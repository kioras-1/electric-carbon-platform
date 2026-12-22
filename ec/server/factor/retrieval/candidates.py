"""Candidate features from graph facts only. No supervision or trained scores here."""
from collections import defaultdict,deque
from factor.knowledge.generator import digest
from .queries import normalize_query

RELATION_TEXT={'BELONGS_TO':'地域隶属','HAS_UNIT':'拥有机组','USES_ENERGY':'使用能源','IMPORTS_FROM':'电力调入关联'}
KIND_TEXT={'region':'区域','plant':'电厂','unit':'机组','energy':'能源'}
FEATURE_KEYS={'path_text','context_texts','candidate_kind','path_hops'}

def candidate_set_id(data,query,dataset_sha=None):
    return 'c-'+digest(dict(dataset_sha256=dataset_sha or digest(data),target_id=query['target_id'],time_start=query['time_start'],time_end=query['time_end']))[:24]

def temporal_relations(data,query):
    facts={}
    for relation in data['relations']:
        if relation['relation']!='IMPORTS_FROM':continue
        rows=[r for r in data['transfer_records'] if r['source_region_id']==relation['target_id'] and r['target_region_id']==relation['source_id'] and query['time_start']<=r['time_start']<query['time_end']]
        if not rows:raise ValueError('候选时段缺少已声明交换关系的记录')
        facts[relation['id']]=dict(state='positive' if any(r['energy_kwh']>0 for r in rows) else 'zero',record_ids=[r['record_id'] for r in rows])
    return facts

def build_candidates(data,query,dataset_sha=None):
    query=normalize_query(data,query);entities={e['id']:e for e in data['entities']};relations={r['id']:r for r in data['relations']}
    facts=temporal_relations(data,query);adjacency=defaultdict(list);priority={'BELONGS_TO':0,'HAS_UNIT':1,'IMPORTS_FROM':2,'USES_ENERGY':3}
    for relation in data['relations']:
        adjacency[relation['source_id']].append((relation['target_id'],relation,'forward'))
        adjacency[relation['target_id']].append((relation['source_id'],relation,'reverse'))
    for values in adjacency.values():values.sort(key=lambda item:(priority[item[1]['relation']],item[0],item[1]['id']))
    target=query['target_id'];paths={target:[]};queue=deque([target])
    while queue:
        current=queue.popleft()
        # Shared energy nodes are attributes, not a shortcut between regions.
        if entities[current]['kind']=='energy':continue
        for nxt,relation,direction in adjacency[current]:
            if nxt not in paths:
                paths[nxt]=paths[current]+[dict(from_id=current,to_id=nxt,relation_id=relation['id'],relation=relation['relation'],direction=direction)]
                queue.append(nxt)
    if set(paths)!=set(entities):raise ValueError('存在无法从主题定位的候选实体')
    def relation_text(relation):
        value=RELATION_TEXT[relation['relation']]
        if relation['id'] in facts:value+='（查询区间电量状态：'+('正值' if facts[relation['id']]['state']=='positive' else '零值')+'）'
        return value
    dataset_sha=dataset_sha or digest(data);cid=candidate_set_id(data,query,dataset_sha);candidates=[]
    order=sorted((i for i in entities if i!=target),key=lambda i:digest([cid,i]))
    for eid in order:
        entity=entities[eid];path=paths[eid];path_ids={step['relation_id'] for step in path}
        tokens=[entities[target]['name']]
        for index,step in enumerate(path):
            tokens.append(' --'+relation_text(relations[step['relation_id']])+('/正向' if step['direction']=='forward' else '/逆向')+'--> ')
            tokens.append('[候选实体]' if index==len(path)-1 else entities[step['to_id']]['name'])
        context_ids=sorted(r['id'] for r in data['relations'] if eid in (r['source_id'],r['target_id']) and r['id'] not in path_ids)
        texts=[]
        for rid in context_ids:
            relation=relations[rid]
            a='[候选实体]' if relation['source_id']==eid else entities[relation['source_id']]['name']
            b='[候选实体]' if relation['target_id']==eid else entities[relation['target_id']]['name']
            texts.append(a+' --'+relation_text(relation)+'--> '+b)
        evidence=sorted({record for rid in path_ids|set(context_ids) for record in facts.get(rid,{}).get('record_ids',[])})
        candidates.append(dict(entity_id=eid,entity_name=entity['name'],features=dict(path_text=''.join(tokens),context_texts=texts,candidate_kind=entity['kind'],path_hops=len(path)),
            provenance=dict(path=path,context_relation_ids=context_ids,temporal_record_ids=evidence),
            proposal='base_1_or_2_hops' if len(path)<=2 else 'explicit_topology_extension'))
    return dict(candidate_set_id=cid,dataset_sha256=dataset_sha,target_id=target,time_start=query['time_start'],time_end=query['time_end'],
                policy='graph-paths-v1',query_graph_context=[dict(relation_id=rid,**fact) for rid,fact in sorted(facts.items())],candidates=candidates,
                model_trained=False,contains_supervision=False)
