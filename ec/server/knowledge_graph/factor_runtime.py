"""Execute the unchanged factor pipeline against task-owned resources and normalized input."""
from pathlib import Path
import json,threading
from .releases import sha,fail
from .native_views import file_sha
from .factor_inputs import verify_resources
from factor.attributes.repository import read_snapshot
from factor.knowledge.store import Store
from factor.jobs.pipeline import Pipeline
from factor.jobs.store import JobError

class UnifiedFactorPipeline:
    def __init__(self,settings,legacy):
        self.settings=settings;self.legacy=legacy;self.engines={};self.lock=threading.Lock();self.job_root=settings.jobs_dir or settings.data_dir
    def verify(self,frozen,query):
        if query!=frozen['query'] or sha(frozen['formula'])!=frozen['formula_sha256']:fail('SNAPSHOT_MISMATCH','查询或固定公式快照摘要不一致。')
        settings=verify_resources(self.settings,self.job_root,frozen['model_bundle'])
        graph=frozen['normalized_graph'];path=self.job_root/graph['relative_path']
        if not path.resolve().is_relative_to((self.job_root/'frozen-inputs/graphs').resolve()) or file_sha(path)!=graph['sha256']:fail('FROZEN_GRAPH_CORRUPT','固定规范时序库被修改。')
        data=read_snapshot(Store(path,settings.resource_dir),query['dataset_id'],query['dataset_version'])
        if sha(data)!=frozen['dataset_sha256'] or data!=frozen['dataset']:fail('SNAPSHOT_MISMATCH','固定SQL时序记录与任务输入不一致。')
        for ticket in frozen['kg_tickets']:
            if ticket['task_query_sha256']!=sha(query) or ticket['native_payload_sha256']!=sha(data) or ticket['task_model_bundle_sha256']!=frozen['model_bundle']['sha256']:fail('TICKET_MISMATCH','任务票据与输入/模型身份不一致。')
        return settings
    def execute(self,frozen,query,save,check):
        if frozen.get('provider')!='unified_knowledge_graph':return self.legacy.execute(frozen,query,save,check)
        check()
        try:settings=self.verify(frozen,query)
        except OSError as error:raise JobError('RESOURCE_UNAVAILABLE','固定图谱、模型或公式资源不可读取：'+str(error),409) from error
        key=frozen['model_bundle']['sha256']
        def engine():
            with self.lock:
                if key not in self.engines:
                    from factor.models.runtime import RetrievalEngine
                    self.engines[key]=RetrievalEngine(settings.data_dir)
                return self.engines[key]
        # Original BERT retrieval, hierarchy, coverage/units and formula engine run unchanged.
        result=Pipeline(settings,engine).execute(frozen,query,save,check)
        check();self.verify(frozen,query)
        result.update(data_provider='unified_knowledge_graph',kg_provenance=frozen['canonical_release'],kg_tickets=frozen['kg_tickets'],model_bundle_sha256=key)
        return result
