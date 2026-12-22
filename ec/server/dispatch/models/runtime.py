"""Local accepted-artifact catalog; all paths rooted in configured data directory."""
import hashlib
import json
import re
import os
from pathlib import Path


def list_models(data_dir):
    root=Path(data_dir)/'models'
    return [json.loads(p.read_text(encoding='utf-8')) for p in sorted(root.glob('*/model-card.json'))]


def predict_accepted(data_dir,model_id,snapshot):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}',model_id):raise ValueError('模型ID无效')
    folder=Path(data_dir)/'models'/model_id;cardpath=folder/'model-card.json'
    if not cardpath.exists():raise KeyError('模型不存在')
    card=json.loads(cardpath.read_text(encoding='utf-8'))
    if not card.get('quality_accepted') or not card.get('trained'):raise ValueError('模型尚未通过验收')
    if hashlib.sha256((folder/'model.pt').read_bytes()).hexdigest()!=card['checkpoint_sha256']:
        raise ValueError('权重摘要不一致')
    if hashlib.sha256((folder/'test.json').read_bytes()).hexdigest()!=card['test_report_sha256']:
        raise ValueError('测试报告摘要不一致')
    report=json.loads((folder/'test.json').read_text(encoding='utf-8'))
    if report.get('partition')!='test' or not report.get('summary',{}).get('passed') or report.get('split_id')!=card['split_id']:
        raise ValueError('测试报告状态或数据划分不一致')
    import torch
    from .checkpoint import load_checkpoint
    from .inference import predict_snapshot
    torch.set_num_threads(max(1,min(4,int(os.getenv('DISPATCH_TORCH_THREADS','2')))))
    gat,_,scales,_=load_checkpoint(folder/'model.pt')
    plan=predict_snapshot(gat,scales,snapshot)
    return dict(model_id=model_id,output_decoder=card['decoder'],posthoc_solver_repair=False,
                input_snapshot=snapshot,plan=plan,validation_scope=card['scope'])
