"""Stage9: verified unified native graph -> pinned factor input; no new operands/formulas."""
from pathlib import Path
from dataclasses import replace
import copy,json,os,shutil,threading,uuid
from .repository import dumps,now,KnowledgeError
from .releases import sha,fail
from .native_views import SERVER,ReadonlyNativeStore,file_sha
from factor.contracts import validate_query
from factor.retrieval.queries import normalize_query
from factor.attributes.repository import read_snapshot
from factor.jobs.pipeline import snapshot,pins
from factor.jobs.store import JobStore,JobError

def request_value(body):
    if not isinstance(body,dict):fail('INVALID_QUERY','请输入查询对象。',400)
    value=copy.deepcopy(body);rid=value.pop('release_id',None)
    if rid is not None and (not isinstance(rid,str) or not rid):fail('INVALID_RELEASE','发布版本标识无效。',400)
    return {'release_id':rid,'query':validate_query(value)}

class FactorInputs:
    def __init__(self,authority,settings):self.authority=authority;self.settings=settings;self.job_root=settings.jobs_dir or settings.data_dir
    def native(self,actor,rid):
        release=self.authority.get(actor,rid)
        if release['state']!='valid':fail('RELEASE_QUARANTINED','此版本已隔离，不接受新核算。')
        with self.authority.repo.connect() as db:row=db.execute("SELECT * FROM kg_native_views WHERE release_id=? AND consumer='factor'",(rid,)).fetchone()
        if row is None:fail('FACTOR_VIEW_NOT_QUALIFIED','请先核准因子原生视图，不能用缺失数据套用旧模型。')
        store=ReadonlyNativeStore(self.authority,actor,rid,'factor');data=read_snapshot(store,row['native_id'],row['native_version'])
        return release,dict(row),data
    def prepare(self,actor,body):
        intent=request_value(body);rid=intent['release_id'];revision=None
        if rid is None:
            with self.authority.repo.connect() as db:route=db.execute("SELECT a.revision,b.release_id FROM kg_active_routes a JOIN kg_binding_sets b USING(binding_id) WHERE channel='default'").fetchone()
            if route is None:fail('NO_ACTIVE_RELEASE','请选择统一发布版或先配置合格默认绑定。')
            rid=route['release_id'];revision=route['revision']
        release,view,data=self.native(actor,rid);query=normalize_query(data,intent['query'])
        targets=[b['entity_id'] for b in release['canonical']['legacy_bindings'] if b['namespace']=='factor_v1' and b['external_dataset_id']==query['dataset_id'] and b['external_id']==query['target_id'] and b['status']=='confirmed']
        if len(set(targets))!=1:fail('TARGET_MAPPING_MISSING','核算目标未唯一对应到统一图谱实体。')
        profiles=['direct_factor'] if query['factor_type']=='direct' else ['average_factor'] if query['factor_type']=='average' else ['direct_factor','average_factor']
        tickets=[]
        for profile in profiles:
            case={'profile':profile,'target_id':targets[0],'time_start':query['time_start'],'time_end':query['time_end'],'boundary_id':query['boundary_id'],'granularity':query['granularity']}
            capability=self.authority.capabilities(actor,rid,case)['cases'][0]
            if not capability['runtime_ready']:fail('FACTOR_NOT_ELIGIBLE',dumps({'message':'该用途/范围/时段的数据或模型资格未通过。','gaps':capability['gaps']+capability['runtime_gaps']}),422)
            ticket=self.authority.ticket(actor,{'release_id':rid,'query':case},persist=False)
            ticket.update(activation_revision=revision,consumer='factor',mapping_sha256=release['manifest']['mapping_sha256'],source_manifest_sha256=sha(release['manifest']['sources']),
                canonical_dataset_id=release['dataset_id'],canonical_dataset_version=release['version'],factor_provider_connected=True)
            tickets.append(ticket)
        # Reuse original model/dataset/sample/encoder and fixed-catalog checks unchanged.
        frozen=snapshot(self.settings,data)
        bundle=freeze_resources(self.settings,frozen['resources'],self.job_root)
        qualification=json.loads(view['qualification_json']);source=self.authority.artifacts/view['artifact'];graph_sha=qualification['artifact_sha256']
        graph=self.job_root/'frozen-inputs/graphs'/(graph_sha+'.sqlite3');graph.parent.mkdir(parents=True,exist_ok=True)
        if not graph.exists():
            temp=graph.with_name(graph.name+'.'+uuid.uuid4().hex+'.tmp');shutil.copyfile(source,temp)
            if file_sha(temp)!=graph_sha:fail('VIEW_CHANGED','复制规范时序库时摘要改变。')
            os.replace(temp,graph)
        if file_sha(graph)!=graph_sha:fail('FROZEN_GRAPH_CORRUPT','固定时序库摘要异常。')
        for ticket in tickets:ticket.update(native_normalized_sha256=graph_sha,task_query_sha256=sha(query),task_model_bundle_sha256=bundle['sha256'])
        frozen.update(provider='unified_knowledge_graph',query=query,kg_tickets=tickets,canonical_release={'release_id':rid,'dataset_id':release['dataset_id'],'version':release['version'],'canonical_sha256':release['canonical_sha']},
            model_bundle=bundle,normalized_graph={'relative_path':'frozen-inputs/graphs/'+graph.name,'sha256':graph_sha},formula_sha256=sha(frozen['formula']))
        return intent,query,frozen

def adapter_pins():return {'knowledge_graph/'+name:file_sha(Path(__file__).with_name(name)) for name in ('factor_inputs.py','factor_runtime.py','factor_bridge.py')}

def freeze_resources(settings,resources,job_root):
    manifest={'resources':resources,'formula_file_sha256':file_sha(settings.resource_dir/'formulas-v2.json'),'adapter_pins':adapter_pins()};key=sha(manifest)
    folder=Path(job_root)/'frozen-inputs/models'/key
    if not folder.exists():
        temp=folder.parent/('pending-'+uuid.uuid4().hex);temp.mkdir(parents=True,exist_ok=True)
        for name,expected in resources.items():
            if not name.startswith('data/'):continue
            relative=name.removeprefix('data/');source=settings.data_dir/relative;target=temp/'data'/relative
            if not source.resolve().is_relative_to(settings.data_dir.resolve()) or file_sha(source)!=expected:fail('MODEL_RESOURCE_CHANGED','模型资源在提交前改变：'+name)
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
            if file_sha(target)!=expected:fail('MODEL_RESOURCE_CHANGED','复制模型时摘要改变：'+name)
        (temp/'contracts').mkdir();shutil.copyfile(settings.resource_dir/'formulas-v2.json',temp/'contracts/formulas-v2.json')
        (temp/'manifest.json').write_text(dumps(manifest),encoding='utf-8')
        try:os.rename(temp,folder)
        except FileExistsError:pass
    bundle={'sha256':key,'relative_path':'frozen-inputs/models/'+key,'manifest':manifest};verify_resources(settings,job_root,bundle)
    return bundle

def verify_resources(settings,job_root,bundle):
    if sha(bundle['manifest'])!=bundle['sha256'] or bundle['relative_path']!='frozen-inputs/models/'+bundle['sha256']:fail('FROZEN_MODEL_CORRUPT','固定模型清单身份异常。')
    folder=Path(job_root)/bundle['relative_path']
    if not folder.resolve().is_relative_to((Path(job_root)/'frozen-inputs/models').resolve()):fail('FROZEN_MODEL_CORRUPT','固定资源路径异常。')
    manifest=bundle['manifest']
    if json.loads((folder/'manifest.json').read_text(encoding='utf-8'))!=manifest:fail('FROZEN_MODEL_CORRUPT','固定模型清单被修改。')
    for name,expected in manifest['resources'].items():
        path=folder/name if name.startswith('data/') else SERVER/name
        if not path.resolve().is_relative_to((folder if name.startswith('data/') else SERVER).resolve()) or file_sha(path)!=expected:fail('RESOURCE_VERSION_CHANGED','固定模型/样本/编码或处理代码改变：'+name)
    for name,expected in manifest['adapter_pins'].items():
        if file_sha(SERVER/name)!=expected:fail('TASK_CODE_CHANGED','统一因子适配代码在提交后改变，请处理旧队列后再部署。')
    if file_sha(folder/'contracts/formulas-v2.json')!=manifest['formula_file_sha256']:fail('FROZEN_FORMULA_CORRUPT','固定公式资源被修改。')
    return replace(settings,data_dir=folder/'data',resource_dir=folder/'contracts')

class UnifiedFactorStore(JobStore):
    """Keep WAL; task and tickets share ONE authoritative transaction, with a durable mirror outbox."""
    def __init__(self,path,authority):super().__init__(path);self.authority=authority
    def initialize(self):
        super().initialize()
        with self.connect(True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS factor_submissions(run_id TEXT PRIMARY KEY REFERENCES runs(id),owner_id TEXT NOT NULL,intent_json TEXT NOT NULL,input_id TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS factor_ticket_outbox(ticket_id TEXT PRIMARY KEY,run_id TEXT NOT NULL REFERENCES runs(id),owner_id TEXT NOT NULL,release_id TEXT NOT NULL,payload_json TEXT NOT NULL,mirrored INTEGER NOT NULL DEFAULT 0)')
            for table in ('factor_submissions',):
                for op in ('UPDATE','DELETE'):db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{op.lower()} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT,'immutable unified submission'); END")
            db.execute("CREATE TRIGGER IF NOT EXISTS immutable_factor_ticket BEFORE UPDATE ON factor_ticket_outbox WHEN NEW.ticket_id!=OLD.ticket_id OR NEW.run_id!=OLD.run_id OR NEW.owner_id!=OLD.owner_id OR NEW.release_id!=OLD.release_id OR NEW.payload_json!=OLD.payload_json BEGIN SELECT RAISE(ABORT,'immutable task ticket'); END")
            db.execute("CREATE TRIGGER IF NOT EXISTS immutable_factor_ticket_delete BEFORE DELETE ON factor_ticket_outbox BEGIN SELECT RAISE(ABORT,'immutable task ticket'); END")
            db.execute("CREATE TRIGGER IF NOT EXISTS immutable_unified_run_input BEFORE UPDATE OF input_id,query_json,owner_id ON runs WHEN EXISTS(SELECT 1 FROM factor_submissions WHERE run_id=OLD.id) AND (NEW.input_id!=OLD.input_id OR NEW.query_json!=OLD.query_json OR NEW.owner_id!=OLD.owner_id) BEGIN SELECT RAISE(ABORT,'immutable unified run input'); END")
            db.execute("CREATE TRIGGER IF NOT EXISTS immutable_unified_run_delete BEFORE DELETE ON runs WHEN EXISTS(SELECT 1 FROM factor_submissions WHERE run_id=OLD.id) BEGIN SELECT RAISE(ABORT,'immutable unified history'); END")
    def unified_by_key(self,owner,key,intent):
        if not key:return None
        with self.connect() as db:
            row=db.execute('SELECT r.*,s.intent_json FROM runs r LEFT JOIN factor_submissions s ON s.run_id=r.id WHERE r.owner_id=? AND r.idempotency_key=?',(owner,key)).fetchone()
        if row is None:return None
        if row['intent_json']!=dumps(intent):raise JobError('IDEMPOTENCY_CONFLICT','相同幂等键不能改图谱版本或查询条件。',409)
        value=dict(row);value.pop('intent_json',None);return self.public(value)
    def create_unified(self,owner,intent,query,frozen,key=None):
        sid=sha(frozen);run_id='run-'+uuid.uuid4().hex;t=now()
        with self.connect(True) as db:
            if key:
                previous=db.execute('SELECT r.*,s.intent_json FROM runs r LEFT JOIN factor_submissions s ON s.run_id=r.id WHERE r.owner_id=? AND r.idempotency_key=?',(owner,key)).fetchone()
                if previous:
                    if previous['intent_json']!=dumps(intent):raise JobError('IDEMPOTENCY_CONFLICT','相同幂等键不能改图谱版本或查询条件。',409)
                    value=dict(previous);value.pop('intent_json',None);return self.public(value),False
            # Read immutable KG identity/health at the acceptance boundary; never claim distributed WAL atomicity.
            release=self.authority.get(owner,frozen['canonical_release']['release_id'])
            if release['state']!='valid' or release['canonical_sha']!=frozen['canonical_release']['canonical_sha256']:fail('RELEASE_NOT_ELIGIBLE','提交前版本已隔离或身份改变。')
            db.execute('INSERT OR IGNORE INTO inputs VALUES(?,?,?)',(sid,dumps(frozen),t))
            db.execute('INSERT INTO runs(id,owner_id,state,query_json,input_id,created_at,updated_at,stage,idempotency_key) VALUES(?,?,?,?,?,?,?,?,?)',(run_id,owner,'queued',dumps(query),sid,t,t,'queued',key))
            db.execute('INSERT INTO factor_submissions VALUES(?,?,?,?)',(run_id,owner,dumps(intent),sid))
            for ticket in frozen['kg_tickets']:db.execute('INSERT INTO factor_ticket_outbox VALUES(?,?,?,?,?,0)',(ticket['ticket_id'],run_id,owner,ticket['release_id'],dumps(ticket)))
            row=self.row(db,run_id);self.event(db,row,'统一图谱输入、固定公式及读取票据已在同一任务事务保存',{'release_id':release['release_id'],'input_id':sid})
        self.flush_outbox();return self.public(row),True
    def flush_outbox(self):
        try:
            with self.connect() as db:rows=db.execute('SELECT * FROM factor_ticket_outbox WHERE mirrored=0').fetchall()
            for row in rows:
                with self.authority.repo.connect() as db:
                    old=db.execute('SELECT payload_json FROM kg_read_tickets WHERE ticket_id=?',(row['ticket_id'],)).fetchone()
                    if old and old[0]!=row['payload_json']:raise JobError('TICKET_MIRROR_CONFLICT','票据镜像存在不同内容',409)
                    db.execute('INSERT OR IGNORE INTO kg_read_tickets VALUES(?,?,?,?,?)',(row['ticket_id'],row['owner_id'],row['release_id'],row['payload_json'],now()))
                with self.connect(True) as db:db.execute('UPDATE factor_ticket_outbox SET mirrored=1 WHERE ticket_id=?',(row['ticket_id'],))
            return True
        except (OSError,__import__('sqlite3').Error,JobError,KnowledgeError):return False  # Durable task-local ticket remains authoritative; retry at recovery/read.
    def recover(self):super().recover();self.flush_outbox()
