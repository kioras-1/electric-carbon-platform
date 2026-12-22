"""Actual new numerical KG operands with certified unchanged trained retrieval features."""
import copy,json,os,shutil,threading,uuid
from .factor_inputs import FactorInputs,request_value,freeze_resources
from .native_views import SERVER,file_sha
from .releases import sha,fail
from factor.retrieval.queries import normalize_query,render_query
from factor.retrieval.candidates import build_candidates
from factor.jobs.pipeline import snapshot,Pipeline

BASE=SERVER/'factor_resources/data/datasets/factor-demo-v1-v1.json'
def code_pins():return {'knowledge_graph/'+n:file_sha(SERVER/'knowledge_graph'/n) for n in ('numeric_projection.py','projection_views.py','projected_factor.py','projection_api.py')}
def certificate(data,base,query):
    q={**query,'dataset_id':base['dataset_id'],'dataset_version':base['version']}
    a=build_candidates(data,query);b=build_candidates(base,q)
    if render_query(data,query)['query_text']!=render_query(base,q)['query_text']:fail('RETRIEVAL_TEXT_CHANGED','查询表达与已训练结构不兼容。')
    left={c['entity_id']:(c['entity_name'],c['features']) for c in a['candidates']};right={c['entity_id']:(c['entity_name'],c['features']) for c in b['candidates']}
    if left!=right:fail('RETRIEVAL_FEATURE_CHANGED','实体、关系或调入零/正值状态改变了模型输入；需单独适配模型，不能改摘要绕过。')
    return a,q

class ProjectedInputs(FactorInputs):
    def prepare(self,actor,body):
        intent=request_value(body);rid=intent['release_id'];revision=None
        if rid is None:
            with self.authority.repo.connect() as db:route=db.execute("SELECT a.revision,b.release_id FROM kg_active_routes a JOIN kg_binding_sets b USING(binding_id) WHERE channel='default'").fetchone()
            if route is None:fail('NO_ACTIVE_RELEASE','请选择已发布版本。')
            rid=route['release_id'];revision=route['revision']
        release,view,data=self.native(actor,rid)
        if not json.loads(view['qualification_json']).get('numerical_projection'):return super().prepare(actor,body)
        query=normalize_query(data,intent['query']);base=json.loads(BASE.read_text(encoding='utf-8'));certificate(data,base,query)
        targets={b['entity_id'] for b in release['canonical']['legacy_bindings'] if b['namespace']=='factor_v1' and b['external_dataset_id']==query['dataset_id'] and b['external_id']==query['target_id'] and b['status']=='confirmed'}
        if len(targets)!=1:fail('TARGET_MAPPING_MISSING','目标身份需要唯一确认。')
        profiles=['direct_factor'] if query['factor_type']=='direct' else ['average_factor'] if query['factor_type']=='average' else ['direct_factor','average_factor'];tickets=[]
        for profile in profiles:
            case={'profile':profile,'target_id':next(iter(targets)),'time_start':query['time_start'],'time_end':query['time_end'],'boundary_id':query['boundary_id'],'granularity':query['granularity']}
            capability=self.authority.capabilities(actor,rid,case)['cases'][0]
            if not capability['runtime_ready']:fail('FACTOR_NOT_ELIGIBLE',str(capability['gaps']+capability['runtime_gaps']),422)
            ticket=self.authority.ticket(actor,{'release_id':rid,'query':case},persist=False)
            ticket.update(activation_revision=revision,consumer='factor',mapping_sha256=release['manifest']['mapping_sha256'],source_manifest_sha256=sha(release['manifest']['sources']),canonical_dataset_id=release['dataset_id'],canonical_dataset_version=release['version'],factor_provider_connected=True);tickets.append(ticket)
        # Keep the original trained-model/version checks on its actual training reference.
        frozen=snapshot(self.settings,base);frozen.update(dataset=data,dataset_sha256=sha(data))
        bundle=freeze_resources(self.settings,frozen['resources'],self.job_root);qualification=json.loads(view['qualification_json']);source=self.authority.artifacts/view['artifact'];graph_sha=qualification['artifact_sha256'];graph=self.job_root/'frozen-inputs/graphs'/(graph_sha+'.sqlite3');graph.parent.mkdir(parents=True,exist_ok=True)
        if not graph.exists():
            temp=graph.with_name(graph.name+'.'+uuid.uuid4().hex+'.tmp');shutil.copyfile(source,temp)
            if file_sha(temp)!=graph_sha:fail('VIEW_CHANGED','复制数值图谱时摘要改变。')
            os.replace(temp,graph)
        if file_sha(graph)!=graph_sha:fail('FROZEN_GRAPH_CORRUPT','数值图谱摘要不一致。')
        for ticket in tickets:ticket.update(native_normalized_sha256=graph_sha,task_query_sha256=sha(query),task_model_bundle_sha256=bundle['sha256'])
        frozen.update(provider='unified_knowledge_graph',query=query,kg_tickets=tickets,canonical_release={'release_id':rid,'dataset_id':release['dataset_id'],'version':release['version'],'canonical_sha256':release['canonical_sha']},model_bundle=bundle,normalized_graph={'relative_path':'frozen-inputs/graphs/'+graph.name,'sha256':graph_sha},formula_sha256=sha(frozen['formula']),numerical_projection={'reference':base,'reference_sha256':sha(base),'code_pins':code_pins()})
        return intent,query,frozen

class FeatureCertifiedEngine:
    def __init__(self,engine,reference):self.engine=engine;self.reference=reference;self.artifact=engine.artifact
    def retrieve(self,data,query):
        candidates,q=certificate(data,self.reference,query)
        result=self.engine.retrieve(self.reference,q)
        # Rebind provenance to actual features/records after equality was proven, preserving scores.
        return {**result,'query':query,'candidate_set':candidates,'dataset_sha256':sha(data),'trained_reference_sha256':sha(self.reference),'feature_compatibility_certified':True}

class ProjectedProcessor:
    def __init__(self,previous):self.previous=previous;self.settings=previous.settings;self.engines={};self.lock=threading.Lock()
    def execute(self,frozen,query,save,check):
        if 'numerical_projection' not in frozen:return self.previous.execute(frozen,query,save,check)
        projection=frozen['numerical_projection']
        if projection['code_pins']!=code_pins() or sha(projection['reference'])!=projection['reference_sha256']:fail('PROJECTION_CODE_CHANGED','数值适配代码或检索结构参考发生改变，停止任务。')
        settings=self.previous.verify(frozen,query);key=frozen['model_bundle']['sha256']
        def engine():
            with self.lock:
                if key not in self.engines:
                    from factor.models.runtime import RetrievalEngine
                    self.engines[key]=RetrievalEngine(settings.data_dir)
                return FeatureCertifiedEngine(self.engines[key],projection['reference'])
        result=Pipeline(settings,engine).execute(frozen,query,save,check)
        self.previous.verify(frozen,query)
        if projection['code_pins']!=code_pins():fail('PROJECTION_CODE_CHANGED','执行期间适配代码改变。')
        result.update(data_provider='unified_knowledge_graph',kg_provenance=frozen['canonical_release'],kg_tickets=frozen['kg_tickets'],model_bundle_sha256=key,numerical_projection={'calculation_dataset_sha256':sha(frozen['dataset']),'trained_reference_sha256':projection['reference_sha256'],'weights_changed':False})
        return result
