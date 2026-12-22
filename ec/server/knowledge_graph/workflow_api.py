"""Read-only stage10 cross-page links and evidence. Does not change model or task execution."""
import json,sqlite3
from urllib.parse import urlencode,quote
from flask import Blueprint,g,jsonify,request,Response
from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
from .repository import KnowledgeError,dumps,digest
from .releases import fail
from .native_views import ReadonlyNativeStore
from factor.jobs.store import JobError

def source_link(rid,**extra):return 'kg-builder.html?'+urlencode({'type':'all','release_id':rid,**extra})+'#kg-release-trace'

def install_workflow(app,users_provider):
    authority=app.extensions['knowledge_graph_releases'];repo=authority.repo;bp=Blueprint('knowledge_workflow',__name__,url_prefix='/api/knowledge-graph/workflow')
    @bp.before_request
    def auth():
        try:verify_jwt_in_request()
        except Exception:fail('UNAUTHENTICATED','请先登录。',401)
        g.workflow_actor=get_jwt_identity();user=users_provider().get(g.workflow_actor)
        if not user or user.get('status')!='approved':fail('FORBIDDEN','账号未获批准。',403)
        g.workflow_admin=user.get('role')=='admin'
    def answer(value):return jsonify(success=True,data=value,error=None)
    @bp.errorhandler(KnowledgeError)
    @bp.errorhandler(JobError)
    def known(e):return jsonify(success=False,data=None,error={'code':e.code,'message':str(e)}),e.status
    @bp.errorhandler(ValueError)
    @bp.errorhandler(TypeError)
    def bad(e):return jsonify(success=False,data=None,error={'code':'INVALID_INPUT','message':str(e)}),400
    @bp.errorhandler(KeyError)
    def missing(e):return jsonify(success=False,data=None,error={'code':'NOT_FOUND','message':'版本、任务或来源不存在'}),404
    @bp.errorhandler(sqlite3.DatabaseError)
    def storage_error(e):return jsonify(success=False,data=None,error={'code':'STORAGE_UNAVAILABLE','message':'版本或历史数据库暂不可读取，未换用其他数据。'}),503
    def sources_for(item):
        sources=list(item['manifest']['sources']);known={s['sha256'] for s in sources}
        for pin in item['manifest']['draft_pins']:
            with repo.connect() as db:row=db.execute('SELECT payload_json FROM draft_revisions WHERE draft_id=? AND revision=?',(pin['draft_id'],pin['revision'])).fetchone()
            payload=json.loads(row[0]);sid=payload.get('source_file_id')
            if not sid:continue
            with repo.connect() as db:meta=db.execute('SELECT filename,sha256 FROM source_handles WHERE source_id=? AND owner_id=?',(sid,g.workflow_actor)).fetchone()
            if meta and meta['sha256'] not in known:
                known.add(meta['sha256']);sources.append({'id':'draft:'+sid,'sha256':meta['sha256'],'filename':meta['filename'],'title':meta['filename'],
                    'kind':'document','data_nature':'unknown','origin':'实体/关系抽取原件；数值取数另见本版本业务资料','role':'extraction_evidence',
                    'draft_id':pin['draft_id'],'draft_revision':pin['revision'],'source_file_id':sid})
        return sources
    @bp.get('/releases/<rid>/extraction-graphs')
    def extraction_graphs(rid):
        # Read the exact revisions pinned at publication, never the mutable draft.
        item=authority.get(g.workflow_actor,rid)
        graphs=[]
        with repo.connect() as db:
            for pin in item['manifest']['draft_pins']:
                row=db.execute('SELECT payload_json FROM draft_revisions WHERE draft_id=? AND revision=?',(pin['draft_id'],pin['revision'])).fetchone()
                if row is None:fail('SOURCE_MISSING','发布时的综合图快照缺失，未读取当前草稿。',409)
                payload=json.loads(row['payload_json'])
                mapped=db.execute('SELECT result_json FROM business_results WHERE run_id=? AND owner_id=?',(pin['run_id'],g.workflow_actor)).fetchone()
                profile=json.loads(mapped[0]).get('summary',{}).get('profile') if mapped else None
                graphs.append({'profile':profile,'draft_id':pin['draft_id'],'revision':pin['revision'],'name':payload.get('name',pin['draft_id']),'graph':payload.get('graph',{'nodes':[],'edges':[]})})
        return answer({'release_id':rid,'canonical_sha256':digest(dumps(item['canonical']).encode()),'graphs':graphs})

    @bp.get('/releases/<rid>')
    def release(rid):
        item=authority.get(g.workflow_actor,rid);data=item['canonical'];caps=authority.capabilities(g.workflow_actor,rid);links={'sources':source_link(rid)}
        factor_bindings={b['entity_id']:b['external_id'] for b in data['legacy_bindings'] if b['namespace']=='factor_v1' and b['status']=='confirmed'}
        with repo.connect() as db:views={r['consumer']:dict(r) for r in db.execute('SELECT * FROM kg_native_views WHERE release_id=?',(rid,))}
        if item['state']=='valid':
            if 'dispatch' in views:
                links['dispatch']='low-carbon-dispatch.html?'+urlencode({'release_id':rid})
                ready=next((c for c in caps['cases'] if c['query']['profile']=='dispatch' and c['runtime_ready']),None)
                if ready:
                    row=views['dispatch'];native=ReadonlyNativeStore(authority,g.workflow_actor,rid,'dispatch').get(row['native_id'],row['native_version'])
                    scene=next((s for s in native['scenarios'] if s['time_start']==ready['query']['time_start'] and s['time_end']==ready['query']['time_end']),None)
                    if scene:links['dispatch']='low-carbon-dispatch.html?'+urlencode({'release_id':rid,'scenario_id':scene['scenario_id']})
            if 'factor' in views:
                links['factor']='spatiotemporal-carbon-factor.html?'+urlencode({'release_id':rid})
                for profile,name,kind in [('direct_factor','factor_direct','direct'),('average_factor','factor_average','average')]:
                    ready=next((c for c in caps['cases'] if c['query']['profile']==profile and c['runtime_ready']),None)
                    if ready and ready['query']['target_id'] in factor_bindings:
                        c=ready['query'];links[name]='spatiotemporal-carbon-factor.html?'+urlencode({'release_id':rid,'target_id':factor_bindings[c['target_id']],'factor_type':kind,'time_start':c['time_start'],'time_end':c['time_end'],'granularity':c['granularity']})
        return answer({'release_id':rid,'dataset_id':item['dataset_id'],'version':item['version'],'state':item['state'],'canonical_sha256':item['canonical_sha'],
            'capabilities':caps,'sources':sources_for(item),'drafts':[p|{'url':'kg-builder.html?'+urlencode({'type':'all','dataset':p['draft_id']})} for p in item['manifest']['draft_pins']],
            'links':links,'counts':{'entities':len(data['entities']),'relations':len(data['relations'])},'readonly':True})
    def source(rid,sid):
        item=authority.get(g.workflow_actor,rid);src=next((s for s in sources_for(item) if s['id']==sid),None)
        if not src:fail('SOURCE_NOT_FOUND','来源不在此发布版本中。',404)
        with repo.connect() as db:handle=db.execute('SELECT source_id FROM source_handles WHERE owner_id=? AND sha256=? LIMIT 1',(g.workflow_actor,src['sha256'])).fetchone()
        if not handle:fail('SOURCE_NOT_FOUND','原件不可读取。',404)
        raw,meta=repo.source(g.workflow_actor,handle[0]);return item,src,raw,meta
    @bp.get('/releases/<rid>/sources/<sid>/evidence')
    def evidence(rid,sid):
        item,src,_,_=source(rid,sid);limit=int(request.args.get('limit',30));offset=int(request.args.get('offset',0))
        if not 1<=limit<=100 or offset<0:fail('INVALID_PAGE','limit为1—100，offset非负。',400)
        rows=[e for e in item['canonical']['evidence'] if e['source_id']==sid]
        if src.get('role')=='extraction_evidence':rows=[{'locator_type':'draft_revision','locator':{'draft_id':src['draft_id'],'revision':src['draft_revision'],'source_file_id':src['source_file_id']}}]
        return answer({'source':src,'evidence':rows[offset:offset+limit],'total':len(rows),'next_offset':offset+limit if offset+limit<len(rows) else None})
    @bp.get('/releases/<rid>/sources/<sid>/download')
    def download(rid,sid):
        _,src,raw,meta=source(rid,sid);name=src.get('filename') or meta['filename']
        return Response(raw,content_type='application/octet-stream',headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(name,safe=''),'X-Content-Type-Options':'nosniff','Cache-Control':'no-store'})
    @bp.get('/tasks/<module>/<jid>')
    def task(module,jid):
        if module=='dispatch':
            job=app.extensions['dispatch_jobs'].jobs.get(jid,private=True)
            if job['kind']!='run' or job['owner']!=g.workflow_actor and not g.workflow_admin:fail('TASK_NOT_FOUND','无权查看此任务。',404)
            payload=job['payload'];ticket=payload.get('kg_ticket');tickets=[ticket] if ticket else [];snapshot=payload['snapshot'];provider=payload.get('provider','legacy')
            query={'scenario_id':snapshot['scenario']['scenario_id'],'time_start':snapshot['scenario']['time_start'],'time_end':snapshot['scenario']['time_end']}
        elif module=='factor':
            store=app.extensions['carbon_factor_jobs'].store;job=store.detail(jid,g.workflow_actor,g.workflow_admin);payload=store.input(jid);tickets=payload.get('kg_tickets',[]);provider=payload.get('provider','legacy');query=job['query']
        else:fail('INVALID_MODULE','仅支持dispatch或factor。',400)
        rid=tickets[0]['release_id'] if tickets else None
        return answer({'module':module,'task_id':jid,'state':job['state'],'provider':provider,'query':query,'tickets':tickets,'release_id':rid,
            'links':{'sources':source_link(rid,task_module=module,task_id=jid)} if rid else {},'history_is_fixed':True})
    app.register_blueprint(bp)
