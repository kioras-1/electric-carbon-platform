"""Initialize empty runtime stores, not the old simulated business dataset or demo history."""
from pathlib import Path
import shutil
from flask import g,jsonify
from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
from dispatch.api import create_blueprint
from dispatch.jobs import JobManager
from dispatch.knowledge.store import Store

def prepare_factor_task_store(data_dir):
    path=Path(data_dir)/'factor/jobs.sqlite3'
    if not path.exists():
        from factor.jobs.store import JobStore
        JobStore(path).initialize()

def install_dispatch_graph_only(app,data_dir,users_provider):
    server=Path(__file__).resolve().parents[1];resources=server/'dispatch_resources';target=Path(data_dir)/'dispatch';target.mkdir(parents=True,exist_ok=True)
    store=Store(target/'knowledge.sqlite3')
    # Retain the accepted model, but never put default-simulation.json into the runtime store.
    model=target/'models/gat-lstm-sim-v1'
    if not model.exists():shutil.copytree(resources/'models/gat-lstm-sim-v1',model)
    manager=JobManager(store.path,server)
    def authorize(access):
        try:verify_jwt_in_request()
        except Exception:return jsonify(success=False,data=None,error={'code':'UNAUTHENTICATED','message':'请先登录。'}),401
        actor=get_jwt_identity();user=users_provider().get(actor)
        if not user or user.get('status')!='approved':return jsonify(success=False,data=None,error={'code':'FORBIDDEN','message':'账号未获批准。'}),403
        admin=user.get('role')=='admin'
        if access=='admin' and not admin:return jsonify(success=False,data=None,error={'code':'FORBIDDEN','message':'需要管理员。'}),403
        g.dispatch_identity={'id':actor,'is_admin':admin,'username':user.get('username',actor)}
    def identity():return g.dispatch_identity
    app.extensions['dispatch_store']=store;app.extensions['dispatch_jobs']=manager
    app.register_blueprint(create_blueprint(resources/'contracts',authorize=authorize,store=store,jobs=manager.jobs,identity=identity))
    @app.get('/api/dispatch/session')
    def dispatch_session():
        denial=authorize('user')
        return denial if denial is not None else jsonify(success=True,data=identity(),error=None)
    return manager
