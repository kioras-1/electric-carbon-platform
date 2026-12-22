"""Read-only document suitability guidance; training column examples are not business records."""
import csv,io
from urllib.parse import urlencode
from flask import Blueprint,g,jsonify
from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
from .repository import KnowledgeError
def install_guidance(app,users_provider):
    repo=app.extensions['knowledge_graph_releases'].repo;bp=Blueprint('document_guidance',__name__)
    @bp.before_request
    def auth():
        try:verify_jwt_in_request()
        except Exception:return jsonify(success=False,error={'code':'UNAUTHENTICATED','message':'请登录。'}),401
        g.guidance_actor=get_jwt_identity();user=users_provider().get(g.guidance_actor)
        if not user or user.get('status')!='approved':return jsonify(success=False,error={'code':'FORBIDDEN','message':'账号未获批准。'}),403
    @bp.errorhandler(KnowledgeError)
    def known(e):return jsonify(success=False,error={'code':e.code,'message':str(e)}),e.status
    @bp.get('/api/knowledge-graph/documents/<did>/guidance')
    def guidance(did):
        draft=repo.get(g.guidance_actor,did);training=False
        if draft.get('source_file_id'):
            raw,meta=repo.source(g.guidance_actor,draft['source_file_id'])
            if meta['filename'].lower().endswith('.csv'):
                try:
                    headers=set(next(csv.reader(io.StringIO(raw.decode('utf-8-sig'))),[]));training={'left_name','right_name','left_values','right_values','left_type','right_type','label'}<=headers
                except (UnicodeError,csv.Error):pass
        requirements={'dispatch':['已确认的地区、电厂、机组、能源和关系','带起止时刻的需求电量','同一时段机组/电厂能力上下限','有单位和边界的排放参数'],
            'direct_factor':['电厂/区域及所属机组','带时段和kWh单位的发电量','同一时段燃料量、含碳率、氧化率，或明确的CO2排放量','完整机组与燃料清单、来源记录'],
            'average_factor':['直接因子所需的本地记录','同一时段的调入来源、接收区域和电量','来源区域发电排放记录或明确的来源直接因子','完整调入清单，不能把未记录的调入视为零']}
        return jsonify(success=True,data={'draft_id':did,'training_examples':training,'business_mapping_prepared':bool(draft.get('business_preparation')),'message':'此CSV是抽取模型的列对/列类型训练样例，left_values/right_values不是可直接核算的业务时序。请另行关联实际业务资料。' if training else '文档关系图可展示，但计算还需完整业务记录、发布版本及模型资格。','requirements':requirements,'builder_url':'kg-builder.html?'+urlencode({'type':'all','dataset':did})+'#kg-business'})
    app.register_blueprint(bp)
