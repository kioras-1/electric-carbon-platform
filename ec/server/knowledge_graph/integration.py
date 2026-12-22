"""C2 authentication and member-page protocol adapter for the unified draft authority."""
from pathlib import Path
from collections import Counter
import copy,json,hashlib
from flask import Blueprint,Response,g,jsonify,request,stream_with_context
from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
from werkzeug.exceptions import RequestEntityTooLarge
from .repository import DraftRepository,KnowledgeError,dumps
from . import extraction, neo4j_projection
from .member.entity_rules import _dedupe_entities,VALID_DATASET_CATEGORIES

ALLOWED={'.pdf','.docx','.xlsx','.csv','.txt','.md','.png','.jpg','.jpeg','.tif','.tiff','.bmp','.webp','.doc','.xls','.ppt','.pptx','.rtf','.odt','.ods','.odp'}
MAX_UPLOAD=15*1024*1024

def install_knowledge_graph(app,data_dir,users_provider):
    repository=DraftRepository(Path(data_dir)/'knowledge_graph')
    bp=Blueprint('knowledge_graph',__name__)
    def owner():return g.knowledge_owner
    @bp.before_request
    def authorize():
        try:verify_jwt_in_request()
        except Exception:return jsonify(success=False,code='UNAUTHENTICATED',message='请登录后使用文档知识抽取。'),401
        who=get_jwt_identity();user=users_provider().get(who)
        if not user or user.get('status')!='approved':return jsonify(success=False,code='FORBIDDEN',message='账号未获批准或已失效。'),403
        g.knowledge_owner=who
    @bp.errorhandler(KnowledgeError)
    def knowledge_error(e):return jsonify(success=False,code=e.code,message=str(e)),e.status
    @bp.errorhandler(ValueError)
    def value_error(e):return jsonify(success=False,code='INVALID_INPUT',message=str(e)),400
    @bp.errorhandler(RequestEntityTooLarge)
    def too_large(e):return jsonify(success=False,code='FILE_TOO_LARGE',message='文件最大15MB。'),413
    def body():
        data=request.get_json(silent=True)
        if not isinstance(data,dict):raise ValueError('请提交JSON对象。')
        return data
    def upload_source():
        upload=request.files.get('file')
        if not upload or not upload.filename:raise ValueError('请选择文档。')
        name=upload.filename.replace('\\','/').split('/')[-1][:255]
        if Path(name).suffix.lower() not in ALLOWED:raise ValueError('不支持此文件格式，请使用PDF、Word、Excel、CSV、文本或图片。')
        raw=upload.read(MAX_UPLOAD+1)
        if not raw:raise ValueError('上传文件为空。')
        if len(raw)>MAX_UPLOAD:raise KnowledgeError('FILE_TOO_LARGE','文件最大15MB。',413)
        source=repository.put_source(owner(),raw,name)
        return raw,name,source
    def source_info(sid):
        raw,meta=repository.source(owner(),sid)
        return raw,meta['filename'],{'source_file_id':sid,'filename':meta['filename'],'sha256':meta['sha256'],'source_kind':'document_upload','authenticity':'unverified'}
    def summary(payload):
        entities=payload.get('entities',[]);graph=payload.get('graph',{'nodes':[],'edges':[]})
        counts=Counter(k for e in graph['edges'] for k in e.get('kinds',[]))
        return {**payload,'entity_count':len(entities),'counts':{'total':len(entities),**{k:sum(e.get('category')==k for e in entities) for k in ('factor','variable','table')}},
                'complete_graph':bool(graph['edges']),'table_relation_count':counts['table'],'text_relation_count':counts['text'],'formula_relation_count':counts['formula'],
                'has_formula_relations':bool(counts['formula']),
                'has_source_file':bool(payload.get('source_file_id')),'storage_backend':'local_authority','ready_for_patents':False,'published':False}
    def save_payload(payload,did=None,revision=None,operation='save_draft'):
        # Strip transport metadata; only the authority assigns identity/revision/state.
        value={k:v for k,v in payload.items() if k not in {'id','revision','state','published','created_at','updated_at','deleted'}}
        return summary(repository.save(owner(),summary(value),did,revision,operation))
    @bp.get('/api/entity-extract/status')
    def status():
        models=extraction.model_status()
        ollama=models.get('ollama') or {}
        llm_desc='实体：spaCy + 去噪；表格/公式：列对MLP + ' + (f"Qwen2.5-VL({ollama.get('vision_model','')})" if ollama.get('vision_ready') else '规则兜底')
        return jsonify(success=True,storage=repository.storage(),models=models,local_ner_ready=models['spacy_ner']['ready'],
                       llm_model=llm_desc,dataset_count=len(repository.list(owner())))
    @bp.post('/api/entity-extract/sync-neo4j')
    def sync_neo4j():
        drafts=[summary(p) for p in repository.list(owner())]
        result=neo4j_projection.sync_all(drafts,owner_id=owner())
        return jsonify(success=True,**result,storage=repository.storage())
    @bp.post('/api/entity-extract/read-file')
    def read_file():
        raw,name,src=upload_source()
        _,pages,warnings=extraction.parse(raw,name,enable_vision_for_entities=True);text=extraction.page_text(pages)
        return jsonify(success=True,filename=name,source_file_id=src['source_file_id'],source=src,text=text[:500000],
                       truncated=len(text)>500000,total_characters=len(text),warnings=warnings+(['图片OCR请核对时间、单位和表格后再使用。'] if Path(name).suffix.lower() in {'.png','.jpg','.jpeg','.tif','.tiff','.bmp','.webp'} else []))
    @bp.post('/api/entity-extract/upload-companion')
    def upload_companion():
        file=request.files.get('file')
        if file is None or not file.filename:raise ValueError('请选择配套业务资料文件。')
        name=Path(file.filename).name;suffix=Path(name).suffix.lower()
        if suffix not in ALLOWED|{'.json'}:raise ValueError('不支持的配套业务文件格式。')
        raw=file.read(MAX_UPLOAD+1)
        if not raw or len(raw)>MAX_UPLOAD:raise ValueError('配套业务文件不能为空且不能超过15MB。')
        src=repository.put_source(owner(),raw,name)
        return jsonify(success=True,filename=name,source_file_id=src['source_file_id'],source=src)
    @bp.post('/api/entity-extract/extract')
    def extract():
        data=body();result=extraction.entities(data.get('text',''),data.get('mode','auto'))
        # Server-owned inference record; client claims cannot turn a rule fallback into model inference.
        src=repository.put_source(owner(),data['text'].encode('utf-8'),'实体抽取输入文本.txt')
        result['input_source']=src
        evidence={k:v for k,v in result.items() if k!='entities'}
        evidence['entity_payload_sha256']=hashlib.sha256(dumps(result['entities']).encode()).hexdigest()
        with repository.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS extraction_runs(run_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,report_json TEXT NOT NULL)')
            db.execute('INSERT INTO extraction_runs VALUES(?,?,?)',(src['source_file_id'],owner(),dumps(evidence)))
        result['extraction_run_id']=src['source_file_id']
        return jsonify(success=True,**result)
    @bp.get('/api/entity-extract/datasets')
    def datasets():
        rows=[summary(p) for p in repository.list(owner())]
        if request.args.get('summary')=='1':rows=[{k:v for k,v in row.items() if k in ('id','name','revision','updated_at','business_preparation','complete_graph','entity_count')} for row in rows]
        return jsonify(success=True,datasets=rows,storage=repository.storage())
    @bp.get('/api/entity-extract/datasets/<did>')
    def dataset(did):return jsonify(success=True,dataset=summary(repository.get(owner(),did)),storage=repository.storage())
    def save_dataset(did=None):
        data=body();name=str(data.get('name','')).strip()
        if not name or len(name)>120:raise ValueError('数据集名称需要1—120个字符。')
        category=data.get('category','mixed')
        if category not in VALID_DATASET_CATEGORIES:raise ValueError('实体类别不合法。')
        if not isinstance(data.get('entities'),list) or len(data['entities'])>20000:raise ValueError('实体列表无效或超过20000个。')
        items=_dedupe_entities(data['entities'])
        if not items:raise ValueError('请选择至少一个有效实体。')
        previous=repository.get(owner(),did) if did else {}
        sources=previous.get('sources',[]).copy()
        sid=data.get('source_file_id') or previous.get('source_file_id','')
        if sid:
            _,_,src=source_info(sid)
            if not any(s['source_file_id']==sid for s in sources):sources.append(src)
        companion_ids=[str(cid).strip() for cid in (data.get('companion_file_ids') or []) if str(cid).strip()]
        business_inputs=copy.deepcopy(previous.get('business_inputs') or {})
        biz_sources=list(business_inputs.get('sources') or [])
        if companion_ids:
            if sid and not any(s.get('source_file_id')==sid for s in biz_sources):
                _,_,main_src=source_info(sid)
                biz_sources.insert(0,{**main_src,'kind':'document'})
            for cid in companion_ids:
                _,_,csrc=source_info(cid)
                if not any(s['source_file_id']==cid for s in sources):sources.append(csrc)
                if not any(s.get('source_file_id')==cid for s in biz_sources):
                    biz_sources.append({**csrc,'kind':'document'})
            business_inputs['sources']=biz_sources
        text=data.get('source_text','')
        if not isinstance(text,str) or len(text)>500000:raise ValueError('源文本过长。')
        if text:
            typed=repository.put_source(owner(),text.encode('utf-8'),'已确认实体输入文本.txt')
            typed['source_kind']='user_confirmed_text';sources.append(typed)
            if not sid:sid=typed['source_file_id']
        report={'mode_used':'user_supplied','actual_model_inference':False}
        run=data.get('extraction_run_id')
        if run:
            with repository.connect() as db:
                row=db.execute("SELECT report_json FROM extraction_runs WHERE run_id=? AND owner_id=?",(run,owner())).fetchone()
            if row is None:raise ValueError('抽取运行记录不存在。')
            report=json.loads(row[0]);report['user_selection_or_edit']=True
        payload={**previous,'name':name,'category':category,'description':str(data.get('description',''))[:2000],
                 'entities':items,'source_text':text,'source_file_id':sid,'source_filename':source_info(sid)[1] if sid else '',
                 'sources':sources,'entity_extraction':report,'graph':previous.get('graph',{'nodes':[],'edges':[],'counts':{}}),
                 **({'business_inputs':business_inputs} if business_inputs else {})}
        saved=save_payload(payload,did,data.get('revision'),'save_entities')
        sync_info=neo4j_projection.sync_draft(saved,owner_id=owner())
        saved['saved_to_neo4j']=bool(sync_info.get('saved_to_neo4j'))
        return jsonify(success=True,dataset=saved,neo4j_sync=sync_info,storage=repository.storage()),(200 if did else 201)
    bp.add_url_rule('/api/entity-extract/datasets','create_dataset',save_dataset,methods=['POST'])
    bp.add_url_rule('/api/entity-extract/datasets/<did>','update_dataset',save_dataset,methods=['PUT'])
    @bp.delete('/api/entity-extract/datasets/<did>')
    def delete_dataset(did):
        data=body();repository.delete(owner(),did,data.get('revision'))
        neo4j_del=neo4j_projection.delete_draft(did)
        return jsonify(success=True,deleted=True,neo4j_sync=neo4j_del,storage=repository.storage())
    @bp.get('/api/entity-extract/datasets/<did>/history')
    def history(did):return jsonify(success=True,history=repository.history(owner(),did))
    @bp.get('/api/entity-extract/complete-graphs')
    def complete_graphs():return jsonify(success=True,graphs=[summary(p) for p in repository.list(owner()) if p.get('graph',{}).get('edges')],storage=repository.storage())
    @bp.get('/api/entity-extract/complete-graphs/<did>')
    def complete_graph(did):
        ds=summary(repository.get(owner(),did));graph=ds.get('graph',{'nodes':[],'edges':[],'counts':{}})
        return jsonify(success=True,graph={**graph,'dataset':{k:v for k,v in ds.items() if k!='graph'},'extraction':graph.get('extraction',{}),'published':False},storage=repository.storage())
    @bp.get('/api/entity-extract/complete-graphs/<did>/source-pdf')
    def source_pdf(did):
        ds=repository.get(owner(),did);sid=request.args.get('source_file_id') or ds.get('source_file_id')
        if sid not in {s['source_file_id'] for s in ds.get('sources',[])}:raise KnowledgeError('SOURCE_NOT_FOUND','此草稿未关联该来源。',404)
        raw,name,_=source_info(sid);pdf=extraction.normalize_pdf(raw,name)
        return Response(pdf,content_type='application/pdf',headers={'Cache-Control':'no-store'})
    @bp.route('/api/entity-extract/complete-graphs/<did>/relations',methods=['PATCH','DELETE'])
    def edit_relation(did):
        data=body();ds=repository.get(owner(),did);graph=ds['graph']
        old=data.get('old_predicate') or data.get('predicate');new=str(data.get('new_predicate','')).strip()
        if request.method=='PATCH' and (not new or len(new)>120):raise ValueError('关系名称需要1—120个字符。')
        matches=[e for e in graph['edges'] if e['subject']==data.get('subject') and e['object']==data.get('object') and old in {e.get('predicate'),e.get('refined_predicate')}]
        if data.get('from') and data.get('to'):matches=[e for e in matches if e['from']==data['from'] and e['to']==data['to']]
        if len(matches)>1:raise KnowledgeError('RELATION_AMBIGUOUS','存在多条不同时段或单位的同名关系，请指定节点身份后再修改。',409)
        if not matches:raise KnowledgeError('RELATION_NOT_FOUND','未找到关系。',404)
        if request.method=='DELETE':graph['edges']=[e for e in graph['edges'] if e not in matches]
        else:
            for e in matches:
                is_formula='formula' in (e.get('kinds') or [])
                e['refined_predicate']=new;e['refined_by']='人工微调';e['user_edited']=True
                if not is_formula:e['predicate']=new
                for ev in (e.get('evidence') or []):
                    if isinstance(ev,dict):ev['refined_relation']=new;ev['refined_by']='人工微调'
        graph['counts']=dict(Counter(k for e in graph['edges'] for k in e['kinds']))
        saved=save_payload({**ds,'graph':graph},did,data.get('revision'),'edit_relation')
        sync_info=neo4j_projection.sync_draft(saved,owner_id=owner())
        return jsonify(success=True,deleted=request.method=='DELETE',updated=request.method=='PATCH',revision=saved['revision'],neo4j_sync=sync_info,storage=repository.storage())
    def build(from_dataset=False):
        kind=request.form.get('kind','table' if from_dataset else 'all');mode=request.form.get('mode','hybrid')
        table_vision=request.form.get('table_vision','auto');formula_vision=request.form.get('formula_vision','auto')
        if kind not in {'table','text','formula','all'}:raise KnowledgeError('FEATURE_NOT_ENABLED','不支持的抽取类型。',400)
        if mode not in {'rules','hybrid','hybrid-vision','hybrid-pix2text'}:raise ValueError('请选择有效抽取模式。')
        did=request.form.get('dataset_id') if from_dataset else None
        previous=repository.get(owner(),did) if did else {}
        if from_dataset and not did:raise ValueError('请选择草稿。')
        expected=None
        if did:
            try:expected=int(request.form.get('revision',''))
            except ValueError:raise KnowledgeError('REVISION_REQUIRED','请刷新草稿后再运行。',409)
            if expected!=previous['revision']:raise KnowledgeError('REVISION_CONFLICT','草稿已改变，请刷新后重试。',409)
        if request.files.get('file') is not None:raw,name,src=upload_source()
        elif previous.get('source_file_id'):raw,name,src=source_info(previous['source_file_id'])
        else:raise ValueError('请上传对应的来源文件。')
        # Capture identity before request context ends, and pin the expected revision for the entire extraction.
        who=owner()
        def save_graph(graph):
            ds={**previous};sources=ds.get('sources',[]).copy()
            if not any(s['source_file_id']==src['source_file_id'] for s in sources):sources.append(src)
            old=ds.get('graph',{})
            stored_graph=copy.deepcopy(graph)
            replace_kinds={'text','table','formula'} if kind=='all' else {kind}
            preserved=[e for e in old.get('edges',[]) if not (set(e.get('kinds',[]))&replace_kinds)]
            if preserved:
                stored_graph['edges']=preserved+stored_graph['edges']
                nodes={n['id']:n for n in old.get('nodes',[])+stored_graph['nodes']};stored_graph['nodes']=list(nodes.values())
                stored_graph['counts']=dict(Counter(k for e in stored_graph['edges'] for k in e['kinds']))
            # Merge method_evidence into stored_graph only (do not pollute single-kind response with other modality)
            old_ev=old.get('method_evidence') if isinstance(old.get('method_evidence'),dict) else {}
            new_ev=stored_graph.get('method_evidence') if isinstance(stored_graph.get('method_evidence'),dict) else {}
            if kind!='all' and old_ev:
                merged_ev=dict(old_ev)
                merged_ev.update(new_ev)
                stored_graph['method_evidence']=merged_ev
            if kind!='table' and 'joint_extraction' not in stored_graph and old.get('joint_extraction'):
                stored_graph['joint_extraction']=old['joint_extraction']
            entities=ds.get('entities') or [{'id':n['id'],'name':n['label'],'category':'factor' if n.get('type')!='value' else 'table','unit':n.get('unit',''),'description':'文档关系候选节点','source':'document_extracted'} for n in stored_graph['nodes']]
            ds.update(name=ds.get('name') or Path(name).stem,category=ds.get('category','mixed'),description=ds.get('description',''),entities=entities,graph=stored_graph,
                      source_file_id=src['source_file_id'],source_filename=name,sources=sources)
            saved_full=save_payload(ds,did,expected,'extract_graph')
            sync_info=neo4j_projection.sync_draft(saved_full,owner_id=who)
            auto_sync=app.extensions.get('kg_automatic_sync')
            auto_result=auto_sync(who,saved_full) if callable(auto_sync) else None
            out={k:v for k,v in saved_full.items() if k!='graph'}
            if isinstance(auto_result,dict) and auto_result.get('revision'):
                out['revision']=auto_result['revision']
            out['saved_to_neo4j']=bool(sync_info.get('saved_to_neo4j'))
            out['neo4j_sync']=sync_info
            if auto_result:out['automatic_sync']=auto_result
            return out
        events=extraction.build_events(raw,name,mode,kind,src,save_graph,table_vision=table_vision,formula_vision=formula_vision)
        return Response(stream_with_context((json.dumps(e,ensure_ascii=False,allow_nan=False)+'\n' for e in events)),content_type='application/x-ndjson; charset=utf-8',headers={'Cache-Control':'no-store','X-Accel-Buffering':'no'})
    bp.add_url_rule('/api/kg/build','build',lambda:build(False),methods=['POST'])
    bp.add_url_rule('/api/kg/build-from-dataset','build_from_dataset',lambda:build(True),methods=['POST'])
    from .business_api import install_business_routes
    install_business_routes(bp,repository,owner)
    app.register_blueprint(bp)
    app.extensions['knowledge_graph_repository']=repository
    from .publication_api import install_publication
    install_publication(app,repository,users_provider)
    return repository
