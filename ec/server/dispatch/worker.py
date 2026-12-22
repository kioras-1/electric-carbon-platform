"""One job per process: no Flask request thread performs training."""
import argparse
import json
from pathlib import Path
import traceback

from dispatch.jobs import JobStore


def run_job(database,jid):
    jobs=JobStore(database)
    if not jobs.claim(jid):return
    payload=jobs.get(jid,private=True)['payload']
    try:
        jobs.progress(jid,dict(percent=5,message='读取已保存输入'))
        if jobs.get(jid)['kind']=='run':
            from dispatch.models.runtime import predict_accepted
            from dispatch.core.solver import solve_comparison
            snapshot=payload['snapshot'];model_id=payload['model_id'];data_dir=Path(database).parent
            card=json.loads((data_dir/'models'/model_id/'model-card.json').read_text(encoding='utf-8'))
            if card['checkpoint_sha256']!=payload['checkpoint_sha256']:raise ValueError('模型版本在任务提交后改变，请重新提交')
            model=predict_accepted(data_dir,model_id,snapshot)
            jobs.progress(jid,dict(percent=55,message='神经方案已生成，正在计算参考对照'))
            comparison=solve_comparison(snapshot)
            if comparison['status']!='succeeded':raise ValueError('参考求解未通过独立检查')
            plans=dict(baseline=comparison['plans']['baseline'],reference=comparison['plans']['reference'],model_raw=model['plan'])
            base=plans['baseline']['total_emission_kg_co2e'];actual=plans['model_raw']['total_emission_kg_co2e']
            result=dict(status='succeeded',source_type='simulation',scenario_id=snapshot['scenario']['scenario_id'],model_id=model_id,
                        input_document=payload.get('input_document'),
                        input_snapshot=snapshot,checkpoint_sha256=payload['checkpoint_sha256'],output_decoder=model['output_decoder'],
                        posthoc_solver_repair=False,plans=plans,reduction_percent=100*(base-actual)/base if base>0 and plans['model_raw']['feasible'] else None)
        else:
            import torch
            from dispatch.models.trainer import train,TrainingConfig
            from dispatch.models.networks import ModelConfig
            torch.set_num_threads(2)
            folder=Path(database).parent/'job-artifacts'/jid/'experiment'
            cfg=TrainingConfig(**payload['training_config'])
            def progress(record):
                jobs.progress(jid,dict(percent=5+90*record['round']/cfg.rounds,message=f'训练第{record["round"]}/{cfg.rounds}轮',metrics=record))
            result=train(payload['dataset'],payload['manifest'],payload['protocol'],folder,cfg,
                         ModelConfig(decoder='hierarchical_allocation'),progress_callback=progress)
            result.update(quality_accepted=False,message='候选权重已保存；未执行测试选模或替换已验收模型',
                          artifact_directory=str(folder.relative_to(Path(database).parent)))
        jobs.progress(jid,dict(percent=100,message='完成'))
        jobs.finish(jid,'succeeded',result=result)
    except InterruptedError as error:
        jobs.finish(jid,'cancelled' if jobs.get(jid)['cancel_requested'] else 'interrupted',error=str(error))
    except Exception as error:
        traceback.print_exc()
        jobs.finish(jid,'failed',error=f'{type(error).__name__}: {error}')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--database',type=Path,required=True);parser.add_argument('--job',required=True)
    args=parser.parse_args();run_job(args.database,args.job)
