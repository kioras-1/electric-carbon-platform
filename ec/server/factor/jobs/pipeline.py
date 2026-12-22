"""Pinned KG -> learned retrieval -> checked attributes -> safe formula execution."""
import json
from pathlib import Path
from factor.knowledge.generator import digest
from factor.model_status import cached_sha,model_status
from factor.attributes.prepare import prepare_attributes
from factor.formulas.calculate import calculate
from factor.formulas.engine import Catalog
from .store import JobError
from factor.retrieval.hierarchical import retrieve as retrieve_hierarchical

def pins(settings):
    root=settings.data_dir; package=Path(__file__).resolve().parents[1]
    manifest_path=root/'training-runs/factor-model-v1/manifest.json'
    manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
    source=json.loads((root/'models/bert-source.json').read_text(encoding='utf-8'))
    files=[manifest_path,manifest_path.parent/manifest['checkpoint'],root/'models/bert-source.json',
        root/'bert-cache'/manifest['cache']['file'],root/'training/query-samples-v1/manifest.json',root/'training/query-samples-v1/split-manifest.json']
    files += [root/'models/bert-base-chinese'/name for name in source['files']]
    files += list((package/'models').glob('*.py'))+list((package/'attributes').glob('*.py'))+list((package/'formulas').glob('*.py'))
    files += list((package/'retrieval').glob('*.py'))+[Path(__file__),package/'contracts.py',package/'knowledge/generator.py']
    return {('data/'+p.relative_to(root).as_posix() if p.is_relative_to(root) else 'factor/'+p.relative_to(package).as_posix()):cached_sha(p) for p in sorted(set(files))}

def snapshot(settings,data):
    status=model_status(settings.data_dir)
    if not status['model_trained']:raise JobError('MODEL_NOT_READY',status['model_error'],503)
    manifest=json.loads((settings.data_dir/'training-runs/factor-model-v1/manifest.json').read_text(encoding='utf-8'))
    if manifest['dataset_sha256']!=digest(data):raise JobError('DATASET_MODEL_MISMATCH','图谱版本与正式模型不一致',422)
    return dict(version=1,dataset=data,dataset_sha256=digest(data),model_manifest=manifest,formula=Catalog(settings.resource_dir/'formulas-v2.json').document,resources=pins(settings))

class Pipeline:
    def __init__(self,settings,engine):self.settings=settings;self.engine=engine
    def execute(self,frozen,query,save,check):
        check()
        try:current=pins(self.settings)
        except (OSError,ValueError,KeyError) as error:raise JobError('RESOURCE_VERSION_CHANGED','固定模型资源不可读取：'+str(error),503)
        if current!=frozen['resources']:raise JobError('RESOURCE_VERSION_CHANGED','固定模型或处理代码已改变，任务停止',409)
        data=frozen['dataset']
        if digest(data)!=frozen['dataset_sha256']:raise JobError('SNAPSHOT_MISMATCH','固定图谱摘要不一致',503)
        engine=self.engine()
        if engine.artifact!=frozen['model_manifest']:raise JobError('RESOURCE_VERSION_CHANGED','内存模型与提交时固定版本不一致，请重启后重新提交',409)
        retrieval=retrieve_hierarchical(engine,data,query,check);check();save('retrieval',retrieval)
        check('attributes')
        attributes=prepare_attributes(data,query,retrieval);check();save('attributes',attributes)
        check('calculation')
        result=calculate(attributes,frozen['formula']);check();save('calculation',result)
        if not result['complete']:raise JobError('FACTOR_UNDEFINED','公式已执行，但存在无效因子；部分结果保存在计算快照中',422)
        result.update(stage=7,job_created=True)
        return result
