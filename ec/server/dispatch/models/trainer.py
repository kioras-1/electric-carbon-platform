"""Alternating training with frozen train/validation separation and experiment logs."""
import copy
from dataclasses import dataclass,asdict
import hashlib
import json
import math
from pathlib import Path
import random
import time
import torch

from dispatch.knowledge.store import scenario_snapshot
from dispatch.core.problem import evaluate,ENERGY_TOLERANCE
from .encoding import fit_scales,encode,collate
from .networks import ModelConfig,DispatchGAT,ConstraintLSTM
from .losses import primal_loss,dual_loss,physical_values
from .checkpoint import save_checkpoint


@dataclass(frozen=True)
class TrainingConfig:
    seed: int = 20261208
    rounds: int = 100
    primal_epochs: int = 2
    dual_epochs: int = 2
    batch_size: int = 16
    learning_rate: float = .001
    initial_rho: float = .5
    rho_multiplier: float = 2.
    rho_max: float = 1000.
    improvement_ratio: float = .5
    gradient_clip: float = 5.
    device: str = 'cpu'
    use_lstm: bool = True

    def __post_init__(self):
        for k in ('rounds','primal_epochs','dual_epochs','batch_size'):
            if type(getattr(self,k)) is not int or getattr(self,k)<=0:raise ValueError(k+' 必须是正整数')
        for k in ('learning_rate','initial_rho','rho_multiplier','rho_max','improvement_ratio','gradient_clip'):
            if not math.isfinite(getattr(self,k)) or getattr(self,k)<=0:raise ValueError(k+' 必须是有限正数')
        if not 0<self.improvement_ratio<1 or self.rho_multiplier<=1 or self.rho_max<self.initial_rho:
            raise ValueError('惩罚更新参数无效')
        if type(self.seed) is not int or not 0<=self.seed<2**32:raise ValueError('seed 无效')
        if self.device!='cpu' and self.device!='cuda':raise ValueError('device 只支持 cpu/cuda')
        if type(self.use_lstm) is not bool:raise ValueError('use_lstm 必须为布尔值')


def checked_step(loss,optimizer,parameters,clip):
    if not bool(torch.isfinite(loss)):raise FloatingPointError('损失出现非有限值')
    loss.backward()
    norm=torch.nn.utils.clip_grad_norm_(list(parameters),clip,error_if_nonfinite=True)
    optimizer.step()
    return float(loss.detach()),float(norm)


def primal_step(gat,lstm,batch,optimizer,rho,scales,first_round=False,clip=5.):
    gat.train();lstm.eval();optimizer.zero_grad(set_to_none=True)
    with torch.no_grad():
        dual=torch.zeros_like(batch['c']) if first_round else lstm(batch['sequence'])
    loss=primal_loss(gat(batch),batch,dual,rho,scales)
    return checked_step(loss,optimizer,gat.parameters(),clip)


def dual_step(gat,lstm,old_lstm,batch,optimizer,rho,scales,first_round=False,clip=5.):
    gat.eval();lstm.train();optimizer.zero_grad(set_to_none=True)
    with torch.no_grad():
        energy=gat(batch)
        old=torch.zeros_like(batch['c']) if first_round else old_lstm(batch['sequence'])
    loss=dual_loss(lstm(batch['sequence']),old,energy,batch,rho,scales)
    return checked_step(loss,optimizer,lstm.parameters(),clip)


def validation_metrics(gat,snapshots,encodings,device):
    gat.eval();plans=[]
    with torch.no_grad():
        predictions=gat(collate(encodings,device)).cpu().tolist()
        for snapshot,prediction in zip(snapshots,predictions):
            plans.append(evaluate(snapshot,dict(zip(snapshot['unit_order'],prediction)),'model_raw'))
    return dict(count=len(plans),feasible_rate=sum(p['feasible'] for p in plans)/len(plans),
                max_violation_kwh=max(p['max_violation_kwh'] for p in plans),
                mean_emission_kg_co2e=sum(p['total_emission_kg_co2e'] for p in plans)/len(plans))


def train(data,manifest,protocol,output_dir,config=None,model_config=None,progress_callback=None):
    """Never reads test encodings or uses reference solutions as training labels."""
    config=config or TrainingConfig();model_config=model_config or ModelConfig()
    output=Path(output_dir)
    if output.exists() and any(output.iterdir()):raise ValueError('训练目录必须为空，避免覆盖已有实验')
    output.mkdir(parents=True,exist_ok=True)
    if config.device=='cuda' and not torch.cuda.is_available():raise ValueError('CUDA 不可用')
    torch.manual_seed(config.seed);random.seed(config.seed)
    if torch.cuda.is_available():torch.cuda.manual_seed_all(config.seed)
    scales=fit_scales(data,manifest)
    train_snapshots=[scenario_snapshot(data,s) for s in manifest['partitions']['train']]
    valid_snapshots=[scenario_snapshot(data,s) for s in manifest['partitions']['validation']]
    training=[encode(s,scales) for s in train_snapshots]
    validation=[encode(s,scales) for s in valid_snapshots]
    if (model_config.n_units,model_config.n_constraints)!=(len(training[0]['unit_order']),len(training[0]['constraint_ids'])):
        raise ValueError('网络尺寸与编码不兼容')
    gat=DispatchGAT(model_config).to(config.device);lstm=ConstraintLSTM(model_config).to(config.device)
    primal_opt=torch.optim.Adam(gat.parameters(),lr=config.learning_rate)
    dual_opt=torch.optim.Adam(lstm.parameters(),lr=config.learning_rate)
    protocol_digest=hashlib.sha256(json.dumps(protocol,sort_keys=True).encode()).hexdigest()
    metadata=dict(training_config=asdict(config),split_id=manifest['split_id'],dataset_sha256=manifest['dataset_sha256'],
                  protocol_id=protocol['protocol_id'],protocol_sha256=protocol_digest,torch_version=str(torch.__version__),
                  test_set_used_for_selection=False)
    (output/'experiment.json').write_text(json.dumps(dict(metadata=metadata,scales=scales.to_dict(),model_config=asdict(model_config)),ensure_ascii=False,indent=2),encoding='utf-8')
    rng=random.Random(config.seed);rho=config.initial_rho;previous_violation=None;best_score=None
    train_batch=collate(training,config.device);started=time.perf_counter()
    for outer in range(config.rounds):
        old_lstm=copy.deepcopy(lstm).eval()
        for p in old_lstm.parameters():p.requires_grad_(False)
        losses_p=[];losses_d=[]
        def batches():
            indices=list(range(len(training)));rng.shuffle(indices)
            for start in range(0,len(indices),config.batch_size):
                yield collate([training[i] for i in indices[start:start+config.batch_size]],config.device)
        for _ in range(config.primal_epochs):
            for batch in batches():losses_p.append(primal_step(gat,lstm,batch,primal_opt,rho,scales,outer==0 or not config.use_lstm,config.gradient_clip)[0])
        if config.use_lstm:
            for _ in range(config.dual_epochs):
                for batch in batches():losses_d.append(dual_step(gat,lstm,old_lstm,batch,dual_opt,rho,scales,outer==0,config.gradient_clip)[0])
        with torch.no_grad():
            train_violation=float(physical_values(gat(train_batch),train_batch)[1].clamp_min(0).max()/scales.energy)
        metrics=validation_metrics(gat,valid_snapshots,validation,config.device)
        score=(-metrics['feasible_rate'],max(0.,metrics['max_violation_kwh']-ENERGY_TOLERANCE),metrics['mean_emission_kg_co2e'])
        record=dict(round=outer+1,rho=rho,primal_loss=sum(losses_p)/len(losses_p),dual_loss=sum(losses_d)/len(losses_d) if losses_d else None,
                    train_max_normalized_violation=train_violation,validation=metrics,elapsed_seconds=time.perf_counter()-started)
        with (output/'history.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(record,allow_nan=False)+'\n')
        if progress_callback is not None:progress_callback(record)
        if best_score is None or score<best_score:
            best_score=score
            save_checkpoint(output/'best.pt',gat,lstm,scales,dict(metadata,selected_round=outer+1,validation=metrics,quality_accepted=False),trained=True)
        if previous_violation is not None and train_violation>config.improvement_ratio*previous_violation:
            rho=min(config.rho_multiplier*rho,config.rho_max)
        previous_violation=train_violation
        if outer==0 or (outer+1)%10==0 or outer+1==config.rounds:
            print(json.dumps(record,ensure_ascii=False),flush=True)
    save_checkpoint(output/'last.pt',gat,lstm,scales,dict(metadata,completed_rounds=config.rounds,quality_accepted=False),trained=True)
    return dict(status='training_completed_not_yet_accepted',best_checkpoint=str(output/'best.pt'),rounds=config.rounds)
