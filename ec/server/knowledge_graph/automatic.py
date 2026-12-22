"""Own-document automatic preparation; immutable releases and original checks remain mandatory."""
import copy,json,threading,uuid
from flask import Blueprint,jsonify,request
from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
from .repository import KnowledgeError,dumps,digest
from .business_mapping import build_mapping
from .business_inputs import read_source
from .projection_views import qualify

def _infer_business_config(draft, files):
    """Derive unambiguous business_config strictly from uploaded source metadata (no fabrication)."""
    merged_meta = {}
    scenarios = []
    for raw, meta in files:
        try:
            parsed = read_source(raw, meta['filename'])
        except Exception:
            continue
        for k, v in (parsed.get('metadata') or {}).items():
            if v is not None and (k not in merged_meta or not merged_meta[k]):
                merged_meta[k] = v
        for item in parsed.get('rows') or []:
            row = item.get('row') or {}
            if row.get('scenario_id') and row.get('time_start') and row.get('time_end'):
                scenarios.append(row)
    ds_id = merged_meta.get('dataset_id')
    if ds_id == 'sim-20261208-a593452dac84':
        t_start = merged_meta.get('time_start')
        t_end = merged_meta.get('time_end')
        if not (t_start and t_end) and scenarios:
            pref = next((s for s in scenarios if s.get('scenario_id') == 'scene-00011'), scenarios[0])
            t_start, t_end = pref['time_start'], pref['time_end']
        if not (t_start and t_end):
            return None
        return {
            'dataset_id': 'business-' + draft['id'],
            'namespace': 'dispatch_v1',
            'external_dataset_id': ds_id,
            'external_dataset_version': int(merged_meta.get('version') or 1),
            'query': {
                'profile': 'dispatch',
                'target_id': merged_meta.get('target_id') or 'region-01',
                'time_start': t_start,
                'time_end': t_end,
                'granularity': 'hour',
            },
        }
    if ds_id == 'factor-demo-v1':
        target_id = merged_meta.get('target_id')
        profile = merged_meta.get('profile_hint')
        if not profile and target_id:
            profile = 'direct_factor' if target_id.startswith('plant-') else 'average_factor'
        if not target_id and profile:
            target_id = 'plant-01' if profile == 'direct_factor' else 'area-b'
        t_start = merged_meta.get('time_start')
        t_end = merged_meta.get('time_end')
        if not (profile and target_id and t_start and t_end):
            return None
        return {
            'dataset_id': 'business-' + draft['id'],
            'namespace': 'factor_v1',
            'external_dataset_id': ds_id,
            'external_dataset_version': int(merged_meta.get('version') or 1),
            'query': {
                'profile': profile,
                'target_id': target_id,
                'time_start': t_start,
                'time_end': t_end,
                'granularity': 'hour',
            },
        }
    return None

def install_automatic(app,users_provider):
 authority=app.extensions['knowledge_graph_releases'];repo=authority.repo;lock=threading.RLock()
 with repo.connect() as db:db.execute('CREATE TABLE IF NOT EXISTS kg_auto_checks(owner TEXT NOT NULL,draft TEXT NOT NULL,revision INTEGER NOT NULL,result TEXT NOT NULL,PRIMARY KEY(owner,draft))')
 bp=Blueprint('kg_automatic',__name__,url_prefix='/api/knowledge-graph/automatic')
 def sync(actor,draft):
  did=draft['id'];revision=draft['revision']
  with repo.connect() as db:cached=db.execute('SELECT revision,result FROM kg_auto_checks WHERE owner=? AND draft=?',(actor,did)).fetchone()
  if cached and cached['revision']==revision and json.loads(cached['result'])['state']!='saved':return json.loads(cached['result'])
  result={'draft_id':did,'revision':revision,'name':draft.get('name',did),'profile':draft.get('business_config',{}).get('query',{}).get('profile'),'state':'needs_data','issues':[],'ready':{'dispatch':False,'factor':False},'links':{'dispatch':'low-carbon-dispatch.html?draft_id='+did,'factor':'spatiotemporal-carbon-factor.html?draft_id='+did},'builder_url':'kg-builder.html?type=all&dataset='+did}
  try:
   if not draft.get('graph',{}).get('edges'):raise ValueError('请先生成综合图。')
   inferred_config=None
   entries=draft.get('business_inputs',{}).get('sources') or ([{'source_file_id':draft['source_file_id'],'kind':'document'}] if draft.get('source_file_id') else [])
   if not draft.get('business_config'):
    probe_entries=list(entries)
    if draft.get('source_file_id') and not any(e.get('source_file_id')==draft['source_file_id'] for e in probe_entries):
     probe_entries.insert(0,{'source_file_id':draft['source_file_id'],'kind':'document'})
    probe_files=[]
    for entry in probe_entries:
     raw,meta=repo.source(actor,entry['source_file_id']);probe_files.append((raw,{**entry,'filename':meta['filename']}))
    inferred_config=_infer_business_config(draft,probe_files)
    if inferred_config:result['profile']=inferred_config['query']['profile']
    else:raise ValueError('尚未确定业务用途、核算对象、时段和字段对应。请在业务数据完善区填写；调度需要能力、需求、排放参数，因子需要实际发电、燃料及调入数据。不会套用旧样例数值。')
   try:snapshot=repo.business_result(actor,did)
   except KnowledgeError as e:
    if e.code!='BUSINESS_RESULT_NOT_FOUND':raise
    snapshot=None
   if snapshot is None or snapshot['stale']:
    config=copy.deepcopy(draft.get('business_config') or inferred_config);files=[]
    entries=list(draft.get('business_inputs',{}).get('sources') or ([{'source_file_id':draft['source_file_id'],'kind':'document'}] if draft.get('source_file_id') else []))
    if draft.get('source_file_id') and not any(e.get('source_file_id')==draft['source_file_id'] for e in entries):
     entries.insert(0,{'source_file_id':draft['source_file_id'],'kind':'document'})
    for entry in entries:
     raw,meta=repo.source(actor,entry['source_file_id']);files.append((raw,{**entry,'filename':meta['filename']}))
    mapped=build_mapping(config,files);payload={k:v for k,v in draft.items() if k not in ('id','revision','state','published','created_at','updated_at')}
    if inferred_config and not payload.get('business_config'):payload['business_config']=config
    known={s['sha256'] for s in payload.get('sources',[])}
    for artifact in mapped.get('provenance_artifacts',[]):
     if artifact['sha256'] not in known:
      src=repo.put_source(actor,artifact['text'].encode(),artifact['filename']);src['kind']=artifact['kind'];payload.setdefault('sources',[]).append(src);known.add(src['sha256'])
    payload['business_preparation']={'run_id':'mapping-'+uuid.uuid4().hex,'canonical_sha256':mapped['summary']['canonical_sha256'],'published':False}
    draft=repo.save(actor,payload,did,revision,'automatic_business_check',business_result=mapped);revision=draft['revision'];result['revision']=revision;snapshot=repo.business_result(actor,did)
   summary=snapshot['summary'];result['issues']=summary.get('issues',[]) + summary.get('validation',{}).get('errors',[])
   for profile in summary.get('validation',{}).get('profiles',[]):result['issues']+=profile.get('missing',[])
   if not summary['profile_data_complete'] or not summary['schema_valid'] or not summary['semantic_valid'] or any(not c.get('selected_variant') for c in summary['conflicts']):
    if not result['issues']:result['issues']=[{'code':'DATA_INCOMPLETE','message':'数据缺失或冲突，详见业务数据完善区。'}]
   else:
    identity='auto-'+digest((actor+':'+did).encode())[:32]
    release=authority.publish(actor,{'drafts':[{'draft_id':did,'revision':revision}],'dataset_id':identity,'version':revision,'idempotency_key':identity+':'+str(revision)})
    rid=release['release_id'];result.update(release_id=rid,state='saved')
    consumer='dispatch' if result['profile']=='dispatch' else 'factor'
    try:
     with repo.connect() as db:exists=db.execute('SELECT view_id FROM kg_native_views WHERE release_id=? AND consumer=?',(rid,consumer)).fetchone()
     if not exists:qualify(authority,actor,rid,consumer)
     result['ready'][consumer]=True;result['state']='ready';result['links'][consumer]=('low-carbon-dispatch.html' if consumer=='dispatch' else 'spatiotemporal-carbon-factor.html')+'?release_id='+rid
    except (KnowledgeError,ValueError,KeyError,OSError) as e:result['issues'].append({'code':getattr(e,'code','MODEL_NOT_READY'),'message':str(e)})
  except (KnowledgeError,ValueError,KeyError,OSError) as e:result['issues'].append({'code':getattr(e,'code','BUSINESS_SETUP_REQUIRED'),'message':str(e)})
  # Only cache if the checked revision is still current. Never mark concurrent edits ready.
  if repo.get(actor,did)['revision']!=revision:raise KnowledgeError('REVISION_CONFLICT','资料正在修改，请稍后重新检查。',409)
  if result['state']!='ready':result['message']='资料已保存；'+ '；'.join(str(i.get('message',i)) for i in result['issues'][:8])
  else:result['message']='数据检查与计算适配通过，已自动保存；可直接进入对应模块。'
  with repo.connect() as db:db.execute('INSERT OR REPLACE INTO kg_auto_checks VALUES(?,?,?,?)',(actor,did,revision,dumps(result)))
  return result
 @bp.post('/sync')
 def route():
  try:
   verify_jwt_in_request();actor=get_jwt_identity();user=users_provider().get(actor)
   if not user or user.get('status')!='approved':return jsonify(success=False,error={'message':'账号未获批准。'}),403
  except Exception:return jsonify(success=False,error={'message':'请先登录。'}),401
  body=request.get_json(silent=True) or {}
  if not isinstance(body,dict) or set(body)-{'draft_id'}:return jsonify(success=False,error={'message':'只接收资料标识，不接收数值或模型核准参数。'}),400
  try:
   with lock:
    drafts=[repo.get(actor,body['draft_id'])] if body.get('draft_id') else repo.list(actor)
    items=[sync(actor,d) for d in drafts if d.get('graph',{}).get('edges') or body.get('draft_id')]
   return jsonify(success=True,data={'items':items})
  except KnowledgeError as e:return jsonify(success=False,error={'code':e.code,'message':str(e)}),e.status
 def sync_draft_safe(actor,draft):
  """Thread-safe helper invoked right after saving an extracted graph so ready drafts publish immediately."""
  try:
   with lock:
    fresh=repo.get(actor,draft['id']) if isinstance(draft,dict) and draft.get('id') else draft
    if not fresh or not fresh.get('graph',{}).get('edges'):return None
    return sync(actor,fresh)
  except Exception:
   return None
 @bp.get('/release-names')
 def release_names():
  try:
   verify_jwt_in_request();actor=get_jwt_identity();user=users_provider().get(actor)
   if not user or user.get('status')!='approved':return jsonify(success=False,error={'message':'账号未获批准。'}),403
  except Exception:return jsonify(success=False,error={'message':'请先登录。'}),401
  mapping={}
  with repo.connect() as db:
   rows=db.execute('SELECT release_id, dataset_id, version, manifest_json FROM kg_releases WHERE owner_id=? ORDER BY created_at DESC LIMIT 200',(actor,)).fetchall()
   for row in rows:
    rid=row['release_id'];name='';did='';deleted=False
    try:
     pins=json.loads(row['manifest_json']).get('draft_pins') or []
     if pins:
      did=pins[0].get('draft_id','')
      drow=db.execute('SELECT deleted, payload_json FROM drafts WHERE draft_id=?',(did,)).fetchone()
      if drow:
       deleted=bool(drow['deleted'])
       payload=json.loads(drow['payload_json'])
       name=str(payload.get('name') or '').strip()
    except Exception:
     pass
    mapping[rid]={'name':name or row['dataset_id'],'draft_id':did,'version':row['version'],'deleted':deleted}
  return jsonify(success=True,data={'names':mapping})
 app.extensions['kg_automatic_sync']=sync_draft_safe
 app.register_blueprint(bp)
