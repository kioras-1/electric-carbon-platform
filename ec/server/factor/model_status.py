"""Lightweight artifact status without importing Torch or starting training."""
import hashlib
import json
from pathlib import Path

_DIGESTS={}
def cached_sha(path):
    stat=path.stat();key=(str(path.resolve()),stat.st_size,stat.st_mtime_ns)
    if key not in _DIGESTS:
        h=hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda:stream.read(4*1024*1024),b''):h.update(block)
        _DIGESTS[key]=h.hexdigest()
    return _DIGESTS[key]

def model_status(data_dir):
    root=Path(data_dir);status=dict(pretrained_encoder_ready=False,model_checkpoint_ready=False,model_trained=False,optimizer_steps=0,
        model_version=None,model_error='正式资源或训练检查点尚未准备')
    try:
        source=json.loads((root/'models/bert-source.json').read_text(encoding='utf-8'));assets=root/'models/bert-base-chinese'
        status['pretrained_encoder_ready']=source['pretrained'] and all((assets/name).is_file() and (assets/name).stat().st_size==item['size'] and cached_sha(assets/name)==item['sha256'] for name,item in source['files'].items())
        run=root/'training-runs/factor-model-v1';manifest=json.loads((run/'manifest.json').read_text(encoding='utf-8'))
        checkpoint=run/manifest['checkpoint']
        if checkpoint.parent!=run or hashlib.sha256(checkpoint.read_bytes()).hexdigest()!=manifest['checkpoint_sha256']:raise ValueError('训练权重摘要校验失败')
        if any(cached_sha(Path(__file__).parent/'models'/name)!=sha for name,sha in manifest['source_code_sha256'].items()):raise ValueError('模型代码版本与权重不一致')
        samples=root/'training/query-samples-v1'
        if cached_sha(samples/'manifest.json')!=manifest['manifest_sha256'] or cached_sha(samples/'split-manifest.json')!=manifest['split_sha256']:raise ValueError('样本或划分版本与权重不一致')
        if not manifest['frozen'] or not manifest['model_trained'] or not status['pretrained_encoder_ready']:raise ValueError('模型版本未就绪')
        status.update(model_checkpoint_ready=True,model_trained=True,optimizer_steps=manifest['selection']['optimizer_steps'],model_version=manifest['model_version'],model_error=None)
    except (OSError,KeyError,TypeError,ValueError) as error:
        status['model_error']=f'{type(error).__name__}: {error}'
    return status
