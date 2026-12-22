"""A2 JWT and worker lifecycle adapter; all resources belong to this A2 checkout."""
import atexit
import os
from pathlib import Path
import sqlite3
import uuid
from flask import g,jsonify,request
from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
from .api import create_blueprint
from .config import Settings
from .jobs.manager import ProcessLock

def install_factor(app,data_dir,users_provider):
    server=Path(__file__).resolve().parents[1];resources=server/'factor_resources';target=Path(data_dir)/'factor'
    target.mkdir(parents=True,exist_ok=True)
    lock=ProcessLock(target/'bootstrap.lock');lock.acquire()
    try:
        database=target/'jobs.sqlite3'
        if not database.exists():
            seed=resources/'initial-jobs.sqlite3';temporary=target/('initial-'+uuid.uuid4().hex+'.sqlite3')
            if seed.is_file():
                source=sqlite3.connect(seed.resolve().as_uri()+'?mode=ro',uri=True);destination=sqlite3.connect(str(temporary))
                try:source.backup(destination)
                finally:destination.close();source.close()
                temporary.replace(database)
    finally:lock.release()
    settings=Settings(host=os.getenv('SERVER_HOST','127.0.0.1'),port=int(os.getenv('SERVER_PORT','18107')),
        data_dir=resources/'data',runtime_dir=target/'runtime',resource_dir=resources/'contracts',client_dir=server.parent/'client',
        boundary_id='simulation-generation-co2-v1',jobs_dir=target)
    def authorize(access):
        try:verify_jwt_in_request()
        except Exception:return jsonify(success=False,data=None,error=dict(code='UNAUTHENTICATED',message='请登录后使用时空碳排放因子分析')),401
        email=get_jwt_identity();user=users_provider().get(email)
        if not user or user.get('status')!='approved':
            return jsonify(success=False,data=None,error=dict(code='FORBIDDEN',message='账号未获批准或已失效')),403
        admin=user.get('role')=='admin'
        if access=='admin' and not admin:
            return jsonify(success=False,data=None,error=dict(code='FORBIDDEN',message='此操作仅管理员可用')),403
        g.factor_identity=dict(id=email,is_admin=admin,username=user.get('username',email))
    def identity():return g.factor_identity
    app.register_blueprint(create_blueprint(settings,authorize=authorize,identity=identity))
    manager=app.extensions['carbon_factor_jobs'];app.extensions['carbon_factor_settings']=settings
    @app.get('/api/carbon-factor/session')
    def factor_session():
        denial=authorize('user')
        if denial is not None:return denial
        return jsonify(success=True,data=identity(),error=None)
    @app.before_request
    def factor_request_size():
        if request.path.startswith('/api/carbon-factor/') and request.content_length is not None and request.content_length>16384:
            return jsonify(success=False,data=None,error=dict(code='PAYLOAD_TOO_LARGE',message='本模块仅接收查询条件，最大16KB')),413
    atexit.register(manager.stop)
    return manager
