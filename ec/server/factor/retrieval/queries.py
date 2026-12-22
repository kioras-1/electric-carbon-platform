"""Structured query -> controlled Chinese expression, without loading any model."""
from datetime import datetime,timedelta
from factor.contracts import validate_query,QueryError
from factor.knowledge.generator import digest

TEMPLATES={
 'imperative':'计算{target}在{start}至{end}的{factor}，以{grain}展示。',
 'question':'{start}到{end}，{target}的{factor}是多少？按{grain}查询。',
 'lookup':'请查询{target}的{factor}，时间从{start}到{end}，粒度为{grain}。',
 'analysis':'对{target}开展{grain}分析，给出{start}至{end}的{factor}。',
 'period_first':'在时间区间[{start}，{end})内，求{target}对应的{factor}，按{grain}汇总。',
 'report':'针对{target}，输出{start}至{end}期间的{factor}，采用{grain}结果。'
}
SPLITS={
 'train':dict(day_indices=[0,1,2,3],templates=['imperative','question','lookup','analysis']),
 'validation':dict(day_indices=[4,5],templates=['period_first']),
 'test':dict(day_indices=[6],templates=['report'])
}
FACTOR_TEXT={'direct':'本地直接碳排放因子','average':'考虑调入电力的平均碳排放因子','both':'直接与调入修正后的平均碳排放因子'}
GRAIN_TEXT={'hour':'小时','day':'自然日','interval':'区间'}

def normalize_query(data,body):
    query=validate_query(body)
    for key in ('time_start','time_end'):query[key]=datetime.fromisoformat(query[key]).isoformat()
    if (query['dataset_id'],query['dataset_version'],query['boundary_id'])!=(data['dataset_id'],data['version'],data['boundary_id']):
        raise QueryError('查询与所选数据版本/口径不一致')
    entity=next((e for e in data['entities'] if e['id']==query['target_id']),None)
    if entity is None or entity['kind']!=query['target_type']:raise QueryError('目标实体不存在或类型不匹配')
    if entity.get('region_level')=='external':raise QueryError('首版外部区域只作为来源，不作为交互查询目标')
    if not datetime.fromisoformat(data['period_start'])<=datetime.fromisoformat(query['time_start'])<datetime.fromisoformat(query['time_end'])<=datetime.fromisoformat(data['period_end']):
        raise QueryError('查询超出图谱数据的实际覆盖范围')
    return query

def render_query(data,body,template_id='imperative'):
    query=normalize_query(data,body)
    if template_id not in TEMPLATES:raise QueryError('不支持的查询表达模板')
    name=next(e['name'] for e in data['entities'] if e['id']==query['target_id'])
    return dict(query=query,query_text=TEMPLATES[template_id].format(target=name,start=query['time_start'],end=query['time_end'],factor=FACTOR_TEXT[query['factor_type']],grain=GRAIN_TEXT[query['granularity']]),template_id=template_id)

def semantic_group_id(data,query,dataset_sha=None):
    # Equivalent day/interval presentations of the exact same task share a group.
    return 'q-'+digest(dict(dataset_sha256=dataset_sha or digest(data),target_id=query['target_id'],factor_type=query['factor_type'],time_start=query['time_start'],time_end=query['time_end']))[:24]

def query_specs(data):
    targets=sorted((e for e in data['entities'] if e['kind']=='plant' or (e['kind']=='region' and e['region_level']!='external')),key=lambda e:e['id'])
    start=datetime.fromisoformat(data['period_start'])
    for split,definition in SPLITS.items():
        for day in definition['day_indices']:
            base=start+timedelta(days=day)
            windows=[(base+timedelta(hours=h),base+timedelta(hours=h+1),'hour') for h in (0,6,12,18)]
            windows += [(base,base+timedelta(days=1),'day'),(base+timedelta(hours=9),base+timedelta(hours=15),'interval')]
            for a,b,grain in windows:
                for entity in targets:
                    for kind in ('direct',) if entity['kind']=='plant' else ('direct','average','both'):
                        query=dict(dataset_id=data['dataset_id'],dataset_version=data['version'],target_id=entity['id'],target_type=entity['kind'],time_start=a.isoformat(),time_end=b.isoformat(),factor_type=kind,granularity=grain,boundary_id=data['boundary_id'])
                        yield split,definition['templates'],normalize_query(data,query)
