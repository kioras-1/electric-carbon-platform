"""Owned local lifecycle control and additive dispatch resume; no model/formula changes."""
from pathlib import Path
from datetime import datetime,timezone
import _thread,json,os,threading,time,uuid
def stamp():return datetime.now(timezone.utc).isoformat()
class ServiceGuard:
    def __init__(self,root,port):
        self.root=Path(root).resolve();self.port=port;self.folder=self.root/'ec/server/data/runtime';self.stream=None;self.ending=threading.Event();self.thread=None;self.info=None
    def __enter__(self):
        self.folder.mkdir(parents=True,exist_ok=True);stream=(self.folder/'service.lock').open('a+b')
        if stream.seek(0,2)==0:stream.write(b'0');stream.flush()
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt;msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl;fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            stream.close();raise RuntimeError('此C2目录已有统一服务运行；请使用原窗口或停止本地系统.cmd，不要重复启动。')
        self.stream=stream;self.info={'run_id':uuid.uuid4().hex,'pid':os.getpid(),'root':str(self.root),'port':self.port,'started_at':stamp(),'state':'starting'};self.write()
        os.environ['C2_SERVICE_RUN_ID']=self.info['run_id'];self.thread=threading.Thread(target=self.watch,name='c2-local-stop',daemon=True);self.thread.start();return self
    def write(self):
        target=self.folder/'service.json';temp=self.folder/('service-'+uuid.uuid4().hex+'.tmp');temp.write_text(json.dumps(self.info,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(temp,target)
    def watch(self):
        path=self.folder/'stop-request.json'
        while not self.ending.wait(.2):
            try:value=json.loads(path.read_text(encoding='utf-8'))
            except (OSError,ValueError):continue
            if value.get('run_id')!=self.info['run_id']:continue
            self.info.update(state='stopping',stop_requested_at=stamp());self.write();_thread.interrupt_main();return
    def __exit__(self,kind,value,tb):
        self.ending.set()
        if self.thread:self.thread.join(1)
        if self.info:self.info.update(state='stopped',stopped_at=stamp());self.write()
        if self.stream:self.stream.close()
_GUARD=None
def set_guard(guard):
    global _GUARD;_GUARD=guard
def running():
    if _GUARD:_GUARD.info['state']='running';_GUARD.write()

def install_runtime(app,users_provider,dispatch_manager):
    from flask import Blueprint,g,jsonify,request
    from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
    from knowledge_graph.repository import KnowledgeError
    from knowledge_graph.releases import fail,sha
    from knowledge_graph.dispatch_inputs import verify_frozen_model
    from system_dispatch_queue import LifecycleDispatchManager
    manager=LifecycleDispatchManager(dispatch_manager.jobs.store.path,dispatch_manager.root)
    manager.jobs=dispatch_manager.jobs
    app.extensions['dispatch_jobs']=manager
    bp=Blueprint('system_runtime',__name__)
    @bp.before_request
    def auth():
        try:verify_jwt_in_request()
        except Exception:fail('UNAUTHENTICATED','请先登录。',401)
        g.runtime_actor=get_jwt_identity();user=users_provider().get(g.runtime_actor)
        if not user or user.get('status')!='approved':fail('FORBIDDEN','账号未获批准。',403)
        g.runtime_admin=user.get('role')=='admin'
    @bp.errorhandler(KnowledgeError)
    def known(e):return jsonify(success=False,error={'code':e.code,'message':str(e)},data=None),e.status
    @bp.errorhandler(KeyError)
    def missing(e):return jsonify(success=False,error={'code':'TASK_NOT_FOUND','message':'任务不存在或无权查看。'},data=None),404
    @bp.errorhandler(OSError)
    @bp.errorhandler(ValueError)
    def unavailable(e):return jsonify(success=False,error={'code':'RESOURCE_UNAVAILABLE','message':'保存输入或模型资源不可用，未恢复任务：'+str(e)},data=None),409
    @bp.get('/api/system/runtime')
    def status():
        dispatch=app.extensions['dispatch_jobs'];factor=app.extensions['carbon_factor_jobs']
        queues={}
        with dispatch.jobs.store.connect() as db:queues['dispatch']={r[0]:r[1] for r in db.execute('SELECT state,COUNT(*) FROM jobs GROUP BY state')}
        with factor.store.connect() as db:queues['factor']={r[0]:r[1] for r in db.execute('SELECT state,COUNT(*) FROM runs GROUP BY state')}
        return jsonify(success=True,data={'service':'system_C2','managed':_GUARD is not None,'run_id':_GUARD.info['run_id'] if _GUARD else None,'state':_GUARD.info['state'] if _GUARD else 'unmanaged','workers':{'dispatch':bool(dispatch.thread and dispatch.thread.is_alive() and not dispatch.stop.is_set()),'factor':factor.ready},'orphan_guard':bool(getattr(dispatch,'host_watchdog',False)),'queues':queues if g.runtime_admin else None,'recovery_policy':{'dispatch':'中断任务明确恢复，沿用保存输入；排队任务重启后继续','factor':'最多自动恢复3次，沿用保存输入；取消不恢复'},'models_and_formulas_unchanged':True},error=None)
    @bp.post('/api/dispatch/runs/<jid>/resume')
    def resume(jid):
        if request.content_length and request.content_length>1024:fail('INVALID_INPUT','恢复仅接收空对象。',400)
        body=request.get_json(silent=True)
        if body not in ({},None):fail('SERVER_INPUT_ONLY','恢复只使用原任务输入，不接收新数据。',400)
        manager=app.extensions['dispatch_jobs'];job=manager.jobs.get(jid,private=True)
        if not manager.thread or not manager.thread.is_alive() or manager.stop.is_set() or _GUARD and _GUARD.info['state']!='running':fail('SERVICE_STOPPING','服务未就绪或正在停止，未恢复任务。',503)
        if job['kind']!='run' or job['owner']!=g.runtime_actor and not g.runtime_admin:fail('TASK_NOT_FOUND','任务不存在或无权查看。',404)
        if job['state']!='interrupted' or job['cancel_requested']:fail('NOT_RESUMABLE','仅未取消的中断调度任务可恢复；成功、失败和取消任务不重复执行。',409)
        payload=job['payload']
        if payload.get('provider')=='unified_knowledge_graph':
            manager.jobs.frozen(jid);verify_frozen_model(manager.jobs.store.path.parent,payload['frozen_model'])
        else:
            import hashlib
            folder=manager.jobs.store.path.parent/'models'/payload['model_id'];card=json.loads((folder/'model-card.json').read_text(encoding='utf-8'))
            if card['checkpoint_sha256']!=payload['checkpoint_sha256'] or hashlib.sha256((folder/'model.pt').read_bytes()).hexdigest()!=payload['checkpoint_sha256']:fail('MODEL_CHANGED','任务模型已改变，不能恢复。',409)
        with manager.jobs.store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS runtime_resume_events(sequence INTEGER PRIMARY KEY,job_id TEXT NOT NULL,actor TEXT NOT NULL,created TEXT NOT NULL,input_sha TEXT NOT NULL,previous_progress TEXT)')
            db.execute('BEGIN IMMEDIATE')
            count=db.execute('SELECT COUNT(*) FROM runtime_resume_events WHERE job_id=?',(jid,)).fetchone()[0]
            if count>=3:fail('RECOVERY_LIMIT','已手动恢复3次，请检查环境后重新提交。',409)
            changed=db.execute("UPDATE jobs SET state='queued',error=NULL,updated=? WHERE id=? AND state='interrupted' AND cancel_requested=0",(stamp(),jid)).rowcount
            if not changed:fail('RESUME_CONFLICT','任务状态已改变，请刷新历史。',409)
            db.execute('INSERT INTO runtime_resume_events(job_id,actor,created,input_sha,previous_progress) VALUES(?,?,?,?,?)',(jid,g.runtime_actor,stamp(),sha(payload),json.dumps(job['progress'],ensure_ascii=False)))
        return jsonify(success=True,data=manager.jobs.get(jid),error=None),202
    app.register_blueprint(bp)
    return manager
