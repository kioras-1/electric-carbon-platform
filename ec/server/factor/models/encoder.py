"""Frozen real BERT encoder. Local assets only; no automatic downloads or fallback."""
import hashlib
import json
import os
from pathlib import Path
import torch
from torch import nn

def bert_classes():
    os.environ.setdefault('USE_TF','0')
    os.environ.setdefault('HF_HOME',str(Path(__file__).resolve().parents[2]/'runtime/huggingface'))
    from transformers import BertModel,BertConfig,BertTokenizer
    return BertModel,BertConfig,BertTokenizer

def assets_identity(directory):
    directory=Path(directory)
    if not directory.is_dir():raise FileNotFoundError('本地预训练 BERT 目录不存在；4.1 不自动下载或训练')
    names=[p for p in directory.rglob('*') if p.is_file()]
    if not (directory/'config.json').is_file() or not (directory/'vocab.txt').is_file():
        raise ValueError('BERT 目录需要 config.json 与 vocab.txt')
    if not any(p.name in ('model.safetensors','pytorch_model.bin') or p.name.endswith('.index.json') for p in names):
        raise ValueError('BERT 目录缺少预训练权重；禁止用随机初始化替代')
    hashes={str(p.relative_to(directory)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(names)}
    return hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()

class FrozenBert(nn.Module):
    def __init__(self,bert,identity,*,pretrained):
        super().__init__();self.bert=bert;self.identity=identity;self.pretrained=bool(pretrained)
        self.hidden_size=bert.config.hidden_size
        self.bert.requires_grad_(False);self.bert.eval();self._token_cache={}

    @classmethod
    def from_local(cls,directory):
        # Import lazily: graph/data inspection and Flask must not require Torch/Transformers startup.
        identity=assets_identity(directory)
        BertModel,_,BertTokenizer=bert_classes()
        bert,info=BertModel.from_pretrained(str(directory),local_files_only=True,output_loading_info=True)
        if info.get('missing_keys') or info.get('mismatched_keys') or info.get('error_msgs'):
            raise ValueError('本地 BERT 权重不完整，禁止随机补齐参数')
        if bert.config.model_type!='bert' or bert.config.hidden_size!=768 or bert.config.num_hidden_layers!=12:
            raise ValueError('生产编码器要求 BERT-base 768 维、12 层')
        tokenizer=BertTokenizer.from_pretrained(str(directory),local_files_only=True)
        if len(tokenizer)!=bert.config.vocab_size:raise ValueError('BERT 词表与权重不匹配')
        return cls(bert,identity,pretrained=True),tokenizer

    def train(self,mode=True):
        super().train(mode);self.bert.eval();return self

    def forward(self,ids,mask):
        shape=ids.shape
        if shape!=mask.shape or ids.dtype!=torch.long or mask.dtype!=torch.bool:
            raise ValueError('BERT ids/mask 维度或类型错误')
        flat_ids=ids.reshape(-1,shape[-1]);flat_mask=mask.reshape_as(flat_ids)
        valid=flat_mask.any(-1)
        result=self.bert.embeddings.word_embeddings.weight.new_zeros((len(flat_ids),shape[-1],self.hidden_size))
        missing=[]
        if self._token_cache:
            lengths=flat_mask.sum(-1).cpu().tolist();token_rows=flat_ids.cpu().tolist()
            for i,n in enumerate(lengths):
                if not n:continue
                value=self._token_cache.get(tuple(token_rows[i][:n]))
                if value is None:missing.append(i)
                else:result[i,:n]=value.to(result.device)
            valid=torch.zeros_like(valid)
            if missing:valid[missing]=True
        if valid.any():
            with torch.no_grad():
                indices=valid.nonzero().flatten()
                for start in range(0,len(indices),8):
                    selected=indices[start:start+8]
                    encoded=self.bert(input_ids=flat_ids[selected],attention_mask=flat_mask[selected].long()).last_hidden_state
                    result[selected]=encoded*flat_mask[selected].unsqueeze(-1)
        return result.reshape(*shape,self.hidden_size)
