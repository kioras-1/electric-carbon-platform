"""Draft-only source enrichment and conformance API; no release/activation endpoint."""
from pathlib import Path
import copy,json,uuid
from flask import Blueprint,Response,jsonify,request,g
from .repository import KnowledgeError,dumps,digest
from .business_mapping import build_mapping,RES

def install_business_routes(bp,repository,owner):
    prefix='/api/knowledge-graph/drafts/<did>/business'
    def body():
        value=request.get_json(silent=True)
        if not isinstance(value,dict):raise ValueError('请输入JSON对象。')
        return value
    def current(did,revision):
        draft=repository.get(owner(),did)
        if type(revision)!=int or draft['revision']!=revision:raise KnowledgeError('REVISION_CONFLICT','草稿已改变，请刷新后重试。',409)
        return draft
    def strip(draft):return {k:v for k,v in draft.items() if k not in ('id','revision','state','published','created_at','updated_at')}
    def check_inputs(draft):
        config=draft.get('business_inputs',{})
        entries=config.get('sources') or ([{'source_file_id':draft['source_file_id'],'filename':draft.get('source_filename',''),'kind':'document'}] if draft.get('source_file_id') else [])
        output=[]
        for entry in entries:
            raw,meta=repository.source(owner(),entry['source_file_id'])
            output.append((raw,{**entry,'filename':meta['filename']}))
        if not output:raise ValueError('请先关联业务文件或提交人工补充。')
        return output
    def view(draft):
        try:
            result=repository.business_result(owner(),draft['id']);check_inputs(draft)
            return {'available':True,'run_id':result['run_id'],'draft_revision':result['draft_revision'],'stale':result['stale'],'summary':result['summary']}
        except KnowledgeError as error:
            if error.code!='BUSINESS_RESULT_NOT_FOUND':raise
            return {'available':False,'stale':False}
    @bp.get('/api/knowledge-graph/business/options')
    def options():
        registry=json.loads((RES/'identity-registry.json').read_text(encoding='utf-8'))
        return jsonify(success=True,data={'mapping_version':'business-mapping-v1','entities':registry['entities'],
            'contexts':[{'namespace':'dispatch_v1','external_dataset_id':'sim-20261208-a593452dac84','label':'三厂联合调度场景'},
                        {'namespace':'factor_v1','external_dataset_id':'factor-demo-v1','label':'地区发电与调入核算场景'},
                        {'namespace':'member_dataset','external_dataset_id':'uploaded-documents','label':'其他文档（需明确实体身份）'}],
            'publication_enabled':False,'reference_scope_note':registry['scope_note']})
    @bp.get(prefix)
    def state(did):
        draft=repository.get(owner(),did)
        return jsonify(success=True,data={'draft_id':did,'revision':draft['revision'],'inputs':draft.get('business_inputs',{}),'last_config':draft.get('business_config'),
                                           'preparation':view(draft),'published':False,'ready_for_patents':False})
    @bp.post(prefix+'/sources')
    def sources(did):
        try:revision=int(request.form.get('revision',''))
        except ValueError:raise KnowledgeError('REVISION_REQUIRED','请选择当前草稿修订。',409)
        draft=current(did,revision);uploads=request.files.getlist('files') or request.files.getlist('file')
        if not uploads or len(uploads)>50:raise ValueError('一次请选择1到50个业务文件。')
        entries=copy.deepcopy(draft.get('business_inputs',{}).get('sources',[]));added=[];known={e['sha256'] for e in entries}
        for upload in uploads:
            name=(upload.filename or '').replace('\\','/').split('/')[-1][:255]
            if Path(name).suffix.lower() not in ('.csv','.xlsx','.xlsm','.docx','.pdf','.txt','.md','.json','.png','.jpg','.jpeg','.tif','.tiff','.bmp','.webp'):raise ValueError('不支持的业务资料格式：'+name)
            raw=upload.read(15*1024*1024+1)
            if not raw or len(raw)>15*1024*1024:raise ValueError('文件不能为空且单文件最大15MB。')
            sha=digest(raw)
            if sha in known:continue
            src=repository.put_source(owner(),raw,name);entry={**src,'kind':'document','data_nature':'unknown'};entries.append(entry);added.append(entry);known.add(sha)
        if not added:return jsonify(success=True,data={'revision':draft['revision'],'added':0,'sources':entries,'duplicate_only':True})
        payload=strip(draft);payload['business_inputs']={'sources':entries};payload['sources']=payload.get('sources',[])+added
        saved=repository.save(owner(),payload,did,revision,'attach_business_sources')
        return jsonify(success=True,data={'revision':saved['revision'],'added':len(added),'sources':entries,'published':False})
    @bp.delete(prefix+'/sources/<source_id>')
    def remove_source(did,source_id):
        data=body();draft=current(did,data.get('revision'));entries=draft.get('business_inputs',{}).get('sources',[])
        if not any(e['source_file_id']==source_id for e in entries):raise KnowledgeError('SOURCE_NOT_FOUND','业务资料不在此草稿中。',404)
        payload=strip(draft);payload['business_inputs']={'sources':[e for e in entries if e['source_file_id']!=source_id]}
        saved=repository.save(owner(),payload,did,data['revision'],'detach_business_source')
        return jsonify(success=True,data={'revision':saved['revision'],'original_source_retained':True})
    @bp.post(prefix+'/supplement')
    def supplement(did):
        data=body();draft=current(did,data.get('revision'));note=str(data.get('note','')).strip();rows=data.get('collections')
        allowed={'entities','relations','capacity_records','demand_records','generation_records','fuel_records','transfer_records','external_factor_records','emission_parameter_records','scope_declarations','fuel_inventory'}
        if not note or not isinstance(rows,dict) or not rows or set(rows)-allowed or any(not isinstance(v,list) or len(v)>2000 for v in rows.values()):raise ValueError('人工补充需说明原因，并按业务集合提交记录数组（每集合最多2000条）。')
        raw=dumps(rows).encode();src=repository.put_source(owner(),raw,'人工业务补充.json');entry={**src,'kind':'manual','note':note,'data_nature':'unknown'}
        payload=strip(draft);entries=payload.get('business_inputs',{}).get('sources',[])
        if not entries and draft.get('source_file_id'):
            _,original=repository.source(owner(),draft['source_file_id'])
            entries=[{'source_file_id':draft['source_file_id'],'filename':original['filename'],'sha256':original['sha256'],'kind':'document','data_nature':'unknown'}]
        if any(e.get('sha256')==src['sha256'] and e.get('note')==note for e in entries):return jsonify(success=True,data={'revision':draft['revision'],'duplicate_only':True})
        payload['business_inputs']={'sources':entries+[entry]};payload['sources']=payload.get('sources',[])+[entry]
        saved=repository.save(owner(),payload,did,data['revision'],'manual_business_supplement')
        return jsonify(success=True,data={'revision':saved['revision'],'source':entry,'published':False})
    @bp.post(prefix+'/prepare')
    def prepare(did):
        data=body();draft=current(did,data.get('revision'));config=data.get('config')
        if not isinstance(config,dict):raise ValueError('请输入完整业务映射设置。')
        config=copy.deepcopy(config);config['dataset_id']='business-'+did
        files=check_inputs(draft);result=build_mapping(config,files)
        previous=draft.get('business_preparation',{})
        if previous:
            old=repository.business_result(owner(),did)
            if not old['stale'] and old['summary']['canonical_sha256']==result['summary']['canonical_sha256'] and draft.get('business_config')==config:
                return jsonify(success=True,data={'revision':draft['revision'],'run_id':old['run_id'],'unchanged':True,'summary':old['summary'],'published':False})
        run_id='mapping-'+uuid.uuid4().hex;payload=strip(draft)
        existing={s['sha256'] for s in payload.get('sources',[])}
        for artifact in result.get('provenance_artifacts',[]):
            if artifact['sha256'] in existing:continue
            src=repository.put_source(owner(),artifact['text'].encode('utf-8'),artifact['filename']);src['kind']=artifact['kind']
            payload.setdefault('sources',[]).append(src);existing.add(src['sha256'])
        payload.update(business_config=config,business_preparation={'run_id':run_id,'canonical_sha256':result['summary']['canonical_sha256'],'published':False})
        saved=repository.save(owner(),payload,did,data['revision'],'prepare_business_mapping',business_result=result)
        return jsonify(success=True,data={'revision':saved['revision'],'run_id':run_id,'summary':result['summary'],'published':False,'ready_for_patents':False})
    @bp.post(prefix+'/source-nature')
    def source_nature(did):
        # Explicit manual provenance declaration; never silently relabel uploaded bytes.
        data=body();draft=current(did,data.get('revision'));nature=data.get('data_nature');note=str(data.get('note','')).strip()
        if nature not in ('unknown','simulated','observed','mixed') or not 1<=len(note)<=2000:raise ValueError('请明确资料性质并填写核对依据。')
        ids=data.get('source_ids')
        if not isinstance(ids,list) or not ids or len(ids)>50:raise ValueError('请选择1—50个已关联来源。')
        payload=strip(draft);entries=copy.deepcopy(payload.get('business_inputs',{}).get('sources',[]));known={e['source_file_id'] for e in entries}
        if set(ids)-known:raise KnowledgeError('SOURCE_NOT_FOUND','声明的来源不在草稿中。',404)
        declaration={'data_nature':nature,'source_ids':ids,'note':note,'declaration_kind':'manual_source_nature_confirmation','not_original_text_extraction':True}
        src=repository.put_source(owner(),dumps(declaration).encode(),'资料性质人工确认.json')
        for entry in entries:
            if entry['source_file_id'] in ids:entry.update(data_nature=nature,nature_declaration={'source_file_id':src['source_file_id'],'sha256':src['sha256'],'note':note})
        entries.append({**src,'kind':'manual','note':'资料性质人工确认：'+note,'data_nature':nature})
        payload['business_inputs']={'sources':entries};payload['sources']=payload.get('sources',[])+[src]
        saved=repository.save(owner(),payload,did,data['revision'],'declare_source_nature')
        return jsonify(success=True,data={'revision':saved['revision'],'declaration':declaration,'source':src,'requires_reprepare':True})
    @bp.get(prefix+'/result')
    def result(did):
        draft=repository.get(owner(),did);check_inputs(draft);value=repository.business_result(owner(),did,request.args.get('run_id'))
        if request.args.get('view')=='mappings':return jsonify(success=True,data={'run_id':value['run_id'],'stale':value['stale'],'entities':value['canonical']['entities'],'bindings':value['canonical']['legacy_bindings'],'sources':value['canonical']['sources']})
        if request.args.get('download')=='1':return Response(dumps(value['canonical']),content_type='application/json; charset=utf-8',headers={'Content-Disposition':'attachment; filename="unified-business-candidate.json"','Cache-Control':'no-store'})
        return jsonify(success=True,data=value)

