"""Freeze an already-trained validation-converged run; preserve all logs and selected weights."""
from dataclasses import asdict
import json
from pathlib import Path
import torch
from factor.config import ROOT
from factor.models.batching import FrozenSamples
from factor.models.encoder import FrozenBert
from factor.models.network import GraphRetriever,ModelConfig
from factor.models.checkpoint import load_trained,code_hashes
from factor.models.training import tensor_digest
from factor.models.runtime import file_sha

def main():
    torch.set_num_threads(2);torch.manual_seed(20261210)
    run=ROOT/'data/training-runs/factor-model-v1'
    if (run/'manifest.json').exists():raise FileExistsError('已冻结版本不覆盖')
    history=[json.loads(line) for line in (run/'epochs.jsonl').read_text(encoding='utf-8').splitlines() if line]
    chosen=max(history,key=lambda r:(r['validation']['exact_set_accuracy'],r['validation']['micro_f1'],-r['validation_kl']))
    if len(history)<15 or len(history)-chosen['epoch']<10 or not all(r['validation']['exact_set_accuracy']==1 for r in history[-10:]):
        raise ValueError('验证集收敛完成标准未满足，不能冻结')
    checkpoint=run/f'epoch-{chosen["epoch"]:04}.pt'
    corpus=FrozenSamples(ROOT/'data/training/query-samples-v1',ROOT/'contracts')
    versions=dict(manifest_sha256=corpus.manifest_sha256,split_sha256=corpus.split_sha256,dataset_sha256=corpus.dataset_sha256)
    encoder,tokenizer=FrozenBert.from_local(ROOT/'data/models/bert-base-chinese')
    frozen_before=tensor_digest(encoder);model=GraphRetriever(encoder,ModelConfig())
    initial={name:p.detach().clone() for name,p in model.named_parameters() if p.requires_grad}
    metadata=load_trained(checkpoint,model,**versions)
    changes={}
    for name,param in model.named_parameters():
        if param.requires_grad:
            family=name.split('.')[0];changes[family]=changes.get(family,0.)+float((param.detach()-initial[name]).square().sum())
    assert all(value>0 for value in changes.values())
    assert not any(p.requires_grad or p.grad is not None for p in encoder.parameters())
    frozen_after=tensor_digest(encoder);assert frozen_before==frozen_after
    recovery=json.loads((run/'recovery-lock.json').read_text(encoding='utf-8'))
    locks=json.loads((run/'pretraining-lock.json').read_text(encoding='utf-8'))['contracts']
    for name in ('training-recovery-v1.json','training-completion-v1.json'):locks[name]=file_sha(ROOT/'contracts'/name)
    assert all(file_sha(ROOT/'contracts'/name)==value for name,value in locks.items())
    cache_path=next((ROOT/'data/bert-cache').glob('*.pt'));cache_payload=torch.load(cache_path,map_location='cpu',weights_only=True)
    assert cache_payload['identity']['encoder_identity']==encoder.identity
    cache=dict(identity=cache_payload['identity'],sequences=len(cache_payload['sequences']),max_tokens=max(map(len,cache_payload['sequences'])),
        file=cache_path.name,sha256=file_sha(cache_path),bytes=cache_path.stat().st_size,contains_labels=False)
    lengths={};texts={'query':set(s['query_text'] for s in corpus.samples),'path':set(),'context':set()}
    for group in corpus.candidates.values():
        for candidate in group['candidates']:
            texts['path'].add(candidate['features']['path_text']);texts['context'].update(candidate['features']['context_texts'])
    for kind,values in texts.items():
        tokens=tokenizer(sorted(values),padding=False,truncation=False)['input_ids'];limit={'query':192,'path':256,'context':128}[kind]
        maximum=max(map(len,tokens));assert maximum<=limit
        lengths[kind]=dict(unique_texts=len(values),max_tokens=maximum,limit=limit)
    selection=dict(epoch=metadata['epoch'],checkpoint=checkpoint.name,alpha=metadata['alpha'],validation=metadata['validation'],
        validation_kl=chosen['validation_kl'],optimizer_steps=metadata['optimizer_steps'])
    artifact=dict(frozen=True,model_trained=True,model_version='factor-model-v1',checkpoint=checkpoint.name,checkpoint_sha256=file_sha(checkpoint),
        **versions,encoder_identity=encoder.identity,cache=cache,selection=selection,epochs_completed=len(history),
        optimizer_steps_executed=history[-1]['optimizer_steps'],run_config=json.loads((ROOT/'contracts/training-run-v1.json').read_text(encoding='utf-8')),
        run_config_sha256=metadata['run_config_sha256'],contract_locks=locks,model_config=asdict(model.config),device='cuda',gpu='NVIDIA GeForce RTX 3050 Laptop GPU',
        recorded_epoch_seconds=sum(row['seconds'] for row in history),token_lengths=lengths,frozen_encoder_before_sha256=frozen_before,
        frozen_encoder_after_sha256=frozen_after,bert_unchanged=True,parameter_squared_change_by_module=changes,
        parameter_comparison='selected trained backbone versus seeded initialization; frozen official encoder before/after loading selected backbone',
        trainable_parameters=sum(p.numel() for p in model.parameters() if p.requires_grad),frozen_parameters=sum(p.numel() for p in encoder.parameters()),
        source_code_sha256=code_hashes(),trainer_sha256=file_sha(ROOT/'factor/models/training.py'),epochs_log_sha256=file_sha(run/'epochs.jsonl'),
        test_used_for_selection=False,test_evaluated=False,recovery=recovery,
        completion_reason='validation-converged completion before original maximum cap; training-completion-v1 contract',
        discarded_partial_epoch_not_counted=True)
    (run/'manifest.json').write_text(json.dumps(artifact,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(frozen=True,epochs=len(history),selected=selection,recorded_optimizer_steps=artifact['optimizer_steps_executed'])))

if __name__=='__main__':main()
