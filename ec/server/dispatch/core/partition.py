import hashlib
import json
from collections import Counter

from dispatch.knowledge.store import scenario_snapshot, capacity_summary


def freeze_manifest(data):
    days=sorted({s['time_start'][:10] for s in data['scenarios']})
    if len(days)!=7 or len(data['scenarios'])!=168:
        raise ValueError('v1 冻结划分仅适用于完整7天168时段')
    if any(sum(s['time_start'].startswith(d) for s in data['scenarios'])!=24 for d in days):
        raise ValueError('必须是完整自然日')
    buckets={k:[] for k in ('train','validation','test','infeasible')}
    grouped={'train':days[:4],'validation':days[4:6],'test':days[6:]}
    for s in data['scenarios']:
        if capacity_summary(scenario_snapshot(data,s['scenario_id']))['feasibility']=='infeasible':
            bucket='infeasible'
        else:
            bucket=next(k for k,v in grouped.items() if s['time_start'][:10] in v)
        buckets[bucket].append(s['scenario_id'])
    payload=json.dumps(data,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(',',':'))
    result=dict(protocol_id='dispatch-evaluation-v1',dataset_id=data['dataset_id'],dataset_version=data['version'],
                dataset_sha256=hashlib.sha256(payload.encode()).hexdigest(),days=grouped,partitions=buckets,
                counts={k:len(v) for k,v in buckets.items()},scenario_type_counts=dict(Counter(s['scenario_type'] for s in data['scenarios'])))
    result['split_id']='split-'+hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()[:16]
    return result
