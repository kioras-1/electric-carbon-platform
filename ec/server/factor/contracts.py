"""Read versioned interface documents; validate query conditions, never inject data."""
from datetime import datetime,timedelta
import json
import re

class QueryError(ValueError):
    pass

def read_contract(directory,name):
    if name not in ('api-v1.json','domain-v1.json','formulas-v1.json','formulas-v2.json','query-v1.schema.json','dataset-v1.schema.json','model-v1.json','training-v1.json','attributes-v1.json','jobs-v1.json'):
        raise KeyError('未知契约')
    return json.loads((directory/name).read_text(encoding='utf-8'))

def validate_query(body):
    if not isinstance(body,dict):raise QueryError('查询必须为 JSON 对象')
    required={'dataset_id','dataset_version','target_id','target_type','time_start','time_end','factor_type','granularity','boundary_id'}
    if set(body)!=required:raise QueryError('查询字段缺失或包含额外字段；本接口只接收查询条件，不接收发电、排放或文件输入')
    for key in ('dataset_id','target_id'):
        if not isinstance(body[key],str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}',body[key]):raise QueryError(key+' 格式无效')
    if type(body['dataset_version']) is not int or body['dataset_version']<1:raise QueryError('数据版本必须是正整数')
    for key,values in [('target_type',('region','plant')),('factor_type',('direct','average','both')),('granularity',('hour','day','interval'))]:
        if body[key] not in values:raise QueryError(key+' 不在首版支持范围')
    if body['target_type']=='plant' and body['factor_type']!='direct':raise QueryError('首版电厂查询仅支持直接因子；调入修正针对区域')
    if body['boundary_id']!='simulation-generation-co2-v1':raise QueryError('首版只支持仿真发电 CO2 口径，不接受 CO2e 自动转换')
    times=[]
    for key in ('time_start','time_end'):
        if not isinstance(body[key],str):raise QueryError('时间必须为带 +08:00 时区的 ISO 字符串')
        try:value=datetime.fromisoformat(body[key])
        except ValueError as error:raise QueryError('时间格式无效') from error
        if value.utcoffset()!=timedelta(hours=8) or value.minute or value.second or value.microsecond:raise QueryError('首版查询时间必须为 +08:00 的整点')
        times.append(value)
    if not timedelta(0)<times[1]-times[0]<=timedelta(days=7):raise QueryError('查询结束时间必须晚于开始时间，首版最多 7 天')
    if body['granularity']=='day' and (times[0].hour or times[1].hour):raise QueryError('日粒度查询需从零点到零点；其他范围使用 interval')
    return dict(body)
