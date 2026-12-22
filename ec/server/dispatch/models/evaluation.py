"""4.2 entry point: frozen holdout assessment, separate from model selection."""
import json
from pathlib import Path
import numpy as np

from dispatch.knowledge.store import scenario_snapshot,capacity_summary
from dispatch.core.solver import baseline,reference
from .encoding import verify_manifest
from .checkpoint import load_checkpoint
from .inference import predict_snapshot


def summarize(rows,anomaly_count,rejected_count,protocol):
    total=len(rows)
    comparable=[r for r in rows if r.get('raw',{}).get('feasible') and r.get('reference',{}).get('reference_accepted')]
    valid=[r for r in rows if 'raw' in r]
    gaps=[100*(r['raw']['total_emission_kg_co2e']-r['reference']['total_emission_kg_co2e'])/max(r['reference']['total_emission_kg_co2e'],1e-12) for r in comparable]
    feasible_count=sum(r['raw']['feasible'] for r in valid)
    summary=dict(test_count=total,feasible_count=feasible_count,raw_feasible_rate=feasible_count/total if total else 0.,
                 comparable_count=len(comparable),nonfinite_or_missing_output_count=total-len(valid),
                 reference_failure_count=sum(not r.get('reference',{}).get('reference_accepted',False) for r in rows),
                 median_emission_gap_percent=float(np.median(gaps)) if gaps else None,
                 p95_emission_gap_percent=float(np.percentile(gaps,95)) if gaps else None,
                 max_raw_violation_kwh=max((r['raw']['max_violation_kwh'] for r in valid),default=None),
                 raw_emission_sum_not_above_baseline=bool(comparable) and sum(r['raw']['total_emission_kg_co2e'] for r in comparable)<=sum(r['baseline']['total_emission_kg_co2e'] for r in comparable),
                 infeasible_count=anomaly_count,infeasible_rejected_count=rejected_count,
                 mean_inference_seconds=sum(r['raw']['inference_seconds'] for r in valid)/len(valid) if valid else None,
                 repaired_outputs_used=False)
    criteria=protocol['model_acceptance']
    summary['passed']=bool(total and comparable and summary['raw_feasible_rate']>=criteria['raw_feasible_rate_min']
                           and summary['median_emission_gap_percent']<=criteria['raw_feasible_emission_gap_to_reference_median_max_percent']
                           and summary['p95_emission_gap_percent']<=criteria['raw_feasible_emission_gap_to_reference_p95_max_percent']
                           and summary['raw_emission_sum_not_above_baseline'] and summary['nonfinite_or_missing_output_count']==0
                           and summary['reference_failure_count']==0 and rejected_count==anomaly_count)
    return summary


def evaluate_checkpoint(checkpoint,data,manifest,protocol,output_path,device='cpu',partition='test'):
    if partition not in ('validation','test'):
        raise ValueError('只能评价 validation 或 test 分区')
    verify_manifest(data,manifest)
    gat,_,scales,metadata=load_checkpoint(checkpoint,device=device)
    if metadata['split_id']!=manifest['split_id'] or metadata['dataset_sha256']!=manifest['dataset_sha256']:
        raise ValueError('模型与评估数据/划分不匹配')
    import hashlib
    protocol_hash=hashlib.sha256(json.dumps(protocol,sort_keys=True).encode()).hexdigest()
    if metadata['protocol_sha256']!=protocol_hash:
        raise ValueError('评估协议与训练记录不匹配')
    output_path=Path(output_path)
    if output_path.exists():raise ValueError('评估报告已存在，不覆盖既有测试记录')
    rows=[]
    for sid in manifest['partitions'][partition]:
        snapshot=scenario_snapshot(data,sid)
        row=dict(scenario_id=sid)
        try:
            row['raw']=predict_snapshot(gat,scales,snapshot)
        except (ValueError,FloatingPointError,OverflowError) as error:
            row['error']=str(error)
        row['baseline']=baseline(snapshot);row['reference']=reference(snapshot)
        rows.append(row)
    rejected=0
    for sid in manifest['partitions']['infeasible']:
        snapshot=scenario_snapshot(data,sid)
        if capacity_summary(snapshot)['feasibility']!='infeasible':raise ValueError('异常分区存在可行样本')
        try:predict_snapshot(gat,scales,snapshot)
        except ValueError:rejected+=1
    report=dict(partition=partition,split_id=manifest['split_id'],metadata=metadata,checkpoint=str(checkpoint),
                summary=summarize(rows,len(manifest['partitions']['infeasible']),rejected,protocol),rows=rows)
    output_path.parent.mkdir(parents=True,exist_ok=True)
    output_path.write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    return report['summary']
