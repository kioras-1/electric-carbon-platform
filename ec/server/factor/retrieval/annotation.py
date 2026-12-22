"""Offline graph-grounded supervision. Never used as neural inference results."""
from collections import defaultdict
from factor.knowledge.generator import digest
from .queries import normalize_query,semantic_group_id

def annotate(data,query,candidate_set,dataset_sha=None):
    query=normalize_query(data,query);entities={e['id']:e for e in data['entities']}
    parent={r['source_id']:r['target_id'] for r in data['relations'] if r['relation']=='BELONGS_TO'}
    unit_parent={r['target_id']:r['source_id'] for r in data['relations'] if r['relation']=='HAS_UNIT'}
    target=query['target_id']
    def ancestor(child,owner):
        seen=set()
        while child not in seen:
            if child==owner:return True
            seen.add(child)
            if child not in parent:return False
            child=parent[child]
        raise ValueError('空间关系循环')
    local_units={uid for uid,pid in unit_parent.items() if ancestor(pid,target)}
    districts={eid for eid,e in entities.items() if e.get('region_level')=='district' and ancestor(eid,target)}
    positive=set(local_units);reasons=defaultdict(set)
    for uid in local_units:reasons[uid].add('local_generation_operand')
    relevant_flows=[];excluded_internal=[]
    if query['factor_type'] in ('average','both'):
        for row in data['transfer_records']:
            if not query['time_start']<=row['time_start']<query['time_end'] or row['target_region_id'] not in districts:continue
            if row['source_region_id'] in districts:excluded_internal.append(row['record_id']);continue
            relevant_flows.append(row)
            if row['energy_kwh']<=0:continue
            source=row['source_region_id']
            if entities[source]['region_level']=='external':positive.add(source);reasons[source].add('external_direct_factor_operand')
            else:
                source_units={uid for uid,pid in unit_parent.items() if ancestor(pid,source)}
                if not source_units:raise ValueError('内部来源区域缺少直接因子所需原子机组')
                positive.update(source_units)
                for uid in source_units:reasons[uid].add('import_source_generation_operand')
    candidate_ids={c['entity_id'] for c in candidate_set['candidates']}
    if not positive or not positive<=candidate_ids:raise ValueError('候选集合未覆盖所需变量拥有者')
    evidence={};sources=set()
    for eid in sorted(positive):
        rows=[]
        if entities[eid]['kind']=='unit':
            generation=[r for r in data['generation_records'] if r['unit_id']==eid and query['time_start']<=r['time_start']<query['time_end']]
            rows.extend(generation)
            rows.extend(r for r in data['fuel_records'] if r['unit_id']==eid and query['time_start']<=r['time_start']<query['time_end'])
        else:rows.extend(r for r in data['external_factor_records'] if r['region_id']==eid and query['time_start']<=r['time_start']<query['time_end'])
        if not rows:raise ValueError('正实体没有对应时段的原始记录')
        sources.update(r['source_id'] for r in rows)
        evidence[eid]=dict(roles=sorted(reasons[eid]),record_ids=sorted(r['record_id'] for r in rows))
    sources.update(r['source_id'] for r in relevant_flows)
    negative=candidate_ids-positive;negative_reasons={}
    for eid in sorted(negative):
        entity=entities[eid]
        negative_reasons[eid]='context_not_atomic_operand' if entity['kind'] in ('plant','region','energy') and entity.get('region_level')!='external' else 'inactive_or_not_required_external_source' if entity.get('region_level')=='external' else 'unit_outside_required_scope'
    dataset_sha=dataset_sha or digest(data)
    return dict(query_group_id=semantic_group_id(data,query,dataset_sha),query=query,dataset_sha256=dataset_sha,candidate_set_id=candidate_set['candidate_set_id'],
                positive_entity_ids=sorted(positive),negative_entity_ids=sorted(negative),
                target_distribution={eid:(1/len(positive) if eid in positive else 0.) for eid in sorted(candidate_ids)},
                evidence=evidence,exchange_record_ids=sorted(r['record_id'] for r in relevant_flows),excluded_internal_flow_record_ids=sorted(excluded_internal),source_ids=sorted(sources),
                negative_reasons=negative_reasons,label_origin='offline_graph_rules_checked_against_records',model_prediction=False,
                definition='需要读取计算属性的原子实体；地域/电厂父级作为上下文，不重复计入排放求和')
