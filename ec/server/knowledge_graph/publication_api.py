"""Authenticated publication/query APIs. Existing patent endpoints stay untouched."""
import copy,json,uuid
from flask import Blueprint,g,jsonify,request
from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
from .repository import KnowledgeError,dumps
from .releases import ReleaseAuthority,ARRAYS,PROFILES,fail

def install_publication(app,repository,users_provider):
    authority=ReleaseAuthority(repository);bp=Blueprint('kg_publications',__name__,url_prefix='/api/knowledge-graph/v1')
    def response(data=None,status=200,error=None):return jsonify(success=error is None,data=data,error=error,request_id=getattr(g,'kg_request_id',uuid.uuid4().hex)),status
    @bp.before_request
    def auth():
        g.kg_request_id=uuid.uuid4().hex
        try:verify_jwt_in_request()
        except Exception:fail('UNAUTHENTICATED','请先登录。',401)
        g.kg_actor=get_jwt_identity();user=users_provider().get(g.kg_actor)
        if not user or user.get('status')!='approved':fail('FORBIDDEN','账号未获批准。',403)
        g.kg_admin=user.get('role')=='admin'
    @bp.errorhandler(KnowledgeError)
    def known(error):return response(status=error.status,error={'code':error.code,'message':str(error),'details':None})
    @bp.errorhandler(ValueError)
    @bp.errorhandler(KeyError)
    @bp.errorhandler(TypeError)
    def invalid(error):return response(status=400,error={'code':'INVALID_INPUT','message':'参数缺失或格式不正确：'+str(error),'details':None})
    def body():
        data=request.get_json(silent=True)
        if not isinstance(data,dict):fail('INVALID_INPUT','请提交JSON对象。',400)
        return data
    def admin():
        if not g.kg_admin:fail('ADMIN_REQUIRED','此操作需要管理员账号。',403)
    def page():
        try:offset=int(request.args.get('cursor',0));limit=int(request.args.get('limit',50))
        except ValueError:fail('INVALID_PAGE','分页参数无效。',400)
        if offset<0 or not 1<=limit<=100:fail('INVALID_PAGE','limit为1—100，cursor为非负整数。',400)
        return offset,limit
    @bp.get('/session')
    def session():return response({'is_admin':g.kg_admin,'publication_enabled':True,'consumers_switched':False})
    @bp.get('/datasets')
    def datasets():
        offset,limit=page();rows=authority.list(g.kg_actor,request.args.get('dataset_id'),offset,limit)
        profile=request.args.get('profile')
        if profile:
            if profile not in PROFILES:fail('INVALID_PROFILE','用途无效。',400)
            rows=[r|{'capabilities':authority.capabilities(g.kg_actor,r['release_id'])['profiles'][profile]} for r in rows]
        return response({'releases':rows,'next_cursor':offset+limit if len(rows)==limit else None})
    @bp.get('/releases/<rid>')
    def release(rid):
        value=authority.get(g.kg_actor,rid);value.pop('canonical');return response(value)
    @bp.route('/releases/<rid>',methods=['PATCH','PUT','DELETE'])
    def immutable(rid):
        authority.get(g.kg_actor,rid);fail('PUBLISHED_DATASET_IMMUTABLE','已发布版本不可修改；请修改草稿并发布新版本。')
    @bp.get('/releases/<rid>/graph')
    def graph(rid):
        release=authority.get(g.kg_actor,rid);data=release['canonical']
        return response({'release_id':rid,'canonical_sha256':release['canonical_sha'],'nodes':data['entities'],'relations':data['relations'],'readonly':True})
    @bp.get('/releases/<rid>/entities/<eid>')
    def entity(rid,eid):
        data=authority.get(g.kg_actor,rid)['canonical'];row=next((e for e in data['entities'] if e['id']==eid),None)
        if row is None:fail('ENTITY_NOT_FOUND','实体不在此版本中。',404)
        return response({'entity':row,'relations':[r for r in data['relations'] if eid in (r['source_id'],r['target_id'])]})
    @bp.get('/releases/<rid>/records')
    def records(rid):
        data=authority.get(g.kg_actor,rid)['canonical'];collection=request.args.get('collection');offset,limit=page()
        if collection not in ARRAYS:fail('INVALID_COLLECTION','记录集合无效。',400)
        rows=data[collection];target=request.args.get('target_id');start=request.args.get('time_start');end=request.args.get('time_end')
        if bool(start)!=bool(end):fail('INVALID_WINDOW','起止时间需同时提供。',400)
        if start:
            from .releases import clock
            a,b=clock(start),clock(end)
            if not a.tzinfo or not b.tzinfo or a>=b:fail('INVALID_WINDOW','时间范围无效。',400)
        def matches(row):
            if target and target not in [row.get(k) for k in ('entity_id','source_region_id','target_region_id','unit_id','region_id','scope_id','id')]:return False
            if start and ('time_start' not in row or clock(row['time_start'])>=b or clock(row['time_end'])<=a):return False
            return True
        rows=[r for r in rows if matches(r)];return response({'collection':collection,'total':len(rows),'records':rows[offset:offset+limit],'next_cursor':offset+limit if offset+limit<len(rows) else None})
    @bp.get('/releases/<rid>/capabilities')
    def capabilities(rid):
        case=dict(request.args) if request.args else None
        return response(authority.capabilities(g.kg_actor,rid,case))
    @bp.get('/sources/<sid>/evidence')
    def evidence(sid):
        # Canonical source IDs are resolved only through this actor's immutable releases.
        matches=[]
        with repository.connect() as db:ids=[r[0] for r in db.execute('SELECT release_id FROM kg_releases WHERE owner_id=?',(g.kg_actor,))]
        for rid in ids:
            data=authority.get(g.kg_actor,rid)['canonical']
            for source in data['sources']:
                if source['id']==sid:matches.append({'release_id':rid,'source':source,'evidence':[e for e in data['evidence'] if e['source_id']==sid]})
        if not matches:fail('SOURCE_NOT_FOUND','来源不存在或无权读取。',404)
        return response({'versions':matches})
    @bp.post('/drafts')
    def create_draft():
        data=body();name=str(data.get('name','新业务草稿')).strip()
        if not 1<=len(name)<=120:fail('INVALID_NAME','名称需1—120个字符。',400)
        payload={'name':name,'category':'mixed','entities':[],'sources':[],'graph':{'nodes':[],'edges':[]}}
        if data.get('clone_release_id'):
            release=authority.get(g.kg_actor,data['clone_release_id'])
            # Exact historical extraction payload, not a client-forged business_preparation.
            pins=release['manifest']['draft_pins']
            if len(pins)!=1:fail('CLONE_MULTIPLE_DRAFTS','合并发布请分别克隆原草稿，再重新映射。',400)
            with repository.connect() as db:row=db.execute('SELECT payload_json FROM draft_revisions WHERE draft_id=? AND revision=?',(pins[0]['draft_id'],pins[0]['revision'])).fetchone()
            payload=json.loads(row[0]);payload.pop('business_preparation',None);payload['name']=name;payload['cloned_from_release']=data['clone_release_id']
        return response(repository.save(g.kg_actor,payload),201)
    @bp.patch('/drafts/<did>')
    def edit_draft(did):
        data=body()
        if set(data)-{'expected_revision','name','description'}:fail('BOUNDED_EDIT_ONLY','此接口仅改名称和说明；业务修改使用现有抽取/完善接口。',400)
        old=repository.get(g.kg_actor,did);payload={k:v for k,v in old.items() if k not in ('id','revision','state','created_at','updated_at')}
        for key,maxlen in [('name',120),('description',2000)]:
            if key in data:
                if not isinstance(data[key],str) or not 1<=len(data[key])<=maxlen:fail('INVALID_INPUT','字段长度无效。',400)
                payload[key]=data[key]
        return response(repository.save(g.kg_actor,payload,did,data.get('expected_revision'),'edit_publication_draft'))
    @bp.post('/drafts/<did>/validate')
    def validate(did):
        data=body();_,manifest=authority.prepare(g.kg_actor,{'drafts':[{'draft_id':did,'revision':data.get('expected_revision')}],'dataset_id':data.get('dataset_id','unified-business'),'version':data.get('version',1)})
        return response(manifest)
    @bp.post('/drafts/<did>/publish')
    def publish_single(did):
        admin();data=body();data['drafts']=[{'draft_id':did,'revision':data.get('expected_revision')}];return response(authority.publish(g.kg_actor,data),201)
    @bp.post('/releases')
    def publish():admin();return response(authority.publish(g.kg_actor,body()),201)
    @bp.post('/validate')
    def validate_release():
        _,manifest=authority.prepare(g.kg_actor,body());return response(manifest)
    @bp.post('/releases/<rid>/native-views')
    def native_view(rid):
        admin();data=body()
        if set(data)!={'consumer'}:fail('SERVER_OWNED_QUALIFICATION','只允许指定consumer，模型/来源/资格由服务端核对。',400)
        from .native_views import seal_legacy_view
        try:return response(seal_legacy_view(authority,g.kg_actor,rid,data['consumer']),201)
        except (OSError,ImportError) as error:fail('MODEL_RESOURCE_UNAVAILABLE','本地原生视图或模型依赖不可用：'+str(error))
    @bp.post('/releases/<rid>/binding-set')
    def binding(rid):admin();return response(authority.bind(g.kg_actor,rid),201)
    @bp.post('/releases/<rid>/health')
    def health(rid):
        admin();authority.get(g.kg_actor,rid);data=body()
        if data.get('state') not in ('valid','quarantined') or not isinstance(data.get('reason'),str) or not 1<=len(data['reason'].strip())<=2000:fail('INVALID_HEALTH','请指定状态并填写1—2000字符的原因。',400)
        operation='release_health:'+rid
        with repository.connect() as db:
            db.execute('BEGIN IMMEDIATE');old=authority._idem(db,g.kg_actor,operation,data)
            if old:return response(old)
            db.execute('UPDATE kg_release_health SET state=?,reason=? WHERE release_id=?',(data['state'],data['reason'],rid));result={'release_id':rid,'state':data['state'],'reason':data['reason']};authority._commit(db,g.kg_actor,operation,data,result)
        return response(result)
    @bp.post('/activations')
    def activate():admin();return response(authority.route(g.kg_actor,body()))
    @bp.post('/rollbacks')
    def rollback():admin();return response(authority.route(g.kg_actor,body(),True))
    @bp.get('/active')
    def active():
        with repository.connect() as db:row=db.execute("SELECT a.revision,a.binding_id,b.release_id FROM kg_active_routes a JOIN kg_binding_sets b USING(binding_id) WHERE channel='default'").fetchone()
        if row:authority.get(g.kg_actor,row['release_id'])
        return response(dict(row) if row else None)
    @bp.post('/read-tickets')
    def ticket():return response(authority.ticket(g.kg_actor,body()),201)
    @bp.get('/read-tickets/<tid>')
    def ticket_get(tid):
        with repository.connect() as db:row=db.execute('SELECT payload_json FROM kg_read_tickets WHERE ticket_id=? AND owner_id=?',(tid,g.kg_actor)).fetchone()
        if not row:fail('TICKET_NOT_FOUND','票据不存在。',404)
        return response(json.loads(row[0]))
    app.register_blueprint(bp);app.extensions['knowledge_graph_releases']=authority
    return authority
