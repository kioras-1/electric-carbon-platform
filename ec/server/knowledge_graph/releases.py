"""Unified graph publication authority. No consumer provider is switched here.

Publication freezes verified draft revisions; readiness is always query-specific.
Native/model attestations are server-owned, never accepted from an HTTP request.
"""
import copy,json,re,uuid
from .repository import KnowledgeError,dumps,digest,now
from .contract_validation import inspect,COLLECTIONS,clock

PROFILES=('dispatch','direct_factor','average_factor')
ARRAYS=('sources','evidence','boundaries','entities','relations','legacy_bindings','extracted_claims',*COLLECTIONS,'fuel_inventory','scope_declarations','use_cases')
PROOF={'evidence_ids','source_id','normalizations','value_origin','record_id','id','capacity_record_id'}

def fail(code,message,status=409):raise KnowledgeError(code,message,status)
def sha(value):return digest(dumps(value).encode())
def semantic(row):return {k:v for k,v in row.items() if k not in PROOF}
def natural(collection,row):
    if collection in COLLECTIONS:
        return tuple(row.get(k) for k in ('entity_id','source_region_id','target_region_id','fuel_id','time_start','time_end','boundary_id'))
    if collection=='legacy_bindings':return tuple(row.get(k) for k in ('namespace','external_dataset_id','external_id'))
    if collection=='relations':return tuple(row.get(k) for k in ('source_id','relation','target_id'))
    if collection=='use_cases':return tuple(row.get(k) for k in ('profile','target_id','time_start','time_end','boundary_id'))
    if collection=='scope_declarations':return tuple(row.get(k) for k in ('scope_id','kind','time_start','time_end'))
    if collection=='fuel_inventory':return tuple(row.get(k) for k in ('unit_id','time_start','time_end'))
    return row.get('id')

def merge_snapshots(snapshots,dataset_id,version):
    """Only equal business values coalesce. Source/evidence objects never coalesce by value."""
    out=copy.deepcopy(snapshots[0]['canonical']);indexes={k:{} for k in ARRAYS};remap={};lineage=[]
    for k in ARRAYS:out[k]=[]
    for snapshot in snapshots:
        data=copy.deepcopy(snapshot['canonical'])
        for collection in ARRAYS:
            for row in data[collection]:
                if collection=='generation_records' and row.get('capacity_record_id') in remap:row['capacity_record_id']=remap[row['capacity_record_id']]
                key=natural(collection,row);previous=indexes[collection].get(key)
                if previous:
                    comparable=(lambda x:{k:v for k,v in x.items() if k not in ('evidence_ids',)}) if collection in ('sources','evidence','boundaries') else semantic
                    if collection=='sources':comparable=lambda x:{k:v for k,v in x.items() if k!='origin'}
                    # A legacy mapping's entity_id and status are semantically significant.
                    if comparable(previous)!=comparable(row):fail('MERGE_CONFLICT',f'{collection}存在不同业务值：{key}；请回草稿裁决。')
                    if 'record_id' in row:remap[row['record_id']]=previous['record_id']
                    lineage.append({'collection':collection,'retained':previous.get('record_id',previous.get('id')),'contributor':row})
                    continue
                if collection=='use_cases':row['id']='case-'+sha(list(key))[:24]
                indexes[collection][key]=row;out[collection].append(row)
    out.update(dataset_id=dataset_id,dataset_version=version,status='contract_validated')
    out['legacy_metadata']={'publication_inputs':[s['canonical'].get('legacy_metadata',{}) for s in snapshots]}
    validation=inspect(out)
    if not validation['schema_valid'] or not validation['semantic_valid']:fail('CONTRACT_INVALID',dumps(validation['errors'])[:4000])
    return out,lineage,validation

def case_check(data,case):
    case=copy.deepcopy(case)
    if case.get('profile') not in PROFILES:fail('INVALID_PROFILE','请选择dispatch、direct_factor或average_factor。',400)
    try:
        start,end=clock(case['time_start']),clock(case['time_end'])
        if not start.tzinfo or not end.tzinfo or start>=end or (end-start).total_seconds()>7*86400:raise ValueError()
        if any((v.minute,v.second,v.microsecond)!=(0,0,0) for v in (start,end)):raise ValueError()
        if any(v.utcoffset().total_seconds()!=28800 for v in (start,end)):raise ValueError()
    except (KeyError,TypeError,ValueError):fail('INVALID_WINDOW','请使用北京时间整点，起止不超过7天。',400)
    case.update(id='requested-case',granularity='hour',runtime_eligibility='not_assessed')
    if not case.get('boundary_id'):case['boundary_id']='dispatch-comparable-v1' if case['profile']=='dispatch' else 'simulation-generation-co2-v1'
    candidate=copy.deepcopy(data);candidate['use_cases']=[case];report=inspect(candidate)
    profile=report['profiles'][0] if report['profiles'] else {}
    gaps=report['errors']+profile.get('missing',[])
    ready=bool(report['schema_valid'] and report['semantic_valid'] and profile.get('data_complete'))
    return {'query':case,'data_ready':ready,'runtime_ready':False,'gaps':gaps,'runtime_gaps':[{'code':'MODEL_VIEW_UNQUALIFIED','message':'尚未通过原生视图、模型资源与运行范围资格核对。'}]}

class ReleaseAuthority:
    def __init__(self,repository):
        self.repo=repository
        with repository.connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS kg_releases(release_id TEXT PRIMARY KEY,dataset_id TEXT NOT NULL,version INTEGER NOT NULL,owner_id TEXT NOT NULL,canonical_sha TEXT NOT NULL,canonical_json TEXT NOT NULL,manifest_json TEXT NOT NULL,created_at TEXT NOT NULL,UNIQUE(dataset_id,version));
            CREATE TABLE IF NOT EXISTS kg_release_health(release_id TEXT PRIMARY KEY REFERENCES kg_releases(release_id),state TEXT NOT NULL CHECK(state IN ('valid','quarantined')),reason TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS kg_release_index(release_id TEXT NOT NULL REFERENCES kg_releases(release_id),collection TEXT NOT NULL,sequence INTEGER NOT NULL,payload_json TEXT NOT NULL,PRIMARY KEY(release_id,collection,sequence));
            CREATE TABLE IF NOT EXISTS kg_native_views(view_id TEXT PRIMARY KEY,release_id TEXT NOT NULL REFERENCES kg_releases(release_id),consumer TEXT NOT NULL,native_id TEXT NOT NULL,native_version INTEGER NOT NULL,payload_sha TEXT NOT NULL,artifact TEXT NOT NULL,qualification_json TEXT NOT NULL,UNIQUE(release_id,consumer));
            CREATE TABLE IF NOT EXISTS kg_native_identities(consumer TEXT,native_id TEXT,native_version INTEGER,payload_sha TEXT NOT NULL,PRIMARY KEY(consumer,native_id,native_version));
            CREATE TABLE IF NOT EXISTS kg_binding_sets(binding_id TEXT PRIMARY KEY,release_id TEXT NOT NULL REFERENCES kg_releases(release_id),views_json TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS kg_active_routes(channel TEXT PRIMARY KEY,revision INTEGER NOT NULL,binding_id TEXT NOT NULL REFERENCES kg_binding_sets(binding_id));
            CREATE TABLE IF NOT EXISTS kg_idempotency(actor_id TEXT,operation TEXT,key TEXT,request_sha TEXT NOT NULL,response_json TEXT NOT NULL,PRIMARY KEY(actor_id,operation,key));
            CREATE TABLE IF NOT EXISTS kg_read_tickets(ticket_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,release_id TEXT NOT NULL REFERENCES kg_releases(release_id),payload_json TEXT NOT NULL,created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS kg_projection_outbox(event_id TEXT PRIMARY KEY,release_id TEXT NOT NULL REFERENCES kg_releases(release_id),payload_sha TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'not_enabled');
            CREATE TABLE IF NOT EXISTS kg_schema_migrations(version INTEGER PRIMARY KEY,applied_at TEXT NOT NULL);
            ''')
            for table in ('kg_releases','kg_release_index','kg_native_views','kg_native_identities','kg_binding_sets','kg_idempotency','kg_read_tickets'):
                for operation in ('UPDATE','DELETE'):db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_{operation.lower()} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'published data is immutable'); END")
            db.execute('INSERT OR IGNORE INTO kg_schema_migrations VALUES(7,?)',(now(),))
            db.executescript('''
            CREATE TRIGGER IF NOT EXISTS kg_active_revision_insert BEFORE INSERT ON kg_active_routes
            WHEN NEW.revision!=1 AND NOT EXISTS(SELECT 1 FROM kg_active_routes WHERE channel=NEW.channel)
            BEGIN SELECT RAISE(ABORT,'activation revision must start at one'); END;
            CREATE TRIGGER IF NOT EXISTS kg_active_revision_update BEFORE UPDATE ON kg_active_routes
            WHEN NEW.revision!=OLD.revision+1 BEGIN SELECT RAISE(ABORT,'activation revision must increase by one'); END;
            CREATE TRIGGER IF NOT EXISTS kg_active_eligible_insert BEFORE INSERT ON kg_active_routes
            WHEN NOT EXISTS(SELECT 1 FROM kg_binding_sets b JOIN kg_release_health h USING(release_id) WHERE b.binding_id=NEW.binding_id AND h.state='valid'
              AND (SELECT count(*) FROM kg_native_views v WHERE v.release_id=b.release_id AND json_extract(v.qualification_json,'$.approved')=1)=2)
            BEGIN SELECT RAISE(ABORT,'activation binding is not eligible'); END;
            CREATE TRIGGER IF NOT EXISTS kg_active_eligible_update BEFORE UPDATE ON kg_active_routes
            WHEN NOT EXISTS(SELECT 1 FROM kg_binding_sets b JOIN kg_release_health h USING(release_id) WHERE b.binding_id=NEW.binding_id AND h.state='valid'
              AND (SELECT count(*) FROM kg_native_views v WHERE v.release_id=b.release_id AND json_extract(v.qualification_json,'$.approved')=1)=2)
            BEGIN SELECT RAISE(ABORT,'activation binding is not eligible'); END;
            ''')
        self.artifacts=repository.root/'release_artifacts';self.artifacts.mkdir(exist_ok=True)

    def _idem(self,db,actor,operation,data):
        key=data.get('idempotency_key')
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9:_-]{1,120}',key):fail('IDEMPOTENCY_REQUIRED','需要1—120位幂等键。',400)
        row=db.execute('SELECT * FROM kg_idempotency WHERE actor_id=? AND operation=? AND key=?',(actor,operation,key)).fetchone()
        if row:
            if row['request_sha']!=sha(data):fail('IDEMPOTENCY_CONFLICT','相同幂等键不能用于不同请求。')
            return json.loads(row['response_json'])
    def _commit(self,db,actor,operation,data,response):
        db.execute('INSERT INTO kg_idempotency VALUES(?,?,?,?,?)',(actor,operation,data['idempotency_key'],sha(data),dumps(response)))
        db.execute('INSERT INTO audit_events(actor_id,operation,reason,expected_revision,result_revision,payload_json) VALUES(?,?,?,?,?,?)',(actor,operation,str(data.get('reason','explicit publication')),data.get('expected_revision'),response.get('revision'),dumps(response)))

    def prepare(self,actor,data):
        refs=data.get('drafts')
        if not isinstance(refs,list) or not 1<=len(refs)<=20:fail('DRAFTS_REQUIRED','请选择1—20个已准备的草稿修订。',400)
        snapshots=[];pins=[]
        for ref in refs:
            draft=self.repo.get(actor,ref['draft_id'])
            if type(ref.get('revision'))!=int or draft['revision']!=ref['revision']:fail('REVISION_CONFLICT','草稿修订已变化。')
            snapshot=self.repo.business_result(actor,ref['draft_id'])
            if snapshot['stale']:fail('STALE_PREPARATION','需重新准备草稿。')
            s=snapshot['summary']
            if s['conflicts'] and any(not c.get('selected_variant') for c in s['conflicts']):fail('UNRESOLVED_CONFLICT','未解决数值冲突不能发布。')
            if not s['schema_valid'] or not s['semantic_valid']:fail('CONTRACT_INVALID','结构或语义检查未通过。')
            snapshots.append(snapshot);pins.append({'draft_id':ref['draft_id'],'revision':ref['revision'],'run_id':snapshot['run_id'],'payload_sha256':snapshot['payload_sha256']})
        dataset_id=data.get('dataset_id','unified-business')
        if not isinstance(dataset_id,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9:_-]{0,119}',dataset_id):fail('INVALID_DATASET','数据集标识无效。',400)
        version=data.get('version')
        if type(version)!=int or version<1:fail('INVALID_VERSION','版本应为正整数。',400)
        canonical,lineage,validation=merge_snapshots(snapshots,dataset_id,version)
        capabilities=[case_check(canonical,c) for c in canonical['use_cases']]
        profiles={p:{'assessed_cases':sum(c['query']['profile']==p for c in capabilities),'data_ready':any(c['query']['profile']==p and c['data_ready'] for c in capabilities),'runtime_ready':False} for p in PROFILES}
        resources={p.name:digest(p.read_bytes()) for p in (self.repo_resource()).glob('*') if p.is_file()}
        manifest={'mapping_revision':'business-mapping-v1','mapping_sha256':digest(__import__('pathlib').Path(__file__).with_name('business_mapping.py').read_bytes()),'resource_pins':resources,'draft_pins':pins,'preparation_issues':[{'run_id':s['run_id'],'issues':s['summary']['issues']} for s in snapshots],'sources':canonical['sources'],'coalesced_lineage':lineage,'validation':validation,'capabilities':capabilities,'profiles':profiles,'eligibility_scope':'listed queries only; never a dataset-wide guarantee','consumers_switched':False,'neo4j_projection':'not_enabled'}
        return canonical,manifest
    @staticmethod
    def repo_resource():
        from .business_mapping import RES
        return RES

    def publish(self,actor,data):
        with self.repo.connect() as db:
            old=self._idem(db,actor,'publish',data)
            if old:return old
        canonical,manifest=self.prepare(actor,data);payload=dumps(canonical);artifact=self.repo.put_source(actor,payload.encode(),'已发布规范图谱.json')
        rid='release-'+uuid.uuid4().hex
        response={'release_id':rid,'dataset_id':canonical['dataset_id'],'version':canonical['dataset_version'],'canonical_sha256':sha(canonical),'profiles':manifest['profiles'],'published':True,'consumers_switched':False}
        with self.repo.connect() as db:
            db.execute('BEGIN IMMEDIATE');old=self._idem(db,actor,'publish',data)
            if old:return old
            # Recheck every revision under the same write lock as the release commit.
            for pin in manifest['draft_pins']:
                row=db.execute('SELECT revision,deleted FROM drafts WHERE draft_id=? AND owner_id=?',(pin['draft_id'],actor)).fetchone()
                if not row or row['revision']!=pin['revision'] or row['deleted']:fail('REVISION_CONFLICT','发布前草稿被修改。')
            if db.execute('SELECT 1 FROM kg_releases WHERE dataset_id=? AND version=?',(canonical['dataset_id'],canonical['dataset_version'])).fetchone():fail('VERSION_CONFLICT','版本已存在，请增加版本号。')
            highest=db.execute('SELECT max(version) FROM kg_releases WHERE dataset_id=?',(canonical['dataset_id'],)).fetchone()[0]
            if highest is not None and canonical['dataset_version']<=highest:fail('VERSION_CONFLICT','发布版本必须递增。')
            manifest['canonical_artifact']=artifact
            db.execute('INSERT INTO kg_releases VALUES(?,?,?,?,?,?,?,?)',(rid,canonical['dataset_id'],canonical['dataset_version'],actor,sha(canonical),payload,dumps(manifest),now()))
            db.execute("INSERT INTO kg_release_health VALUES(?,'valid','')",(rid,))
            for collection in ARRAYS:
                db.executemany('INSERT INTO kg_release_index VALUES(?,?,?,?)',((rid,collection,i,dumps(r)) for i,r in enumerate(canonical[collection])))
            db.execute('INSERT INTO kg_projection_outbox(event_id,release_id,payload_sha) VALUES(?,?,?)',('event-'+uuid.uuid4().hex,rid,sha(canonical)))
            self._commit(db,actor,'publish',data,response)
        return response

    def get(self,actor,rid):
        with self.repo.connect() as db:
            row=db.execute('SELECT r.*,h.state,h.reason FROM kg_releases r JOIN kg_release_health h USING(release_id) WHERE release_id=? AND owner_id=?',(rid,actor)).fetchone()
        if row is None:fail('RELEASE_NOT_FOUND','版本不存在或无权读取。',404)
        result=dict(row);canonical=json.loads(row['canonical_json']);manifest=json.loads(row['manifest_json'])
        if sha(canonical)!=row['canonical_sha']:fail('RELEASE_CORRUPT','已发布图谱摘要异常。')
        self.repo.source(actor,manifest['canonical_artifact']['source_file_id'])
        for src in manifest['sources']:
            with self.repo.connect() as db:ref=db.execute('SELECT source_id FROM source_handles WHERE owner_id=? AND sha256=?',(actor,src['sha256'])).fetchone()
            if ref is None:fail('SOURCE_MISSING','发布来源丢失。')
            self.repo.source(actor,ref[0])
        return {k:v for k,v in result.items() if k not in ('canonical_json','manifest_json')}|{'canonical':canonical,'manifest':manifest}

    def list(self,actor,dataset=None,offset=0,limit=50):
        with self.repo.connect() as db:
            rows=db.execute('SELECT release_id,dataset_id,version,canonical_sha,created_at FROM kg_releases WHERE owner_id=?'+(' AND dataset_id=?' if dataset else '')+' ORDER BY created_at DESC,release_id LIMIT ? OFFSET ?',((actor,dataset,limit,offset) if dataset else (actor,limit,offset))).fetchall()
        return [dict(r) for r in rows]

    def capabilities(self,actor,rid,case=None):
        release=self.get(actor,rid);cases=[case] if case else release['canonical']['use_cases'];output=[]
        for c in cases:
            result=case_check(release['canonical'],c)
            with self.repo.connect() as db:row=db.execute('SELECT * FROM kg_native_views WHERE release_id=? AND consumer=?',(rid,'dispatch' if c['profile']=='dispatch' else 'factor')).fetchone()
            if row:
                qualification=json.loads(row['qualification_json']);result['view_id']=row['view_id']
                from .native_views import verify_view
                errors=verify_view(self,row,qualification)
                if c.get('target_id') not in qualification.get('allowed_targets',[]):errors.append({'code':'NATIVE_TARGET_UNMAPPED','message':'目标未核对到原生视图中的计算范围。'})
                if not errors and qualification.get('approved') and result['data_ready']:
                    result.update(runtime_ready=True,runtime_gaps=[])
                    if c['profile']=='dispatch':
                        from .native_views import ReadonlyNativeStore
                        from dispatch.knowledge.store import capacity_summary,scenario_snapshot
                        native=ReadonlyNativeStore(self,actor,rid,'dispatch').get(row['native_id'],row['native_version'])
                        selected=[s for s in native['scenarios'] if clock(s['time_start'])>=clock(c['time_start']) and clock(s['time_end'])<=clock(c['time_end'])]
                        checks=[capacity_summary(scenario_snapshot(native,s['scenario_id'])) for s in selected]
                        if not checks or any(v['feasibility']!='feasible' for v in checks):
                            result.update(runtime_ready=False,runtime_gaps=[{'code':'DISPATCH_INFEASIBLE','message':'当前时段需求与机组/电厂共同能力限制不相容。'}])
                else:result['runtime_gaps']=errors or qualification.get('gaps',result['runtime_gaps'])
            if release['state']!='valid':result.update(runtime_ready=False,runtime_gaps=[{'code':'RELEASE_QUARANTINED','message':release['reason']}])
            output.append(result)
        return {'release_id':rid,'cases':output,'profiles':{p:{'assessed_cases':sum(c['query']['profile']==p for c in output),'data_ready':any(c['query']['profile']==p and c['data_ready'] for c in output),'runtime_ready':any(c['query']['profile']==p and c['runtime_ready'] for c in output)} for p in PROFILES},'scope':'only the listed target/time/boundary; missing profiles are not ready'}

    def bind(self,actor,rid):
        capabilities=self.capabilities(actor,rid)
        if not all(capabilities['profiles'][p]['runtime_ready'] for p in PROFILES):fail('NOT_ELIGIBLE','三个用途尚未全部通过数据与运行资格，不能建立默认绑定。')
        with self.repo.connect() as db:
            views=[dict(r) for r in db.execute('SELECT view_id,consumer FROM kg_native_views WHERE release_id=?',(rid,))]
            bid='binding-'+sha({'release':rid,'views':views})[:32];db.execute('INSERT OR IGNORE INTO kg_binding_sets VALUES(?,?,?)',(bid,rid,dumps(views)))
        return {'binding_set_id':bid,'release_id':rid,'consumers_switched':False}

    def route(self,actor,data,rollback=False):
        operation='rollback' if rollback else 'activate'
        with self.repo.connect() as db:
            old=self._idem(db,actor,operation,data)
            if old:return old
            row=db.execute('SELECT * FROM kg_binding_sets WHERE binding_id=?',(data.get('binding_set_id'),)).fetchone()
        if not row:fail('BINDING_NOT_FOUND','绑定不存在。',404)
        self.bind(actor,row['release_id'])
        if not str(data.get('reason','')).strip():fail('REASON_REQUIRED','切换需要说明。',400)
        with self.repo.connect() as db:
            db.execute('BEGIN IMMEDIATE');old=self._idem(db,actor,operation,data)
            if old:return old
            current=db.execute("SELECT * FROM kg_active_routes WHERE channel='default'").fetchone();revision=current['revision'] if current else 0
            if type(data.get('expected_revision'))!=int or revision!=data['expected_revision']:fail('ACTIVATION_CONFLICT','默认版本已改变，请刷新后重试。')
            if rollback:
                seen=db.execute("SELECT 1 FROM audit_events WHERE actor_id=? AND operation IN ('activate','rollback') AND json_extract(payload_json,'$.binding_set_id')=?",(actor,data['binding_set_id'])).fetchone()
                if not seen:fail('ROLLBACK_TARGET_INVALID','只能回滚至曾启用的绑定。')
            health=db.execute('SELECT state FROM kg_release_health WHERE release_id=?',(row['release_id'],)).fetchone()
            if health['state']!='valid':fail('RELEASE_QUARANTINED','隔离版本不能切换。')
            db.execute("INSERT INTO kg_active_routes VALUES('default',?,?) ON CONFLICT(channel) DO UPDATE SET revision=excluded.revision,binding_id=excluded.binding_id",(revision+1,data['binding_set_id']))
            result={'revision':revision+1,'binding_set_id':data['binding_set_id'],'release_id':row['release_id'],'previous_binding_set_id':current['binding_id'] if current else None,'consumers_switched':False}
            self._commit(db,actor,operation,data,result)
        return result

    def ticket(self,actor,data,persist=True):
        rid=data.get('release_id');route_revision=None
        if not rid:
            with self.repo.connect() as db:route=db.execute("SELECT a.revision,b.release_id FROM kg_active_routes a JOIN kg_binding_sets b USING(binding_id) WHERE channel='default'").fetchone()
            if route is None:fail('NO_ACTIVE_RELEASE','尚未设置合格默认版本。')
            rid=route['release_id'];route_revision=route['revision']
        case=data.get('query');cap=self.capabilities(actor,rid,case) if case else None
        if not cap or len(cap['cases'])!=1 or not cap['cases'][0]['runtime_ready']:fail('NOT_ELIGIBLE','此范围/时段尚未通过数据、覆盖与模型视图检查。')
        release=self.get(actor,rid);view_id=cap['cases'][0]['view_id']
        with self.repo.connect() as db:row=db.execute('SELECT * FROM kg_native_views WHERE view_id=?',(view_id,)).fetchone()
        q=json.loads(row['qualification_json']);ticket={'ticket_id':'ticket-'+uuid.uuid4().hex,'release_id':rid,'activation_revision':route_revision,'canonical_sha256':release['canonical_sha'],'mapping_revision':release['manifest']['mapping_revision'],'resource_pins':release['manifest']['resource_pins'],'consumer_view_id':view_id,'native_dataset_id':row['native_id'],'native_version':row['native_version'],'native_payload_sha256':row['payload_sha'],'model_bundle_id':q['model_bundle_id'],'model_resource_pins':q['pins'],'query':cap['cases'][0]['query'],'consumers_switched':False}
        if not persist:return ticket
        with self.repo.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT state FROM kg_release_health WHERE release_id=?',(rid,)).fetchone()[0]!='valid':fail('RELEASE_QUARANTINED','票据提交前版本已被隔离。')
            db.execute('INSERT INTO kg_read_tickets VALUES(?,?,?,?,?)',(ticket['ticket_id'],actor,rid,dumps(ticket),now()))
        return ticket
