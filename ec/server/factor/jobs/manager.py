"""One process-locked serial worker. Durable state is authoritative across restarts."""
import logging
import os
import threading
import uuid
from .store import JobStore,JobError

class BoundaryStop(Exception):
    def __init__(self,state):self.state=state

class ProcessLock:
    def __init__(self,path):self.path=path;self.stream=None
    def acquire(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        stream=self.path.open('a+b')
        try:
            if self.path.stat().st_size==0:stream.write(b'0');stream.flush()
            stream.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            stream.close();raise JobError('WORKER_ALREADY_RUNNING','同一任务库已有后台工作进程',503)
        self.stream=stream
    def release(self):
        if self.stream:self.stream.close();self.stream=None

class JobManager:
    def __init__(self,settings,processor):
        self.settings=settings;self.processor=processor;job_dir=settings.jobs_dir or settings.data_dir
        self.store=JobStore(job_dir/'jobs.sqlite3')
        self.lock=ProcessLock(job_dir/'jobs-worker.lock');self.guard=threading.Lock()
        self.stop_event=threading.Event();self.wake=threading.Event();self.thread=None;self.worker=uuid.uuid4().hex;self.error=None
    @property
    def ready(self):return bool(self.thread and self.thread.is_alive() and not self.stop_event.is_set() and self.error is None)
    def start(self):
        with self.guard:
            if self.ready:return
            if self.thread and self.thread.is_alive():raise JobError('WORKER_STOPPING','后台进程正在停止',503)
            self.lock.acquire()
            try:
                self.store.initialize();self.store.recover();self.stop_event.clear();self.error=None
                self.thread=threading.Thread(target=self.loop,name='carbon-factor-worker',daemon=True);self.thread.start()
            except BaseException:self.lock.release();raise
    def stop(self,timeout=30):
        self.stop_event.set();self.wake.set()
        if self.thread:self.thread.join(timeout)
        return not self.thread or not self.thread.is_alive()
    def check(self,row,stage=None):
        if self.store.control(row['id'],row['attempt'],self.worker):raise BoundaryStop('cancelled')
        if self.stop_event.is_set():raise BoundaryStop('interrupted')
        if stage:self.store.begin_stage(row['id'],row['attempt'],self.worker,stage)
    def loop(self):
        try:
            while not self.stop_event.is_set():
                row=self.store.claim(self.worker)
                if row is None:self.wake.wait(.25);self.wake.clear();continue
                try:
                    frozen=self.store.input(row['id'])
                    import json
                    result=self.processor.execute(frozen,json.loads(row['query_json']),
                        lambda stage,payload:self.store.stage(row['id'],row['attempt'],self.worker,stage,payload),lambda stage=None:self.check(row,stage))
                    self.check(row);self.store.finish(row['id'],row['attempt'],self.worker,'succeeded',result=result)
                except BoundaryStop as error:self.store.finish(row['id'],row['attempt'],self.worker,error.state)
                except Exception as error:
                    code=getattr(error,'code','TASK_INTERNAL_ERROR')
                    if code=='TASK_INTERNAL_ERROR':logging.exception('后台核算任务失败 %s',row['id'])
                    detail=dict(code=code,message=str(error) if code!='TASK_INTERNAL_ERROR' else '后台计算异常，请查看服务日志',details=getattr(error,'details',{}))
                    self.store.finish(row['id'],row['attempt'],self.worker,'failed',error=detail)
        except Exception as error:
            self.error=str(error);logging.exception('后台工作进程停止')
        finally:self.lock.release()
