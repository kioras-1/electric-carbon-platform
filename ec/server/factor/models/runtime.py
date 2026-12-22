"""Label-free trained retrieval. Only neural scores and validation-frozen alpha select entities."""
import hashlib
import json
from pathlib import Path
import threading
import torch
from .encoder import FrozenBert
from .network import GraphRetriever,ModelConfig
from .batching import BatchCollator,feature_row
from .checkpoint import load_trained
from .cache import attach_cache
from factor.retrieval.queries import render_query
from factor.retrieval.candidates import build_candidates
from factor.knowledge.generator import digest

def file_sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(4*1024*1024),b''):h.update(block)
    return h.hexdigest()

class RetrievalEngine:
    def __init__(self,data_dir,device='cpu'):
        torch.set_num_threads(2)
        self.data_dir=Path(data_dir);self.device=torch.device(device);self.lock=threading.Lock()
        run=self.data_dir/'training-runs/factor-model-v1';artifact=json.loads((run/'manifest.json').read_text(encoding='utf-8'))
        if not artifact.get('frozen') or artifact.get('model_trained') is not True:raise ValueError('正式训练版本尚未冻结')
        checkpoint=run/artifact['checkpoint']
        if checkpoint.parent!=run or file_sha(checkpoint)!=artifact['checkpoint_sha256']:raise ValueError('正式权重文件摘要不一致')
        sample_dir=self.data_dir/'training/query-samples-v1'
        manifest_path=sample_dir/'manifest.json';manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
        versions=dict(manifest_sha256=file_sha(manifest_path),split_sha256=file_sha(sample_dir/'split-manifest.json'),dataset_sha256=manifest['dataset_sha256'])
        encoder,tokenizer=FrozenBert.from_local(self.data_dir/'models/bert-base-chinese')
        payload=torch.load(checkpoint,map_location='cpu',weights_only=True)
        self.model=GraphRetriever(encoder,ModelConfig(**payload['metadata']['config']))
        self.metadata=load_trained(checkpoint,self.model,**versions);self.model.to(self.device);self.model.eval()
        self.artifact=artifact;self.collator=BatchCollator(tokenizer);self.dataset_sha256=versions['dataset_sha256']
        cache_path=self.data_dir/'bert-cache'/artifact['cache']['file']
        if cache_path.parent!=self.data_dir/'bert-cache' or file_sha(cache_path)!=artifact['cache']['sha256']:raise ValueError('BERT缓存摘要不一致')
        attach_cache(encoder,cache_path,self.device)

    def retrieve(self,data,query):
        if digest(data)!=self.dataset_sha256:raise ValueError('当前图谱版本不适用于已训练权重')
        rendered=render_query(data,query);candidate_set=build_candidates(data,rendered['query'])
        row=(feature_row(rendered,candidate_set),None,{})
        with self.lock,torch.inference_mode():
            batch=self.collator([row]);output=self.model(batch['inputs'].to(self.device))
        probabilities=output['probabilities'][0].cpu().tolist();logits=output['logits'][0].cpu().tolist()
        maximum=max(probabilities);alpha=self.metadata['alpha']
        scores=[dict(entity_id=c['entity_id'],entity_name=c['entity_name'],probability=p,logit=s,selected=p>=alpha*maximum)
                for c,p,s in zip(candidate_set['candidates'],probabilities,logits)]
        return dict(query=rendered['query'],query_text=rendered['query_text'],candidate_set=candidate_set,
            scores=scores,selected_entity_ids=sorted(row['entity_id'] for row in scores if row['selected']),
            model_trained=True,optimizer_steps=self.metadata['optimizer_steps'],model_version='factor-model-v1',
            checkpoint_sha256=self.artifact['checkpoint_sha256'],dataset_sha256=self.dataset_sha256,
            decoder=dict(type='relative_softmax_threshold',alpha=alpha,selection_source='validation only'),
            annotation_used=False,factor_computed=False)
