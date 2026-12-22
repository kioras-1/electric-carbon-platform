import json
import importlib.util
import hashlib
from pathlib import Path

from flask import Blueprint, jsonify, request, Response,current_app,send_file
from functools import wraps

from dispatch import CONTRACT_VERSION, __version__
from dispatch.knowledge.generator import generate
from dispatch.knowledge.store import DatasetConflict, graph_view, scenario_snapshot, capacity_summary
from dispatch.core.problem import prepare_snapshot, evaluate
from dispatch.models.runtime import list_models
from dispatch.jobs import csv_export
from graph_visualization import dispatch_binding


def create_blueprint(contract_dir, authorize=None, store=None,jobs=None,identity=None):
    """A2 migration must supply an authorization adapter before exposure.

    authorize(access) returns None on success or a Flask response on denial.
    The standalone host is local-only simulation development without accounts.
    A2 must supply the adapter before publishing business routes.
    """
    bp = Blueprint('low_carbon_dispatch', __name__, url_prefix='/api/dispatch')

    @bp.get('/health')
    def health():
        available=list_models(store.path.parent)
        manager=current_app.extensions.get('dispatch_jobs')
        return jsonify(success=True, data={
            'service': 'low-carbon-dispatch', 'version': __version__,
            'contract_version': CONTRACT_VERSION, 'stage': 5,
            'status': 'trained_model_available' if available else 'reference_calculation_ready', 'algorithm_ready': bool(available),
            'development_substage': '5', 'model_code_ready': True,
            'model_trained': bool(available),
            'worker_busy': bool(manager and manager.process is not None),
            'reference_solver_ready': all(importlib.util.find_spec(m) for m in ('numpy','scipy')),
            'authentication': 'local_simulation_development' if authorize is None else 'host_adapter',
            'integration_target': 'system_A2', 'navigation_group': '电碳知识'
        }, error=None)

    @bp.get('/contract')
    def contract():
        spec = json.loads((contract_dir / 'api-v1.json').read_text(encoding='utf-8'))
        return jsonify(success=True, data=spec, error=None)

    def business(access):
        def decorator(fn):
            @wraps(fn)
            def wrapped(*args, **kwargs):
                if authorize is not None:
                    denial = authorize(access)
                    if denial is not None:
                        return denial
                try:
                    return fn(*args, **kwargs)
                except DatasetConflict as error:
                    return jsonify(success=False,data=None,error=dict(code='VERSION_CONFLICT',message=str(error))),409
                except KeyError as error:
                    return jsonify(success=False,data=None,error=dict(code='NOT_FOUND',message=str(error))),404
                except (ValueError,TypeError,OverflowError) as error:
                    return jsonify(success=False,data=None,error=dict(code='INVALID_DATA',message=str(error))),400
                except ModuleNotFoundError:
                    return jsonify(success=False,data=None,error=dict(code='DEPENDENCY_MISSING',message='请安装 requirements-solver.txt 中的参考求解依赖')),503
                except PermissionError as error:
                    return jsonify(success=False,data=None,error=dict(code='FORBIDDEN',message=str(error))),403
            return wrapped
        return decorator

    def selected():
        dataset_id = request.args.get('dataset_id')
        if not dataset_id:
            raise ValueError('请提供 dataset_id')
        version = request.args.get('version')
        return store.get(dataset_id, int(version) if version is not None else None)

    @bp.get('/examples')
    @business('user')
    def examples():
        return jsonify(success=True,data=json.loads((contract_dir.parent/'examples/index.json').read_text(encoding='utf-8')),error=None)

    @bp.get('/examples/<name>')
    @business('user')
    def example_file(name):
        entries=json.loads((contract_dir.parent/'examples/index.json').read_text(encoding='utf-8'))
        if name not in {entry['file'] for entry in entries}:raise KeyError('示例文件不存在')
        return send_file(contract_dir.parent/'examples'/name,as_attachment=True,download_name=name)

    @bp.post('/documents/preview')
    @business('user')
    def document_preview():
        from .document_import import preview,MAX_BYTES
        from .knowledge.store import scenario_snapshot
        if request.content_length and request.content_length>MAX_BYTES+1024*1024:raise ValueError('文件不能超过 16 MB')
        file=request.files.get('file')
        if file is None:raise ValueError('请选择文档或图片')
        try:version=int(request.form.get('version','1'))
        except ValueError:raise ValueError('数据版本无效')
        data=store.get(request.form.get('dataset_id'),version)
        snapshot=scenario_snapshot(data,request.form.get('scenario_id'))
        return jsonify(success=True,data=preview(file.read(MAX_BYTES+1),file.filename or '',snapshot),error=None)

    @bp.get('/datasets')
    @business('user')
    def datasets():
        return jsonify(success=True,data=store.list(),error=None)

    @bp.post('/datasets/generate')
    @business('admin')
    def generate_dataset():
        params = request.get_json()
        if not isinstance(params,dict) or set(params) - {'seed','period_count','scenario_types','generator_version'}:
            raise ValueError('生成参数必须为对象，且只包含契约支持的字段')
        result = store.put(generate(**params))
        return jsonify(success=True,data=result,error=None),201 if result['created'] else 200

    @bp.post('/datasets')
    @business('admin')
    def import_dataset():
        payload = request.get_json()
        result = store.put(payload)
        return jsonify(success=True,data=result,error=None),201 if result['created'] else 200

    @bp.get('/datasets/export')
    @business('admin')
    def export_dataset():
        return jsonify(success=True,data=selected(),error=None)

    @bp.get('/scenarios')
    @business('user')
    def scenarios():
        data = selected()
        return jsonify(success=True,data=dict(dataset_id=data['dataset_id'],dataset_version=data['version'],scenarios=data['scenarios']),error=None)

    @bp.get('/scenarios/<scenario_id>')
    @business('user')
    def scenario(scenario_id):
        snapshot = scenario_snapshot(selected(),scenario_id)
        return jsonify(success=True,data=dict(snapshot=snapshot,capacity_summary=capacity_summary(snapshot)),error=None)

    @bp.get('/graph')
    @business('user')
    def graph():
        data = selected()
        sid = request.args.get('scenario_id')
        if request.args.get('time_start'):
            matches = [s for s in data['scenarios'] if s['time_start'] == request.args['time_start']]
            if not matches:
                raise KeyError('时段不存在')
            if sid and sid != matches[0]['scenario_id']:
                raise ValueError('scenario_id 与 time_start 不一致')
            sid = matches[0]['scenario_id']
        return jsonify(success=True,data=graph_view(data,sid,request.args.get('region_id')),error=None)

    @bp.get('/graph/entities/<entity_id>')
    @business('user')
    def entity(entity_id):
        data = selected()
        view = graph_view(data)
        node = next((n for n in view['nodes'] if n['id'] == entity_id),None)
        if node is None:
            raise KeyError('实体不存在')
        rows = [r for r in data['unit_periods'] if r['unit_id'] == entity_id] + [r for r in data['plant_periods'] if r['plant_id'] == entity_id]
        sid = request.args.get('scenario_id')
        if sid:
            scenario_snapshot(data,sid)
            rows = [r for r in rows if r['scenario_id'] == sid]
        return jsonify(success=True,data=dict(dataset_id=data['dataset_id'],dataset_version=data['version'],entity=node,
                       relations=[r for r in view['relations'] if entity_id in (r['source_id'],r['target_id'])],
                       period_records=rows,source=dict(type='simulation',generator_version=data['generator_version'],seed=data['seed'])),error=None)

    def request_snapshot():
        body=request.get_json()
        if not isinstance(body,dict) or not isinstance(body.get('dataset_id'),str) or not isinstance(body.get('scenario_id'),str):
            raise ValueError('需要 dataset_id、scenario_id 及可选 version、overrides')
        if 'version' in body and (type(body['version']) is not int or body['version']<1):
            raise ValueError('version 必须为正整数')
        data=store.get(body['dataset_id'],body.get('version'))
        return body,prepare_snapshot(data,body['scenario_id'],body.get('overrides'))

    @bp.post('/validate')
    @business('user')
    def validate_scenario():
        _,snapshot=request_snapshot()
        cap=capacity_summary(snapshot)
        return jsonify(success=True,data=dict(input_valid=True,feasibility=cap['feasibility'],issues=cap['issues'],
                       capacity_summary=cap,input_snapshot=snapshot),error=None)

    @bp.post('/reference/solve')
    @business('user')
    def solve_reference():
        from dispatch.core.solver import solve_comparison
        _,snapshot=request_snapshot()
        result=solve_comparison(snapshot)
        if result['status']=='infeasible':
            return jsonify(success=False,data=result,error=dict(code='INFEASIBLE',message='；'.join(result['capacity_summary']['issues']))),422
        return jsonify(success=True,data=result,error=None)

    @bp.post('/plans/evaluate')
    @business('user')
    def evaluate_plan():
        body,snapshot=request_snapshot()
        result=evaluate(snapshot,body.get('energy_kwh'),'submitted')
        return jsonify(success=True,data=dict(input_snapshot=snapshot,plan=result),error=None)

    @bp.get('/evaluation/protocol')
    @business('user')
    def evaluation_protocol():
        return jsonify(success=True,data=dict(protocol=json.loads((contract_dir/'evaluation-v1.json').read_text(encoding='utf-8')),
                       split=json.loads((contract_dir/'split-v1.json').read_text(encoding='utf-8'))),error=None)

    @bp.get('/models')
    @business('user')
    def models():
        return jsonify(success=True,data=list_models(store.path.parent),error=None)

    @bp.post('/models/<model_id>/predict')
    @business('user')
    def predict_model(model_id):
        from dispatch.models.runtime import predict_accepted
        _,snapshot=request_snapshot()
        cap=capacity_summary(snapshot)
        if cap['feasibility']=='infeasible':
            return jsonify(success=False,data=dict(capacity_summary=cap),error=dict(code='INFEASIBLE',message='；'.join(cap['issues']))),422
        return jsonify(success=True,data=predict_accepted(store.path.parent,model_id,snapshot),error=None)

    def principal():
        if identity is not None:
            user=identity()
            if not isinstance(user,dict) or not isinstance(user.get('id'),str) or not user['id']:
                raise PermissionError('无有效任务身份')
            return user
        if authorize is not None:raise PermissionError('集成环境必须提供服务端身份适配器')
        return dict(id='local-developer',is_admin=True)

    def owned(jid,kind):
        job=jobs.get(jid);user=principal()
        if job['kind']!=kind:raise KeyError('任务不存在')
        if job['owner']!=user['id'] and not user.get('is_admin',False):raise PermissionError('无权访问其他用户的任务')
        return job

    @bp.post('/runs')
    @business('user')
    def create_run():
        body,snapshot=request_snapshot()
        model_id=body.get('model_id')
        card=next((c for c in list_models(store.path.parent) if c['model_id']==model_id),None)
        if card is None or not card.get('quality_accepted'):raise ValueError('请选择已验收模型')
        # Even infeasible attempts are retained; worker marks failure with its cause.
        source=body.get('input_document')
        if source is not None:
            if not isinstance(source,dict) or set(source)-{'filename','sha256','method'} or any(not isinstance(v,str) or len(v)>250 for v in source.values()):raise ValueError('文件来源字段无效')
        job=jobs.create('run',principal()['id'],dict(snapshot=snapshot,model_id=model_id,checkpoint_sha256=card['checkpoint_sha256'],input_document=source))
        return jsonify(success=True,data=dict(job,run_id=job['id']),error=None),202

    @bp.get('/runs')
    @business('user')
    def runs():
        user=principal()
        return jsonify(success=True,data=jobs.list('run',None if user.get('is_admin',False) else user['id']),error=None)

    @bp.get('/runs/<run_id>')
    @business('owner_or_admin')
    def get_run(run_id):
        job=owned(run_id,'run')
        frozen=jobs.get(run_id,private=True)['payload']['snapshot']
        job['visualization']=dispatch_binding(job,frozen)
        return jsonify(success=True,data=job,error=None)

    @bp.get('/runs/<run_id>/export')
    @business('owner_or_admin')
    def export_run(run_id):
        job=owned(run_id,'run')
        if request.args.get('format')=='json':
            return Response(json.dumps(job,ensure_ascii=False,indent=2),mimetype='application/json',
                            headers={'Content-Disposition':f'attachment; filename="dispatch-{run_id}.json"'})
        content=csv_export(job)
        return Response(content,content_type='text/csv; charset=utf-8',headers={'Content-Disposition':f'attachment; filename="dispatch-{run_id}.csv"'})

    @bp.post('/runs/<run_id>/cancel')
    @business('owner_or_admin')
    def cancel_run(run_id):
        owned(run_id,'run');return jsonify(success=True,data=jobs.cancel(run_id),error=None)

    @bp.post('/train-jobs')
    @business('admin')
    def create_training():
        body=request.get_json();user=principal()
        if not user.get('is_admin',False):raise PermissionError('仅管理员可创建训练任务')
        if not isinstance(body,dict):raise ValueError('训练参数必须为对象')
        manifest=json.loads((contract_dir/'split-v1.json').read_text(encoding='utf-8'))
        if body.get('split_id',manifest['split_id'])!=manifest['split_id']:raise ValueError('未知冻结划分')
        version=body.get('version',manifest['dataset_version'])
        if type(version) is not int or version<1:raise ValueError('version必须为正整数')
        data=store.get(body.get('dataset_id'),version)
        digest=hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        if digest!=manifest['dataset_sha256']:raise ValueError('当前训练仅支持已冻结标准数据版本；新数据须先建立独立划分与协议')
        config=body.get('training_config',{})
        allowed={'rounds':(1,500),'primal_epochs':(1,10),'dual_epochs':(1,10),'batch_size':(1,77),'seed':(0,2**32-1)}
        if not isinstance(config,dict) or set(config)-set(allowed)-{'learning_rate'}:raise ValueError('训练配置字段不支持')
        for key,value in config.items():
            if key=='learning_rate':
                if type(value) not in (int,float) or not 1e-6<=value<=.01:raise ValueError('学习率范围1e-6..0.01')
            elif type(value) is not int or not allowed[key][0]<=value<=allowed[key][1]:raise ValueError(key+' 超出支持范围')
        payload=dict(dataset=data,manifest=manifest,protocol=json.loads((contract_dir/'evaluation-v1.json').read_text(encoding='utf-8')),training_config=config)
        job=jobs.create('train',user['id'],payload)
        return jsonify(success=True,data=dict(job,job_id=job['id']),error=None),202

    @bp.get('/train-jobs')
    @business('admin')
    def training_jobs():
        user=principal()
        return jsonify(success=True,data=jobs.list('train',None if user.get('is_admin',False) else user['id']),error=None)

    @bp.get('/train-jobs/<job_id>')
    @business('admin')
    def get_training(job_id):return jsonify(success=True,data=owned(job_id,'train'),error=None)

    @bp.post('/train-jobs/<job_id>/cancel')
    @business('admin')
    def cancel_training(job_id):
        owned(job_id,'train');return jsonify(success=True,data=jobs.cancel(job_id),error=None)

    @bp.get('/train-jobs/<job_id>/log')
    @business('admin')
    def training_log(job_id):
        owned(job_id,'train')
        path=store.path.parent/'job-artifacts'/job_id/'worker.log'
        text=path.read_text(encoding='utf-8',errors='replace')[-20000:] if path.exists() else ''
        return jsonify(success=True,data=dict(log=text),error=None)

    @bp.get('/train-jobs/<job_id>/history')
    @business('admin')
    def training_history(job_id):
        owned(job_id,'train')
        path=store.path.parent/'job-artifacts'/job_id/'experiment'/'history.jsonl'
        records=[]
        if path.exists():
            for line in path.read_text(encoding='utf-8').splitlines():
                try:records.append(json.loads(line))
                except json.JSONDecodeError:continue
        return jsonify(success=True,data=records[-500:],error=None)

    spec = json.loads((contract_dir / 'api-v1.json').read_text(encoding='utf-8'))
    for index, endpoint in enumerate(spec['endpoints']):
        if endpoint['status'] == 'implemented':
            continue

        def placeholder(access=endpoint['access'], **_kwargs):
            if authorize is not None:
                denial = authorize(access)
                if denial is not None:
                    return denial
            return jsonify(success=False, data=None, error={
                'code': 'NOT_IMPLEMENTED',
                'message': '当前完成4.2独立训练与验收。后台训练/历史任务接口待工作台阶段实现；模型同步推理使用 /models/<id>/predict。'
            }), 501

        bp.add_url_rule(endpoint['path'], endpoint=f'planned_{index}',
                        view_func=placeholder, methods=[endpoint['method']])
    return bp
