"""LLM-assisted fine-grained relation categorization for formula KG triples."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import re
from threading import Lock

import requests


SERVER_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = SERVER_ROOT.parent
CONFIG_PATH = Path(os.getenv('EC_CONFIG_DIR', str(PROJECT_ROOT / 'config'))) / 'app-config.json'
CACHE_PATH = SERVER_ROOT / 'data' / 'formula_llm_cache.json'
_CACHE_LOCK = Lock()


def _load_cache() -> dict:
    try:
        if CACHE_PATH.is_file():
            data = json.loads(CACHE_PATH.read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def _save_cache(cache: dict) -> None:
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        # Keep cache bounded to most recent 2000 entries
        if len(cache) > 2000:
            keys = list(cache.keys())[-2000:]
            cache = {k: cache[k] for k in keys}
        CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding='utf-8')
    except OSError:
        pass


def _cache_key(model: str, item: dict) -> str:
    raw = '|'.join((
        'v3',
        model,
        item.get('subject', ''),
        item.get('predicate', ''),
        item.get('object', ''),
        item.get('formula', ''),
        item.get('paths', ''),
    ))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]


def _ollama_settings() -> dict:
    cfg = {}
    try:
        if CONFIG_PATH.is_file():
            cfg = json.loads(CONFIG_PATH.read_text(encoding='utf-8')).get('ollama', {})
    except (OSError, ValueError):
        pass
    return {
        'base_url': (os.getenv('OLLAMA_BASE_URL') or cfg.get('base_url') or 'http://127.0.0.1:11434').strip().rstrip('/'),
        'model': (os.getenv('OLLAMA_MODEL') or cfg.get('model') or 'qwen2.5:7b').strip(),
        'timeout': int(os.getenv('OLLAMA_TIMEOUT') or cfg.get('timeout') or 90),
    }


def choose_ollama_model(preferred: str, available: list[str]) -> str:
    if not available:
        return preferred
    if preferred in available:
        return preferred
    for fallback in ('qwen2.5:7b', 'qwen2.5:3b'):
        if fallback in available:
            return fallback
    non_think = [m for m in available if 'r1' not in m.lower()]
    return non_think[0] if non_think else available[0]


def _direct_session() -> requests.Session:
    """Bypass system HTTP proxies (e.g. Clash 7897) when talking to local Ollama."""
    session = requests.Session()
    session.trust_env = False
    return session


def strip_think_tags(text: str) -> str:
    return re.sub(r'<think>[\s\S]*?</think>', '', text or '', flags=re.I).strip()


def _parse_json_list(content: str) -> list[dict]:
    cleaned = strip_think_tags(content)
    fenced = re.search(r'```(?:json)?\s*([\s\S]*?)```', cleaned, re.I)
    if fenced:
        cleaned = fenced.group(1).strip()
    for open_c, close_c in (('[', ']'), ('{', '}')):
        start = cleaned.find(open_c)
        end = cleaned.rfind(close_c)
        if start >= 0 and end > start:
            try:
                parsed = json.loads(cleaned[start:end + 1])
                if isinstance(parsed, list):
                    return parsed
                if isinstance(parsed, dict):
                    for key in ('items', 'relations', 'results', 'data', 'triples', 'refined_relations'):
                        if isinstance(parsed.get(key), list):
                            return parsed[key]
                    for value in parsed.values():
                        if isinstance(value, list) and value and isinstance(value[0], dict):
                            return value
                    if parsed and all(isinstance(v, dict) for v in parsed.values()):
                        out = []
                        for k, v in parsed.items():
                            row = dict(v)
                            if 'idx' not in row and str(k).isdigit():
                                row['idx'] = int(k)
                            out.append(row)
                        return out
                    if 'refined_relation' in parsed or 'relation' in parsed:
                        return [parsed]
            except ValueError:
                continue
    return []


COARSE_PREDICATES = {'计算依赖', '正相关', '负相关', '约束', '依赖', '影响', '相关'}


def _domain_role_prefix(text: str) -> str:
    s = str(text or '')
    for kw, short in (
        ('低位发热量', '燃料热值'),
        ('燃料消耗', '燃料耗量'),
        ('CO2', '燃料碳因子'),
        ('二氧化碳', '燃料碳因子'),
        ('概率权重', '调度权重'),
        ('权重', '加权系数'),
        ('低成本/必须运行机组', '低成本机组'),
        ('新增机组', '新增机组'),
        ('样本机组', '样本机组'),
        ('上网电量', '上网电量'),
        ('发电量', '发电量'),
        ('排放因子', '排放因子'),
        ('线损', '线损率'),
        ('热值', '热值'),
        ('煤耗', '煤耗'),
    ):
        if kw in s:
            return short
    return ''


def _heuristic_refine(edge: dict) -> tuple[str, str]:
    predicate = str(edge.get('predicate') or '').strip()
    ev = (edge.get('evidence') or [{}])[0] if isinstance(edge.get('evidence'), list) else {}
    paths = ev.get('formula_paths') or []
    flat = ' '.join(' '.join(str(step) for step in p) for p in paths)
    derivation = str(ev.get('derivation') or '')
    constraint = str(ev.get('constraint') or '')
    logical = str(ev.get('logical_condition') or '')
    obj = str(edge.get('object') or '')
    subj = str(edge.get('subject') or '')
    role = _domain_role_prefix(obj)

    if predicate == '计算依赖':
        if '÷ 右支' in flat:
            return f'{role or "分母"}加权归一化分母', '位于分母位置，作为加权平均或单位换算的归一化基准'
        if '∑' in flat and '÷' in flat:
            return f'{role or "求和项"}分子加权计算', '位于求和分子项，参与加权平均计算'
        if '∑' in flat:
            return f'{role or "求和项"}累加核算依赖', '通过求和算子累加计算目标电碳指标'
        if '×' in flat:
            return f'{role or "因子"}乘积权重计算', '以乘积因子或权重形式参与目标量计算'
        if '+' in flat or '−' in flat:
            return f'{role or "分量"}线性加权合成', '以线性项形式参与目标量合成计算'
        return f'{role or "输入变量"}直接核算依赖', '目标量由该输入变量直接计算得到'

    if predicate == '正相关':
        if '∑' in flat:
            return f'{role or "分子"}求和正向驱动', '位于求和分子项，增大将直接推高目标排放指标'
        if '÷ 左支' in flat:
            return f'{role or "分子"}同向正向放大', '位于分式分子，与目标值同向递增'
        if '×' in flat:
            return f'{role or "因子"}乘积正向增益', '作为正向乘数放大目标电碳指标'
        return f'{role or "变量"}单调正向驱动', '其他变量固定时随该变量同向递增'

    if predicate == '负相关':
        if '÷ 右支' in flat:
            return f'{role or "分母"}分母反向抑制', '位于分式分母，增大将直接拉低单位排放指标'
        if '− 右支' in flat or '负号' in flat:
            return f'{role or "减项"}减项反向抵扣', '位于减法/负号分支，对目标值起抵扣作用'
        return f'{role or "变量"}单调反向抑制', '其他变量固定时随该变量反向递减'

    if predicate == '约束':
        if derivation == '求和范围子树' or ev.get('bound_index'):
            return '求和索引边界约束', f'限定求和索引范围（{constraint or ev.get("bound_index")}）'
        if logical:
            return '量化域成立约束', f'在逻辑域 {logical} 下成立的约束'
        if 'max' in obj.lower() or '上限' in obj or '<=' in constraint or '<' in constraint:
            return f'{role or "变量"}上限阈值约束', f'限制变量不超过上界（{constraint}）'
        if 'min' in obj.lower() or '下限' in obj or '>=' in constraint or '>' in constraint:
            return f'{role or "变量"}下限阈值约束', f'限制变量不低于下界（{constraint}）'
        if '权重' in subj or '权重' in obj or 'λ' in subj or 'λ' in obj:
            return '调度权重区间约束', '限定调度或加权系数的取值边界'
        return f'{role or "表达式"}数学关系约束', f'由公式结构推导的约束（{constraint or derivation}）'

    return predicate or '公式语义关联', '基于公式结构推导'


def _call_ollama(items: list[dict], settings: dict) -> dict[int, tuple[str, str]]:
    prompt_lines = []
    for item in items:
        prompt_lines.append(
            f"{item['idx']}. 主体={item['subject']} | 基础关系={item['predicate']} | 客体={item['object']} "
            f"| 公式={item['formula']} | 路径={item['paths']}"
        )
    system_prompt = (
        '你是电力碳排放公式知识图谱专家。请把每条粗粒度的公式关系（计算依赖/正相关/负相关/约束）细化为'
        '兼具「当前客体业务含义 + 数学运算角色」的精细关系名（5~10个汉字）。\n'
        '硬性要求：\n'
        '1. 禁止原样照抄「计算依赖」「正相关」「负相关」「约束」这四个粗词！\n'
        '2. 必须严格忠实于当前输入的主体、客体与公式，只能提炼输入中实际出现的业务名词，'
        '严禁凭空引入输入中不存在的概念（例如输入没提到电网/调度/脱硫时绝不能出现这些词）！\n'
        '3. 命名模板：<客体简称> + <数学角色>（如“乘积核算”“分子正向驱动”“分母反向抑制”“累加贡献”“边界约束”）。\n'
        '4. 必须覆盖输入的每一条 idx，严格返回 JSON 对象：'
        '{"items": [{"idx": 0, "refined_relation": "燃料耗量乘积核算", "reason": "简短理由"}]}'
    )
    payload = {
        'model': settings['model'],
        'stream': False,
        'format': 'json',
        'options': {'temperature': 0.15},
        'messages': [
            {'role': 'system', 'content': system_prompt},
            {'role': 'user', 'content': '\n'.join(prompt_lines)},
        ],
    }
    session = _direct_session()
    resp = session.post(f"{settings['base_url']}/api/chat", json=payload, timeout=settings['timeout'])
    resp.raise_for_status()
    data = resp.json()
    content = (data.get('message') or {}).get('content') or ''
    parsed = _parse_json_list(content)
    mapped: dict[int, tuple[str, str]] = {}
    for pos, row in enumerate(parsed):
        if not isinstance(row, dict):
            continue
        raw_idx = row.get('idx', row.get('index', row.get('id', pos)))
        try:
            idx = int(str(raw_idx).strip())
        except ValueError:
            idx = pos
        rel = str(row.get('refined_relation') or row.get('relation') or row.get('category') or '').strip()[:20]
        reason = str(row.get('reason') or row.get('explanation') or '').strip()[:120]
        src_item = next((it for it in items if it['idx'] == idx), None)
        hallucinated = False
        if src_item and rel:
            src_blob = f"{src_item['subject']} {src_item['object']} {src_item['formula']}"
            for guard_kw in ('调度', '低成本', '新增机组', '样本机组', '区域电网', '电网', '脱硫', '净购入'):
                if guard_kw in rel and guard_kw not in src_blob:
                    hallucinated = True
                    break
        if rel and not hallucinated and rel not in COARSE_PREDICATES and len(rel) >= 4:
            mapped[idx] = (rel, reason)
    if not mapped:
        logging.warning('Ollama returned unparsed or coarse content: %s', content[:300])
    return mapped


def refine_formula_relations(edges: list[dict], method_evidence: dict | None = None) -> dict:
    """Attach fine-grained relation categories via local Ollama LLM (chunked per formula) with fallback."""
    if not edges:
        return {'llm_used': False, 'model': '', 'refined_count': 0, 'source': 'none'}

    settings = _ollama_settings()
    all_items = []
    for idx, edge in enumerate(edges[:48]):
        ev = (edge.get('evidence') or [{}])[0] if isinstance(edge.get('evidence'), list) else {}
        paths = ev.get('formula_paths') or []
        all_items.append({
            'idx': idx,
            'tree_id': str(ev.get('formula_tree_id') or 'default'),
            'subject': str(edge.get('subject') or ''),
            'predicate': str(edge.get('predicate') or ''),
            'object': str(edge.get('object') or ''),
            'formula': str(ev.get('formula') or ev.get('formula_latex') or '')[:120],
            'paths': ' ; '.join('->'.join(map(str, p)) for p in paths[:2]) or str(ev.get('derivation') or ''),
        })

    # Check local hash cache first so repeated runs on the same formulas return instantaneously
    llm_map: dict[int, tuple[str, str]] = {}
    cache_hits = 0
    with _CACHE_LOCK:
        cache = _load_cache()
    uncached_items = []
    for item in all_items:
        ckey = _cache_key(settings['model'], item)
        cached = cache.get(ckey)
        if isinstance(cached, dict) and cached.get('refined_relation'):
            llm_map[item['idx']] = (cached['refined_relation'], cached.get('reason', ''))
            cache_hits += 1
        else:
            uncached_items.append(item)

    # Group uncached items into small batches (max 6 per formula)
    chunks: list[list[dict]] = []
    by_tree: dict[str, list[dict]] = {}
    for item in uncached_items:
        by_tree.setdefault(item['tree_id'], []).append(item)
    for group in by_tree.values():
        for i in range(0, len(group), 6):
            chunks.append(group[i:i + 6])

    llm_used = cache_hits > 0
    llm_error = ''
    if chunks:
        try:
            session = _direct_session()
            probe = session.get(f"{settings['base_url']}/api/tags", timeout=2.0)
            if probe.ok:
                available = [m.get('name', '') for m in (probe.json().get('models') or []) if isinstance(m, dict)]
                chosen_model = choose_ollama_model(settings['model'], available)
                new_entries = {}
                for chunk in chunks:
                    part = _call_ollama(chunk, {**settings, 'model': chosen_model})
                    llm_map.update(part)
                    for item in chunk:
                        if item['idx'] in part:
                            rel, reason = part[item['idx']]
                            new_entries[_cache_key(chosen_model, item)] = {'refined_relation': rel, 'reason': reason}
                if new_entries:
                    with _CACHE_LOCK:
                        merged = _load_cache()
                        merged.update(new_entries)
                        _save_cache(merged)
                if llm_map:
                    llm_used = True
                    settings['model'] = chosen_model
            else:
                llm_error = f'Ollama HTTP {probe.status_code}'
        except Exception as exc:
            llm_error = str(exc)
            logging.info('Ollama formula refinement unavailable, using structural semantic fallback: %s', exc)

    refined_count = 0
    for idx, edge in enumerate(edges):
        if idx in llm_map:
            rel, reason = llm_map[idx]
            by = f"Ollama {settings['model']}"
        else:
            rel, reason = _heuristic_refine(edge)
            by = '公式路径语义细化（Ollama 未启动兜底）'
        edge['refined_predicate'] = rel
        edge['refined_reason'] = reason
        edge['refined_by'] = by
        if isinstance(edge.get('evidence'), list) and edge['evidence']:
            edge['evidence'][0]['refined_relation'] = rel
            edge['evidence'][0]['refined_reason'] = reason
            edge['evidence'][0]['refined_by'] = by
        refined_count += 1

    return {
        'llm_used': llm_used,
        'model': settings['model'] if llm_used else '公式路径语义细化（兜底）',
        'configured_model': settings['model'],
        'base_url': settings['base_url'],
        'refined_count': refined_count,
        'cache_hits': cache_hits,
        'fallback_reason': '' if llm_used else llm_error,
    }


def _damerau_one(a: str, b: str) -> bool:
    """True when two short stems differ by at most 1 edit or 1 adjacent transposition."""
    a, b = a.casefold(), b.casefold()
    if a == b:
        return True
    if len(a) == len(b):
        diffs = [i for i, (ca, cb) in enumerate(zip(a, b)) if ca != cb]
        if len(diffs) == 1:
            return True
        if len(diffs) == 2 and diffs[1] == diffs[0] + 1:
            i, j = diffs
            return a[i] == b[j] and a[j] == b[i]
        return False
    if abs(len(a) - len(b)) == 1:
        short, long = (a, b) if len(a) < len(b) else (b, a)
        for i in range(len(long)):
            if long[:i] + long[i + 1:] == short:
                return True
    return False


def _split_symbol(sym: str) -> tuple[str, str]:
    base = str(sym or '').split('__sup__', 1)[0]
    brace = re.match(r'^([A-Za-zΑ-Ωα-ω][A-Za-z0-9]*)_\{([^{}]+)\}$', base)
    if brace:
        stem, sub = brace.group(1), brace.group(2)
    else:
        stem, _, sub = base.partition('_')
    norm_sub = re.sub(r'[\s_,，−\-]+', '', sub).casefold()
    return stem, norm_sub


def _page_raw_definitions(page_text: str) -> list[tuple[str, str, str]]:
    """Extract all (symbol, meaning, raw_line) pairs from a page regardless of symbol whitelist."""
    found = []
    sym_pat = r'(?:[A-Za-zΑ-Ωα-ω][A-Za-z0-9]*_\{[A-Za-z0-9_,−-]+\}|[A-Za-zΑ-Ωα-ω][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)'
    for line in re.split(r'[\n；;]+', page_text or ''):
        cleaned = line.strip()
        if not cleaned or len(cleaned) > 220:
            continue
        m = re.match(rf'^(?:其中\s*|式中[：:]?\s*)?({sym_pat})\s*(?:是|为|表示|代表|是指|定义为)\s*([^。；;\n]{{2,95}})', cleaned)
        if not m:
            continue
        sym, meaning = m.group(1).strip(), m.group(2).strip().rstrip('；;。，,')
        meaning = re.sub(r'\s*[（(][^()（）]{1,30}[）)]\s*$', '', meaning).strip()
        if len(meaning) >= 2:
            found.append((sym, meaning, cleaned))
    return found


def fill_missing_formula_definitions(pages, method_evidence: dict | None, graph: dict) -> dict:
    """Fill unmatched formula variable definitions via (1) typo/OCR tolerance, (2) local Ollama context."""
    if not method_evidence:
        return {'typo_filled': 0, 'llm_filled': 0, 'filled': {}}

    page_map = {page.number: (page.text or '') for page in (pages or [])}
    missing: list[tuple[str, int, str, str]] = []  # (tree_key, page_num, symbol, latex)
    seen_missing = set()
    for tree_key, info in method_evidence.items():
        page_num = int(info.get('page') or 0)
        latex = str(info.get('latex') or '')
        for sym, defn in (info.get('variables') or {}).items():
            if defn is None and len(sym) >= 2 and (page_num, sym) not in seen_missing:
                seen_missing.add((page_num, sym))
                missing.append((tree_key, page_num, sym, latex))

    if not missing:
        return {'typo_filled': 0, 'llm_filled': 0, 'filled': {}}

    resolved: dict[tuple[int, str], dict] = {}
    typo_filled = 0
    llm_filled = 0

    # Tier 2: same-subscript edit-distance <= 1 / transposition tolerance (e.g. EF_EL_k_y <-> FE_{EL,k,y})
    still_missing = []
    for tree_key, page_num, sym, latex in missing:
        stem, sub = _split_symbol(sym)
        matched = None
        if sub and len(stem) >= 2:
            nearby_text = '\n'.join(page_map.get(p, '') for p in (page_num, page_num - 1, page_num + 1))
            for cand_sym, meaning, raw_line in _page_raw_definitions(nearby_text):
                c_stem, c_sub = _split_symbol(cand_sym)
                if c_sub == sub and _damerau_one(stem, c_stem):
                    matched = {
                        'name': meaning,
                        'page': page_num,
                        'text': raw_line,
                        'model': f'符号容错对齐（原文 {cand_sym}）',
                    }
                    break
        if matched:
            resolved[(page_num, sym)] = matched
            typo_filled += 1
        else:
            still_missing.append((tree_key, page_num, sym, latex))

    # Tier 3: local Ollama context gap-filling for remaining unmatched variables
    if still_missing:
        settings = _ollama_settings()
        try:
            session = _direct_session()
            probe = session.get(f"{settings['base_url']}/api/tags", timeout=2.0)
            if probe.ok:
                available = [m.get('name', '') for m in (probe.json().get('models') or []) if isinstance(m, dict)]
                model = choose_ollama_model(settings['model'], available)
                by_page: dict[int, list[tuple[str, str]]] = {}
                for _, page_num, sym, latex in still_missing[:12]:
                    by_page.setdefault(page_num, []).append((sym, latex))
                for page_num, items in by_page.items():
                    cur_txt = (page_map.get(page_num) or '')[:1800]
                    next_txt = (page_map.get(page_num + 1) or '')[:900]
                    context = f'【第 {page_num} 页】\n{cur_txt}'
                    if next_txt.strip():
                        context += f'\n\n【第 {page_num + 1} 页】\n{next_txt}'
                    if not context.strip():
                        continue
                    var_lines = '\n'.join(f'- {sym}（所在公式：{latex[:120]}）' for sym, latex in items)
                    prompt = (
                        '请严格根据下面的文档原文，为缺失释义的公式变量提取简洁准确的中文含义（只从原文归纳，不得编造；'
                        '必须严格核对变量下标与所在公式语境，例如 EF_电 对应电力/电网排放因子而非脱硫排放因子；'
                        '若公式在页尾，其“式中”释义常在下一页开头；若原文完全未提及，meaning 返回空字符串）。\n'
                        '严格返回 JSON 对象：{"items": [{"symbol": "变量原名", "meaning": "中文含义"}]}\n\n'
                        f'待补充变量：\n{var_lines}\n\n文档原文：\n{context}'
                    )
                    resp = session.post(
                        f"{settings['base_url']}/api/chat",
                        json={
                            'model': model,
                            'stream': False,
                            'format': 'json',
                            'options': {'temperature': 0.1},
                            'messages': [{'role': 'user', 'content': prompt}],
                        },
                        timeout=settings['timeout'],
                    )
                    if not resp.ok:
                        continue
                    content = (resp.json().get('message') or {}).get('content') or ''
                    for row in _parse_json_list(content):
                        if not isinstance(row, dict):
                            continue
                        sym = str(row.get('symbol') or '').strip()
                        meaning = str(row.get('meaning') or row.get('name') or '').strip().rstrip('。；;，,')
                        if sym and 2 <= len(meaning) <= 70 and meaning != sym and (page_num, sym) not in resolved:
                            if any(s == sym for s, _ in items):
                                resolved[(page_num, sym)] = {
                                    'name': meaning,
                                    'page': page_num,
                                    'text': '由公式上下文语义归纳补全',
                                    'model': f'Ollama {model}（语义补全）',
                                }
                                llm_filled += 1
        except Exception as exc:
            logging.info('Ollama formula variable gap-filling skipped: %s', exc)

    if not resolved:
        return {'typo_filled': 0, 'llm_filled': 0, 'filled': {}}

    # Apply resolved definitions back to method_evidence, graph nodes, and graph edges
    sym_to_name = {sym: info['name'] for (_, sym), info in resolved.items()}
    sym_to_defn = {sym: info for (_, sym), info in resolved.items()}
    for info in method_evidence.values():
        page_num = int(info.get('page') or 0)
        variables = info.get('variables') or {}
        for sym in list(variables):
            if variables[sym] is None:
                defn = resolved.get((page_num, sym)) or sym_to_defn.get(sym)
                if defn:
                    variables[sym] = defn

    for node in graph.get('nodes') or []:
        label = node.get('label')
        if label in sym_to_name:
            node['label'] = sym_to_name[label]

    for edge in graph.get('edges') or []:
        if edge.get('subject') in sym_to_name:
            edge['subject'] = sym_to_name[edge['subject']]
        if edge.get('object') in sym_to_name:
            edge['object'] = sym_to_name[edge['object']]
        for ev in edge.get('evidence') or []:
            vdefs = ev.setdefault('variable_definitions', {})
            for sym in ev.get('symbols') or []:
                if sym in sym_to_defn and sym not in vdefs:
                    vdefs[sym] = sym_to_defn[sym]

    return {'typo_filled': typo_filled, 'llm_filled': llm_filled, 'filled': sym_to_name}
