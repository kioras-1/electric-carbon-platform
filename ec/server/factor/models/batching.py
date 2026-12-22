"""Whitelist-only model inputs; supervision stays outside forward()."""
from dataclasses import dataclass,fields,replace
import hashlib
import json
from pathlib import Path
import torch
from factor.retrieval.samples import SampleRepository

KINDS={'region':0,'plant':1,'unit':2,'energy':3}

@dataclass(frozen=True)
class ModelInputs:
    query_ids:torch.Tensor
    query_mask:torch.Tensor
    path_ids:torch.Tensor
    path_mask:torch.Tensor
    context_ids:torch.Tensor
    context_mask:torch.Tensor
    candidate_mask:torch.Tensor
    kind_ids:torch.Tensor
    hops:torch.Tensor

    def to(self,device):return replace(self,**{f.name:getattr(self,f.name).to(device) for f in fields(self)})

def feature_row(sample,candidate_set):
    """Copy only stage-3 feature whitelist. IDs kept separately solely for output alignment."""
    return dict(query_text=sample['query_text'],candidates=[dict(c['features']) for c in candidate_set['candidates']])

class FrozenSamples:
    def __init__(self,directory,contract_dir):
        self.directory=Path(directory);bundle=SampleRepository(directory).load();self.manifest=bundle['manifest']
        contract=Path(contract_dir)/'training-v1.json'
        if hashlib.sha256(contract.read_bytes()).hexdigest()!=self.manifest['training_contract_sha256']:
            raise ValueError('训练契约与冻结样本不匹配')
        self.manifest_sha256=hashlib.sha256((self.directory/'manifest.json').read_bytes()).hexdigest()
        self.split_sha256=self.manifest['files']['split-manifest.json'];self.dataset_sha256=self.manifest['dataset_sha256']
        self.samples=bundle['samples'];self.candidates={c['candidate_set_id']:c for c in bundle['candidate_sets']}
        self.labels={r['query_group_id']:r for r in bundle['labels']}
        self.partitions=bundle['split']['partitions']

    def rows(self,split,limit=None,*,supervised=False):
        if split not in self.partitions:raise ValueError('未知冻结分区')
        selected=[s for s in self.samples if s['split']==split]
        if limit is not None:
            if type(limit)!=int or limit<1:raise ValueError('limit 必须为正整数')
            selected=selected[:limit]
        for sample in selected:
            candidate=self.candidates[sample['candidate_set_id']]
            metadata=dict(sample_id=sample['sample_id'],candidate_ids=[c['entity_id'] for c in candidate['candidates']])
            target=None
            if supervised:
                label=self.labels[sample['query_group_id']]
                if label['split']!=split or sample['sample_id'] not in self.partitions[split]['sample_ids']:
                    raise ValueError('监督划分不一致')
                target=[label['target_distribution'][eid] for eid in metadata['candidate_ids']]
            yield feature_row(sample,candidate),target,metadata

class BatchCollator:
    def __init__(self,tokenizer,query_length=192,path_length=256,context_length=128,max_contexts=16):
        self.tokenizer=tokenizer;self.query_length=query_length;self.path_length=path_length
        self.context_length=context_length;self.max_contexts=max_contexts;self._tokens_cache={}
        if any(type(x)!=int or x<2 for x in (query_length,path_length,context_length,max_contexts)):
            raise ValueError('长度配置无效')
        if tokenizer.pad_token_id is None:raise ValueError('分词器必须有 PAD token')

    def tokens(self,texts,limit):
        if any(not isinstance(t,str) or not t.strip() for t in texts):raise ValueError('模型输入文本不能为空')
        missing=sorted(set(texts)-self._tokens_cache.keys())
        if missing:
            values=self.tokenizer(missing,add_special_tokens=True,padding=False,truncation=False)['input_ids']
            self._tokens_cache.update(zip(missing,values))
        encoded=[self._tokens_cache[text] for text in texts]
        if any(len(row)>limit for row in encoded):raise ValueError('文本超过配置长度，拒绝静默截断；请提高长度或建立新特征版本')
        length=max(map(len,encoded));ids=torch.full((len(texts),length),self.tokenizer.pad_token_id,dtype=torch.long)
        mask=torch.zeros_like(ids,dtype=torch.bool)
        for index,row in enumerate(encoded):ids[index,:len(row)]=torch.tensor(row);mask[index,:len(row)]=True
        return ids,mask

    def __call__(self,rows):
        if not rows:raise ValueError('批次不能为空')
        features,targets,metadata=zip(*rows);b=len(rows);c=max(len(row['candidates']) for row in features)
        if c<1 or any(not row['candidates'] for row in features):raise ValueError('查询必须有候选')
        for row in features:
            if set(row)!={'query_text','candidates'}:raise ValueError('输入混入白名单之外字段')
            for candidate in row['candidates']:
                if set(candidate)!={'path_text','context_texts','candidate_kind','path_hops'}:raise ValueError('候选混入标签或元数据')
                if candidate['candidate_kind'] not in KINDS or type(candidate['path_hops'])!=int or not 1<=candidate['path_hops']<=16:
                    raise ValueError('候选类型或跳数无效')
                if not isinstance(candidate['context_texts'],list) or len(candidate['context_texts'])>self.max_contexts:raise ValueError('邻域数量超出范围')
        qids,qmask=self.tokens([row['query_text'] for row in features],self.query_length)
        flat=[candidate for row in features for candidate in row['candidates']]
        pids,pmask=self.tokens([x['path_text'] for x in flat],self.path_length)
        context_texts=[text for x in flat for text in x['context_texts']]
        tids,tmask=self.tokens(context_texts,self.context_length) if context_texts else (torch.zeros((0,1),dtype=torch.long),torch.zeros((0,1),dtype=torch.bool))
        r=max(1,max(len(x['context_texts']) for x in flat));pad=self.tokenizer.pad_token_id
        paths=torch.full((b,c,pids.shape[-1]),pad,dtype=torch.long);paths_mask=torch.zeros_like(paths,dtype=torch.bool)
        contexts=torch.full((b,c,r,tids.shape[-1]),pad,dtype=torch.long);contexts_mask=torch.zeros_like(contexts,dtype=torch.bool)
        cmask=torch.zeros((b,c),dtype=torch.bool);kinds=torch.zeros((b,c),dtype=torch.long);hops=torch.zeros((b,c))
        pi=ti=0
        for bi,row in enumerate(features):
            for ci,candidate in enumerate(row['candidates']):
                paths[bi,ci]=pids[pi];paths_mask[bi,ci]=pmask[pi];pi+=1;cmask[bi,ci]=True
                kinds[bi,ci]=KINDS[candidate['candidate_kind']];hops[bi,ci]=candidate['path_hops']/16.
                for ri,_ in enumerate(candidate['context_texts']):contexts[bi,ci,ri]=tids[ti];contexts_mask[bi,ci,ri]=tmask[ti];ti+=1
        inputs=ModelInputs(qids,qmask,paths,paths_mask,contexts,contexts_mask,cmask,kinds,hops)
        target=None
        if any(t is not None for t in targets):
            if any(t is None for t in targets):raise ValueError('批次监督状态必须一致')
            target=torch.zeros((b,c))
            for bi,values in enumerate(targets):
                if len(values)!=len(features[bi]['candidates']):raise ValueError('监督与候选数量不同')
                target[bi,:len(values)]=torch.tensor(values)
        return dict(inputs=inputs,targets=target,metadata=list(metadata))
