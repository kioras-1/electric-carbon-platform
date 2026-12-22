"""Build typed local document graphs and trace cross-sentence table/text relations."""

import re
from collections import Counter, defaultdict

from .kg_extract import (CLAUSE_BREAK, ENTITY_LIST, LIST_TAIL, PROSE_VERB, RELATIONS, SENTENCE_BREAK, _prose_relation,
                        _split_prose, _table_mention_patterns, _table_mentions, _table_text_context, canonical, triple)
from .kg_joint_schema import LABELS, MAX_CANDIDATES, MODEL_NAME, NODE_TYPES


WINDOW = 4
REFERENCE = re.compile(r'^(?:(?:随后|同时|因此|此外|目前|今年|本期|进一步)[，,]?\s*)?'
                       r'(?P<ref>(?:该|上述|这家|这个)(?:发电企业|发电厂|电力公司|电网|电厂|企业|公司|机组|单位|部门|厂|站)'
                       r'|前者|后者|其)\s*(?P<body>.+)$')
FOREIGN_ORG = re.compile(r'^(?:但|其中|同时)?(?P<name>[\u4e00-\u9fffA-Za-z0-9]{2,24}?'
                         r'(?:发电厂|电厂|电网|公司|企业|机组))(?=\s|[，,。于在开展已将正为]|$)')
TABLE_CAPTION = re.compile(r'^(?:表|Table)\s*[A-Za-z]?\s*\d+(?:[.\-－]\d+)*\s*[：:、.]?\s+\S.{0,70}$', re.I)
PAGE_COUNTER = re.compile(r'^(?:第\s*)?\d+\s*(?:页)?(?:\s*[/／]\s*\d+\s*页?)?$')
EXPLICIT_TOPIC = re.compile(
    r'^(?:对于|对|就)\s*(?P<actor>[^，,。；]{1,28}?(?:电网|电厂|电站|公司|企业|机组|部门|单位))\s*[，,]\s*(?P<body>.+)$'
)
METHOD_PURPOSE = re.compile(r'^(?P<method>.{2,55}?(?:方法|工艺|模型|技术))\s*(?:用于|来|以)?(?:计算|核算|测算|确定|评估).+')
DOMAIN_SPLIT = re.compile(r'[，,：:；;、（）()]|(?:分别为|定为|选定|列为|来自|购入|投入|配备|装有|启用|采用|使用|'
                          r'消耗|产生|供给|外售|产出|排出|排放|交付|列入|改用|换装|是|为)')
DOMAIN_NOUN = re.compile(
    r'(?P<entity>[\u4e00-\u9fffA-Za-z0-9·-]{0,14}?'
    r'(?:天然气|石灰石|石膏|炉渣|底渣|粉煤灰|飞灰|灰渣|燃料油|柴油|热水|蒸汽|冷凝水|煤|'
    r'颗粒|生物质燃料|工艺|技术|装置|设备|系统))'
)
UNSPECIFIED = {'燃料', '工艺', '技术', '装置', '设备', '系统', '来料', '矿煤'}
DENIAL = re.compile(r'无关|不涉及|未|不(?:再|需|使|供|产)|并非|取消|排除|仅(?:供|作)参考|背景资料|培训材料|资料附录')
CONTEXT_FEATURES = tuple(re.compile(pattern) for pattern in (
    r'(?:主|主要|运行|锅炉)燃料|燃料品种|燃料类别|原料品种',
    r'出库|入炉投入|核减|核销|扣减|耗用|物料投入',
    r'副产物|排出|排灰|外排物|产出物',
    r'交付|外送|外输|外售|出热介质|送往',
    r'改造|整改|新(?:增|装)|选型|换装|配备|加装',
))


def _entity_matches(name, reference):
    if reference in {'前者', '后者', '其'} or reference.endswith(('单位', '企业', '部门')):
        return True
    if reference.endswith(('厂', '站')):
        return any(token in name for token in ('电厂', '电站', '热电', '发电'))
    if reference.endswith('公司'):
        return any(token in name for token in ('公司', '集团', '企业'))
    return any(token in name for token in ('机组', '电网') if reference.endswith(token))


def _page_margin_lines(pages, entity_pattern):
    repeated = Counter()
    locations = {}
    for page in pages:
        lines = [(index, canonical(line)) for index, line in enumerate(page.text.splitlines()) if line.strip()]
        if len(lines) < 2:
            continue
        for position, (index, line) in (('top', lines[0]), ('bottom', lines[-1])):
            if len(line) > 70 or entity_pattern.search(line) or SENTENCE_BREAK.search(line) or PROSE_VERB.search(line):
                continue
            # Match a changing page suffix only when it agrees with the physical page number.
            signature = re.sub(rf'\s+(?:第\s*)?{page.number}(?:\s*页)?$', ' <页码>', line)
            key = position, signature
            locations[page.number, index] = key
            repeated[key] += 1
    return {location for location, key in locations.items() if repeated[key] >= 2}


def _sentences(pages, names, *, document_layout=False):
    patterns = _table_mention_patterns(names)
    margins = _page_margin_lines(pages, patterns[0]) if document_layout else set()
    for page in pages:
        for index, line in enumerate(page.text.splitlines()):
            if document_layout and ((page.number, index) in margins or PAGE_COUNTER.fullmatch(line.strip())
                                    or TABLE_CAPTION.fullmatch(line.strip())):
                continue
            for raw in _split_prose(line, SENTENCE_BREAK):
                text = canonical(raw)
                if not 4 <= len(text) <= 420 or re.search(r'[=≤≥<>]|^(?:式中|其中[:：]|式内)', text):
                    continue
                matches = tuple(dict.fromkeys(entity for entity, *_ in _table_mentions(text, names, patterns)))
                unknown = FOREIGN_ORG.match(text)
                yield {'page': page.number, 'text': text, 'actors': matches[:8],
                       'unknown': bool(unknown and unknown['name'] not in names and not REFERENCE.match(text))}


def _graph_nodes(sentences, anchors, actor, target, reference, antecedent_index, ordered, nearest):
    nodes, links, identifiers = [], set(), {}

    def add(kind, key, text):
        index = identifiers.get((kind, key))
        if index is None:
            identifiers[kind, key] = index = len(nodes)
            nodes.append((kind, text[:180]))
        return index

    def connect(kind, start, end):
        if start != end:
            links.add((kind, min(start, end), max(start, end)))

    mentions, contexts = defaultdict(list), defaultdict(list)
    sentence_nodes = []
    target_index = len(sentences) - 1
    for offset, sentence in enumerate(sentences):
        sentence_node = add('句子', offset, sentence['text'])
        sentence_nodes.append(sentence_node)
        entities = sentence['actors'] if offset != target_index else (*sentence['actors'], target)
        for entity in dict.fromkeys(entities):
            entity_node = add('实体', entity, entity)
            mention_node = add('提及', (entity, offset), f"{entity}，{sentence['text']}")
            connect('实体-提及', entity_node, mention_node)
            connect('句子-实体', sentence_node, entity_node)
            for prior in mentions[entity]:
                connect('提及-提及', prior, mention_node)
            for prior in contexts[entity]:
                connect('句子-句子', prior, sentence_node)
            mentions[entity].append(mention_node)
            contexts[entity].append(sentence_node)
        if offset:
            connect('相邻句', sentence_nodes[-2], sentence_node)

    head, tail = identifiers['实体', actor], identifiers['实体', target]
    for entity, anchor in anchors.items():
        evidence_node = add('表格三元组', entity, '，'.join(anchor[key] for key in ('subject', 'predicate', 'object')))
        connect('实体-表格三元组', identifiers['实体', entity], evidence_node)
    anchor_sentence, current = sentences[antecedent_index], sentences[target_index]
    context = sorted(set(contexts[actor] + contexts[target]))
    return {'nodes': nodes, 'edges': sorted(links), 'head': head, 'tail': tail, 'context': context,
            'features': [1 / (target_index - antecedent_index), float(anchor_sentence['page'] == current['page']),
                         float(len(anchor_sentence['actors']) == 1), float(ordered == actor) if ordered else 0,
                         float(bool(ordered) and ordered != actor), float(_entity_matches(actor, reference)),
                         float(all(not item['unknown'] for item in sentences[antecedent_index + 1: target_index])),
                         float(antecedent_index == nearest)]}


def joint_candidates(pages, triples):
    refs, aliases = _table_text_context(pages, triples)
    if not refs:
        return []
    anchors = defaultdict(dict)
    for item in triples:
        source = item['evidence']
        if item['subject'] in refs and source.get('row'):
            key = source['page'], source['table'], source['row']
            anchors[item['subject']].setdefault(key, item)
    names = {**{name: name for name in refs}, **aliases}
    sentences = list(_sentences(pages, names))
    result = []
    for index, current in enumerate(sentences):
        match = REFERENCE.match(current['text'])
        if not match:
            continue
        clause = next(_split_prose(match['body'], CLAUSE_BREAK), '')
        fact = _prose_relation('样本电厂' + clause, None)
        if not fact or fact.subject != '样本电厂':
            continue
        cue = RELATIONS[fact.verb.casefold()]
        if cue not in LABELS[1:]:
            continue
        start = max(0, index - WINDOW)
        window = sentences[start:index + 1]
        positions = {}
        for offset, sentence in enumerate(window[:-1]):
            if current['page'] - sentence['page'] <= 1:
                for actor in sentence['actors']:
                    positions[actor] = offset
        if not positions:
            continue
        ref = match['ref']
        nearest = max(positions.values())
        last = window[nearest]
        ordered = None
        if ref in {'前者', '后者'}:
            if len(last['actors']) != 2:
                continue
            ordered = last['actors'][1 if ref == '后者' else 0]
        elif len(last['actors']) > 1:
            # A plural antecedent does not license assigning a singular pronoun to one of its members.
            continue
        targets = _split_prose(LIST_TAIL.sub('', fact.target), ENTITY_LIST) if cue == '供给' else [fact.target]
        local_anchors = {actor: min(anchors[actor].values(), key=lambda item: abs(item['evidence']['page'] - current['page']))
                         for actor in positions}
        for target in targets:
            target = canonical(target)
            if not 2 <= len(target) <= 70 or target in positions:
                continue
            for actor, offset in sorted(positions.items(), key=lambda entry: -entry[1])[:5]:
                graph = _graph_nodes(window, local_anchors, actor, target, ref, offset, ordered, nearest)
                graph['cue'] = cue
                result.append({'subject': actor, 'object': target, 'cue': cue, 'offset': index,
                               'antecedent': window[offset], 'statement': current, 'table_ref': local_anchors[actor],
                               'recipient': fact.recipient,
                               'eligible': (ordered == actor if ordered else _entity_matches(actor, ref))
                               and not any(item['unknown'] for item in window[offset + 1:-1]), 'graph': graph})
                if len(result) >= MAX_CANDIDATES:
                    return result
    return result


def _domain_entities(text, vocabulary):
    names = {(value, match.start()) for value in vocabulary if len(value) >= 2
             for match in re.finditer(re.escape(value), text)}
    start = 0
    for boundary in [*DOMAIN_SPLIT.finditer(text), None]:
        end = boundary.start() if boundary else len(text)
        part = re.sub(r'^(?:主要|实际|此次|当前|其中)\s*', '', text[start:end].strip())
        match = DOMAIN_NOUN.match(part)
        if match and match['entity'] not in UNSPECIFIED:
            names.add((match['entity'], start))
        start = boundary.end() if boundary else end
    return list(dict.fromkeys(name for name, _ in sorted(names, key=lambda item: (item[1], -len(item[0]), item[0]))))


def document_candidates(pages, triples, *, open_pairs=False):
    refs, aliases = _table_text_context(pages, triples)
    if not refs:
        return {}, []
    names = {**{name: name for name in refs}, **aliases}
    regional = defaultdict(set)
    for name in refs:
        if name.endswith('区域电网'):
            regional[name.removesuffix('区域电网') + '电网'].add(name)
    for alias, targets in regional.items():
        if len(targets) == 1:
            names.setdefault(alias, next(iter(targets)))
    sentences = list(_sentences(pages, names, document_layout=True))
    positions = defaultdict(list)
    mentions = [set(sentence['actors']) for sentence in sentences]
    nodes, edges, ids = [], set(), {}
    anchors = defaultdict(list)

    def node(kind, key, text):
        if (kind, key) not in ids:
            ids[kind, key] = len(nodes)
            nodes.append((kind, text))
        return ids[kind, key]

    def link(kind, first, second):
        if first != second:
            edges.add((kind, min(first, second), max(first, second)))

    for item in triples:
        if item['subject'] in refs and item['evidence'].get('row'):
            anchors[item['subject']].append(item)
    pending = []
    for index, sentence in enumerate(sentences):
        for actor in sentence['actors']:
            positions[actor].append(index)
        text = sentence['text']
        reference = REFERENCE.match(text)
        topic = EXPLICIT_TOPIC.match(text) if not reference else None
        scoped_actor = names.get(canonical(topic['actor'])) if topic else None
        body = (reference or topic)['body'] if reference or topic else text
        for clause in _split_prose(body, CLAUSE_BREAK):
            direct = _prose_relation(clause, None)
            marker = PROSE_VERB.match(clause.strip())
            omitted = not reference and not direct and bool(marker)
            if omitted and topic and not scoped_actor:
                # A named organization outside the table cannot inherit another entity's row.
                continue
            fact = (_prose_relation('样本电厂' + clause, None) if reference or omitted else direct)
            if not fact:
                continue
            cue = RELATIONS[fact.verb.casefold()]
            if fact.subject != '样本电厂':
                mentions[index].add(names.get(fact.subject, fact.subject))
            mentions[index].add(canonical(fact.target))
            if cue not in LABELS[1:]:
                continue
            exact = scoped_actor if omitted else names.get(fact.subject) if not reference else ''
            if not exact and not (reference or omitted):
                continue
            prior = {actor: entries[-1 - (entries[-1] == index)] for actor, entries in positions.items()
                     if actor in anchors and (entries[-1] < index or len(entries) > 1)}
            if not prior:
                continue
            nearest = max(prior.values())
            nearest_mentions = sentences[nearest]['actors']
            ref = reference['ref'] if reference else ''
            chosen = None
            if ref in {'前者', '后者'}:
                if len(nearest_mentions) != 2:
                    continue
                chosen = nearest_mentions[ref == '后者']
            elif ref and len(nearest_mentions) > 1:
                continue
            actors = [exact] if exact else sorted(prior, key=prior.get, reverse=True)[:5]
            for actor in actors:
                if actor not in prior:
                    continue
                antecedent = prior[actor]
                if ref and not (_entity_matches(actor, ref) and (not chosen or actor == chosen)):
                    continue
                foreign = any(item['unknown'] for item in sentences[antecedent + 1:index])
                if not exact and (foreign or omitted and (len(nearest_mentions) != 1 or antecedent != nearest)):
                    continue
                method = METHOD_PURPOSE.match(fact.target) if cue == '采用' else None
                targets = (_split_prose(LIST_TAIL.sub('', fact.target), ENTITY_LIST) if cue == '供给'
                           else [method['method'] if method else fact.target])
                for value in targets:
                    target = canonical(value)
                    if not 2 <= len(target) <= 70 or target in prior:
                        continue
                    mentions[index].update((actor, target))
                    table = min(anchors[actor], key=lambda row: abs(row['evidence']['page'] - sentence['page']))
                    pending.append({'subject': actor, 'object': target, 'cue': cue, 'offset': index,
                                    'antecedent': sentences[antecedent], 'antecedent_index': antecedent,
                                    'statement': sentence, 'table_ref': table, 'recipient': fact.recipient,
                                    'eligible': True, 'features': [bool(exact), bool(omitted and not exact), bool(ref), bool(chosen),
                                                   antecedent == nearest, len(nearest_mentions) == 1,
                                                   1 / (index - antecedent), not foreign]})

    if open_pairs:
        known = {item['object'] for item in triples if item['evidence'].get('object_type') == '能源使用情况'
                 and not item['evidence'].get('value') and 2 <= len(item['object']) <= 24}
        explicit = {item['offset'] for item in pending}
        pending = []
        prior = {}
        for index, sentence in enumerate(sentences):
            targets = _domain_entities(sentence['text'], known)
            mentions[index].update(targets)
            actors = [actor for actor in sentence['actors'] if actor in anchors]
            if index not in explicit and targets and prior and not REFERENCE.match(sentence['text']):
                nearest = max(prior.values())
                local = actors or sorted(prior, key=prior.get, reverse=True)[:5]
                ambiguous = not actors and sum(offset == nearest for offset in prior.values()) > 1
                for actor in local:
                    if actor not in prior:
                        continue
                    offset = prior[actor]
                    antecedent = sentences[offset]
                    external = sentence['unknown'] or any(item['unknown'] for item in sentences[offset + 1:index])
                    denied = bool(DENIAL.search(sentence['text']))
                    table = min(anchors[actor], key=lambda item: abs(item['evidence']['page'] - sentence['page']))
                    for target in targets[:8]:
                        if target == actor or target in names:
                            continue
                        pending.append({'subject': actor, 'object': target, 'cue': '', 'offset': index,
                                        'antecedent': antecedent, 'statement': sentence, 'table_ref': table,
                                        'recipient': '', 'eligible': not external and not denied and not ambiguous,
                                        'context_features': [float(bool(pattern.search(sentence['text'])))
                                                             for pattern in CONTEXT_FEATURES],
                                        'features': [actor in actors, not external, offset == nearest,
                                                     antecedent['page'] == sentence['page'],
                                                     len(antecedent['actors']) == 1, bool(actors),
                                                     1 / (index - offset), not denied]})
            prior.update(dict.fromkeys(actors, index))

    sentence_ids, entity_positions = [], defaultdict(list)
    for index, sentence in enumerate(sentences):
        sent = node('句子', index, sentence['text'])
        sentence_ids.append(sent)
        if index:
            link('相邻句', sentence_ids[-2], sent)
        for entity in sorted(mentions[index]):
            ent = node('实体', entity, entity)
            mention = node('提及', (entity, index), f"{entity}，{sentence['text']}")
            link('句子-实体', sent, ent)
            link('实体-提及', ent, mention)
            prior = entity_positions[entity]
            # Chain repeated mentions and sentences through the entity hub.
            if prior:
                link('提及-提及', ids['提及', (entity, prior[-1])], mention)
                link('句子-句子', sentence_ids[prior[-1]], sent)
            prior.append(index)
    for actor, rows in anchors.items():
        ent = node('实体', actor, actor)
        for item in rows:
            source = item['evidence']
            fact = tuple(item[key] for key in ('subject', 'predicate', 'object'))
            tab = node('表格三元组', (fact, source['page'], source['table'], source['row']), '，'.join(fact))
            link('实体-表格三元组', ent, tab)
    candidates, seen = [], set()
    for entry in pending:
        key = tuple(entry[field] for field in ('subject', 'object', 'cue', 'offset'))
        if key in seen:
            continue
        seen.add(key)
        context = sorted(set(entity_positions[entry['subject']] + entity_positions[entry['object']]))
        entry['pair'] = {'head': ids['实体', entry['subject']], 'tail': ids['实体', entry['object']],
                         'context': [sentence_ids[index] for index in context], 'features': entry.pop('features'),
                         'cue': entry['cue']}
        if open_pairs:
            entry['pair']['context_features'] = entry.pop('context_features')
        candidates.append(entry)
        if len(candidates) == MAX_CANDIDATES:
            break
    return {'nodes': nodes, 'edges': sorted(edges)}, candidates


def _graph_preview(graph, limit=24):
    """Build a compact typed subgraph preview (4 node types, 5 edge types) for UI rendering."""
    if not graph or not graph.get('nodes'):
        return None
    raw_nodes, raw_edges = graph['nodes'], graph.get('edges', [])
    picked = []
    # Keep a balanced sample across all 4 node types so the visualization reflects the heterogeneous structure.
    per_type = {'实体': 6, '提及': 6, '句子': 6, '表格三元组': 6}
    counts = defaultdict(int)
    for index, (kind, _text) in enumerate(raw_nodes):
        if len(picked) >= limit:
            break
        if counts[kind] < per_type.get(kind, 4):
            picked.append(index)
            counts[kind] += 1
    selected = {old: new for new, old in enumerate(picked)}
    nodes = [{'id': new, 'type': raw_nodes[old][0], 'text': raw_nodes[old][1]} for old, new in selected.items()]
    edges = [{'type': kind, 'from': selected[first], 'to': selected[second]}
             for kind, first, second in raw_edges if first in selected and second in selected]
    return {
        'total_nodes': len(raw_nodes), 'total_edges': len(raw_edges),
        'node_counts': {kind: sum(k == kind for k, _ in raw_nodes) for kind in NODE_TYPES},
        'edge_types': sorted({kind for kind, _, _ in raw_edges}),
        'nodes': nodes, 'edges': edges,
    }


def extract_joint_relations(pages, triples, model, analysis):
    document = None
    if callable(getattr(type(model), 'joint_document', None)):
        document, candidates = document_candidates(pages, triples)
    else:
        candidates = joint_candidates(pages, triples)
    open_document, open_candidates = ({}, [])
    if callable(getattr(type(model), 'joint_open_document', None)):
        open_document, open_candidates = document_candidates(pages, triples, open_pairs=True)
    preview = _graph_preview(document or open_document)
    summary = {'candidates': len(candidates) + len(open_candidates), 'open_candidates': len(open_candidates),
               'count': 0, 'model': MODEL_NAME, 'status': 'no_candidates',
               **({'document_graph': preview} if preview else {})}
    if not (candidates or open_candidates):
        return [], summary
    predictions = ((model.joint_document(document, [entry['pair'] for entry in candidates]) if document
                    else model.joint([entry['graph'] for entry in candidates])) if candidates else [])
    opened = (model.joint_open_document(open_document, [entry['pair'] for entry in open_candidates])
              if open_candidates else [])
    summary['status'] = 'scored' if len(predictions) == len(candidates) and len(opened) == len(open_candidates) else 'unavailable'
    if not predictions and not opened:
        return [], summary
    model.record(MODEL_NAME, len(predictions) + len(opened))
    ranked = defaultdict(list)
    for current, scored, graph, is_open in ((candidates, predictions, document, False),
                                            (open_candidates, opened, open_document, True)):
        for entry, result in zip(current, scored):
            label, score = result.get('label'), result.get('score', 0)
            accepted = label in LABELS[1:] if is_open else label == entry['cue']
            if entry['eligible'] and accepted and score >= (.83 if is_open else .66):
                ranked[entry['offset'], entry['object']].append((score, entry, graph, label, is_open))
    extracted = []
    for matches in ranked.values():
        matches.sort(key=lambda pair: -pair[0])
        score, entry, document, label, is_open = matches[0]
        if len(matches) > 1 and score - matches[1][0] < .12:
            continue
        anchor, statement = entry['table_ref'], entry['statement']
        source = anchor['evidence']
        previous = entry['antecedent']
        nodes, edges = (document or entry['graph'])['nodes'], (document or entry['graph'])['edges']
        graph_size = len(nodes)
        if document:
            pair = entry['pair']
            evidence_ids = set(pair['context'][:12]) | set(pair['context'][-12:]) | {pair['head'], pair['tail']}
            extra = {endpoint for _, first, second in edges for endpoint in (first, second)
                     if first in (pair['head'], pair['tail']) or second in (pair['head'], pair['tail'])}
            selected = sorted(evidence_ids) + sorted(extra - evidence_ids)[:32]
            indices = {index: new for new, index in enumerate(selected)}
            nodes = [nodes[index] for index in selected]
            edges = [(kind, indices[first], indices[second]) for kind, first, second in edges
                     if first in indices and second in indices]
        trace = {'model': MODEL_NAME, 'score': round(score, 4),
                 **({'candidate_source': '全文实体对'} if is_open else {}),
                 'document_nodes': graph_size, 'attention': '字符级' if document else '句子级',
                 'antecedent': {key: previous[key] for key in ('page', 'text')},
                 'table_fact': {key: anchor[key] for key in ('subject', 'predicate', 'object')},
                 'nodes': {kind: sum(node_kind == kind for node_kind, _ in nodes) for kind in NODE_TYPES},
                 'edge_types': sorted({kind for kind, _, _ in edges}),
                 'subgraph': {'nodes': [{'id': index, 'type': kind, 'text': text}
                                       for index, (kind, text) in enumerate(nodes)],
                              'edges': [{'type': kind, 'from': first, 'to': second} for kind, first, second in edges]}}
        recipient = {'recipient': entry['recipient']} if entry['recipient'] else {}
        item = triple(entry['subject'], label, entry['object'], 'table', statement['page'], statement['text'],
                      table=source['table'], table_page=source['page'], row=source['row'],
                      subject_type=source.get('subject_type'), joint=trace, **recipient)
        if item:
            table = analysis.get(f"{source['page']}:{source['table']}")
            if table is not None:
                table.setdefault('joint_relations', []).append({key: item[key] for key in ('subject', 'predicate', 'object')})
            extracted.append(item)
    summary['count'] = len(extracted)
    return extracted, summary
