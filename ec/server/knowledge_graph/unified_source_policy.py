"""Published extracted knowledge is the only source for new patent business calculations.

Read-only historical records and the trained model's internal reference are retained;
the old simulated business store cannot submit any new calculation.
"""
def install_source_policy(app,users_provider):
    from flask import request,jsonify
    from flask_jwt_extended import verify_jwt_in_request,get_jwt_identity
    @app.before_request
    def source_policy():
        path=request.path
        legacy_post=request.method=='POST' and (path in ('/api/dispatch/runs','/api/carbon-factor/runs','/api/dispatch/train-jobs') or path.startswith('/api/dispatch/models/') and path.endswith('/predict'))
        legacy_download=request.method=='GET' and path.startswith('/api/dispatch/examples/')
        old_listing=request.method=='GET' and path in ('/api/dispatch/datasets','/api/dispatch/examples','/api/carbon-factor/datasets')
        overrides=request.method=='POST' and path in ('/api/dispatch/unified/runs','/api/dispatch/unified/validate')
        old_upload=request.method=='POST' and path in ('/api/dispatch/documents/preview','/api/dispatch/unified/documents/preview')
        if not (legacy_post or old_listing or overrides or old_upload or legacy_download):return
        try:verify_jwt_in_request()
        except Exception:return jsonify(success=False,data=None,error={'code':'UNAUTHENTICATED','message':'请先登录。'}),401
        user=users_provider().get(get_jwt_identity())
        if not user or user.get('status')!='approved':return jsonify(success=False,data=None,error={'code':'FORBIDDEN','message':'账号未获批准。'}),403
        if legacy_post or old_upload or legacy_download:return jsonify(success=False,data=None,error={'code':'UNIFIED_GRAPH_REQUIRED','message':'新计算只从资料抽取后的统一知识图谱取数；请先完善、发布并选择图谱版本。原记录仅供历史查看，不再启用旧仿真业务数据。'}),409
        if old_listing:return jsonify(success=True,data=[],error=None)
        body=request.get_json(silent=True)
        if isinstance(body,dict) and (body.get('input_document') or body.get('overrides') and (not isinstance(body['overrides'],dict) or set(body['overrides'])-{'demand_kwh'})):return jsonify(success=False,data=None,error={'code':'GRAPH_OPERANDS_REQUIRED','message':'业务数值必须来自所选统一图谱；请回到资料完善页修改后发布新版本，不在调度表单中替换。'}),409
