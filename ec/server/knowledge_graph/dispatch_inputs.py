"""Stage8 server-owned dispatch input, immutable resources and atomic task/ticket commit."""
from pathlib import Path
import copy,json,os,shutil,sqlite3,uuid
from .repository import dumps,now,KnowledgeError
from .releases import sha,fail
from .native_views import ReadonlyNativeStore,file_sha,SERVER
from dispatch.jobs import JobStore
from dispatch.core.problem import prepare_snapshot
from dispatch.knowledge.store import capacity_summary,graph_view

def canonical_query(authority,actor,rid,scene):
    data=authority.get(actor,rid)['canonical']
    cases=[c for c in data['use_cases'] if c['profile']=='dispatch']
    if not cases:fail('DISPATCH_SCOPE_MISSING','发布版本没有声明调度范围。')
    targets={c['target_id'] for c in cases}
    if len(targets)!=1:fail('DISPATCH_SCOPE_AMBIGUOUS','当前模型只支持明确的一套全厂调度范围。')
    query=copy.deepcopy(cases[0]);query.update(time_start=scene['time_start'],time_end=scene['time_end'])
    return query

class DispatchInputs:
    def __init__(self,authority,model_root):self.authority=authority;self.model_root=Path(model_root)
    def resolve(self,actor,body,require_ready=True):
        if not isinstance(body,dict):fail('INVALID_INPUT','需要JSON对象。',400)
        if set(body)-{'release_id','dataset_id','version','scenario_id','overrides','model_id','input_document'}:fail('SERVER_INPUT_ONLY','只接收版本、场景及允许的本次覆盖；不得上传快照、模型摘要或票据。',400)
        rid=body.get('release_id');activation_revision=None
        if rid is None:
            with self.authority.repo.connect() as db:route=db.execute("SELECT a.revision,b.release_id FROM kg_active_routes a JOIN kg_binding_sets b USING(binding_id) WHERE channel='default'").fetchone()
            if not route:fail('NO_ACTIVE_RELEASE','请选择统一图谱发布版，或先建立合格默认绑定。')
            rid=route['release_id'];activation_revision=route['revision']
        if not isinstance(rid,str) or not rid:fail('INVALID_RELEASE','发布版本无效。',400)
        release=self.authority.get(actor,rid)
        if release['state']!='valid':fail('RELEASE_QUARANTINED','版本已隔离，不能提交新调度。')
        with self.authority.repo.connect() as db:row=db.execute("SELECT * FROM kg_native_views WHERE release_id=? AND consumer='dispatch'",(rid,)).fetchone()
        if not row:fail('DISPATCH_VIEW_NOT_QUALIFIED','尚未核准调度原生视图，请先核对完整数据和模型资格。')
        native=ReadonlyNativeStore(self.authority,actor,rid,'dispatch').get(row['native_id'],row['native_version'])
        if body.get('dataset_id') not in (None,native['dataset_id']) or body.get('version') not in (None,native['version']):fail('NATIVE_VERSION_MISMATCH','所选原生数据身份与统一发布版不一致。')
        scene=next((s for s in native['scenarios'] if s['scenario_id']==body.get('scenario_id')),None)
        if not scene:fail('SCENARIO_NOT_FOUND','调度场景不在此发布版中。',404)
        query=canonical_query(self.authority,actor,rid,scene)
        cap=self.authority.capabilities(actor,rid,query)['cases'][0]
        if not cap['runtime_ready'] and require_ready:fail('DISPATCH_NOT_ELIGIBLE',dumps({'message':'此场景的数据、范围或模型资格未通过。','gaps':cap['gaps']+cap['runtime_gaps']}))
        snapshot=prepare_snapshot(native,scene['scenario_id'],body.get('overrides'))
        self.check_envelope(native,snapshot)
        capacity=capacity_summary(snapshot)
        if require_ready and capacity['feasibility']!='feasible':fail('INFEASIBLE','；'.join(capacity['issues']),422)
        return {'release':release,'view':dict(row),'native':native,'query':query,'snapshot':snapshot,'capability':cap,'capacity':capacity,'activation_revision':activation_revision}

    @staticmethod
    def check_envelope(native,snapshot):
        # Retain supported per-task edits; do not claim unrestricted numerical generalization.
        demand=snapshot['scenario']['demand_kwh'];values=[s['demand_kwh'] for s in native['scenarios']]
        # Demand is a user-specified per-task operating condition.
        # prepare_snapshot validates its value; resolve checks physical capacity.
        # Preserve the qualified unit/plant envelope below.
        for collection,key in [('unit_periods','unit_id'),('plant_periods','plant_id')]:
            for row in snapshot[collection]:
                allrows=[r for r in native[collection] if r[key]==row[key]]
                lower=min(r['min_energy_kwh'] for r in allrows);upper=max(r['max_energy_kwh'] for r in allrows)
                if row['min_energy_kwh']<lower or row['max_energy_kwh']>upper:fail('MODEL_NUMERIC_SCOPE',row[key]+'的能力范围超出已核准数值范围。')

    def prepare_job(self,actor,body):
        resolved=self.resolve(actor,body);model_id=body.get('model_id')
        if model_id!='gat-lstm-sim-v1':fail('MODEL_NOT_QUALIFIED','当前统一视图仅核准已有gat-lstm-sim-v1。')
        source=body.get('input_document')
        if source is not None and (not isinstance(source,dict) or set(source)-{'filename','sha256','method'} or any(not isinstance(v,str) or len(v)>250 for v in source.values())):fail('INVALID_DOCUMENT_METADATA','文件来源说明无效。',400)
        ticket=self.authority.ticket(actor,{'release_id':resolved['release']['release_id'],'query':resolved['query']},persist=False)
        ticket['activation_revision']=resolved['activation_revision']
        ticket.update(mapping_sha256=resolved['release']['manifest']['mapping_sha256'],source_manifest_sha256=sha(resolved['release']['manifest']['sources']),
            canonical_dataset_id=resolved['release']['dataset_id'],canonical_dataset_version=resolved['release']['version'],dispatch_provider_connected=True,factor_provider_connected=False)
        snapshot=resolved['snapshot'];ticket.update(task_snapshot_sha256=sha(snapshot),task_overrides_sha256=sha(snapshot['overrides']),consumer='dispatch')
        graph=graph_view(resolved['native'],snapshot['scenario']['scenario_id']);graph.update(period_records=copy.deepcopy(snapshot),capacity_summary=resolved['capacity'])
        ticket['task_graph_sha256']=sha(graph)
        qualification=json.loads(resolved['view']['qualification_json'])
        bundle=freeze_model(self.model_root,model_id,qualification,self.model_root/'frozen-models')
        ticket['task_model_bundle_sha256']=bundle['sha256']
        payload={'snapshot':snapshot,'graph_snapshot':graph,'model_id':model_id,'checkpoint_sha256':bundle['manifest']['files']['models/'+model_id+'/model.pt'],'input_document':source,'provider':'unified_knowledge_graph','kg_ticket':ticket,'frozen_model':bundle,'overrides_provenance':{'kind':'task_override','not_kg_mutation':True,'input_document':source,'values':copy.deepcopy(snapshot['overrides'])}}
        return payload

def freeze_model(model_root,model_id,qualification,destination):
    files={};origin=Path(model_root)/'models'/model_id;pins={name.replace('\\','/'):value for name,value in qualification['pins'].items()}
    for path in sorted(origin.glob('*')):
        if not path.is_file():continue
        rel='models/'+model_id+'/'+path.name;expected=pins.get('dispatch_resources/'+rel)
        if expected is None or file_sha(path)!=expected:fail('MODEL_RESOURCE_CHANGED','当前运行模型与已核准资源不一致：'+path.name)
        files[rel]=expected
    if set(files)!=set(k.removeprefix('dispatch_resources/') for k in pins if k.startswith('dispatch_resources/models/'+model_id+'/')):fail('MODEL_RESOURCE_MISSING','当前模型资源缺失。')
    codepins={str(p.relative_to(SERVER)):file_sha(p) for p in (SERVER/'dispatch').rglob('*.py')}
    for name in ('dispatch_inputs.py','dispatch_bridge.py','dispatch_worker.py'):codepins['knowledge_graph/'+name]=file_sha(Path(__file__).with_name(name))
    manifest={'model_id':model_id,'files':files,'code_pins':codepins,'model_bundle_id':qualification['model_bundle_id']};key=sha(manifest);folder=Path(destination)/key
    if not folder.exists():
        temporary=Path(destination)/('pending-'+uuid.uuid4().hex);temporary.mkdir(parents=True)
        for name,expected in files.items():
            target=temporary/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(Path(model_root)/name,target)
            if file_sha(target)!=expected:fail('MODEL_RESOURCE_CHANGED','复制模型时资源改变。')
        (temporary/'manifest.json').write_text(dumps(manifest),encoding='utf-8')
        try:os.rename(temporary,folder)
        except FileExistsError:pass  # Concurrent writer published the identical content-addressed bundle.
    bundle={'sha256':key,'relative_path':'frozen-models/'+key,'manifest':manifest}
    verify_frozen_model(model_root,bundle)
    return bundle

def verify_frozen_model(model_root,bundle):
    key=bundle['sha256'];manifest=bundle['manifest']
    if sha(manifest)!=key or bundle['relative_path']!='frozen-models/'+key:fail('FROZEN_MODEL_CORRUPT','任务模型清单摘要异常。')
    root=Path(model_root)/bundle['relative_path']
    if root.resolve().parent!=(Path(model_root)/'frozen-models').resolve():fail('FROZEN_MODEL_CORRUPT','任务模型路径异常。')
    if json.loads((root/'manifest.json').read_text(encoding='utf-8'))!=manifest:fail('FROZEN_MODEL_CORRUPT','任务模型清单被修改。')
    for name,expected in manifest['files'].items():
        path=root/name
        if not path.resolve().is_relative_to(root.resolve()) or file_sha(path)!=expected:fail('FROZEN_MODEL_CORRUPT','任务权重或报告被修改：'+name)
    for name,expected in manifest['code_pins'].items():
        path=SERVER/name
        if not path.resolve().is_relative_to(SERVER.resolve()) or file_sha(path)!=expected:fail('TASK_CODE_CHANGED','计算代码在提交后改变；停止任务以防静默换版本：'+name)
    return root

class FrozenJobStore(JobStore):
    def __init__(self,path):
        super().__init__(path)
        with self.store.connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS dispatch_input_snapshots(job_id TEXT PRIMARY KEY REFERENCES jobs(id),payload_sha256 TEXT NOT NULL,payload_json TEXT NOT NULL,created_at TEXT NOT NULL);
            CREATE TRIGGER IF NOT EXISTS dispatch_frozen_input_update BEFORE UPDATE ON dispatch_input_snapshots BEGIN SELECT RAISE(ABORT,'task input is immutable'); END;
            CREATE TRIGGER IF NOT EXISTS dispatch_frozen_input_delete BEFORE DELETE ON dispatch_input_snapshots BEGIN SELECT RAISE(ABORT,'task input is immutable'); END;
            CREATE TRIGGER IF NOT EXISTS dispatch_frozen_job_payload BEFORE UPDATE OF payload ON jobs WHEN EXISTS(SELECT 1 FROM dispatch_input_snapshots WHERE job_id=OLD.id) AND NEW.payload!=OLD.payload BEGIN SELECT RAISE(ABORT,'task payload is immutable'); END;
            CREATE TRIGGER IF NOT EXISTS dispatch_frozen_job_delete BEFORE DELETE ON jobs WHEN EXISTS(SELECT 1 FROM dispatch_input_snapshots WHERE job_id=OLD.id) BEGIN SELECT RAISE(ABORT,'frozen task history is immutable'); END;
            ''')
    def create_unified(self,owner,payload,authority):
        jid=uuid.uuid4().hex;stamp=now();serial=dumps(payload);ticket=payload['kg_ticket']
        if ticket['consumer']!='dispatch' or sha(payload['snapshot'])!=ticket['task_snapshot_sha256']:fail('TASK_INPUT_CORRUPT','输入快照与票据不一致。')
        with self.store.connect() as db:
            db.execute('ATTACH DATABASE ? AS kg',(str(authority.repo.path.resolve()),))
            if any(db.execute('PRAGMA '+name+'.journal_mode').fetchone()[0].lower() not in ('delete','truncate','persist') for name in ('main','kg')):fail('STORAGE_MODE_INCOMPATIBLE','跨库原子提交要求回滚日志模式，当前不兼容。')
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT r.owner_id,r.canonical_sha,h.state FROM kg.kg_releases r JOIN kg.kg_release_health h USING(release_id) WHERE release_id=?',(ticket['release_id'],)).fetchone()
            if row is None or row[0]!=owner:fail('RELEASE_NOT_FOUND','无权提交此版本。',404)
            if row[1]!=ticket['canonical_sha256'] or row[2]!='valid':fail('RELEASE_NOT_ELIGIBLE','提交前版本资格已改变。')
            view=db.execute('SELECT release_id,payload_sha FROM kg.kg_native_views WHERE view_id=?',(ticket['consumer_view_id'],)).fetchone()
            if view is None or view[0]!=ticket['release_id'] or view[1]!=ticket['native_payload_sha256']:fail('VIEW_CORRUPT','提交前原生视图身份不一致。')
            db.execute('INSERT INTO kg.kg_read_tickets VALUES(?,?,?,?,?)',(ticket['ticket_id'],owner,ticket['release_id'],dumps(ticket),stamp))
            db.execute('INSERT INTO jobs(id,kind,owner,state,payload,created,updated) VALUES(?,?,?,?,?,?,?)',(jid,'run',owner,'queued',serial,stamp,stamp))
            db.execute('INSERT INTO dispatch_input_snapshots VALUES(?,?,?,?)',(jid,sha(payload),serial,stamp))
            db.execute('INSERT INTO kg.audit_events(actor_id,operation,reason,payload_json) VALUES(?,?,?,?)',(owner,'dispatch_submit','atomic ticket + immutable job input',dumps({'job_id':jid,'ticket_id':ticket['ticket_id'],'release_id':ticket['release_id'],'input_sha256':sha(payload)})))
        return self.get(jid)
    def frozen(self,jid):
        job=self.get(jid,private=True)
        with self.store.connect() as db:row=db.execute('SELECT payload_sha256,payload_json FROM dispatch_input_snapshots WHERE job_id=?',(jid,)).fetchone()
        if row is None or sha(job['payload'])!=row[0] or dumps(job['payload'])!=row[1]:fail('TASK_INPUT_CORRUPT','任务输入快照校验失败。')
        return job
