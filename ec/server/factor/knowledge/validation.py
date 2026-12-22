"""Validate stage-2 graph, records and coverage; not a factor calculation engine."""
from collections import Counter,defaultdict
from datetime import datetime,timedelta
import json
import re
from pathlib import Path
from jsonschema import Draft202012Validator,FormatChecker
from .generator import canonical

class DataValidationError(ValueError):pass

def validate_dataset(data,contract_dir=None):
    contracts=Path(contract_dir or Path(__file__).resolve().parents[2]/'contracts')
    def require(test,message):
        if not test:raise DataValidationError(message)
    try:canonical(data)
    except (ValueError,TypeError) as error:raise DataValidationError('数据不是有效 JSON，或含非有限数值') from error
    schema=json.loads((contracts/'dataset-v1.schema.json').read_text(encoding='utf-8'))
    error=next(Draft202012Validator(schema,format_checker=FormatChecker()).iter_errors(data),None)
    if error:raise DataValidationError('字段结构错误 '+'.'.join(map(str,error.absolute_path))+': '+error.message)
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,99}',data['dataset_id']),'dataset_id 须为可安全保存的标识')
    def clock(value):
        t=datetime.fromisoformat(value)
        require(t.utcoffset()==timedelta(hours=8) and t.minute==t.second==t.microsecond==0,'所有时间须为 +08:00 整点')
        return t
    start=clock(data['period_start']);end=clock(data['period_end'])
    domain=json.loads((contracts/'domain-v1.json').read_text(encoding='utf-8'))['planned_scope']
    require(start==clock(domain['period_start']) and end==clock(domain['period_end']),'首版数据必须覆盖约定的 168 小时窗口')
    slots={(start+timedelta(hours=i)).isoformat() for i in range(168)}
    entities={e['id']:e for e in data['entities']}
    require(len(entities)==len(data['entities']),'实体 ID 重复')
    bykind={k:{i:e for i,e in entities.items() if e['kind']==k} for k in ('region','plant','unit','energy')}
    regions=bykind['region'];plants=bykind['plant'];units=bykind['unit'];energies=bykind['energy']
    require((len(regions),len(plants),len(units),len(energies))==(5,3,12,4),'首版需要 5 空间实体、3 电厂、12 机组、4 能源')
    levels=Counter(e.get('region_level') for e in regions.values())
    require(levels=={'city':1,'district':3,'external':1},'空间层级须为 1 父城市、3 分区、1 外部供电区域')
    require(all(e['id']=='region-01' and e.get('legacy_id')=='region-01' for e in regions.values() if e['region_level']=='city'),'原区域须明确映射为父城市 region-01')
    require(all('region_level' not in e for e in entities.values() if e['kind']!='region'),'非地域实体不能声明空间层级')
    require(set(energies)=={'thermal','hydro','wind','solar'},'能源实体类型不完整')
    require(set(plants)=={f'plant-{k:02}' for k in (1,2,3)},'原电厂 ID 映射未保留')
    require(set(units)=={f'unit-{k:02}-{e}' for k in (1,2,3) for e in energies},'原机组 ID 映射未保留')
    require(all(e.get('legacy_id')==e['id'] for e in list(plants.values())+list(units.values())+list(energies.values())),'既有实体缺少明确 legacy_id 映射')
    source_ids={s['id'] for s in data['sources']}
    require(len(source_ids)==len(data['sources']) and source_ids,'来源 ID 重复或为空')
    require(all(s.get('sha256') for s in data['sources']),'每个来源须保留 SHA256')
    sources={s['id']:s for s in data['sources']}
    require({'legacy-kg','simulation-rules','generator-code'}<=source_ids,'缺少标准图谱/仿真规则/生成代码来源')
    for field,sid in [('rules_sha256','simulation-rules'),('source_snapshot_sha256','legacy-kg'),('generator_code_sha256','generator-code')]:
        require(data['generation_metadata'][field]==sources[sid]['sha256'],'生成摘要与来源摘要不一致')
    relation_ids=set();triples=set();parent={};unit_parent={};unit_energy={};flow_pairs=set()
    for r in data['relations']:
        a,b=entities.get(r['source_id']),entities.get(r['target_id'])
        require(a is not None and b is not None,'关系引用不存在的实体')
        triple=(r['source_id'],r['relation'],r['target_id'])
        require(r['id'] not in relation_ids and triple not in triples,'关系或关系 ID 重复')
        relation_ids.add(r['id']);triples.add(triple)
        require(r.get('source_reference') in source_ids,'关系缺少有效来源')
        if r['relation']=='BELONGS_TO':
            valid=(a['kind']=='plant' and b['kind']=='region' and b['region_level']=='district') or (a['kind']=='region' and a['region_level']=='district' and b['kind']=='region' and b['region_level']=='city')
            require(valid,'空间归属类型或层级错误，禁止空间循环')
            require(a['id'] not in parent,'同一对象出现多个空间父级');parent[a['id']]=b['id']
        elif r['relation']=='HAS_UNIT':
            require(a['kind']=='plant' and b['kind']=='unit','机组归属关系类型错误')
            require(b['id'] not in unit_parent,'机组出现多个所属电厂');unit_parent[b['id']]=a['id']
            require(b['id'].split('-')[1]==a['id'].split('-')[1],'机组与既有电厂映射不一致')
        elif r['relation']=='USES_ENERGY':
            require(a['kind']=='unit' and b['kind']=='energy','能源关系类型错误')
            require(a['id'] not in unit_energy,'机组出现多个能源类型');unit_energy[a['id']]=b['id']
            require(a['id'].endswith('-'+b['id']),'能源类型与既有机组映射不一致')
        else:
            require(a['kind']==b['kind']=='region' and a['region_level']=='district' and b['region_level'] in ('district','external') and a['id']!=b['id'],'IMPORTS_FROM 方向或区域类型错误')
            flow_pairs.add((b['id'],a['id']))
    districts={i for i,e in regions.items() if e['region_level']=='district'}
    external={i for i,e in regions.items() if e['region_level']=='external'}
    require(set(parent)==set(plants)|districts,'空间归属缺失')
    require(Counter(parent[p] for p in plants)=={r:1 for r in districts},'首版每分区应有一座电厂')
    require(set(unit_parent)==set(units) and set(unit_energy)==set(units),'机组归属或能源关系不完整')
    require(Counter(unit_parent.values())=={p:4 for p in plants},'每座电厂须有 4 台机组')
    require(flow_pairs and any(a in external for a,b in flow_pairs),'缺少外部调入拓扑')
    all_record_ids=set()
    def time_key(row):
        require(row['record_id'] not in all_record_ids,'时序记录 ID 重复');all_record_ids.add(row['record_id'])
        a=clock(row['time_start']);b=clock(row['time_end'])
        require(row['time_start'] in slots and b-a==timedelta(hours=1),'记录越界、重叠粒度或时段不合法')
        require(row['source_id'] in source_ids,'时序记录来源不存在')
        return row['time_start']
    capacities={}
    for row in data['capacity_records']:
        t=time_key(row);eid=row['entity_id'];kind=row['entity_kind']
        require(eid in entities and entities[eid]['kind']==kind,'能力记录实体引用/类型错误')
        key=(eid,t);require(key not in capacities,'能力记录重复')
        require(row['min_energy_kwh']<=row['max_energy_kwh']<=1e6,'能力上下限错误')
        capacities[key]=row
    require(set(capacities)=={(i,t) for i in set(units)|set(plants) for t in slots},'机组或电厂能力时段覆盖不完整')
    generation={};region_generation=defaultdict(float);plant_generation=defaultdict(float)
    for row in data['generation_records']:
        t=time_key(row);uid=row['unit_id'];require(uid in units,'发电记录机组不存在')
        key=(uid,t);require(key not in generation,'发电记录重复')
        cap=capacities[key]
        require(row['capacity_record_id']==cap['record_id'],'发电记录对应能力参照错误')
        require(cap['min_energy_kwh']-1e-6<=row['generation_kwh']<=cap['max_energy_kwh']+1e-6,'仿真发电量超出能力范围')
        if unit_energy[uid]=='solar' and (clock(t).hour<=6 or clock(t).hour>=18):require(row['generation_kwh']==0,'夜间光伏发电量须为零')
        if row['emission_mode']=='fuel':require('co2_kg' not in row,'燃料计算模式不能再叠加排放记录')
        generation[key]=row;pid=unit_parent[uid]
        plant_generation[(pid,t)]+=row['generation_kwh'];region_generation[(parent[pid],t)]+=row['generation_kwh']
    require(set(generation)=={(i,t) for i in units for t in slots},'机组发电时段覆盖不完整')
    for key,value in plant_generation.items():
        cap=capacities[key];require(cap['min_energy_kwh']-1e-6<=value<=cap['max_energy_kwh']+1e-6,'电厂合计发电量超出其能力参照')
    fuels=set();fuel_counts=Counter()
    for row in data['fuel_records']:
        t=time_key(row);key=(row['unit_id'],t)
        require(key in generation and generation[key]['emission_mode']=='fuel','燃料记录与发电排放模式不一致')
        fkey=(*key,row['fuel_id']);require(fkey not in fuels,'燃料记录重复');fuels.add(fkey);fuel_counts[key]+=1
    require(set(fuel_counts)=={key for key,row in generation.items() if row['emission_mode']=='fuel'},'燃料模式缺少对应燃料参数')
    factors={}
    for row in data['external_factor_records']:
        t=time_key(row);require(row['region_id'] in external,'外部因子引用非外部供电区域')
        key=(row['region_id'],t);require(key not in factors,'外部来源因子重复');factors[key]=row
    require(set(factors)=={(i,t) for i in external for t in slots},'外部直接因子覆盖不完整')
    flows={};incoming=defaultdict(set);outgoing=defaultdict(set);out_energy=defaultdict(float)
    for row in data['transfer_records']:
        t=time_key(row);pair=(row['source_region_id'],row['target_region_id'])
        require(pair in flow_pairs,'交换方向与 IMPORTS_FROM 关系不一致')
        key=(*pair,t);require(key not in flows,'交换记录重复');flows[key]=row
        if row['energy_kwh']>0:
            incoming[t].add(pair[1]);outgoing[t].add(pair[0]);out_energy[(pair[0],t)]+=row['energy_kwh']
    require(set(flows)=={(a,b,t) for a,b in flow_pairs for t in slots},'交换时段记录缺失，零调入也须显式保存')
    for t in slots:
        require(not incoming[t]&outgoing[t],'首版不支持同一时段转供或循环交换')
    for key,value in out_energy.items():
        if key[0] in districts:require(value<=region_generation[key]+1e-6,'内部供电来源调出量超过其本地发电量')
    seen_days=set();scenario_ids=set()
    for scene in data['scenarios']:
        a=clock(scene['time_start']);b=clock(scene['time_end'])
        require(a.hour==0 and b-a==timedelta(days=1) and start<=a<b<=end,'情景必须为覆盖窗口内的完整一天')
        require(a not in seen_days and scene['id'] not in scenario_ids,'情景重复');seen_days.add(a);scenario_ids.add(scene['id'])
    require(seen_days=={start+timedelta(days=i) for i in range(7)},'七类情景未覆盖完整 7 天')
    return dict(valid=True,source_type='simulation',boundary_id=data['boundary_id'],entities=len(entities),relations=len(triples),
        local_regions=3,external_regions=1,plants=3,units=12,hours=168,generation_records=len(generation),fuel_records=len(data['fuel_records']),
        capacity_records=len(capacities),transfer_records=len(flows),external_factor_records=len(factors),scenarios=7,
        generation_coverage=1.0,capacity_coverage=1.0,transfer_coverage=1.0,external_factor_coverage=1.0,
        legacy_ids_preserved=True,energy_not_capacity=True,co2e_reused=False)
