"""Fixed-topology encoding fitted exclusively on the frozen training partition."""
from dataclasses import dataclass, asdict
import hashlib
import json
import math
import numpy as np
import torch

from dispatch.core.problem import unit_emission, emission_derivative
from dispatch.knowledge.store import capacity_summary, scenario_snapshot
from . import ENCODING_VERSION

KINDS=('thermal','hydro','wind','solar')
PARAMETERS=('alpha','beta','gamma','delta','epsilon','factor_kg_per_kwh')


def constraint_arrays(snapshot):
    ids=snapshot['unit_order']; n=len(ids)
    rows={r['unit_id']:r for r in snapshot['unit_periods']}
    units={u['id']:u for u in snapshot['units']}
    a=[];c=[];names=[];kinds=[]
    for i,uid in enumerate(ids):
        eye=np.eye(n)[i]
        a.extend([-eye,eye]);c.extend([rows[uid]['min_energy_kwh'],-rows[uid]['max_energy_kwh']])
        names.extend([uid+':min',uid+':max']);kinds.extend([0,1])
    plants={r['plant_id']:r for r in snapshot['plant_periods']}
    for p in snapshot['plants']:
        pid=p['id'];mask=np.array([float(units[u]['plant_id']==pid) for u in ids])
        a.extend([-mask,mask]);c.extend([plants[pid]['min_energy_kwh'],-plants[pid]['max_energy_kwh']])
        names.extend([pid+':min',pid+':max']);kinds.extend([2,3])
    a.append(-np.ones(n));c.append(snapshot['scenario']['demand_kwh']);names.append('system:demand');kinds.append(4)
    return np.array(a),np.array(c),names,np.array(kinds)


def signature(snapshot):
    units={u['id']:u for u in snapshot['units']}
    _,_,names,_=constraint_arrays(snapshot)
    topology=dict(encoding_version=ENCODING_VERSION,unit_order=snapshot['unit_order'],
                  units=[(u,units[u]['plant_id'],units[u]['energy_type']) for u in snapshot['unit_order']],constraint_ids=names)
    return hashlib.sha256(json.dumps(topology,sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Scales:
    energy: float
    emission: float
    topology_signature: str
    fitted_scenario_ids: tuple
    encoding_version: str = ENCODING_VERSION

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls,data):
        data=dict(data);data['fitted_scenario_ids']=tuple(data['fitted_scenario_ids'])
        result=cls(**data)
        if result.encoding_version!=ENCODING_VERSION or not all(math.isfinite(v) and v>0 for v in (result.energy,result.emission)):
            raise ValueError('缩放参数或编码版本不兼容')
        return result


def verify_manifest(data,manifest):
    digest=hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(',',':')).encode()).hexdigest()
    if (data['dataset_id'],data['version'],digest)!=(manifest['dataset_id'],manifest['dataset_version'],manifest['dataset_sha256']):
        raise ValueError('数据内容与冻结划分不一致')
    all_ids=[s['scenario_id'] for s in data['scenarios']]
    values=sum(manifest['partitions'].values(),[])
    if len(values)!=len(set(values)) or set(values)!=set(all_ids):
        raise ValueError('划分遗漏或重复场景')
    if not manifest['partitions']['train'] or not manifest['partitions']['validation'] or not manifest['partitions']['test']:
        raise ValueError('训练/验证/测试分区不能为空')


def fit_scales(data,manifest):
    verify_manifest(data,manifest)
    energy=1.;emission=1.;topology=None
    for sid in manifest['partitions']['train']:
        snap=scenario_snapshot(data,sid)
        if capacity_summary(snap)['feasibility']!='feasible':
            raise ValueError('不可行场景不能进入训练集')
        sig=signature(snap)
        if topology is not None and topology!=sig:
            raise ValueError('训练场景拓扑不一致')
        topology=sig;rows={r['unit_id']:r for r in snap['unit_periods']}
        energy=max(energy,max(r['max_energy_kwh'] for r in rows.values()))
        emission=max(emission,sum(unit_emission(u,rows[u['id']]['max_energy_kwh']) for u in snap['units']))
    return Scales(energy,emission,topology,tuple(manifest['partitions']['train']))


def encode(snapshot,scales):
    if signature(snapshot)!=scales.topology_signature:
        raise ValueError('机组顺序、能源类型或约束结构与模型不兼容')
    if capacity_summary(snapshot)['feasibility']!='feasible':
        raise ValueError('容量不可行，拒绝送入神经模型')
    ids=snapshot['unit_order'];n=len(ids);units={u['id']:u for u in snapshot['units']}
    rows={r['unit_id']:r for r in snapshot['unit_periods']}
    lower=np.array([rows[u]['min_energy_kwh'] for u in ids]);upper=np.array([rows[u]['max_energy_kwh'] for u in ids])
    params=np.array([[units[u]['emission'].get(p,0.) for p in PARAMETERS] for u in ids])
    scaled=params*np.array([scales.energy**2/scales.emission,scales.energy/scales.emission,1/scales.emission,
                            1/scales.emission,scales.energy,scales.energy/scales.emission])
    onehot=np.array([[float(units[u]['energy_type']==k) for k in KINDS] for u in ids])
    features=np.column_stack([onehot,lower/scales.energy,upper/scales.energy,scaled,
                              np.full(n,snapshot['scenario']['demand_kwh']/scales.energy)])
    a,c,names,kinds=constraint_arrays(snapshot);m=len(c)
    con=np.column_stack([a,c/scales.energy,np.eye(5)[kinds]])
    # Full nonlinear parameters occur in target token; no coefficient-sum information loss.
    sequence=np.zeros((m+1,con.shape[1]+1+6*n))
    sequence[1:,:con.shape[1]]=con
    sequence[0,:n]=[emission_derivative(units[u],float((lower[i]+upper[i])/2))*scales.energy/scales.emission for i,u in enumerate(ids)]
    sequence[0,n]=sum(unit_emission(units[u],0.) for u in ids)/scales.emission
    sequence[0,con.shape[1]]=1.
    sequence[0,con.shape[1]+1:]=scaled.reshape(-1)
    return dict(variable_features=features,constraint_features=con,sequence=sequence,edge_mask=a!=0,
                a=a,c=c,lower=lower,upper=upper,parameters=params,
                thermal=np.array([units[u]['energy_type']=='thermal' for u in ids]),
                constraint_ids=names,unit_order=ids,scenario_id=snapshot['scenario']['scenario_id'])


def collate(encodings,device='cpu'):
    if not encodings:
        raise ValueError('批次不能为空')
    for item in encodings:
        if item['constraint_ids']!=encodings[0]['constraint_ids'] or item['unit_order']!=encodings[0]['unit_order']:
            raise ValueError('批次机组或约束顺序不同')
    batch={}
    for key in ('variable_features','constraint_features','sequence','edge_mask','a','c','lower','upper','parameters','thermal'):
        array=np.stack([e[key] for e in encodings])
        batch[key]=torch.as_tensor(array,device=device,dtype=torch.bool if key in ('edge_mask','thermal') else torch.float64)
    return batch
