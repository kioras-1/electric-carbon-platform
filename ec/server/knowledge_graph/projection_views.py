"""Explicit numerical compatibility qualification; old exact-alignment views remain intact."""
import json,uuid
from .native_views import SERVER,file_sha,seal_legacy_view,verify_view
from .repository import dumps,KnowledgeError
from .releases import sha,fail
from .numeric_projection import project

def qualify(authority,actor,rid,consumer):
    try:return seal_legacy_view(authority,actor,rid,consumer)
    except KnowledgeError as error:
        if error.code!='NATIVE_ALIGNMENT_FAILED':raise
    release=authority.get(actor,rid)
    if release['state']!='valid':fail('RELEASE_QUARANTINED','隔离版本不能获得运行资格。')
    basepath=SERVER/('dispatch_resources/default-simulation.json' if consumer=='dispatch' else 'factor_resources/data/datasets/factor-demo-v1-v1.json')
    base=json.loads(basepath.read_text(encoding='utf-8'));version=2+int(sha({'release_id':rid})[:7],16)
    native,report=project(release['canonical'],base,consumer,version)
    pins={str(basepath.relative_to(SERVER)):file_sha(basepath)}
    for p in (SERVER/consumer).rglob('*.py'):pins[str(p.relative_to(SERVER))]=file_sha(p)
    for name in ('numeric_projection.py','projection_views.py','projected_factor.py'):
        pins['knowledge_graph/'+name]=file_sha(SERVER/'knowledge_graph'/name)
    if consumer=='factor':
        from .projected_factor import certificate
        from factor.model_status import model_status
        from factor.knowledge.store import Store
        root=SERVER/'factor_resources/data';status=model_status(root)
        if not status['model_trained']:fail('MODEL_NOT_READY',str(status['model_error']))
        bindings={r['entity_id']:r['external_id'] for r in release['canonical']['legacy_bindings'] if r['namespace']=='factor_v1' and r['status']=='confirmed'}
        for case in release['canonical']['use_cases']:
            if case['profile']=='dispatch':continue
            target=bindings[case['target_id']];kind=next(e['kind'] for e in native['entities'] if e['id']==target)
            certificate(native,base,{'dataset_id':native['dataset_id'],'dataset_version':native['version'],'target_id':target,'target_type':kind,'factor_type':'direct' if case['profile']=='direct_factor' else 'average','time_start':case['time_start'],'time_end':case['time_end'],'granularity':case.get('granularity','hour'),'boundary_id':native['boundary_id']})
        for folder in ('models','training-runs/factor-model-v1','training/query-samples-v1','bert-cache'):
            for p in (root/folder).rglob('*'):
                if p.is_file():pins[str(p.relative_to(SERVER))]=file_sha(p)
        artifact=authority.artifacts/('factor-'+uuid.uuid4().hex+'.sqlite3');store=Store(artifact,SERVER/'factor_resources/contracts');store.initialize();store.put(native);store.audit_normalized(native['dataset_id'],native['version']);model_id=status['model_version']
    else:
        from dispatch.models.runtime import predict_accepted
        from dispatch.knowledge.store import scenario_snapshot
        from dispatch.core.problem import evaluate
        model_id='gat-lstm-sim-v1';modelroot=SERVER/'dispatch_resources'
        # Validate every declared demonstration hour, using the actual new operands.
        cases=[c for c in release['canonical']['use_cases'] if c['profile']=='dispatch'];selected=[s for s in native['scenarios'] if any(c['time_start']<=s['time_start'] and s['time_end']<=c['time_end'] for c in cases)]
        if not selected:fail('NO_DECLARED_SCENARIO','没有声明可验收的调度时段。')
        for scene in selected:
            saved=scenario_snapshot(native,scene['scenario_id']);result=predict_accepted(modelroot,model_id,saved)
            if not evaluate(saved,result['plan']['energy_kwh'],'model_raw')['feasible']:fail('PROJECTED_MODEL_INFEASIBLE','新数值未通过原模型的独立约束校验，不自动修复方案。')
        for p in (modelroot/'models'/model_id).rglob('*'):
            if p.is_file():pins[str(p.relative_to(SERVER))]=file_sha(p)
        artifact=authority.artifacts/('dispatch-'+uuid.uuid4().hex+'.json');artifact.write_text(dumps(native),encoding='utf-8')
    src=authority.repo.put_source(actor,dumps({'canonical_release_id':rid,'native':native,'projection':report}).encode(),'统一资料实际数值投影_'+consumer+'.json')
    allowed=([c['target_id'] for c in release['canonical']['use_cases'] if c['profile']=='dispatch'] if consumer=='dispatch' else [b['entity_id'] for b in release['canonical']['legacy_bindings'] if b['namespace']=='factor_v1' and b['status']=='confirmed'])
    qualification={'approved':True,'owner_id':actor,'allowed_targets':allowed,'native_alignment':report,'model_bundle_id':model_id+'-'+sha(pins)[:16],'pins':pins,'artifact_sha256':file_sha(artifact),'legacy_source':src,'scope':'numerical projection with separately certified model structure; no old operand substitution','gaps':[],'numerical_projection':True}
    viewid='view-'+uuid.uuid4().hex
    with authority.repo.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT view_id FROM kg_native_views WHERE release_id=? AND consumer=?',(rid,consumer)).fetchone()
        if old:fail('QUALIFICATION_CONFLICT','版本已有视图，请刷新。')
        db.execute('INSERT INTO kg_native_identities VALUES(?,?,?,?)',(consumer,native['dataset_id'],native['version'],sha(native)))
        db.execute('INSERT INTO kg_native_views VALUES(?,?,?,?,?,?,?,?)',(viewid,rid,consumer,native['dataset_id'],native['version'],sha(native),artifact.name,dumps(qualification)))
        db.execute('INSERT INTO audit_events(actor_id,operation,reason,payload_json) VALUES(?,?,?,?)',(actor,'qualify_numerical_projection','complete source-backed records; original trained model unchanged',dumps({'release_id':rid,'view_id':viewid,'projection':report})))
    return {'view_id':viewid,'consumer':consumer,'approved':True,'numerical_projection':True,'native_payload_sha256':sha(native)}
