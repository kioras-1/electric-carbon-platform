"""City queries reuse trained regional retrieval; no annotation or required-set oracle."""
from copy import deepcopy
from factor.attributes.checks import Topology

POLICY='city-district-trained-retrieval-v1'

def retrieve(engine,data,query,check=lambda:None):
    primary=engine.retrieve(data,query)
    target=next(e for e in data['entities'] if e['id']==primary['query']['target_id'])
    # Atomic district and plant behaviour remains the frozen neural decoder.
    if target.get('region_level')!='city' or primary['query']['factor_type']=='direct':return primary
    districts=sorted(Topology(data).districts(target['id']))
    if len(districts)<2:return primary
    result=deepcopy(primary);primary_ids=set(primary['selected_entity_ids']);selected=set(primary_ids)
    traces=[];origins={eid:[target['id']] for eid in primary_ids}
    for district in districts:
        check()
        subquery=dict(primary['query'],target_id=district,target_type='region')
        sub=engine.retrieve(data,subquery)
        # All calls must use the same pinned dataset and checkpoint.
        if sub['dataset_sha256']!=primary['dataset_sha256'] or sub['checkpoint_sha256']!=primary['checkpoint_sha256']:
            raise ValueError('分层检索使用了不同的图谱或模型快照')
        ids=set(sub['selected_entity_ids']);selected.update(ids)
        for eid in ids:origins.setdefault(eid,[]).append(district)
        traces.append(dict(target_id=district,query=sub['query'],selected_entity_ids=sorted(ids),
                           scores=sub['scores'],decoder=sub['decoder']))
    candidates={c['entity_id'] for c in primary['candidate_set']['candidates']}
    if not selected<=candidates:raise ValueError('分层模型返回主题候选范围外的实体')
    result.update(primary_selected_entity_ids=sorted(primary_ids),selected_entity_ids=sorted(selected),
        hierarchical_retrieval=dict(policy=POLICY,subqueries=traces,added_entity_ids=sorted(selected-primary_ids),
            selection_method='union_of_trained_primary_and_district_retrieval',annotation_used=False),
        selection_sources={eid:dict(method='primary_model' if eid in primary_ids else 'district_model',query_target_ids=origins[eid]) for eid in selected})
    # Keep the city query probabilities as-is: subquery probabilities are not comparable.
    for score in result['scores']:
        score['primary_selected']=score['selected'];score['selected']=score['entity_id'] in selected
        score['selection_source']=result['selection_sources'].get(score['entity_id'])
    result['decoder']=dict(primary['decoder'],composition_policy=POLICY,
        selection_source='trained city and district subquery union; original probabilities retained')
    return result
