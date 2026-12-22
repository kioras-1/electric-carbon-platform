"""Frozen unified jobs use saved data/resources; retained jobs run the original worker."""
import argparse,json,subprocess,sys,threading,atexit,traceback
from pathlib import Path
from dispatch.jobs import JobManager,TERMINAL
from .dispatch_inputs import FrozenJobStore,verify_frozen_model
from .releases import sha,fail

def run_job(database,jid):
    jobs=FrozenJobStore(database);job=jobs.get(jid,private=True)
    if job['payload'].get('provider')!='unified_knowledge_graph':
        from dispatch.worker import run_job as legacy
        return legacy(database,jid)
    if not jobs.claim(jid):return
    try:
        payload=jobs.frozen(jid)['payload'];snapshot=payload['snapshot'];ticket=payload['kg_ticket'];root=Path(database).parent
        if sha(snapshot)!=ticket['task_snapshot_sha256'] or sha(snapshot['overrides'])!=ticket['task_overrides_sha256'] or sha(payload['graph_snapshot'])!=ticket['task_graph_sha256']:fail('TASK_INPUT_CORRUPT','快照、显示图或单任务覆盖摘要改变。')
        jobs.progress(jid,dict(percent=5,message='读取提交时固定的统一图谱输入和模型资源'))
        modelroot=verify_frozen_model(root,payload['frozen_model'])
        from dispatch.models.runtime import predict_accepted
        from dispatch.core.solver import solve_comparison
        from dispatch.core.problem import evaluate
        from dispatch.knowledge.store import capacity_summary
        if capacity_summary(snapshot)['feasibility']!='feasible':raise ValueError('固定快照的独立容量检查未通过')
        model=predict_accepted(modelroot,payload['model_id'],snapshot)
        jobs.progress(jid,dict(percent=55,message='模型方案已生成，核查31项约束及同输入参考对照'))
        comparison=solve_comparison(snapshot)
        if comparison['status']!='succeeded':raise ValueError('参考求解未通过独立检查')
        independent=evaluate(snapshot,model['plan']['energy_kwh'],'model_raw')
        if not independent['feasible']:raise ValueError('原始神经方案未通过独立约束检查，不进行后处理修复')
        verify_frozen_model(root,payload['frozen_model']);jobs.frozen(jid)
        plans=dict(baseline=comparison['plans']['baseline'],reference=comparison['plans']['reference'],model_raw=model['plan'])
        base=plans['baseline']['total_emission_kg_co2e'];actual=plans['model_raw']['total_emission_kg_co2e']
        result=dict(status='succeeded',source_type=snapshot['source_type'],scenario_id=snapshot['scenario']['scenario_id'],model_id=payload['model_id'],
            input_document=payload.get('input_document'),input_snapshot=snapshot,checkpoint_sha256=payload['checkpoint_sha256'],output_decoder=model['output_decoder'],
            posthoc_solver_repair=False,plans=plans,reduction_percent=100*(base-actual)/base if base>0 else None,
            data_provider='unified_knowledge_graph',kg_ticket=ticket,task_input_sha256=sha(payload),frozen_model_sha256=payload['frozen_model']['sha256'],
            independent_constraints={'passed':True,'count':len(independent['constraint_checks']),'max_violation_kwh':independent['max_violation_kwh']},
            overrides_provenance=payload['overrides_provenance'])
        jobs.progress(jid,dict(percent=100,message='完成，统一版本、输入快照与结果已保存'));jobs.finish(jid,'succeeded',result=result)
    except InterruptedError as error:jobs.finish(jid,'cancelled' if jobs.get(jid)['cancel_requested'] else 'interrupted',error=str(error))
    except Exception as error:
        traceback.print_exc();jobs.finish(jid,'failed',error=f'{type(error).__name__}: {error}')

class UnifiedJobManager(JobManager):
    def __init__(self,path,root):
        super().__init__(path,root);self.jobs=FrozenJobStore(path)
    def loop(self):
        while not self.stop.is_set():
            with self.jobs.store.connect() as db:row=db.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
            if row is None:self.stop.wait(.25);continue
            jid=row[0];logs=self.jobs.store.path.parent/'job-artifacts'/jid;logs.mkdir(parents=True,exist_ok=True)
            try:
                with (logs/'worker.log').open('ab') as log:
                    self.process=subprocess.Popen([sys.executable,'-B','-X','utf8','-u','-m','knowledge_graph.dispatch_worker','--database',str(self.jobs.store.path.resolve()),'--job',jid],cwd=self.root,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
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

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--database',type=Path,required=True);parser.add_argument('--job',required=True);args=parser.parse_args();run_job(args.database,args.job)
