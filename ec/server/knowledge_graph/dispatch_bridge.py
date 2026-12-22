"""Stage8 additive routes and queue adapter; no changes to either patent's model/formulas."""
import json
from flask import Blueprint,g,jsonify,request
from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
from .repository import KnowledgeError
from .releases import fail,clock
from .dispatch_inputs import DispatchInputs
from .dispatch_worker import UnifiedJobManager
from .native_views import ReadonlyNativeStore,seal_legacy_view
from dispatch.knowledge.store import graph_view

def install_dispatch_bridge(app,data_dir,users_provider,original_manager):
    if original_manager.thread is not None:raise RuntimeError('Dispatch bridge must be installed before the queue starts')
    authority=app.extensions['knowledge_graph_releases'];manager=UnifiedJobManager(original_manager.jobs.store.path,original_manager.root)
    inputs=DispatchInputs(authority,manager.jobs.store.path.parent)
    bp=Blueprint('unified_dispatch',__name__,url_prefix='/api/dispatch/unified')
    @bp.before_request
    def auth():
        try:verify_jwt_in_request()
        except Exception:fail('UNAUTHENTICATED','请先登录。',401)
        g.kg_dispatch_actor=get_jwt_identity();user=users_provider().get(g.kg_dispatch_actor)
        if not user or user.get('status')!='approved':fail('FORBIDDEN','账号未获批准。',403)
        g.kg_dispatch_admin=user.get('role')=='admin'
    def ok(data,status=200):return jsonify(success=True,data=data,error=None),status
    @bp.errorhandler(KnowledgeError)
    def known(e):return jsonify(success=False,data=None,error={'code':e.code,'message':str(e)}),e.status
    @bp.errorhandler(ValueError)
    @bp.errorhandler(KeyError)
    @bp.errorhandler(TypeError)
    def invalid(e):return jsonify(success=False,data=None,error={'code':'INVALID_INPUT','message':str(e)}),400
    @bp.errorhandler(OSError)
    @bp.errorhandler(ImportError)
    def unavailable(e):return jsonify(success=False,data=None,error={'code':'RESOURCE_UNAVAILABLE','message':str(e)}),409
    def body():
        data=request.get_json(silent=True)
        if not isinstance(data,dict):fail('INVALID_INPUT','请输入JSON对象。',400)
        return data
    @bp.get('/releases')
    def releases():
        output=[]
        with authority.repo.connect() as db:active=db.execute("SELECT a.revision,b.release_id FROM kg_active_routes a JOIN kg_binding_sets b USING(binding_id) WHERE channel='default'").fetchone()
        for release in authority.list(g.kg_dispatch_actor,limit=100):
            with authority.repo.connect() as db:
                row=db.execute("SELECT native_id,native_version FROM kg_native_views WHERE release_id=? AND consumer='dispatch'",(release['release_id'],)).fetchone()
                health=db.execute('SELECT state FROM kg_release_health WHERE release_id=?',(release['release_id'],)).fetchone()
            output.append({'release_id':release['release_id'],'canonical_dataset_id':release['dataset_id'],'canonical_version':release['version'],
                'dataset_id':row['native_id'] if row else 'unified-'+release['release_id'],'version':row['native_version'] if row else 1,'view_registered':bool(row),'state':health['state'],'source_kind':'unified',
                'is_default':bool(active and active['release_id']==release['release_id']),'activation_revision':active['revision'] if active and active['release_id']==release['release_id'] else None})
        return ok(output)
    @bp.post('/qualify')
    def qualify():
        if not g.kg_dispatch_admin:fail('ADMIN_REQUIRED','核准原生视图需要管理员。',403)
        data=body()
        if set(data)!={'release_id'}:fail('SERVER_INPUT_ONLY','核准只接受发布版本标识。',400)
        return ok(seal_legacy_view(authority,g.kg_dispatch_actor,data['release_id'],'dispatch'))
    @bp.get('/scenarios')
    def scenarios():
        rid=request.args.get('release_id');release=authority.get(g.kg_dispatch_actor,rid)
        if release['state']!='valid':fail('RELEASE_QUARANTINED','版本已隔离。')
        with authority.repo.connect() as db:row=db.execute("SELECT * FROM kg_native_views WHERE release_id=? AND consumer='dispatch'",(rid,)).fetchone()
        if not row:fail('DISPATCH_VIEW_NOT_QUALIFIED','此发布版尚未核准调度原生视图；管理员可点击核对调度资格。')
        data=ReadonlyNativeStore(authority,g.kg_dispatch_actor,rid,'dispatch').get(row['native_id'],row['native_version'])
        cases=[c for c in release['canonical']['use_cases'] if c['profile']=='dispatch']
        scenes=[s for s in data['scenarios'] if any(clock(s['time_start'])>=clock(c['time_start']) and clock(s['time_end'])<=clock(c['time_end']) for c in cases)]
        return ok({'dataset_id':data['dataset_id'],'dataset_version':data['version'],'release_id':rid,'scenarios':scenes})
    @bp.get('/graph')
    def graph():
        data={k:request.args[k] for k in ('release_id','scenario_id') if k in request.args};resolved=inputs.resolve(g.kg_dispatch_actor,data,False)
        view=graph_view(resolved['native'],data.get('scenario_id'),request.args.get('region_id'));view['unified_provenance']={'release_id':resolved['release']['release_id'],'canonical_dataset_id':resolved['release']['dataset_id'],'canonical_version':resolved['release']['version'],'native_payload_sha256':resolved['view']['payload_sha']};view['capability']=resolved['capability'];return ok(view)
    @bp.post('/validate')
    def validate():
        resolved=inputs.resolve(g.kg_dispatch_actor,body(),False);cap=resolved['capacity'];eligible=resolved['capability']['runtime_ready']
        return ok({'input_valid':True,'feasibility':cap['feasibility'] if eligible else 'not_eligible','issues':cap['issues']+[v['message'] for v in resolved['capability']['gaps']+resolved['capability']['runtime_gaps']],
            'capacity_summary':cap,'input_snapshot':resolved['snapshot'],'release_id':resolved['release']['release_id'],'provider':'unified_knowledge_graph'})
    @bp.post('/documents/preview')
    def document_preview():
        from dispatch.document_import import preview,MAX_BYTES
        resolved=inputs.resolve(g.kg_dispatch_actor,{'release_id':request.form.get('release_id'),'scenario_id':request.form.get('scenario_id')})
        file=request.files.get('file')
        if file is None:fail('FILE_REQUIRED','请选择文件。',400)
        return ok(preview(file.read(MAX_BYTES+1),file.filename or '',resolved['snapshot']))
    @bp.post('/runs')
    def run():
        payload=inputs.prepare_job(g.kg_dispatch_actor,body());job=manager.jobs.create_unified(g.kg_dispatch_actor,payload,authority)
        return ok(job|{'run_id':job['id'],'provider':'unified_knowledge_graph','release_id':payload['kg_ticket']['release_id'],'input_snapshot_sha256':payload['kg_ticket']['task_snapshot_sha256']},202)
    @bp.get('/runs/<jid>/input')
    def input_record(jid):
        job=manager.jobs.get(jid,private=True)
        if job['owner']!=g.kg_dispatch_actor and not g.kg_dispatch_admin:fail('FORBIDDEN','无权访问此任务。',403)
        if job['kind']!='run':fail('INVALID_KIND','不是调度计算任务。',400)
        if job['payload'].get('provider')!='unified_knowledge_graph':return ok({'job_id':jid,'provider':'legacy'})
        payload=manager.jobs.frozen(jid)['payload']
        return ok({'job_id':jid,'provider':'unified_knowledge_graph','snapshot':payload['snapshot'],'graph_snapshot':payload['graph_snapshot'],'kg_ticket':payload['kg_ticket'],'model_bundle_sha256':payload['frozen_model']['sha256'],'overrides_provenance':payload['overrides_provenance']})
    app.register_blueprint(bp);app.extensions['dispatch_jobs']=manager;app.extensions['dispatch_unified_inputs']=inputs
    return manager
