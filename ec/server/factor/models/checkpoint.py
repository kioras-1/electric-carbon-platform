"""Untrained architecture checkpoint round-trip; cannot label it as trained."""
from dataclasses import asdict
import hashlib
from pathlib import Path
import torch

def code_hashes():
    root=Path(__file__).parent
    return {name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in ('encoder.py','batching.py','network.py','checkpoint.py')}

def save_untrained(path,model,*,manifest_sha256,split_sha256,dataset_sha256):
    if model.training_steps:raise ValueError('已有训练更新的模型不能保存为未训练状态')
    path=Path(path)
    if path.exists():raise FileExistsError('检查点不覆盖已有文件')
    metadata=dict(format='factor-architecture-v1',trained=False,optimizer_steps=0,encoder_identity=model.encoder.identity,
        pretrained_encoder=model.encoder.pretrained,config=asdict(model.config),source_sha256=code_hashes(),
        manifest_sha256=manifest_sha256,split_sha256=split_sha256,dataset_sha256=dataset_sha256)
    # Exclusive creation; verification checkpoints only belong in temporary directories.
    with path.open('xb') as stream:torch.save(dict(metadata=metadata,state_dict=model.state_dict()),stream)
    return metadata

def load_untrained(path,model,*,manifest_sha256,split_sha256,dataset_sha256):
    payload=torch.load(path,map_location='cpu',weights_only=True);metadata=payload['metadata']
    expected=dict(format='factor-architecture-v1',trained=False,optimizer_steps=0,encoder_identity=model.encoder.identity,
        pretrained_encoder=model.encoder.pretrained,config=asdict(model.config),source_sha256=code_hashes(),
        manifest_sha256=manifest_sha256,split_sha256=split_sha256,dataset_sha256=dataset_sha256)
    if metadata!=expected:raise ValueError('检查点身份、模型配置、数据、划分、源码或状态不匹配')
    state=payload['state_dict'];current=model.state_dict()
    if set(state)!=set(current) or any(state[k].shape!=v.shape or state[k].dtype!=v.dtype or not torch.isfinite(state[k]).all() for k,v in current.items()):
        raise ValueError('检查点参数缺失、形状错误或包含非有限数值')
    # A checkpoint must not substitute different frozen encoder parameters under the same identity.
    for key,value in current.items():
        if key.startswith('encoder.') and (key not in state or not torch.equal(state[key],value.cpu())):
            raise ValueError('冻结 BERT 参数与检查点不一致')
    model.load_state_dict(state,strict=True);return metadata

def save_trained(path,model,*,manifest_sha256,split_sha256,dataset_sha256,alpha,epoch,validation,run_config_sha256):
    if not model.encoder.pretrained or model.training_steps<1:raise ValueError('训练检查点要求正式BERT和真实更新步数')
    if not 0<alpha<=1:raise ValueError('检索阈值无效')
    metadata=dict(format='factor-trained-v1',trained=True,optimizer_steps=model.training_steps,encoder_identity=model.encoder.identity,
        config=asdict(model.config),source_sha256=code_hashes(),manifest_sha256=manifest_sha256,split_sha256=split_sha256,
        dataset_sha256=dataset_sha256,alpha=alpha,decoder='relative_softmax_threshold',epoch=epoch,validation=validation,
        run_config_sha256=run_config_sha256)
    state={k:v.detach().cpu() for k,v in model.state_dict().items() if not k.startswith('encoder.')}
    if any(not torch.isfinite(value).all() for value in state.values()):raise ValueError('训练参数包含非有限值')
    with Path(path).open('xb') as stream:torch.save(dict(metadata=metadata,state_dict=state),stream)
    return metadata

def load_trained(path,model,*,manifest_sha256,split_sha256,dataset_sha256):
    payload=torch.load(path,map_location='cpu',weights_only=True);metadata=payload['metadata']
    expected=dict(format='factor-trained-v1',trained=True,encoder_identity=model.encoder.identity,config=asdict(model.config),
        source_sha256=code_hashes(),manifest_sha256=manifest_sha256,split_sha256=split_sha256,dataset_sha256=dataset_sha256,
        decoder='relative_softmax_threshold')
    if not model.encoder.pretrained or any(metadata.get(k)!=v for k,v in expected.items()) or type(metadata.get('optimizer_steps'))!=int or metadata['optimizer_steps']<1 or not 0<metadata.get('alpha',0)<=1:
        raise ValueError('训练检查点状态、结构、编码器、代码或数据身份不一致')
    state=payload['state_dict'];current={k:v for k,v in model.state_dict().items() if not k.startswith('encoder.')}
    if set(state)!=set(current) or any(state[k].shape!=v.shape or state[k].dtype!=v.dtype or not torch.isfinite(state[k]).all() for k,v in current.items()):
        raise ValueError('训练检查点参数缺失或无效')
    model.load_state_dict(state,strict=False);model.training_steps=metadata['optimizer_steps'];model.eval()
    return metadata
