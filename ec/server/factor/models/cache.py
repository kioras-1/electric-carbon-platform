"""Content-addressed cache of frozen BERT token outputs. Never stores labels."""
import hashlib
import json
from pathlib import Path
import torch

POLICY='bert-eval-float32-unpadded-v1'

def populate_cache(encoder,tokenizer,corpus,directory,device):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    texts=set()
    for sample in corpus.samples:texts.add(sample['query_text'])
    for candidate_set in corpus.candidates.values():
        for candidate in candidate_set['candidates']:
            f=candidate['features'];texts.add(f['path_text']);texts.update(f['context_texts'])
    tokens=tokenizer(sorted(texts),add_special_tokens=True,truncation=False,padding=False)['input_ids']
    sequences=sorted({tuple(row) for row in tokens})
    if max(map(len,sequences))>encoder.bert.config.max_position_embeddings:raise ValueError('BERT位置长度不足')
    identity=dict(policy=POLICY,encoder_identity=encoder.identity,sequences_sha256=hashlib.sha256(json.dumps(sequences).encode()).hexdigest())
    key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest();path=directory/(key+'.pt')
    if path.exists():
        payload=torch.load(path,map_location='cpu',weights_only=True)
        if payload['identity']!=identity:raise ValueError('BERT缓存身份不一致')
    else:
        encoder.to(device);encoder.eval();values=[]
        for start in range(0,len(sequences),8):
            group=sequences[start:start+8];width=max(map(len,group))
            ids=torch.full((len(group),width),tokenizer.pad_token_id,dtype=torch.long,device=device);mask=torch.zeros_like(ids,dtype=torch.bool)
            for i,row in enumerate(group):ids[i,:len(row)]=torch.tensor(row,device=device);mask[i,:len(row)]=True
            result=encoder(ids,mask)
            values.extend(result[i,:len(row)].cpu().contiguous() for i,row in enumerate(group))
            if start%128==0:print('BERT_CACHE',min(start+8,len(sequences)),'/',len(sequences),flush=True)
        payload=dict(identity=identity,sequences=[list(row) for row in sequences],values=values)
        temporary=path.with_suffix('.partial');torch.save(payload,temporary);temporary.replace(path)
    if len(payload['sequences'])!=len(payload['values']):raise ValueError('缓存条数错误')
    for row,value in zip(payload['sequences'],payload['values']):
        if value.shape!=(len(row),encoder.hidden_size) or value.dtype!=torch.float32 or not torch.isfinite(value).all():raise ValueError('BERT缓存张量错误')
    encoder._token_cache={tuple(row):value.to(device) for row,value in zip(payload['sequences'],payload['values'])}
    return dict(identity=identity,sequences=len(sequences),max_tokens=max(map(len,sequences)),file=path.name,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),bytes=path.stat().st_size,contains_labels=False)

def attach_cache(encoder,path,device):
    payload=torch.load(path,map_location='cpu',weights_only=True)
    if payload['identity']['encoder_identity']!=encoder.identity or payload['identity']['policy']!=POLICY:raise ValueError('缓存与BERT资源不匹配')
    encoder._token_cache={tuple(row):value.to(device) for row,value in zip(payload['sequences'],payload['values'])}
