"""A2 host adapter. No runtime imports from the standalone development tree."""
import json
from pathlib import Path
import shutil

from flask import g,jsonify
from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity

from .api import create_blueprint
from .jobs import JobManager
from .knowledge.store import Store


def install_dispatch(app,data_dir,users_provider):
    server_root=Path(__file__).resolve().parents[1]
    resources=server_root/'dispatch_resources'
    target=Path(data_dir)/'dispatch'
    target.mkdir(parents=True,exist_ok=True)
    store=Store(target/'knowledge.sqlite3')
    seed=json.loads((resources/'default-simulation.json').read_text(encoding='utf-8'))
    try:store.get(seed['dataset_id'],seed['version'])
    except KeyError:store.put(seed)
    model_target=target/'models/gat-lstm-sim-v1'
    if not model_target.exists():
        shutil.copytree(resources/'models/gat-lstm-sim-v1',model_target)
    manager=JobManager(store.path,server_root)

    def authorize(access):
        try:verify_jwt_in_request()
        except Exception:
            return jsonify(success=False,data=None,error=dict(code='UNAUTHENTICATED',message='请登录后使用电碳调度功能')),401
        email=get_jwt_identity();user=users_provider().get(email)
        if not user or user.get('status')!='approved':
            return jsonify(success=False,data=None,error=dict(code='FORBIDDEN',message='账号未获批准或已失效')),403
        is_admin=user.get('role')=='admin'
        if access=='admin' and not is_admin:
            return jsonify(success=False,data=None,error=dict(code='FORBIDDEN',message='此操作仅管理员可用')),403
        g.dispatch_identity=dict(id=email,is_admin=is_admin,username=user.get('username',email))

    def identity():return g.dispatch_identity

    app.extensions['dispatch_store']=store
    app.extensions['dispatch_jobs']=manager
    app.register_blueprint(create_blueprint(resources/'contracts',authorize=authorize,store=store,jobs=manager.jobs,identity=identity))

    @app.get('/api/dispatch/session')
    def dispatch_session():
        denial=authorize('user')
        if denial is not None:return denial
        return jsonify(success=True,data=identity(),error=None)

    return manager
