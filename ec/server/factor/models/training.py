"""Actual optimizer training on frozen train split; checkpoint/decoder selection on validation only."""
from dataclasses import asdict
import hashlib
import json
import random
import time
from pathlib import Path
import numpy as np
import torch
from .encoder import FrozenBert
from .batching import FrozenSamples,BatchCollator
from .network import GraphRetriever,ModelConfig,retrieval_kl
from .cache import populate_cache
from .checkpoint import save_trained,load_trained,code_hashes
from .runtime import file_sha
from factor.config import ROOT

def tensor_digest(model):
    h=hashlib.sha256()
    for key,value in model.state_dict().items():h.update(key.encode());h.update(value.detach().cpu().contiguous().numpy().tobytes())
    return h.hexdigest()

def metrics(probabilities,targets,alpha):
    predicted=probabilities>=alpha*probabilities.max(-1,keepdim=True).values;truth=targets>0
    tp=int((predicted&truth).sum());fp=int((predicted&~truth).sum());fn=int((~predicted&truth).sum())
    return dict(exact_set_accuracy=float((predicted==truth).all(-1).float().mean()),micro_f1=2*tp/max(1,2*tp+fp+fn),
        precision=tp/max(1,tp+fp),recall=tp/max(1,tp+fn),tp=tp,fp=fp,fn=fn,samples=len(targets))

@torch.inference_mode()
def evaluate(model,collator,rows,device,batch_size):
    model.eval();probabilities=[];targets=[];total=0.
    for i in range(0,len(rows),batch_size):
        batch=collator(rows[i:i+batch_size]);x=batch['inputs'].to(device);y=batch['targets'].to(device)
        output=model(x);total+=float(retrieval_kl(output['logits'],y,x.candidate_mask))*len(y)
        probabilities.append(output['probabilities'].cpu());targets.append(y.cpu())
    return torch.cat(probabilities),torch.cat(targets),total/len(rows)

def train(resume=False):
    config_path=ROOT/'contracts/training-run-v1.json';cfg=json.loads(config_path.read_text(encoding='utf-8'));config_sha=file_sha(config_path)
    run=ROOT/'data/training-runs/factor-model-v1'
    if run.exists() and (not resume or (run/'manifest.json').exists()):raise FileExistsError('训练版本已存在或已冻结，不覆盖')
    if resume and not run.exists():raise FileNotFoundError('没有可恢复的训练记录')
    run.mkdir(parents=True,exist_ok=resume)
    locked={name:file_sha(ROOT/'contracts'/name) for name in ('training-run-v1.json','retrieval-acceptance-v1.json')}
    if not resume:
        (run/'pretraining-lock.json').write_text(json.dumps(dict(contracts=locked,source_code=code_hashes(),trainer_sha256=file_sha(Path(__file__)),test_evaluated=False),indent=2),encoding='utf-8')
    else:
        previous=json.loads((run/'pretraining-lock.json').read_text(encoding='utf-8'))
        if previous['contracts']!=locked or previous['source_code']!=code_hashes():raise ValueError('原始训练锁与当前数据/代码不匹配')
        locked['training-recovery-v1.json']=file_sha(ROOT/'contracts/training-recovery-v1.json')
        config_sha=locked['training-recovery-v1.json']
        cfg['alpha_tie_break']='smallest among equal validation exact-set and F1'
    random.seed(cfg['seed']);np.random.seed(cfg['seed']);torch.manual_seed(cfg['seed']);torch.cuda.manual_seed_all(cfg['seed'])
    torch.set_num_threads(2);torch.backends.cudnn.benchmark=False;torch.backends.cudnn.deterministic=True
    device=torch.device('cuda' if torch.cuda.is_available() else 'cpu');start=time.monotonic()
    print('DEVICE',device,torch.cuda.get_device_name(0) if device.type=='cuda' else '',flush=True)
    corpus=FrozenSamples(ROOT/'data/training/query-samples-v1',ROOT/'contracts')
    encoder,tokenizer=FrozenBert.from_local(ROOT/'data/models/bert-base-chinese');encoder.to(device)
    collator=BatchCollator(tokenizer);lengths={}
    texts={'query':set(s['query_text'] for s in corpus.samples),'path':set(),'context':set()}
    for group in corpus.candidates.values():
        for candidate in group['candidates']:
            texts['path'].add(candidate['features']['path_text']);texts['context'].update(candidate['features']['context_texts'])
    for kind,values in texts.items():
        values=sorted(values);encoded=tokenizer(values,add_special_tokens=True,truncation=False,padding=False)['input_ids']
        limit={'query':collator.query_length,'path':collator.path_length,'context':collator.context_length}[kind]
        maximum=max(map(len,encoded));assert maximum<=limit,(kind,maximum,limit)
        lengths[kind]=dict(unique_texts=len(values),max_tokens=maximum,limit=limit)
    print('OFFICIAL_TOKEN_LENGTHS',json.dumps(lengths),flush=True)
    cache=populate_cache(encoder,tokenizer,corpus,ROOT/'data/bert-cache',device)
    frozen_before=tensor_digest(encoder)
    model=GraphRetriever(encoder,ModelConfig(dropout=cfg['dropout'])).to(device)
    initial={name:param.detach().cpu().clone() for name,param in model.named_parameters() if param.requires_grad}
    optimizer=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=cfg['learning_rate'],weight_decay=cfg['weight_decay'])
    train_rows=list(corpus.rows('train',supervised=True));validation_rows=list(corpus.rows('validation',supervised=True))
    versions=dict(manifest_sha256=corpus.manifest_sha256,split_sha256=corpus.split_sha256,dataset_sha256=corpus.dataset_sha256)
    best_key=(-1.,-1.,float('-inf'));best=None;perfect=0;history=[];recovery=None
    if resume:
        history=[json.loads(line) for line in (run/'epochs.jsonl').read_text(encoding='utf-8').splitlines() if line]
        chosen=max(history,key=lambda r:(r['validation']['exact_set_accuracy'],r['validation']['micro_f1'],-r['validation_kl']))
        checkpoint=run/f'epoch-{chosen["epoch"]:04}.pt'
        metadata=load_trained(checkpoint,model,**versions)
        p,y,val_loss=evaluate(model,collator,validation_rows,device,cfg['batch_size'])
        choices=[(metrics(p,y,a),a) for a in cfg['alpha_grid']]
        val,alpha=max(choices,key=lambda row:(row[0]['exact_set_accuracy'],row[0]['micro_f1'],-row[1]))
        name=f'recovery-calibrated-{chosen["epoch"]:04}.pt'
        save_trained(run/name,model,**versions,alpha=alpha,epoch=chosen['epoch'],validation=val,run_config_sha256=config_sha)
        best=dict(epoch=chosen['epoch'],checkpoint=name,alpha=alpha,validation=val,validation_kl=val_loss,optimizer_steps=model.training_steps)
        best_key=(val['exact_set_accuracy'],val['micro_f1'],-val_loss)
        model.training_steps=history[-1]['optimizer_steps']
        recovery=dict(restored_checkpoint=checkpoint.name,previous_completed_epoch=history[-1]['epoch'],
            restored_weight_optimizer_steps=metadata['optimizer_steps'],previous_executed_steps=model.training_steps,
            optimizer_reinitialized=True,calibration_contract_sha256=config_sha,trainer_sha256=file_sha(Path(__file__)))
        with (run/'recovery-lock.json').open('x',encoding='utf-8') as stream:json.dump(recovery,stream,indent=2)
        print('RECOVERY',json.dumps(dict(**recovery,validation_alpha=alpha)),flush=True)
    with (run/'epochs.jsonl').open('a' if resume else 'x',encoding='utf-8') as log:
        for epoch in range((history[-1]['epoch']+1) if history else 1,cfg['epochs']+1):
            epoch_start=time.monotonic();order=list(train_rows);random.shuffle(order);model.train();loss_sum=0.;max_grad=0.
            for i in range(0,len(order),cfg['batch_size']):
                batch=collator(order[i:i+cfg['batch_size']]);x=batch['inputs'].to(device);y=batch['targets'].to(device)
                optimizer.zero_grad(set_to_none=True);output=model(x);loss=retrieval_kl(output['logits'],y,x.candidate_mask)
                if not torch.isfinite(loss):raise FloatingPointError('训练损失非有限')
                loss.backward();norm=torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad],cfg['gradient_clip'],error_if_nonfinite=True)
                optimizer.step();model.training_steps+=1;loss_sum+=float(loss.detach())*len(y);max_grad=max(max_grad,float(norm))
            p,y,val_loss=evaluate(model,collator,validation_rows,device,cfg['batch_size'])
            choices=[(metrics(p,y,alpha),alpha) for alpha in cfg['alpha_grid']]
            val,alpha=max(choices,key=lambda row:(row[0]['exact_set_accuracy'],row[0]['micro_f1'],-row[1] if resume else -abs(row[1]-.5)))
            key=(val['exact_set_accuracy'],val['micro_f1'],-val_loss)
            if key>best_key:
                checkpoint=f'epoch-{epoch:04}.pt';save_trained(run/checkpoint,model,**versions,alpha=alpha,epoch=epoch,validation=val,run_config_sha256=config_sha)
                best_key=key;best=dict(epoch=epoch,checkpoint=checkpoint,alpha=alpha,validation=val,validation_kl=val_loss,optimizer_steps=model.training_steps)
            train_exact=None
            if val['exact_set_accuracy']==1 and epoch>=15:
                tp,ty,_=evaluate(model,collator,train_rows,device,cfg['batch_size']);train_exact=metrics(tp,ty,alpha)['exact_set_accuracy']
            perfect=perfect+1 if train_exact==1 else 0
            row=dict(epoch=epoch,optimizer_steps=model.training_steps,train_kl=loss_sum/len(train_rows),validation_kl=val_loss,validation=val,
                alpha=alpha,train_exact=train_exact,max_gradient_norm=max_grad,seconds=time.monotonic()-epoch_start,best_epoch=best['epoch'])
            history.append(row);log.write(json.dumps(row)+'\n');log.flush();print('EPOCH',json.dumps(row),flush=True)
            if perfect>=3:break
    if any(p.grad is not None or p.requires_grad for p in encoder.parameters()):raise AssertionError('BERT冻结失败')
    frozen_after=tensor_digest(encoder)
    if frozen_before!=frozen_after:raise AssertionError('BERT参数发生变化')
    changes={}
    for name,param in model.named_parameters():
        if param.requires_grad:
            delta=float((param.detach().cpu()-initial[name]).square().sum());family=name.split('.')[0];changes[family]=changes.get(family,0.)+delta
    if not all(delta>0 for delta in changes.values()):raise AssertionError('存在未更新的可训练模块')
    for name,expected in locked.items():assert file_sha(ROOT/'contracts'/name)==expected
    artifact=dict(frozen=True,model_trained=True,model_version='factor-model-v1',checkpoint=best['checkpoint'],checkpoint_sha256=file_sha(run/best['checkpoint']),
        **versions,encoder_identity=encoder.identity,cache=cache,selection=best,epochs_completed=len(history),optimizer_steps_executed=model.training_steps,
        run_config=cfg,run_config_sha256=config_sha,contract_locks=locked,model_config=asdict(model.config),device=str(device),
        gpu=torch.cuda.get_device_name(0) if device.type=='cuda' else None,seconds=time.monotonic()-start,token_lengths=lengths,
        frozen_encoder_before_sha256=frozen_before,frozen_encoder_after_sha256=frozen_after,bert_unchanged=True,
        parameter_squared_change_by_module=changes,trainable_parameters=sum(p.numel() for p in model.parameters() if p.requires_grad),
        frozen_parameters=sum(p.numel() for p in encoder.parameters()),source_code_sha256=code_hashes(),trainer_sha256=file_sha(Path(__file__)),
        epochs_log_sha256=file_sha(run/'epochs.jsonl'),test_used_for_selection=False,test_evaluated=False,recovery=recovery)
    (run/'manifest.json').write_text(json.dumps(artifact,ensure_ascii=False,indent=2),encoding='utf-8')
    print('TRAINING_COMPLETE',json.dumps(best),flush=True)
    return artifact
