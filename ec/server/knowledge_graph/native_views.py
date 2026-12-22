"""Lossless read-only legacy views, explicitly qualified by a server-side operation.

Original metadata/order may be retained only when ALL original numerical records
are already present in the canonical graph with equal values. No gap filling.
Changed data requires a new separately accepted model bundle (stages 8/9).
"""
from pathlib import Path
from contextlib import contextmanager
import copy,hashlib,json,os,sqlite3,uuid
from .repository import dumps,digest,KnowledgeError
from .releases import sha,fail,clock

SERVER=Path(__file__).resolve().parents[1]

def file_sha(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(4*1024*1024),b''):h.update(chunk)
    return h.hexdigest()

def aligned(canonical,native,consumer):
    namespace=consumer+'_v1';bindings={r['external_id']:r['entity_id'] for r in canonical['legacy_bindings'] if r['namespace']==namespace and r['external_dataset_id']==native['dataset_id'] and r['status']=='confirmed'}
    def cid(value):
        if value in bindings:return bindings[value]
        # The fuel concept is added by the explicit legacy reference, not a native entity.
        if value=='simulation-coal':
            entity=next((e for e in canonical['entities'] if e['id']=='kg-fuel-simulation-coal' and e['kind']=='fuel'),None)
            if entity:return entity['id']
        return None
    errors=[];count=0
    boundary='dispatch-comparable-v1' if consumer=='dispatch' else native['boundary_id']
    index={collection:{} for collection in ('capacity_records','demand_records','emission_parameter_records','generation_records','fuel_records','transfer_records','external_factor_records')}
    for collection,rows in index.items():
        for row in canonical[collection]:
            if row['boundary_id']!=boundary:continue
            key=(row.get('entity_id'),row.get('source_region_id'),row.get('target_region_id'),row.get('fuel_id'),row['time_start'],row['time_end'])
            rows[key]=row
    consumed={k:set() for k in index}
    def equal(collection,reference,keys):
        nonlocal count
        key=tuple(reference.get(k) for k in ('entity_id','source_region_id','target_region_id','fuel_id','time_start','time_end'))
        found=index[collection].get(key);count+=1
        if found is None or any(found.get(k)!=reference.get(k) for k in keys):
            if len(errors)<30:errors.append({'code':'NATIVE_ALIGNMENT_MISMATCH','message':collection+': '+str(key)})
        else:consumed[collection].add(key)
    if consumer=='factor':
        for collection,fields in {
            'capacity_records':('entity_kind','min_energy_kwh','max_energy_kwh','energy_unit'),
            'generation_records':('generation_kwh','emission_mode','co2_kg','energy_unit','co2_unit'),
            'fuel_records':('fuel_mass_kg','carbon_fraction','oxidation_fraction','mass_unit'),
            'transfer_records':('energy_kwh','energy_unit'),
            'external_factor_records':('direct_factor_kg_per_kwh','factor_unit')}.items():
            for row in native[collection]:
                reference=copy.deepcopy(row)
                for key in ('entity_id','unit_id','region_id','source_region_id','target_region_id','fuel_id'):
                    if key in reference:reference[{'unit_id':'entity_id','region_id':'entity_id'}.get(key,key)]=cid(row[key])
                if collection=='transfer_records':reference['entity_id']=reference['target_region_id']
                equal(collection,reference,fields)
        entities={e['id']:e for e in canonical['entities']}
        for entity in native['entities']:
            target=entities.get(cid(entity['id']),{})
            if any(target.get(k)!=entity[k] for k in ('kind','region_level','energy_type') if k in entity):errors.append({'code':'ENTITY_MAPPING_MISMATCH','message':entity['id']})
        relations={(r['source_id'],r['relation'],r['target_id']) for r in canonical['relations']}
        if any((cid(r['source_id']),r['relation'],cid(r['target_id'])) not in relations for r in native['relations']):errors.append({'code':'TOPOLOGY_MISMATCH','message':'因子实体关系未完整对应'})
    else:
        scenes={s['scenario_id']:s for s in native['scenarios']}
        for collection,source,target in [('capacity_records','unit_periods','unit_id'),('capacity_records','plant_periods','plant_id')]:
            for row in native[source]:
                scene=scenes[row['scenario_id']];reference={**row,'entity_id':cid(row[target]),'time_start':scene['time_start'],'time_end':scene['time_end']}
                equal(collection,reference,('min_energy_kwh','max_energy_kwh'))
        # region-01 is a membership selector, not a geographical identity binding.
        scope=next((c['target_id'] for c in canonical['use_cases'] if c['profile']=='dispatch'),None)
        for scene in native['scenarios']:equal('demand_records',{**scene,'entity_id':scope},('demand_kwh',))
        expected_order=[cid(u) for u in native['unit_order']]
        if None in expected_order or any(c.get('unit_order')!=expected_order for c in canonical['use_cases'] if c['profile']=='dispatch'):errors.append({'code':'UNIT_ORDER_MISMATCH','message':'机组顺序或身份未核对'})
        relations={(r['source_id'],r['relation'],r['target_id']) for r in canonical['relations']}
        for unit in native['units']:
            if (cid(unit['plant_id']),'HAS_UNIT',cid(unit['id'])) not in relations or (cid(unit['id']),'USES_ENERGY',cid(unit['energy_type'])) not in relations:errors.append({'code':'TOPOLOGY_MISMATCH','message':unit['id']})
            for scene in native['scenarios']:
                rows=[r for r in index['emission_parameter_records'].values() if r['entity_id']==cid(unit['id']) and clock(r['time_start'])<=clock(scene['time_start']) and clock(r['time_end'])>=clock(scene['time_end'])]
                expected={k:v for k,v in unit['emission'].items() if k not in ('model','boundary','parameter_source')}
                if len(rows)!=1 or rows[0]['model']!=unit['emission']['model'] or rows[0]['parameters']!=expected:
                    if len(errors)<30:errors.append({'code':'PARAMETER_MISMATCH','message':unit['id']+' '+scene['scenario_id']})
    for collection,rows in index.items():
        if collection=='emission_parameter_records' or (consumer=='dispatch' and collection not in ('capacity_records','demand_records')):continue
        if set(rows)!=consumed[collection]:errors.append({'code':'UNPROJECTED_RECORDS','message':collection+'有缺项或额外记录；不允许用冻结数据代替'})
    sources={s['id']:s for s in canonical['sources']}
    for collection,rows in index.items():
        for row in rows.values():
            if sources.get(row['source_id'],{}).get('data_nature')!='simulated':
                if len(errors)<40:errors.append({'code':'NATIVE_SOURCE_NATURE_MISMATCH','message':'未明确为仿真场景的来源不能套用旧版仿真元数据'})
            if collection=='generation_records' and row.get('measurement_role')!='scenario':errors.append({'code':'NATIVE_MEASUREMENT_ROLE_MISMATCH','message':'历史或预测角色不能改为仿真场景'})
    return {'matched':not errors,'checked_rows':count,'gaps':errors[:40],'policy':'retain native envelope/order only after all operands and topology match; no numerical supplements'}

def seal_legacy_view(authority,actor,rid,consumer):
    """Server/CLI only. Fixed server roots; never client supplied paths/pins/approved flags."""
    if consumer not in ('dispatch','factor'):fail('INVALID_CONSUMER','消费者无效。',400)
    release=authority.get(actor,rid)
    if release['state']!='valid':fail('RELEASE_QUARANTINED','不能核准隔离版本。')
    with authority.repo.connect() as db:existing=db.execute('SELECT * FROM kg_native_views WHERE release_id=? AND consumer=?',(rid,consumer)).fetchone()
    if existing:
        errors=verify_view(authority,existing,json.loads(existing['qualification_json']))
        if errors:fail('VIEW_OR_MODEL_CHANGED',dumps(errors))
        return {'view_id':existing['view_id'],'consumer':consumer,'approved':True,'unchanged':True}
    path=SERVER/('dispatch_resources/default-simulation.json' if consumer=='dispatch' else 'factor_resources/data/datasets/factor-demo-v1-v1.json')
    native=json.loads(path.read_text(encoding='utf-8'));report=aligned(release['canonical'],native,consumer)
    if not report['matched']:fail('NATIVE_ALIGNMENT_FAILED',dumps(report))
    # Persist the truthful original native envelope as legacy provenance, not document extraction.
    source=authority.repo.put_source(actor,path.read_bytes(),'旧版原生图谱_'+consumer+'.json')
    pins={str(path.relative_to(SERVER)):file_sha(path)}
    for code in (SERVER/consumer).rglob('*.py'):pins[str(code.relative_to(SERVER))]=file_sha(code)
    if consumer=='factor':
        from factor.model_status import model_status
        root=SERVER/'factor_resources/data';status=model_status(root)
        if not status['model_trained']:fail('MODEL_NOT_READY',str(status['model_error']))
        from factor.models.runtime import RetrievalEngine
        engine=RetrievalEngine(root)
        if engine.dataset_sha256!=sha(native):fail('MODEL_DATASET_MISMATCH','冻结BERT训练图谱与原生视图不符。')
        for folder in ('models','training-runs/factor-model-v1','training/query-samples-v1','bert-cache'):
            for p in (root/folder).rglob('*'):
                if p.is_file():pins[str(p.relative_to(SERVER))]=file_sha(p)
        from factor.knowledge.store import Store
        artifact=authority.artifacts/('factor-'+uuid.uuid4().hex+'.sqlite3');store=Store(artifact,SERVER/'factor_resources/contracts');store.initialize();store.put(native);store.audit_normalized(native['dataset_id'],native['version'])
        model_id=status['model_version']
    else:
        from dispatch.models.runtime import predict_accepted
        from dispatch.knowledge.store import scenario_snapshot
        modelroot=SERVER/'dispatch_resources';model_id='gat-lstm-sim-v1'
        # Existing accepted inference verifies checkpoint/report. No training or model alteration.
        predict_accepted(modelroot,model_id,scenario_snapshot(native,'scene-00011'))
        for p in (modelroot/'models'/model_id).rglob('*'):
            if p.is_file():pins[str(p.relative_to(SERVER))]=file_sha(p)
        artifact=authority.artifacts/('dispatch-'+uuid.uuid4().hex+'.json');artifact.write_text(dumps(native),encoding='utf-8')
    allowed_targets=([c['target_id'] for c in release['canonical']['use_cases'] if c['profile']=='dispatch'] if consumer=='dispatch' else [b['entity_id'] for b in release['canonical']['legacy_bindings'] if b['namespace']=='factor_v1' and b['external_dataset_id']==native['dataset_id'] and b['status']=='confirmed' and next((e['kind'] for e in native['entities'] if e['id']==b['external_id']),None) in ('region','plant')])
    qualification={'approved':True,'owner_id':actor,'allowed_targets':allowed_targets,'native_alignment':report,'model_bundle_id':model_id+'-'+sha(pins)[:16],'pins':pins,'artifact_sha256':file_sha(artifact),'legacy_source':source,'scope':'exact existing simulation graph; original consumer guards remain mandatory','gaps':[]}
    viewid='view-'+uuid.uuid4().hex
    with authority.repo.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        previous=db.execute('SELECT payload_sha FROM kg_native_identities WHERE consumer=? AND native_id=? AND native_version=?',(consumer,native['dataset_id'],native['version'])).fetchone()
        if previous and previous[0]!=sha(native):fail('NATIVE_IDENTITY_CONFLICT','原生身份已绑定不同摘要。')
        db.execute('INSERT OR IGNORE INTO kg_native_identities VALUES(?,?,?,?)',(consumer,native['dataset_id'],native['version'],sha(native)))
        existing=db.execute('SELECT view_id FROM kg_native_views WHERE release_id=? AND consumer=?',(rid,consumer)).fetchone()
        if existing:return {'view_id':existing[0],'unchanged':True}
        db.execute('INSERT INTO kg_native_views VALUES(?,?,?,?,?,?,?,?)',(viewid,rid,consumer,native['dataset_id'],native['version'],sha(native),artifact.name,dumps(qualification)))
        db.execute('INSERT INTO audit_events(actor_id,operation,reason,payload_json) VALUES(?,?,?,?)',(actor,'seal_native_view','server-only exact alignment and frozen resource verification',dumps({'release_id':rid,'view_id':viewid,'qualification':qualification})))
    return {'view_id':viewid,'consumer':consumer,'native_payload_sha256':sha(native),'approved':True}

def verify_view(authority,row,qualification):
    try:
        path=authority.artifacts/row['artifact']
        if path.parent.resolve()!=authority.artifacts.resolve() or file_sha(path)!=qualification['artifact_sha256']:raise ValueError('原生视图摘要改变')
        authority.repo.source(qualification['owner_id'],qualification['legacy_source']['source_file_id'])
        for name,expected in qualification['pins'].items():
            p=SERVER/name
            if not p.resolve().is_relative_to(SERVER.resolve()) or file_sha(p)!=expected:raise ValueError('模型/资源版本改变：'+name)
        return []
    except (OSError,ValueError,KeyError) as error:return [{'code':'VIEW_OR_MODEL_CHANGED','message':str(error)}]

class ReadonlyNativeStore:
    """Consumer protocol with real native normalized SQLite; no put/initialize/write connection."""
    def __init__(self,authority,actor,rid,consumer):self.authority=authority;self.actor=actor;self.rid=rid;self.consumer=consumer
    def _store(self):
        self.authority.get(self.actor,self.rid)
        with self.authority.repo.connect() as db:row=db.execute('SELECT * FROM kg_native_views WHERE release_id=? AND consumer=?',(self.rid,self.consumer)).fetchone()
        if not row:fail('VIEW_NOT_FOUND','尚未核准兼容视图。')
        gaps=verify_view(self.authority,row,json.loads(row['qualification_json']))
        if gaps:fail('VIEW_OR_MODEL_CHANGED',dumps(gaps))
        path=self.authority.artifacts/row['artifact']
        if self.consumer=='factor':
            from factor.knowledge.store import Store
            return row,Store(path,SERVER/'factor_resources/contracts')
        return row,path
    def get(self,dataset_id,version=None):
        row,store=self._store()
        if dataset_id!=row['native_id'] or version is not None and version!=row['native_version']:raise KeyError('原生版本不存在')
        result=store.get(dataset_id,row['native_version']) if self.consumer=='factor' else json.loads(store.read_text(encoding='utf-8'))
        if sha(result)!=row['payload_sha']:fail('VIEW_CORRUPT','原生快照摘要异常。')
        return result
    def list(self):
        row,_=self._store();return [{'dataset_id':row['native_id'],'version':row['native_version'],'sha256':row['payload_sha']}]
    def audit_normalized(self,dataset_id,version):
        self.get(dataset_id,version);_,store=self._store();return store.audit_normalized(dataset_id,version)
    def inspect_records(self,dataset_id,version,collection,limit=20,offset=0):
        self.get(dataset_id,version);_,store=self._store();return store.inspect_records(dataset_id,version,collection,limit,offset)
    @contextmanager
    def connect(self,write=False):
        if write:fail('PUBLISHED_DATASET_IMMUTABLE','已发布视图只读。')
        _,store=self._store()
        if self.consumer!='factor':fail('INVALID_CONSUMER','仅因子视图提供规范SQL。',400)
        with store.connect() as db:
            db.execute('PRAGMA query_only=ON');yield db
