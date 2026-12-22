"""Read-only single-job presentation, derived entirely from its pinned evidence."""
from .knowledge.generator import digest
from .jobs.store import JobError
from graph_visualization import factor_binding

def present(job):
    frozen=job['input_snapshot'];data=frozen['dataset'];sha=digest(data)
    if sha!=frozen['dataset_sha256']:raise JobError('SNAPSHOT_MISMATCH','任务图谱摘要不一致',503)
    artifacts={a['stage']:a['payload'] for a in job['stage_snapshots'] if a['attempt']==job['attempt']}
    retrieval=artifacts.get('retrieval');attributes=artifacts.get('attributes');calculation=artifacts.get('calculation')
    for payload in (retrieval,attributes,calculation):
        if payload and (payload['dataset_sha256']!=sha or payload['query']!=job['query']):
            raise JobError('SNAPSHOT_MISMATCH','展示证据不属于同一查询/图谱快照',503)
    entities={e['id']:e for e in data['entities']};relations={r['id']:r for r in data['relations']}
    selected=set(retrieval['selected_entity_ids']) if retrieval else set();target=job['query']['target_id']
    node_ids={target};edge_ids=set();score_map={s['entity_id']:s for s in retrieval['scores']} if retrieval else {}
    if retrieval:
        for candidate in retrieval['candidate_set']['candidates']:
            if candidate['entity_id'] not in selected:continue
            node_ids.add(candidate['entity_id'])
            edge_ids.update(s['relation_id'] for s in candidate['provenance']['path'])
            edge_ids.update(candidate['provenance']['context_relation_ids'])
    missing=set((job.get('error') or {}).get('details',{}).get('missing_entity_ids',[]))
    node_ids.update(missing)
    for rid in edge_ids:
        if rid not in relations:raise JobError('SNAPSHOT_MISMATCH','检索路径引用了未知关系',503)
        node_ids.update((relations[rid]['source_id'],relations[rid]['target_id']))
    nodes=[dict(entities[eid],role='target' if eid==target else 'selected' if eid in selected else 'missing' if eid in missing else 'context',
        probability=score_map.get(eid,{}).get('probability'),selected=eid in selected) for eid in sorted(node_ids)]
    for node in nodes:
        node['selection_source']=(retrieval or {}).get('selection_sources',{}).get(node['id'])
    graph=dict(nodes=nodes,relations=[relations[rid] for rid in sorted(edge_ids)],selected_entity_ids=sorted(selected),
        missing_entity_ids=sorted(missing),retrieval_available=retrieval is not None,source='pinned_job_retrieval',dataset_sha256=sha,
        scores=retrieval['scores'] if retrieval else [],decoder=retrieval['decoder'] if retrieval else None,
        hierarchical_retrieval=retrieval.get('hierarchical_retrieval') if retrieval else None,
        primary_selected_entity_ids=retrieval.get('primary_selected_entity_ids',retrieval['selected_entity_ids']) if retrieval else [])
    groups={};edges={};dag=calculation['dag'] if calculation else {'nodes':[],'edges':[]};mapping={}
    for node in dag['nodes']:
        key=node.get('formula_id') or 'inputs';mapping[node['id']]=key
        group=groups.setdefault(key,dict(id=key,count=0));group['count']+=1
    for edge in dag['edges']:
        a,b=mapping[edge['source']],mapping[edge['target']]
        if a!=b:edges[(a,b)]=edges.get((a,b),0)+1
    attributes_view=None if not attributes else {k:attributes[k] for k in ('snapshot_id','attributes_sha256','coverage','variable_buckets','sources')}
    if attributes_view is not None:attributes_view.update(record_count=len(attributes['records']),record_ids=[r['record_id'] for r in attributes['records']])
    public={k:v for k,v in job.items() if k not in ('input_snapshot','stage_snapshots','result')}
    public.update(presentation_version=1,service_stage=8,graph=graph,attributes=attributes_view,
        calculation=calculation,result=job['result'],stage_snapshots=[{k:v for k,v in s.items() if k!='payload'} for s in job['stage_snapshots']],
        formula_graph=dict(nodes=list(groups.values()),edges=[dict(source=a,target=b,count=n) for (a,b),n in sorted(edges.items())],
            instance_nodes=len(dag['nodes']),instance_edges=len(dag['edges']),grouped=True),
        provenance=dict(input_id=job['input_id'],dataset_id=data['dataset_id'],dataset_version=data['version'],dataset_sha256=sha,
            formula_version=frozen['formula']['formula_version'],formula_catalog_sha256=digest(frozen['formula']),
            checkpoint_sha256=frozen['model_manifest']['checkpoint_sha256'],source_type='simulation',boundary_id=data['boundary_id']),
        target=entities[target],source='immutable_job_snapshot',annotation_used=False)
    public['visualization']=factor_binding(job,data,attributes,calculation)
    public['visualization']['provenance']['dataset_sha256']=sha
    return public
