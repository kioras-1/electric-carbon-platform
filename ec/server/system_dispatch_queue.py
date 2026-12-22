"""Operational subprocess ownership around the unchanged frozen dispatch execution path."""
import os,subprocess,sys
from knowledge_graph.dispatch_worker import UnifiedJobManager
from dispatch.jobs import TERMINAL
class LifecycleDispatchManager(UnifiedJobManager):
    host_watchdog=True
    def loop(self):
        while not self.stop.is_set():
            with self.jobs.store.connect() as db:row=db.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
            if row is None:self.stop.wait(.25);continue
            jid=row[0];logs=self.jobs.store.path.parent/'job-artifacts'/jid;logs.mkdir(parents=True,exist_ok=True)
            try:
                with (logs/'worker.log').open('ab') as log:
                    self.process=subprocess.Popen([sys.executable,'-B','-X','utf8','-u','-m','system_dispatch_worker','--database',str(self.jobs.store.path.resolve()),'--job',jid,'--host-pid',str(os.getpid())],cwd=self.root,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    while self.process.poll() is None:
                        job=self.jobs.get(jid)
                        if self.stop.is_set() or job['cancel_requested'] or job['state']=='interrupted':
                            self.jobs.finish(jid,'cancelled' if job['cancel_requested'] else 'interrupted',error='用户取消' if job['cancel_requested'] else '服务停止')
                            try:self.process.wait(timeout=20)
                            except subprocess.TimeoutExpired:self.terminate_worker()
                            break
                        self.stop.wait(.2)
                    if self.jobs.get(jid)['state'] not in TERMINAL:self.jobs.finish(jid,'interrupted' if self.stop.is_set() else 'failed',error=f'工作进程退出（{self.process.returncode}），可查看任务日志')
            except Exception as error:self.jobs.finish(jid,'failed',error=str(error))
            finally:self.process=None
