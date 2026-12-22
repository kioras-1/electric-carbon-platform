"""Additive unified factor routes. Original APIs, models, formulas and worker remain intact."""
import json,re
from flask import Blueprint,g,jsonify,request
from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
from .repository import KnowledgeError
from .releases import fail
from .factor_inputs import FactorInputs,UnifiedFactorStore,request_value
from .factor_runtime import UnifiedFactorPipeline
from .native_views import seal_legacy_view,ReadonlyNativeStore
from factor.jobs.store import JobError
from factor.knowledge.store import graph_view
from factor.contracts import QueryError
from factor.presentation import present
from factor.model_status import model_status
from factor.formulas.engine import Catalog

def install_factor_bridge(app,users_provider,manager):
    if manager.thread is not None:raise RuntimeError('Factor bridge must be installed before its worker starts')
    authority=app.extensions['knowledge_graph_releases'];settings=manager.settings;inputs=FactorInputs(authority,settings)
    manager.store=UnifiedFactorStore(manager.store.path,authority);manager.store.initialize()
    manager.processor=UnifiedFactorPipeline(settings,manager.processor)
    bp=Blueprint('unified_factor',__name__,url_prefix='/api/carbon-factor/unified')
    @bp.before_request
    def auth():
        try:verify_jwt_in_request()
        except Exception:fail('UNAUTHENTICATED','请先登录。',401)
        g.factor_actor=get_jwt_identity();user=users_provider().get(g.factor_actor)
        if not user or user.get('status')!='approved':fail('FORBIDDEN','账号未获批准或已失效。',403)
        g.factor_admin=user.get('role')=='admin'
    def answer(data,status=200):return jsonify(success=True,data=data,error=None),status
    @bp.errorhandler(KnowledgeError)
    @bp.errorhandler(JobError)
    def known(e):return jsonify(success=False,data=None,error={'code':e.code,'message':str(e)}),e.status
    @bp.errorhandler(QueryError)
    @bp.errorhandler(ValueError)
    @bp.errorhandler(TypeError)
    def invalid(e):return jsonify(success=False,data=None,error={'code':'INVALID_QUERY','message':str(e)}),400
    @bp.errorhandler(KeyError)
    def missing(e):return jsonify(success=False,data=None,error={'code':'NOT_FOUND','message':'版本或任务不存在'}),404
    @bp.errorhandler(OSError)
    @bp.errorhandler(ImportError)
    def unavailable(e):return jsonify(success=False,data=None,error={'code':'RESOURCE_UNAVAILABLE','message':str(e)}),409
    def body():
        value=request.get_json(silent=True)
        if not isinstance(value,dict):fail('INVALID_QUERY','只接收查询对象，不接收操作数或文件。',400)
        return value
    @bp.get('/datasets')
    def datasets():
        output=[]
        with authority.repo.connect() as db:active=db.execute("SELECT a.revision,b.release_id FROM kg_active_routes a JOIN kg_binding_sets b USING(binding_id) WHERE channel='default'").fetchone()
        for release in authority.list(g.factor_actor,limit=100):
            with authority.repo.connect() as db:
                raw=db.execute('SELECT canonical_json FROM kg_releases WHERE release_id=?',(release['release_id'],)).fetchone()[0]
                view=db.execute("SELECT native_id,native_version FROM kg_native_views WHERE release_id=? AND consumer='factor'",(release['release_id'],)).fetchone()
                health=db.execute('SELECT state FROM kg_release_health WHERE release_id=?',(release['release_id'],)).fetchone()[0]
            canonical=json.loads(raw);rows=canonical['generation_records'];cases=[c for c in canonical['use_cases'] if c['profile'] in ('direct_factor','average_factor')]
            if not cases:continue
            output.append({'release_id':release['release_id'],'canonical_dataset_id':release['dataset_id'],'canonical_version':release['version'],'source_kind':'unified',
                'dataset_id':view['native_id'] if view else 'unified-'+release['release_id'],'version':view['native_version'] if view else 1,'boundary_id':cases[0]['boundary_id'],
                'period_start':min((r['time_start'] for r in rows),default=cases[0]['time_start']),'period_end':max((r['time_end'] for r in rows),default=cases[0]['time_end']),
                'summary':{'entities':len(canonical['entities']),'generation_records':len(rows)},'view_registered':bool(view),'state':health,
                'is_default':bool(active and active['release_id']==release['release_id']),'activation_revision':active['revision'] if active and active['release_id']==release['release_id'] else None})
        return answer(output)
    @bp.post('/qualify')
    def qualify():
        if not g.factor_admin:fail('ADMIN_REQUIRED','原生视图核准需要管理员。',403)
        data=body()
        if set(data)!={'release_id'}:fail('SERVER_INPUT_ONLY','仅接受发布版本标识。',400)
        return answer(seal_legacy_view(authority,g.factor_actor,data['release_id'],'factor'))
    @bp.get('/graph')
    def graph():
        release,view,data=inputs.native(g.factor_actor,request.args.get('release_id'))
        return answer(graph_view(data,request.args.get('target_id'))|{'unified_provenance':{'release_id':release['release_id'],'canonical_dataset_id':release['dataset_id'],'canonical_version':release['version']}})
    @bp.get('/health')
    def health():
        # Unified readiness does not depend on the retained legacy knowledge.sqlite3.
        release,view,data=inputs.native(g.factor_actor,request.args.get('release_id'));model=model_status(settings.data_dir)
        manifest=json.loads((settings.data_dir/'training/query-samples-v1/manifest.json').read_text(encoding='utf-8'));formula=Catalog(settings.resource_dir/'formulas-v2.json')
        from .releases import sha
        return answer({**model,'training_samples_ready':manifest['dataset_sha256']==sha(data),'formula_engine_ready':bool(formula.document),'sample_count':manifest['sample_count'],
            'version':'unified-factor-stage9','release_id':release['release_id'],'data_source':'unified_knowledge_graph','job_queue_ready':manager.ready})
    @bp.post('/runs')
    def run():
        data=body();intent=request_value(data);key=request.headers.get('Idempotency-Key')
        if key is not None and not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',key):raise JobError('INVALID_IDEMPOTENCY_KEY','幂等键格式无效')
        old=manager.store.unified_by_key(g.factor_actor,key,intent)
        if old:return answer({'run':old,'created':False})
        intent,query,frozen=inputs.prepare(g.factor_actor,data)
        manager.start();row,created=manager.store.create_unified(g.factor_actor,intent,query,frozen,key);manager.wake.set()
        return answer({'run':row,'created':created,'provider':'unified_knowledge_graph','release_id':frozen['canonical_release']['release_id']},202 if created else 200)
    @bp.get('/runs/<run_id>/input')
    def input_record(run_id):
        manager.store.detail(run_id,g.factor_actor,g.factor_admin);frozen=manager.store.input(run_id)
        return answer({'run_id':run_id,'provider':frozen.get('provider','legacy'),'input_snapshot':frozen})
    @bp.get('/runs/<run_id>/presentation')
    def presentation(run_id):
        job=manager.store.detail(run_id,g.factor_actor,g.factor_admin,export=True);frozen=job['input_snapshot'];result=present(job)
        if frozen.get('provider')=='unified_knowledge_graph':result.update(kg_provenance=frozen['canonical_release'],kg_tickets=frozen['kg_tickets'],model_bundle_sha256=frozen['model_bundle']['sha256'])
        return answer(result)
    app.register_blueprint(bp);app.extensions['factor_unified_inputs']=inputs
    return manager
