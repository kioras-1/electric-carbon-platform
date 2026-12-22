"""Independent retrieval, attribute, formula and durable job APIs."""
from functools import wraps
import sqlite3
import threading
import re
from flask import Blueprint,jsonify,request
from . import __version__,CONTRACT_VERSION
from .contracts import QueryError,read_contract,validate_query
from .knowledge.store import Store,graph_view
from .knowledge.validation import DataValidationError
from .retrieval.queries import render_query
from .retrieval.candidates import build_candidates
from .retrieval.hierarchical import retrieve as retrieve_hierarchical
from .retrieval.samples import SampleRepository,BUNDLE_ID
from .model_status import model_status
from .attributes.prepare import prepare_attributes
from .attributes.repository import read_snapshot
from .attributes.checks import PreparationError
from .formulas.calculate import calculate
from .formulas.engine import Catalog,FormulaError
from .jobs.manager import JobManager
from .jobs.pipeline import Pipeline,snapshot
from .jobs.store import JobError

def create_blueprint(settings,authorize=None,identity=None):
    bp=Blueprint('carbon_factor',__name__,url_prefix='/api/carbon-factor')
    store=Store(settings.data_dir/'knowledge.sqlite3',settings.resource_dir)
    samples=SampleRepository(settings.data_dir/'training'/BUNDLE_ID)
    retrieval_engine=None
    retrieval_lock=threading.Lock()
    def answer(data=None,error=None,status=200):
        return jsonify(success=error is None,data=data,error=error),status
    def business(access):
        def decorate(fn):
            @wraps(fn)
            def wrapped(*args,**kwargs):
                if authorize is not None:
                    denial=authorize(access)
                    if denial is not None:return denial
                    if identity is None:return answer(error={'code':'HOST_IDENTITY_REQUIRED','message':'集成主机必须提供服务端身份适配器'},status=503)
                return fn(*args,**kwargs)
            return wrapped
        return decorate
    @bp.get('/health')
    def health():
        try:available=store.list();dataset_error=None
        except Exception:available=[];dataset_error='知识图谱数据库不可读取，请运行本阶段数据验收'
        try:
            manifest=samples.manifest()
            corpus_ready=any(row['sha256']==manifest['dataset_sha256'] for row in available)
            sample_error=None if corpus_ready else '样本与当前知识图谱版本不匹配'
        except (KeyError,ValueError,OSError) as error:
            manifest=None;corpus_ready=False;sample_error=f'样本检查失败 [{type(error).__name__}]：{error}'
        model=model_status(settings.data_dir)
        try:Catalog(settings.resource_dir/'formulas-v2.json');formula_ready=True;formula_error=None
        except (OSError,ValueError,KeyError) as error:formula_ready=False;formula_error=str(error)
        return answer(dict(service='spatiotemporal-carbon-factor',version=__version__,contract_version=CONTRACT_VERSION,**model,
            stage=8,status='job_service_ready' if jobs.ready and model['model_trained'] and corpus_ready and formula_ready else 'calculation_preview_ready' if model['model_trained'] and corpus_ready and formula_ready else 'attribute_preparation_ready' if model['model_trained'] and corpus_ready else 'model_code_ready' if corpus_ready else 'knowledge_ready' if available else 'knowledge_not_prepared',business_ready=bool(jobs.ready and model['model_trained'] and corpus_ready and formula_ready),dataset_ready=bool(available),model_code_ready=True,
            attribute_code_ready=True,attribute_preparation_ready=bool(model['model_trained'] and corpus_ready),
            formula_engine_ready=formula_ready,formula_error=formula_error,calculation_preview_ready=bool(model['model_trained'] and corpus_ready and formula_ready),job_queue_ready=jobs.ready,job_worker_error=jobs.error,
            query_expression_ready=True,training_samples_ready=corpus_ready,sample_count=manifest['sample_count'] if corpus_ready else 0,sample_error=sample_error,
            dataset_count=len(available),dataset_error=dataset_error,
            authentication='host_adapter' if authorize else 'local_development_only',boundary_id=settings.boundary_id,
            data_source='versioned_knowledge_graph',upload_supported=False))
    @bp.get('/contract')
    def contract():return answer(read_contract(settings.resource_dir,'api-v1.json'))
    @bp.get('/domain')
    def domain():return answer(read_contract(settings.resource_dir,'domain-v1.json'))
    @bp.get('/formulas')
    def formulas():
        try:return answer(Catalog(settings.resource_dir/'formulas-v2.json').document)
        except (OSError,ValueError,KeyError) as error:return answer(error=dict(code='FORMULA_CATALOG_UNAVAILABLE',message=str(error)),status=503)
    @bp.get('/training-contract')
    def training_contract():return answer(read_contract(settings.resource_dir,'training-v1.json'))
    @bp.get('/model-contract')
    def model_contract():
        contract=read_contract(settings.resource_dir,'model-v1.json');status=model_status(settings.data_dir)
        contract.update(trained=status['model_trained'],pretrained_encoder_ready=status['pretrained_encoder_ready'],
            trained_checkpoint_ready=status['model_checkpoint_ready'],optimizer_steps=status['optimizer_steps'])
        return answer(contract)
    @bp.get('/attributes-contract')
    def attributes_contract():return answer(read_contract(settings.resource_dir,'attributes-v1.json'))
    @bp.get('/jobs-contract')
    def jobs_contract():return answer(read_contract(settings.resource_dir,'jobs-v1.json'))
    def get_engine():
        nonlocal retrieval_engine
        if retrieval_engine is None:
            with retrieval_lock:
                if retrieval_engine is None:
                    from .models.runtime import RetrievalEngine
                    retrieval_engine=RetrievalEngine(settings.data_dir)
        return retrieval_engine
    jobs=JobManager(settings,Pipeline(settings,get_engine))
    @bp.record_once
    def attach_jobs(state):state.app.extensions['carbon_factor_jobs']=jobs
    def selected():
        did=request.args.get('dataset_id')
        if not did:raise ValueError('请提供 dataset_id')
        try:version=int(request.args.get('dataset_version','1'))
        except ValueError:raise ValueError('dataset_version 必须为正整数')
        if version<1:raise ValueError('dataset_version 必须为正整数')
        return store.get(did,version)
    def knowledge(fn):
        @wraps(fn)
        def wrapped(*args,**kwargs):
            try:return fn(*args,**kwargs)
            except (sqlite3.DatabaseError,DataValidationError):return answer(error=dict(code='DATASET_UNAVAILABLE',message='知识图谱数据库校验失败，请执行数据验收'),status=503)
            except OSError as error:return answer(error=dict(code='RESOURCE_UNAVAILABLE',message=f'资源读取失败 [{type(error).__name__}]：{error}'),status=503)
            except KeyError as error:return answer(error=dict(code='NOT_FOUND',message=str(error.args[0])),status=404)
            except ValueError as error:return answer(error=dict(code='INVALID_DATA',message=str(error)),status=400)
        return wrapped
    @bp.get('/datasets')
    @business('user')
    @knowledge
    def datasets():return answer(store.list())
    @bp.get('/graph')
    @business('user')
    @knowledge
    def graph():return answer(graph_view(selected(),request.args.get('target_id')))
    @bp.get('/scenarios')
    @business('user')
    @knowledge
    def scenarios():
        data=selected()
        return answer(dict(dataset_id=data['dataset_id'],dataset_version=data['version'],scenarios=data['scenarios']))
    @bp.get('/records')
    @business('user')
    @knowledge
    def inspect_records():
        data=selected()
        try:limit=int(request.args.get('limit','20'));offset=int(request.args.get('offset','0'))
        except ValueError:raise ValueError('limit/offset 必须是整数')
        return answer(store.inspect_records(data['dataset_id'],data['version'],request.args.get('collection','generation_records'),limit,offset))
    @bp.post('/queries/preview')
    @business('user')
    @knowledge
    def query_preview():
        body=request.get_json(silent=True)
        validate_query(body)
        data=store.get(body['dataset_id'],body['dataset_version'])
        rendered=render_query(data,body)
        return answer(dict(**rendered,candidate_set=build_candidates(data,rendered['query']),model_trained=False,model_scores=None,annotation_returned=False,
                           notice='这里只生成模型输入和未评分候选，不执行模型检索或因子计算'))
    @bp.post('/retrieval/preview')
    @business('user')
    @knowledge
    def retrieval_preview():
        nonlocal retrieval_engine
        body=request.get_json(silent=True);validate_query(body)
        data=store.get(body['dataset_id'],body['dataset_version'])
        render_query(data,body)
        try:
            return answer(retrieve_hierarchical(get_engine(),data,body))
        except (OSError,ValueError,ImportError,RuntimeError) as error:
            return answer(error=dict(code='MODEL_NOT_READY',message='正式模型不可用：'+str(error)),status=503)
    @bp.post('/attributes/preview')
    @business('user')
    @knowledge
    def attributes_preview():
        body=request.get_json(silent=True);validate_query(body)
        data=read_snapshot(store,body['dataset_id'],body['dataset_version'])
        render_query(data,body)
        try:retrieval=retrieve_hierarchical(get_engine(),data,body)
        except (OSError,ValueError,ImportError,RuntimeError) as error:
            return answer(error=dict(code='MODEL_NOT_READY',message='正式模型不可用：'+str(error)),status=503)
        try:return answer(prepare_attributes(data,body,retrieval))
        except PreparationError as error:return answer(error=dict(code=error.code,message=str(error),details=error.details),status=422)
    @bp.post('/calculation/preview')
    @business('user')
    @knowledge
    def calculation_preview():
        body=request.get_json(silent=True);validate_query(body)
        data=read_snapshot(store,body['dataset_id'],body['dataset_version']);render_query(data,body)
        try:retrieval=retrieve_hierarchical(get_engine(),data,body)
        except (OSError,ValueError,ImportError,RuntimeError) as error:
            return answer(error=dict(code='MODEL_NOT_READY',message='正式模型不可用：'+str(error)),status=503)
        try:
            attributes=prepare_attributes(data,body,retrieval)
            return answer(calculate(attributes,settings.resource_dir/'formulas-v2.json'))
        except (PreparationError,FormulaError) as error:return answer(error=dict(code=error.code,message=str(error),details=error.details),status=422)
        except OSError as error:return answer(error=dict(code='FORMULA_CATALOG_UNAVAILABLE',message=str(error)),status=503)
    def checked_samples():
        manifest=samples.manifest()
        data=store.get(manifest['dataset_id'],manifest['dataset_version'])
        from .knowledge.generator import digest
        if digest(data)!=manifest['dataset_sha256']:raise DataValidationError('训练样本与知识图谱版本不匹配')
        return manifest
    @bp.get('/samples/manifest')
    @business('user')
    @knowledge
    def sample_manifest():return answer(checked_samples())
    @bp.get('/samples')
    @business('admin')
    @knowledge
    def sample_page():
        checked_samples()
        try:limit=int(request.args.get('limit','5'));offset=int(request.args.get('offset','0'))
        except ValueError:raise ValueError('limit/offset 必须为整数')
        return answer(samples.page(request.args.get('split','train'),limit,offset))
    @bp.get('/samples/<sample_id>')
    @business('admin')
    @knowledge
    def sample_detail(sample_id):
        checked_samples();return answer(samples.detail(sample_id))
    @bp.post('/runs')
    @business('user')
    @knowledge
    def create_run():
        try:
            from .retrieval.queries import normalize_query
            body=validate_query(request.get_json(silent=True));who=principal()
            from datetime import datetime
            for field in ('time_start','time_end'):body[field]=datetime.fromisoformat(body[field]).isoformat()
            key=request.headers.get('Idempotency-Key')
            if key is not None and not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',key):raise JobError('INVALID_IDEMPOTENCY_KEY','幂等键格式无效')
            old=jobs.store.by_key(who['id'],key,body)
            if old:return answer(dict(run=old,created=False))
            data=read_snapshot(store,body['dataset_id'],body['dataset_version']);query=normalize_query(data,body)
            frozen=snapshot(settings,data);jobs.start()
            row,created=jobs.store.create(who['id'],query,frozen,key);jobs.wake.set()
            return answer(dict(run=row,created=created),status=202 if created else 200)
        except JobError as error:return job_error(error)
        except QueryError as error:return answer(error=dict(code='INVALID_QUERY',message=str(error)),status=400)
        except (OSError,ImportError,RuntimeError) as error:return answer(error=dict(code='JOB_SERVICE_UNAVAILABLE',message=str(error)),status=503)
    def principal():
        if authorize is None:return dict(id='local-development',is_admin=True)
        who=identity()
        if not isinstance(who,dict) or not isinstance(who.get('id'),str) or not who['id'].strip() or type(who.get('is_admin',False)) is not bool:
            raise JobError('HOST_IDENTITY_REQUIRED','服务端身份适配器返回值无效',503)
        return who
    def job_error(error):return answer(error=dict(code=error.code,message=str(error)),status=error.status)
    def job_read(fn):
        @wraps(fn)
        def wrapped(*args,**kwargs):
            try:return fn(*args,**kwargs)
            except JobError as error:return job_error(error)
            except (KeyError,FileNotFoundError):return answer(error=dict(code='NOT_FOUND',message='任务不存在'),status=404)
            except ValueError as error:return answer(error=dict(code='INVALID_ARGUMENT',message=str(error)),status=400)
            except sqlite3.DatabaseError:return answer(error=dict(code='JOB_DATABASE_UNAVAILABLE',message='任务数据库读取失败'),status=503)
        return wrapped
    @bp.get('/runs')
    @business('user')
    @job_read
    def runs():
        who=principal()
        return answer(jobs.store.page(who['id'],who.get('is_admin',False),int(request.args.get('limit','20')),int(request.args.get('offset','0')),request.args.get('state')))
    @bp.get('/runs/<run_id>')
    @business('user')
    @job_read
    def run_detail(run_id):
        who=principal();return answer(jobs.store.detail(run_id,who['id'],who.get('is_admin',False)))
    @bp.post('/runs/<run_id>/cancel')
    @business('user')
    @job_read
    def cancel_run(run_id):
        who=principal();return answer(jobs.store.cancel(run_id,who['id'],who.get('is_admin',False)))
    @bp.get('/runs/<run_id>/export')
    @business('user')
    @job_read
    def export_run(run_id):
        who=principal();response,status=answer(jobs.store.detail(run_id,who['id'],who.get('is_admin',False),export=True))
        response.headers['Content-Disposition']='attachment; filename="'+run_id+'.json"'
        return response,status
    @bp.get('/runs/<run_id>/presentation')
    @business('user')
    @job_read
    def run_presentation(run_id):
        from .presentation import present
        who=principal();return answer(present(jobs.store.detail(run_id,who['id'],who.get('is_admin',False),export=True)))
    return bp
