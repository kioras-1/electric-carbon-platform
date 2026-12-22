"""Explicit checks for stage-5 inputs. Never fills model selections or computes factors."""
from collections import defaultdict
from datetime import datetime,timedelta
import math

HOUR=timedelta(hours=1)

class PreparationError(ValueError):
    def __init__(self,code,message,**details):
        super().__init__(message);self.code=code;self.details=details

def require(test,code,message,**details):
    if not test:raise PreparationError(code,message,**details)

def clock(value,record_id=None):
    try:t=datetime.fromisoformat(value)
    except (TypeError,ValueError):raise PreparationError('RESOLUTION_MISMATCH','时间字段无法解析',record_id=record_id,value=value)
    require(t.utcoffset()==timedelta(hours=8) and t.minute==t.second==t.microsecond==0,
            'RESOLUTION_MISMATCH','原始记录必须为+08:00整点；不插值',record_id=record_id,value=value)
    return t

def number(row,key,unit=None,maximum=None):
    value=row.get(key)
    require(type(value) in (int,float) and math.isfinite(value) and value>=0 and (maximum is None or value<=maximum),
            'INVALID_VALUE','关键变量缺失、非有限、负数或超出范围',record_id=row.get('record_id'),field=key,value=value)
    return float(value)

def check_units(row,units,boundary,sources):
    require(row.get('boundary_id')==boundary,'BOUNDARY_MISMATCH','记录口径与查询不一致，不转换CO2e',record_id=row.get('record_id'))
    require(row.get('source_id') in sources and row.get('source_type')=='simulation',
            'SOURCE_MISMATCH','记录缺少有效仿真来源',record_id=row.get('record_id'))
    for field,expected in units.items():
        require(row.get(field)==expected,'UNIT_MISMATCH','单位不符；首版不做隐式换算',record_id=row.get('record_id'),field=field,expected=expected,actual=row.get(field))

class Topology:
    def __init__(self,data):
        self.entities={e['id']:e for e in data['entities']};self.parent={};self.unit_parent={};self.flow_relations={};self.relation_ids=[]
        require(len(self.entities)==len(data['entities']),'DATASET_TOPOLOGY_INVALID','实体ID重复')
        seen=set()
        for r in data['relations']:
            a,b=r['source_id'],r['target_id'];kind=r['relation']
            require(a in self.entities and b in self.entities and r['id'] not in seen,'DATASET_TOPOLOGY_INVALID','关系引用错误或重复')
            seen.add(r['id'])
            if kind=='BELONGS_TO':
                valid=(self.entities[a]['kind']=='plant' and self.entities[b].get('region_level')=='district') or (self.entities[a].get('region_level')=='district' and self.entities[b].get('region_level')=='city')
                require(a not in self.parent and valid,
                        'DATASET_TOPOLOGY_INVALID','空间父级重复或类型错误')
                self.parent[a]=b
            elif kind=='HAS_UNIT':
                require(b not in self.unit_parent and self.entities[a]['kind']=='plant' and self.entities[b]['kind']=='unit',
                        'DATASET_TOPOLOGY_INVALID','机组父级重复或类型错误')
                self.unit_parent[b]=a
            elif kind=='IMPORTS_FROM':
                pair=(b,a) # physical source -> recipient, opposite to IMPORTS_FROM.
                require(pair not in self.flow_relations and a!=b and self.entities[a].get('region_level')=='district' and self.entities[b].get('region_level') in ('district','external'),
                        'DATASET_TOPOLOGY_INVALID','调入边方向或空间类型错误')
                self.flow_relations[pair]=r['id']
        for entity in self.parent:self.within(entity,entity,check_cycle=True)
        require(set(self.parent)=={i for i,e in self.entities.items() if e['kind']=='plant' or e.get('region_level')=='district'},'DATASET_TOPOLOGY_INVALID','电厂或分区空间归属缺失')
        require(set(self.unit_parent)=={i for i,e in self.entities.items() if e['kind']=='unit'},'DATASET_TOPOLOGY_INVALID','机组归属缺失')

    def within(self,entity,target,check_cycle=False):
        seen=set();found=False
        while True:
            require(entity not in seen,'DATASET_TOPOLOGY_INVALID','空间归属存在循环')
            seen.add(entity);found=found or entity==target
            if entity not in self.parent:return found
            entity=self.parent[entity]

    def units(self,target):return {u for u,p in self.unit_parent.items() if self.within(p,target)}
    def districts(self,target):return {i for i,e in self.entities.items() if e.get('region_level')=='district' and self.within(i,target)}

class Records:
    """Indexes only applicable owner/window records. Duplicates/coarse overlaps are errors."""
    def __init__(self,data,start,end):
        self.data=data;self.start=start;self.end=end;self.used={};self.roles=defaultdict(set);self.index_cache={}
        self.sources={s['id']:s for s in data['sources']};self.missing=[];self.checked=defaultdict(set)

    def index(self,collection,owners,key_fields):
        cache=(collection,tuple(sorted(owners,key=repr)),tuple(key_fields))
        if cache in self.index_cache:return self.index_cache[cache]
        result={}
        for row in self.data[collection]:
            owner=tuple(row.get(k) for k in key_fields[:-1])
            if owner not in owners:continue
            a=clock(row.get('time_start'),row.get('record_id'));b=clock(row.get('time_end'),row.get('record_id'))
            if not a<self.end or not b>self.start:continue
            require(b-a==HOUR,'RESOLUTION_MISMATCH','粗粒度或重叠记录不能拆成小时观测',record_id=row.get('record_id'),collection=collection)
            key=(*owner,a.isoformat())
            require(key not in result,'DUPLICATE_RECORD','同一实体/交换与小时出现重复记录',collection=collection,key=key)
            result[key]=row
        self.index_cache[cache]=result;return result

    def need(self,index,key,collection,role):
        row=index.get(key)
        self.checked[collection].add(key)
        if row is None:self.missing.append(dict(collection=collection,key=list(key),role=role));return None
        self.keep(collection,row,role);return row

    def keep(self,collection,row,role):
        rid=row.get('record_id');require(isinstance(rid,str) and rid,'INVALID_VALUE','记录缺少ID')
        if rid in self.used:
            require(self.used[rid]['collection']==collection and self.used[rid]['record']==row,'DUPLICATE_RECORD','同一记录ID指向不同内容',record_id=rid)
        else:self.used[rid]=dict(collection=collection,record=dict(row))
        self.roles[rid].add(role)

    def finish_coverage(self):
        if self.missing:raise PreparationError('DATA_COVERAGE_INCOMPLETE','所需小时记录不完整；缺失不能视为零',missing_cells=self.missing)

    def validate(self,row,units):check_units(row,units,self.data['boundary_id'],self.sources)
