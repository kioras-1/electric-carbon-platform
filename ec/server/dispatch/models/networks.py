"""Bipartite GAT proposal model and a separate constraint-sequence LSTM."""
from dataclasses import dataclass, asdict
import torch
from torch import nn
from torch.nn import functional as F


@dataclass(frozen=True)
class ModelConfig:
    n_units: int = 12
    n_constraints: int = 31
    hidden: int = 64
    heads: int = 4
    lstm_hidden: int = 64
    decoder: str = 'sigmoid'

    def __post_init__(self):
        if any(type(getattr(self,k)) is not int or getattr(self,k)<=0 for k in ('n_units','n_constraints','hidden','heads','lstm_hidden')) or self.hidden%self.heads:
            raise ValueError('网络维度必须为正整数，hidden 必须整除 heads')
        if self.decoder not in ('sigmoid','hierarchical_allocation'):
            raise ValueError('未知输出层')


def capped_allocation(target,lower,upper,scores):
    """Differentiable capacity distribution, not an optimization solver/repair.

    N rounds suffice: any nonterminal round saturates at least one coordinate.
    Inputs must have a feasible target; encode performs the capacity precheck.
    """
    output=lower
    remaining=(target-lower.sum(-1)).clamp_min(0)
    priority=torch.exp(scores.clamp(-20,20))
    for _ in range(lower.shape[-1]):
        room=(upper-output).clamp_min(0)
        weights=priority*(room>1e-12).to(priority.dtype)
        shares=remaining[:,None]*weights/weights.sum(-1,keepdim=True).clamp_min(1e-30)
        addition=torch.minimum(shares,room)
        output=output+addition
        remaining=(remaining-addition.sum(-1)).clamp_min(0)
    return output


def feasible_decode(scores,batch,n_units):
    n_plants=(batch['a'].shape[1]-2*n_units-1)//2
    membership=-batch['a'][:,2*n_units:2*n_units+2*n_plants:2,:]
    unit_lo=batch['lower'];unit_hi=batch['upper']
    factory_lo=batch['c'][:,2*n_units:2*n_units+2*n_plants:2]
    factory_hi=-batch['c'][:,2*n_units+1:2*n_units+2*n_plants:2]
    lower=torch.maximum(factory_lo,torch.einsum('bpn,bn->bp',membership,unit_lo))
    upper=torch.minimum(factory_hi,torch.einsum('bpn,bn->bp',membership,unit_hi))
    target=torch.maximum(batch['c'][:,-1],lower.sum(-1))
    active=(membership>0)&((unit_hi-unit_lo)[:,None,:]>1e-12)
    expanded=scores[:,None,:].expand_as(membership)
    factory_scores=torch.logsumexp(expanded.masked_fill(~active,-40.),dim=-1)
    factory_output=capped_allocation(target,lower,upper,factory_scores)
    output=torch.zeros_like(unit_lo)
    for k in range(n_plants):
        member=membership[:,k,:]
        output=output+capped_allocation(factory_output[:,k],unit_lo*member,unit_hi*member,scores)
    return output


class BipartiteAttention(nn.Module):
    def __init__(self,hidden,heads):
        super().__init__();self.heads=heads;self.width=hidden//heads
        self.source=nn.Linear(hidden,hidden,bias=False);self.target=nn.Linear(hidden,hidden,bias=False)
        self.source_score=nn.Parameter(torch.empty(heads,self.width))
        self.target_score=nn.Parameter(torch.empty(heads,self.width))
        self.edge_score=nn.Parameter(torch.zeros(heads))
        self.output=nn.Linear(hidden,hidden);self.norm=nn.LayerNorm(hidden)
        nn.init.xavier_uniform_(self.source_score);nn.init.xavier_uniform_(self.target_score)

    def forward(self,source,target,mask,edge_coefficients):
        # mask: batch × target_count × source_count. No normalization-derived edges.
        b,nt,ns=mask.shape
        if not bool(mask.any(-1).all()):
            raise ValueError('存在没有邻居的目标节点')
        s=self.source(source).reshape(b,ns,self.heads,self.width)
        t=self.target(target).reshape(b,nt,self.heads,self.width)
        logits=(s*self.source_score).sum(-1)[:,None,:,:]+(t*self.target_score).sum(-1)[:,:,None,:]
        logits=F.leaky_relu(logits+edge_coefficients[:,:,:,None]*self.edge_score,negative_slope=.2)
        weights=logits.masked_fill(~mask[:,:,:,None],float('-inf')).softmax(dim=2)
        message=torch.einsum('btsh,bshd->bthd',weights,s).reshape(b,nt,-1)
        return self.norm(target+F.elu(self.output(message))),weights


class DispatchGAT(nn.Module):
    def __init__(self,config):
        super().__init__();self.config=config
        self.variable_encoder=nn.Sequential(nn.Linear(13,config.hidden),nn.ELU())
        self.constraint_encoder=nn.Sequential(nn.Linear(config.n_units+6,config.hidden),nn.ELU())
        self.to_constraints=BipartiteAttention(config.hidden,config.heads)
        self.to_variables=BipartiteAttention(config.hidden,config.heads)
        self.readout=nn.Sequential(nn.Linear(config.hidden,config.hidden),nn.ELU(),nn.Linear(config.hidden,1))
        self.double()

    def forward(self,batch,return_attention=False):
        v=self.variable_encoder(batch['variable_features']);c=self.constraint_encoder(batch['constraint_features'])
        c,vc=self.to_constraints(v,c,batch['edge_mask'],batch['a'])
        v,cv=self.to_variables(c,v,batch['edge_mask'].transpose(1,2),batch['a'].transpose(1,2))
        scores=self.readout(v).squeeze(-1)
        fraction=torch.sigmoid(scores)
        # Engineering extension: raw proposal satisfies individual unit bounds by construction.
        energy=(feasible_decode(scores,batch,self.config.n_units) if self.config.decoder=='hierarchical_allocation'
                else batch['lower']+(batch['upper']-batch['lower'])*fraction)
        return (energy,dict(variable_to_constraint=vc,constraint_to_variable=cv)) if return_attention else energy


class ConstraintLSTM(nn.Module):
    def __init__(self,config):
        super().__init__();self.config=config
        self.lstm=nn.LSTM(input_size=7*config.n_units+7,hidden_size=config.lstm_hidden,batch_first=True)
        self.dual_head=nn.Linear(config.lstm_hidden,config.n_constraints)
        self.double()

    def forward(self,sequence):
        _,(hidden,_)=self.lstm(sequence)
        return F.softplus(self.dual_head(hidden[-1]))
