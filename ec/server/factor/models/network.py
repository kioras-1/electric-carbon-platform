"""Learned graph retrieval backbone, stage 4.1. No optimizer, training loop or rules."""
from dataclasses import dataclass,asdict
import math
import torch
from torch import nn
from torch.nn.utils.rnn import pack_padded_sequence,pad_packed_sequence
from .batching import ModelInputs

@dataclass(frozen=True)
class ModelConfig:
    projection_dim:int=128
    gat_heads:int=2
    matching_hidden_dim:int=64
    lstm_hidden_dim:int=64
    kind_dim:int=8
    dropout:float=.1

    def __post_init__(self):
        for name in ('projection_dim','gat_heads','matching_hidden_dim','lstm_hidden_dim','kind_dim'):
            if type(getattr(self,name))!=int or getattr(self,name)<1:raise ValueError('模型维度必须为正整数')
        if self.projection_dim%self.gat_heads or not 0<=self.dropout<1:raise ValueError('注意力头数或 dropout 无效')

def masked_softmax(scores,mask,dim=-1):
    # Safe for empty padded neighborhoods; all-zero instead of NaN.
    masked=scores.masked_fill(~mask,torch.finfo(scores.dtype).min)
    probabilities=torch.softmax(masked,dim)*mask
    return probabilities/probabilities.sum(dim,keepdim=True).clamp_min(torch.finfo(scores.dtype).tiny)

def mean_tokens(tokens,mask):
    return (tokens*mask.unsqueeze(-1)).sum(-2)/mask.sum(-1,keepdim=True).clamp_min(1)

class QueryRelationGAT(nn.Module):
    """One query-conditioned GAT layer on a path/adjacent-relation star graph.

    Node 0 is the candidate path; remaining nodes are its off-path relation texts.
    Only self loops and path<->adjacent-relation edges are present. This is a small
    relation semantic graph, not fabricated all-to-all connectivity between entities.
    """
    def __init__(self,dim,heads,dropout):
        super().__init__();self.heads=heads;self.width=dim//heads
        self.nodes=nn.Linear(dim,dim,bias=False);self.query=nn.Linear(dim,dim,bias=False)
        self.source=nn.Parameter(torch.empty(heads,self.width));self.destination=nn.Parameter(torch.empty(heads,self.width))
        self.condition=nn.Parameter(torch.empty(heads,self.width));self.output=nn.Linear(dim,dim)
        self.dropout=nn.Dropout(dropout);self.norm=nn.LayerNorm(dim)
        for value in (self.source,self.destination,self.condition):nn.init.xavier_uniform_(value)

    def forward(self,nodes,node_mask,query):
        b,c,n,d=nodes.shape
        h=self.nodes(nodes).reshape(b,c,n,self.heads,self.width).permute(0,1,3,2,4)
        q=self.query(query).reshape(b,self.heads,self.width)[:,None,:,None,:]
        left=(h*self.source[None,None,:,None,:]).sum(-1)
        right=(h*self.destination[None,None,:,None,:]).sum(-1)
        condition=(h*q*self.condition[None,None,:,None,:]).sum(-1)
        scores=torch.nn.functional.leaky_relu(left.unsqueeze(-1)+(right+condition).unsqueeze(-2),.2)
        star=torch.eye(n,dtype=torch.bool,device=nodes.device);star[0,:]=True;star[:,0]=True
        edges=star[None,None,None]&node_mask[:,:,None,:,None]&node_mask[:,:,None,None,:]
        attention=masked_softmax(scores,edges)
        out=torch.matmul(self.dropout(attention),h).permute(0,1,3,2,4).reshape(b,c,n,d)
        enhanced=self.norm(nodes+self.output(out))*node_mask.unsqueeze(-1)
        return enhanced,attention

class BidirectionalAttention(nn.Module):
    def __init__(self,dim):
        super().__init__();self.query=nn.Linear(dim,1,bias=False);self.path=nn.Linear(dim,1,bias=False)
        self.interaction=nn.Parameter(torch.ones(dim)/math.sqrt(dim))

    def forward(self,path,query,path_mask,query_mask):
        similarity=self.path(path)+self.query(query).squeeze(-1)[:,None,None,:]
        similarity=similarity+torch.einsum('bcpd,bqd,d->bcpq',path,query,self.interaction)
        q_attention=masked_softmax(similarity,query_mask[:,None,None,:]&path_mask.unsqueeze(-1))
        aligned_query=torch.einsum('bcpq,bqd->bcpd',q_attention,query)
        peak=similarity.masked_fill(~query_mask[:,None,None,:],torch.finfo(similarity.dtype).min).amax(-1)
        p_attention=masked_softmax(peak,path_mask)
        summary=(p_attention.unsqueeze(-1)*path).sum(-2).unsqueeze(-2).expand_as(path)
        matching=torch.cat((path,aligned_query,path*aligned_query,path*summary),dim=-1)*path_mask.unsqueeze(-1)
        return matching,q_attention,p_attention

def validate_inputs(x):
    if not isinstance(x,ModelInputs):raise ValueError('forward 仅接收 ModelInputs，不能传入标注或样本元数据')
    if x.query_ids.ndim!=2 or x.path_ids.ndim!=3 or x.context_ids.ndim!=4:raise ValueError('输入维数错误')
    b,c,p=x.path_ids.shape
    if min(b,c,p,x.query_ids.shape[-1],x.context_ids.shape[-1])<1:raise ValueError('输入长度不能为空')
    if x.query_ids.shape[0]!=b or x.context_ids.shape[:2]!=(b,c):raise ValueError('批次维度不一致')
    for ids,mask in ((x.query_ids,x.query_mask),(x.path_ids,x.path_mask),(x.context_ids,x.context_mask)):
        if ids.shape!=mask.shape or ids.dtype!=torch.long or mask.dtype!=torch.bool:raise ValueError('ID/掩码不匹配')
        if mask.shape[-1]>1 and (mask[...,1:]&~mask[...,:-1]).any():raise ValueError('序列掩码必须为连续前缀')
    if x.candidate_mask.shape!=(b,c) or x.candidate_mask.dtype!=torch.bool or not x.candidate_mask.any(-1).all():raise ValueError('候选掩码无效')
    if not x.query_mask.any(-1).all() or not torch.equal(x.path_mask.any(-1),x.candidate_mask):raise ValueError('空查询或候选路径')
    if (x.context_mask.any(-1)&~x.candidate_mask.unsqueeze(-1)).any():raise ValueError('填充候选不能有邻域')
    if x.kind_ids.shape!=(b,c) or x.kind_ids.dtype!=torch.long or (x.kind_ids<0).any() or (x.kind_ids>=4).any():raise ValueError('实体类型索引无效')
    if x.hops.shape!=(b,c) or not torch.isfinite(x.hops).all() or (x.hops<0).any() or (x.hops>1).any():raise ValueError('跳数特征无效')

class GraphRetriever(nn.Module):
    def __init__(self,encoder,config=None):
        super().__init__();self.config=config or ModelConfig();self.encoder=encoder;self.training_steps=0;cfg=self.config;d=cfg.projection_dim
        self.projection=nn.Linear(encoder.hidden_size,d);self.relation_gat=QueryRelationGAT(d,cfg.gat_heads,cfg.dropout)
        self.bidirectional_attention=BidirectionalAttention(d);self.kind_embedding=nn.Embedding(4,cfg.kind_dim)
        self.matching_fnn=nn.Sequential(nn.Linear(4*d+cfg.kind_dim+1,cfg.matching_hidden_dim),nn.ReLU(),nn.Dropout(cfg.dropout))
        self.lstm=nn.LSTM(cfg.matching_hidden_dim,cfg.lstm_hidden_dim,num_layers=1,batch_first=True)
        self.scoring_fnn=nn.Sequential(nn.Linear(cfg.lstm_hidden_dim,cfg.matching_hidden_dim),nn.Tanh(),nn.Linear(cfg.matching_hidden_dim,1))

    def forward(self,x):
        validate_inputs(x)
        q=self.projection(self.encoder(x.query_ids,x.query_mask))*x.query_mask.unsqueeze(-1)
        p=self.projection(self.encoder(x.path_ids,x.path_mask))*x.path_mask.unsqueeze(-1)
        ctx=self.projection(self.encoder(x.context_ids,x.context_mask))*x.context_mask.unsqueeze(-1)
        nodes=torch.cat((mean_tokens(p,x.path_mask).unsqueeze(-2),mean_tokens(ctx,x.context_mask)),dim=-2)
        node_mask=torch.cat((x.candidate_mask.unsqueeze(-1),x.context_mask.any(-1)),dim=-1)
        graph,graph_attention=self.relation_gat(nodes,node_mask,mean_tokens(q,x.query_mask))
        p=(p+graph[:,:,0].unsqueeze(-2))*x.path_mask.unsqueeze(-1)
        matching,q_attention,p_attention=self.bidirectional_attention(p,q,x.path_mask,x.query_mask)
        kinds=self.kind_embedding(x.kind_ids).unsqueeze(-2).expand(*p.shape[:-1],self.config.kind_dim)
        hops=x.hops[:,:,None,None].expand(*p.shape[:-1],1)
        matching=self.matching_fnn(torch.cat((matching,kinds,hops),dim=-1))*x.path_mask.unsqueeze(-1)
        b,c,t,h=matching.shape;valid=x.candidate_mask.reshape(-1)
        values=matching.reshape(b*c,t,h)[valid];masks=x.path_mask.reshape(b*c,t)[valid]
        packed=pack_padded_sequence(values,masks.sum(-1).cpu(),batch_first=True,enforce_sorted=False)
        encoded,_=self.lstm(packed);encoded,_=pad_packed_sequence(encoded,batch_first=True,total_length=t)
        pooled=encoded.masked_fill(~masks.unsqueeze(-1),torch.finfo(encoded.dtype).min).amax(-2)
        flat=matching.new_zeros(b*c);flat[valid]=self.scoring_fnn(pooled).squeeze(-1)
        logits=flat.reshape(b,c).masked_fill(~x.candidate_mask,float('-inf'))
        return dict(logits=logits,probabilities=masked_softmax(logits,x.candidate_mask),
                    graph_attention=graph_attention,query_attention=q_attention,path_attention=p_attention,
                    model_trained=self.training_steps>0,pretrained_encoder=self.encoder.pretrained)

def retrieval_kl(logits,target,candidate_mask):
    if logits.shape!=target.shape or target.shape!=candidate_mask.shape:raise ValueError('损失维度不匹配')
    if candidate_mask.dtype!=torch.bool or not candidate_mask.any(-1).all():raise ValueError('损失候选掩码错误')
    if not torch.isfinite(logits[candidate_mask]).all() or not torch.isfinite(target).all() or (target<0).any():raise ValueError('损失输入非有限或负数')
    if (target[~candidate_mask]!=0).any() or not torch.allclose(target.sum(-1),torch.ones_like(target.sum(-1)),atol=1e-6):raise ValueError('目标分布无效')
    log_probability=torch.log_softmax(logits.masked_fill(~candidate_mask,float('-inf')),dim=-1)
    positive=target>0
    return (target[positive]*(target[positive].log()-log_probability[positive])).sum()/logits.shape[0]
