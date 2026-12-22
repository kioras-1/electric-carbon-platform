"""Durable job records and a single, subprocess-based local worker queue."""
import atexit
from datetime import datetime, timezone
import io
import csv
import json
from pathlib import Path
import subprocess
import sys
import threading
import uuid
import os

from dispatch.knowledge.store import Store

TERMINAL=('succeeded','failed','interrupted','cancelled')


def now():return datetime.now(timezone.utc).isoformat()


class JobStore:
    def __init__(self,path):
        self.store=Store(path)
        with self.store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, kind TEXT NOT NULL, owner TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL, result TEXT, error TEXT, progress TEXT, cancel_requested INTEGER DEFAULT 0, created TEXT, updated TEXT)')

    def create(self,kind,owner,payload):
        jid=uuid.uuid4().hex;timestamp=now()
        with self.store.connect() as db:
            db.execute('INSERT INTO jobs(id,kind,owner,state,payload,created,updated) VALUES(?,?,?,?,?,?,?)',
                       (jid,kind,owner,'queued',json.dumps(payload,ensure_ascii=False,allow_nan=False),timestamp,timestamp))
        return self.get(jid)

    def get(self,jid,private=False):
        with self.store.connect() as db:
            db.row_factory=__import__('sqlite3').Row
            row=db.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone()
        if row is None:raise KeyError('任务不存在')
        job=dict(row)
        for field in ('payload','result','progress'):
            job[field]=json.loads(job[field]) if job[field] else None
        if not private:
            job.pop('payload')
        return job

    def list(self,kind,owner=None):
        with self.store.connect() as db:
            rows=db.execute('SELECT id FROM jobs WHERE kind=?'+(' AND owner=?' if owner else '')+' ORDER BY created DESC LIMIT 100',
                            (kind,owner) if owner else (kind,)).fetchall()
        jobs=[self.get(r[0]) for r in rows]
        for job in jobs:
            result=job.pop('result')
            if result:
                job['summary']={k:result.get(k) for k in ('status','scenario_id','model_id','reduction_percent','quality_accepted')}
        return jobs

    def claim(self,jid):
        with self.store.connect() as db:
            return db.execute("UPDATE jobs SET state='running',updated=? WHERE id=? AND state='queued' AND cancel_requested=0",(now(),jid)).rowcount==1

    def progress(self,jid,record):
        job=self.get(jid)
        if job['cancel_requested'] or job['state']!='running':raise InterruptedError('任务取消或服务已中断')
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET progress=?,updated=? WHERE id=? AND state='running'",(json.dumps(record,allow_nan=False),now(),jid))

    def finish(self,jid,state,result=None,error=None):
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET state=?,result=?,error=?,updated=? WHERE id=? AND state NOT IN ('succeeded','failed','interrupted','cancelled')",
                       (state,json.dumps(result,ensure_ascii=False,allow_nan=False) if result is not None else None,error,now(),jid))

    def cancel(self,jid):
        job=self.get(jid)
        if job['state'] in TERMINAL:return job
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET cancel_requested=1,state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,updated=? WHERE id=?",(now(),jid))
        return self.get(jid)

    def recover(self):
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET state='interrupted',error='服务重启，原运行任务已中断；请重新提交',updated=? WHERE state='running'",(now(),))


def csv_export(job):
    if job['kind']!='run' or job['state']!='succeeded':raise ValueError('只有完成的调度任务可以导出CSV')
    result=job['result'];snapshot=result['input_snapshot'];names={u['id']:u['name'] for u in snapshot['units']}
    output=io.StringIO(newline='');writer=csv.writer(output)
    writer.writerow(['run_id','source_type','dataset_id','dataset_version','scenario_id','model_id','checkpoint_sha256','plan_source','unit_id','unit_name','energy_kwh','emission_kgCO2e','plan_feasible'])
    for plan in result['plans'].values():
        for uid,p in plan['energy_kwh'].items():
            # Spreadsheet formula injection protection for imported entity names/IDs.
            def safe(v):
                return "'"+v if isinstance(v,str) and v[:1] in ('=','+','-','@','\t','\r') else v
            writer.writerow([safe(v) for v in [job['id'],'simulation',snapshot['dataset_id'],snapshot['dataset_version'],snapshot['scenario']['scenario_id'],
                            result['model_id'],result['checkpoint_sha256'],plan['plan_source'],uid,names[uid],p,
                            plan['emissions_kg_co2e'][uid],plan['feasible']]])
    return '\ufeff'+output.getvalue()


class JobManager:
    def __init__(self,path,root):
        self.jobs=JobStore(path);self.root=Path(root);self.stop=threading.Event();self.process=None;self.thread=None

    def start(self):
        if self.thread is not None:return
        self.jobs.recover()
        self.thread=threading.Thread(target=self.loop,name='dispatch-queue',daemon=True);self.thread.start()
        atexit.register(self.shutdown)

    def loop(self):
        while not self.stop.is_set():
            with self.jobs.store.connect() as db:
                row=db.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
            if row is None:
                self.stop.wait(.25);continue
            jid=row[0]
            logs=self.jobs.store.path.parent/'job-artifacts'/jid;logs.mkdir(parents=True,exist_ok=True)
            try:
                with (logs/'worker.log').open('ab') as log:
                    self.process=subprocess.Popen([sys.executable,'-X','utf8','-u','-m','dispatch.worker','--database',str(self.jobs.store.path.resolve()),'--job',jid],
                                cwd=self.root,stdout=log,stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    while self.process.poll() is None:
                        job=self.jobs.get(jid)
                        if self.stop.is_set() or job['cancel_requested'] or job['state']=='interrupted':
                            # Publish stop state first: workers observe it at their next
                            # progress boundary and leave Python/Torch cleanly.
                            self.jobs.finish(jid,'cancelled' if job['cancel_requested'] else 'interrupted',error='用户取消' if job['cancel_requested'] else '服务停止')
                            try:self.process.wait(timeout=20)
                            except subprocess.TimeoutExpired:self.terminate_worker()
                            break
                        self.stop.wait(.2)
                    if self.jobs.get(jid)['state'] not in TERMINAL:
                        self.jobs.finish(jid,'interrupted' if self.stop.is_set() else 'failed',error=f'工作进程退出（{self.process.returncode}），可查看任务日志')
            except Exception as error:
                self.jobs.finish(jid,'failed',error=str(error))
            finally:self.process=None

    def terminate_worker(self):
        if self.process is None or self.process.poll() is not None:return
        if os.name=='nt':
            # Only this manager's freshly spawned PID and its descendants are targeted.
            # Windows venv python.exe may be a redirector with a child interpreter.
            result=subprocess.run(['taskkill','/PID',str(self.process.pid),'/T','/F'],capture_output=True,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),timeout=10)
            if result.returncode and self.process.poll() is None:
                raise RuntimeError('强制结束工作进程失败：'+result.stderr.decode(errors='replace'))
        else:self.process.terminate()
        self.process.wait(timeout=10)

    def shutdown(self):
        self.stop.set()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=25)
            if self.thread.is_alive():raise RuntimeError('后台任务进程尚未完全退出')
