"""Additive compatibility APIs; original frozen execution paths remain available."""
import json,re
from flask import Blueprint,g,jsonify,request
from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
from .repository import KnowledgeError
from .releases import fail,sha
from .projection_views import qualify
from .projected_factor import ProjectedInputs,ProjectedProcessor,BASE,certificate
from .factor_inputs import request_value
from factor.jobs.store import JobError

def install_projection(app,users_provider):
    authority=app.extensions['knowledge_graph_releases'];manager=app.extensions['carbon_factor_jobs'];settings=manager.settings
    manager.processor=ProjectedProcessor(manager.processor);inputs=ProjectedInputs(authority,settings)
    bp=Blueprint('projected_knowledge',__name__)
    @bp.before_request
    def auth():
        try:verify_jwt_in_request()
        except Exception:fail('UNAUTHENTICATED','请登录。',401)
        actor=get_jwt_identity();user=users_provider().get(actor)
        if not user or user.get('status')!='approved':fail('FORBIDDEN','账号未获批准。',403)
        g.factor_actor=actor;g.factor_admin=user.get('role')=='admin'
    def answer(value,status=200):return jsonify(success=True,data=value,error=None),status
    @bp.errorhandler(KnowledgeError)
    @bp.errorhandler(JobError)
    def known(e):return jsonify(success=False,data=None,error={'code':e.code,'message':str(e)}),e.status
    @bp.errorhandler(ValueError)
    @bp.errorhandler(TypeError)
    def bad(e):return jsonify(success=False,data=None,error={'code':'INVALID_INPUT','message':str(e)}),400
    @bp.errorhandler(OSError)
    @bp.errorhandler(ImportError)
    def missing(e):return jsonify(success=False,data=None,error={'code':'RESOURCE_UNAVAILABLE','message':str(e)}),409
    @bp.post('/api/knowledge-graph/projected/releases/<rid>/qualify')
    def qualify_view(rid):
        if not g.factor_admin:fail('ADMIN_REQUIRED','资格核准需要管理员。',403)
        body=request.get_json(silent=True)
        if not isinstance(body,dict) or set(body)!={'consumer'} or body['consumer'] not in ('factor','dispatch'):fail('INVALID_CONSUMER','只接收factor或dispatch。',400)
        return answer(qualify(authority,g.factor_actor,rid,body['consumer']),201)
    @bp.get('/api/carbon-factor/projected/health')
    def health():
        release,view,data=inputs.native(g.factor_actor,request.args.get('release_id'))
        from factor.model_status import model_status
        from factor.formulas.engine import Catalog
        base=json.loads(BASE.read_text(encoding='utf-8'));manifest=json.loads((settings.data_dir/'training/query-samples-v1/manifest.json').read_text(encoding='utf-8'))
        bindings={b['entity_id']:b['external_id'] for b in release['canonical']['legacy_bindings'] if b['namespace']=='factor_v1' and b['status']=='confirmed'}
        queries=[]
        for case in release['canonical']['use_cases']:
            if case['profile']=='dispatch':continue
            target=bindings[case['target_id']];kind=next(e['kind'] for e in data['entities'] if e['id']==target)
            q={'dataset_id':data['dataset_id'],'dataset_version':data['version'],'target_id':target,'target_type':kind,'factor_type':'direct' if case['profile']=='direct_factor' else 'average','time_start':case['time_start'],'time_end':case['time_end'],'granularity':case.get('granularity','hour'),'boundary_id':data['boundary_id']}
            certificate(data,base,q)
            queries.append(q)
        return answer({**model_status(settings.data_dir),'training_samples_ready':manifest['dataset_sha256']==sha(base),'formula_engine_ready':bool(Catalog(settings.resource_dir/'formulas-v2.json').document),'sample_count':manifest['sample_count'],'version':'projected-numeric-v1','release_id':release['release_id'],'data_source':'unified_knowledge_graph','job_queue_ready':manager.ready,'numerical_projection':bool(json.loads(view['qualification_json']).get('numerical_projection')),'trained_reference_sha256':sha(base),'calculation_dataset_sha256':sha(data),'default_query':next((q for q in queries if q['factor_type']=='average'),queries[0] if queries else None)})
    @bp.post('/api/carbon-factor/projected/runs')
    def run():
        body=request.get_json(silent=True);intent=request_value(body);key=request.headers.get('Idempotency-Key')
        if key is not None and not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',key):raise JobError('INVALID_IDEMPOTENCY_KEY','幂等键格式无效')
        old=manager.store.unified_by_key(g.factor_actor,key,intent)
        if old:return answer({'run':old,'created':False})
        intent,query,frozen=inputs.prepare(g.factor_actor,body);manager.start();row,created=manager.store.create_unified(g.factor_actor,intent,query,frozen,key);manager.wake.set()
        return answer({'run':row,'created':created,'provider':'unified_knowledge_graph','release_id':frozen['canonical_release']['release_id']},202 if created else 200)
    @bp.post('/api/carbon-factor/projected/qualify')
    @bp.post('/api/dispatch/projected/qualify')
    def module_qualify():
        if not g.factor_admin:fail('ADMIN_REQUIRED','资格核准需要管理员。',403)
        body=request.get_json(silent=True)
        if not isinstance(body,dict) or set(body)!={'release_id'}:fail('SERVER_OWNED_QUALIFICATION','仅接收发布版本。',400)
        consumer='dispatch' if request.path.startswith('/api/dispatch/') else 'factor'
        return answer(qualify(authority,g.factor_actor,body['release_id'],consumer),201)
    app.register_blueprint(bp)
