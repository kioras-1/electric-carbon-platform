"""Portable tensor/primitive-only checkpoints; untrained artifacts rejected by default."""
from dataclasses import asdict
import os
from pathlib import Path
import tempfile
import torch

from .encoding import Scales
from .networks import ModelConfig,DispatchGAT,ConstraintLSTM
from . import ENCODING_VERSION


def save_checkpoint(path,gat,lstm,scales,metadata,trained=False):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    payload=dict(format_version=1,encoding_version=ENCODING_VERSION,trained=bool(trained),
                 config=asdict(gat.config),scales=scales.to_dict(),metadata=metadata,
                 gat_state={k:v.detach().cpu() for k,v in gat.state_dict().items()},
                 lstm_state={k:v.detach().cpu() for k,v in lstm.state_dict().items()})
    fd,name=tempfile.mkstemp(dir=path.parent,suffix='.tmp')
    os.close(fd)
    try:
        torch.save(payload,name)
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)


def load_checkpoint(path,device='cpu',allow_untrained=False):
    payload=torch.load(path,map_location=device,weights_only=True)
    if payload.get('format_version')!=1 or payload.get('encoding_version')!=ENCODING_VERSION:
        raise ValueError('模型格式或编码版本不兼容')
    if not payload.get('trained') and not allow_untrained:
        raise ValueError('这是未训练的检查文件，不能用于业务推理')
    config=ModelConfig(**payload['config']);scales=Scales.from_dict(payload['scales'])
    gat=DispatchGAT(config).to(device);lstm=ConstraintLSTM(config).to(device)
    gat.load_state_dict(payload['gat_state'],strict=True);lstm.load_state_dict(payload['lstm_state'],strict=True)
    gat.eval();lstm.eval()
    return gat,lstm,scales,payload['metadata']
