"""Offline contract/example checks only. No DB, host, retrieval, publish or formula execution."""
from pathlib import Path
from datetime import datetime,timedelta
from collections import defaultdict
import json,math
from jsonschema import Draft202012Validator,FormatChecker

CONTRACT=Path(__file__).resolve().parent/'resources/business-v1'
COLLECTIONS=('capacity_records','demand_records','generation_records','fuel_records','transfer_records','external_factor_records','emission_parameter_records')
HOUR=timedelta(hours=1)
def clock(value):return datetime.fromisoformat(value)

def inspect(data):
    schema=json.loads((CONTRACT/'dataset.schema.json').read_text(encoding='utf-8'))
    failures=[{'code':'SCHEMA_INVALID','path':'.'.join(map(str,e.absolute_path)),'message':e.message} for e in Draft202012Validator(schema,format_checker=FormatChecker()).iter_errors(data)]
    def issue(code,path,message):failures.append(dict(code=code,path=path,message=message))
    def finite(value,path=''):
        if isinstance(value,float) and not math.isfinite(value):issue('NONFINITE',path,'数值必须有限')
        if isinstance(value,dict):
            for k,v in value.items():finite(v,path+'.'+k)
        elif isinstance(value,list):
            for i,v in enumerate(value):finite(v,path+'.'+str(i))
    finite(data)
    if failures:return {'schema_valid':False,'semantic_valid':False,'errors':failures,'profiles':[],'runtime_compatible':'not_assessed'}
    indexes={}
    for name,key in [('sources','id'),('evidence','id'),('boundaries','id'),('entities','id'),('relations','id'),('extracted_claims','id'),('fuel_inventory','id'),('scope_declarations','id'),('use_cases','id')]:
        rows=data[name];indexes[name]={r[key]:r for r in rows}
        if len(rows)!=len(indexes[name]):issue('DUPLICATE_ID',name,'集合内标识重复')
    entities=indexes['entities'];sources=indexes['sources'];evidence=indexes['evidence'];boundaries=indexes['boundaries']
    for source in sources.values():
        if source['kind']=='document' and not source.get('filename'):issue('SOURCE_METADATA_MISSING',source['id'],'原文来源需文件名及文件摘要')
        if source['kind'] in ('legacy','generated') and not source.get('origin'):issue('SOURCE_METADATA_MISSING',source['id'],'旧数据或规则来源需可定位origin')
    def kind(eid):return entities.get(eid,{}).get('kind')
    def proof(row,path):
        refs=row.get('evidence_ids',[])
        if not refs:issue('SOURCE_MISSING',path,'缺少来源证据')
        for ref in refs:
            if ref not in evidence:issue('REFERENCE_MISSING',path,'证据ID不存在: '+ref)
    for ev in evidence.values():
        source=sources.get(ev['source_id'])
        if not source:issue('SOURCE_MISSING',ev['id'],'来源不存在');continue
        loc=ev['locator'];typ=ev['locator_type']
        allowed={'document':{'document_cell','document_text'},'manual':{'manual_note'},'generated':{'generation_rule'},'legacy':{'legacy_path'}}[source['kind']]
        if typ not in allowed:issue('PROVENANCE_MISMATCH',ev['id'],'来源类别与证据定位不符')
        required={'document_cell':['row','column'],'document_text':['text'],'manual_note':['note'],'generation_rule':['rule'],'legacy_path':['path']}[typ]
        if any(k not in loc for k in required):issue('EVIDENCE_INCOMPLETE',ev['id'],'证据定位缺少 '+','.join(required))
    for ent in entities.values():
        proof(ent,ent['id'])
        if ent['kind']=='region' and 'region_level' not in ent:issue('REGION_LEVEL_MISSING',ent['id'],'地域层级缺失')
        if ent['kind']!='region' and 'region_level' in ent:issue('ENTITY_TYPE_MISMATCH',ent['id'],'非地域不能声明地域层级')
        if ent['kind']=='energy' and 'energy_type' not in ent:issue('ENERGY_TYPE_MISSING',ent['id'],'能源枚举缺失')
    parents={};unit_parent={};energy={};fuel_links=set();imports=set();seen=set()
    for rel in data['relations']:
        proof(rel,rel['id']);a,b,k=rel['source_id'],rel['target_id'],rel['relation'];triple=(a,k,b)
        if a not in entities or b not in entities:issue('REFERENCE_MISSING',rel['id'],'关系端点不存在');continue
        if triple in seen:issue('DUPLICATE_RELATION',rel['id'],'关系重复')
        seen.add(triple)
        if a==b:issue('RELATION_SELF_LOOP',rel['id'],'不允许自环')
        if ('valid_from' in rel)!=('valid_to' in rel):issue('TIME_INVALID',rel['id'],'关系有效期必须成对声明')
        if 'valid_from' in rel and clock(rel['valid_to'])<=clock(rel['valid_from']):issue('TIME_INVALID',rel['id'],'关系有效期结束需晚于开始')
        if k=='BELONGS_TO':
            valid=(kind(a)=='plant' and kind(b)=='region') or (kind(a)==kind(b)=='region' and entities[a].get('region_level')=='district' and entities[b].get('region_level')=='city')
            if not valid:issue('RELATION_DIRECTION',rel['id'],'空间归属应为电厂→区域、分区→城市')
            if a in parents:issue('MULTIPLE_PARENTS',a,'多个空间父级')
            parents[a]=b
        elif k=='HAS_UNIT':
            if (kind(a),kind(b))!=('plant','unit'):issue('RELATION_DIRECTION',rel['id'],'HAS_UNIT必须电厂→机组')
            if b in unit_parent:issue('MULTIPLE_PARENTS',b,'机组多个父电厂')
            unit_parent[b]=a
        elif k=='USES_ENERGY':
            if (kind(a),kind(b))!=('unit','energy'):issue('RELATION_DIRECTION',rel['id'],'USES_ENERGY必须机组→能源')
            if a in energy:issue('MULTIPLE_ENERGIES',a,'机组多个能源')
            energy[a]=b
        elif k=='USES_FUEL':
            if (kind(a),kind(b))!=('unit','fuel'):issue('RELATION_DIRECTION',rel['id'],'USES_FUEL必须机组→燃料')
            fuel_links.add((a,b))
        elif k=='IMPORTS_FROM':
            if kind(a)!=kind(b) or kind(a)!='region' or entities[a].get('region_level')!='district' or entities[b].get('region_level') not in ('district','external'):
                issue('RELATION_DIRECTION',rel['id'],'IMPORTS_FROM必须接收分区→来源分区/外部区域')
            imports.add((b,a))
    for eid in parents:
        visited=set();node=eid
        while node in parents:
            if node in visited:issue('TOPOLOGY_CYCLE',eid,'空间归属成环');break
            visited.add(node);node=parents[node]
    bindings=set()
    for row in data['legacy_bindings']:
        proof(row,'legacy_bindings');key=(row['namespace'],row.get('external_dataset_id'),row['external_id'])
        if key in bindings:issue('BINDING_CONFLICT',str(key),'同命名空间ID多重绑定')
        bindings.add(key)
        if row['entity_id'] not in entities:issue('REFERENCE_MISSING',str(key),'绑定实体不存在')
    for row in data['extracted_claims']:
        proof(row,row['id'])
        if 'entity_id' in row and row['entity_id'] not in entities:issue('REFERENCE_MISSING',row['id'],'候选实体不存在')
    all_records={};record_keys=set();origin={'document':'document_extract','manual':'manual_entry','generated':'rule_generated','legacy':'legacy_import'}
    unit_rules=json.loads((CONTRACT/'units-and-boundaries.json').read_text(encoding='utf-8'))
    for collection in COLLECTIONS:
        for row in data[collection]:
            rid=row['record_id'];proof(row,rid)
            if rid in all_records:issue('DUPLICATE_RECORD_ID',rid,'记录ID跨集合重复')
            all_records[rid]=(collection,row)
            if row['entity_id'] not in entities:issue('REFERENCE_MISSING',rid,'记录所属实体不存在')
            if row['boundary_id'] not in boundaries:issue('BOUNDARY_MISSING',rid,'记录边界不存在')
            elif collection!='capacity_records':
                boundary=boundaries[row['boundary_id']]
                expected=('CO2e','dispatch_comparable') if collection in ('demand_records','emission_parameter_records') else ('CO2','generation_direct')
                if (boundary['gas'],boundary['scope'])!=expected:issue('BOUNDARY_MISMATCH',rid,'记录量纲与边界不符，不能混用CO2和CO2e')
            if row['source_id'] not in sources:issue('SOURCE_MISSING',rid,'记录来源不存在')
            else:
                if origin[sources[row['source_id']]['kind']]!=row['value_origin']:issue('PROVENANCE_MISMATCH',rid,'记录生成方式与来源不符')
                if any(evidence[e]['source_id']!=row['source_id'] for e in row['evidence_ids'] if e in evidence):issue('PROVENANCE_MISMATCH',rid,'证据指向其他来源')
            a,b=clock(row['time_start']),clock(row['time_end'])
            if b<=a:issue('TIME_INVALID',rid,'结束时间必须晚于开始')
            if collection!='emission_parameter_records' and b-a!=HOUR:issue('TIME_RESOLUTION',rid,'规范业务记录为小时，粗粒度保留在候选区')
            identity=(row['entity_id'],row['time_start'],row['time_end'],row['boundary_id'])
            if collection=='fuel_records':identity+=row['fuel_id'],
            if collection=='transfer_records':identity+=row['source_region_id'],row['target_region_id']
            key=(collection,*identity)
            if key in record_keys:issue('DUPLICATE_RECORD',rid,'实体/指标/时段/边界记录重复，不重复累计')
            record_keys.add(key)
            for trace in row.get('normalizations',[]):
                rule=unit_rules['units'].get(trace['raw_unit']);field=trace['field']
                if not rule or rule['canonical']!=trace['canonical_unit'] or rule['multiplier']!=trace['multiplier']:
                    issue('CONVERSION_INVALID',rid,'单位换算不在允许表中');continue
                expected_units={'generation_kwh':'kWh','energy_kwh':'kWh','demand_kwh':'kWh','min_energy_kwh':'kWh','max_energy_kwh':'kWh',
                    'co2_kg':'kgCO2','fuel_mass_kg':'kg','carbon_fraction':'1','oxidation_fraction':'1','direct_factor_kg_per_kwh':'kgCO2/kWh'}
                if expected_units.get(field)!=trace['canonical_unit']:issue('CONVERSION_DIMENSION',rid,'换算单位与目标字段物理量不符')
                if trace['evidence_id'] not in row['evidence_ids']:issue('CONVERSION_EVIDENCE',rid,'换算缺少原值证据')
                expected=trace['raw_value']*trace['multiplier']
                if field not in row or not math.isclose(expected,trace['canonical_value'],rel_tol=1e-10,abs_tol=1e-10) or row.get(field)!=trace['canonical_value']:
                    issue('CONVERSION_INVALID',rid,'换算结果与规范数值不一致')
            if collection=='capacity_records':
                if kind(row['entity_id'])!=row['entity_kind']:issue('ENTITY_TYPE_MISMATCH',rid,'能力所属类型不一致')
                if row['min_energy_kwh']>row['max_energy_kwh']:issue('CAPACITY_INVALID',rid,'下限大于上限')
            if collection=='demand_records' and kind(row['entity_id'])!='region':issue('ENTITY_TYPE_MISMATCH',rid,'需求必须属于地区')
            if collection=='generation_records':
                if kind(row['entity_id'])!=row['aggregation_level']:issue('AGGREGATION_LEVEL',rid,'总量/原子机组层级不符')
                if row['emission_mode']=='record' and 'co2_kg' not in row:issue('EMISSION_INPUT_MISSING',rid,'记录模式缺CO2')
                if row['emission_mode']=='fuel' and 'co2_kg' in row:issue('EMISSION_MODE_CONFLICT',rid,'燃料模式不能叠加CO2')
            if collection=='fuel_records' and (kind(row['entity_id']),kind(row['fuel_id']))!=('unit','fuel'):issue('ENTITY_TYPE_MISMATCH',rid,'燃料记录需机组和燃料实体')
            if collection=='transfer_records':
                if (row['source_region_id'],row['target_region_id']) not in imports or row['entity_id']!=row['target_region_id']:
                    issue('FLOW_DIRECTION',rid,'流记录必须来源→接收，且匹配反向IMPORTS_FROM')
            if collection=='external_factor_records' and (kind(row['entity_id'])!='region' or entities[row['entity_id']].get('region_level')!='external'):
                issue('ENTITY_TYPE_MISMATCH',rid,'外部因子必须属于外部区域')
            if collection=='emission_parameter_records':
                needed={'alpha','beta','gamma','delta','epsilon'} if row['model']=='thermal_nonlinear' else {'factor_kg_per_kwh'}
                if set(row['parameters'])!=needed or row['parameter_units']!={k:unit_rules['dispatch_parameter_units'][k] for k in needed}:
                    issue('PARAMETER_INCOMPLETE',rid,'模型参数集合/量纲不完整或存在多余参数')
                if kind(row['entity_id'])!='unit':issue('ENTITY_TYPE_MISMATCH',rid,'排放参数必须属于机组')
    for row in data['generation_records']:
        reference=all_records.get(row['capacity_record_id'])
        if not reference or reference[0]!='capacity_records':issue('CAPACITY_REFERENCE',row['record_id'],'能力引用不存在');continue
        cap=reference[1]
        if any(row[k]!=cap[k] for k in ('entity_id','time_start','time_end','boundary_id')):issue('CAPACITY_REFERENCE',row['record_id'],'能力引用实体/时段/边界不符')
        if not cap['min_energy_kwh']<=row['generation_kwh']<=cap['max_energy_kwh']:issue('CAPACITY_VIOLATION',row['record_id'],'发电量越界')
        fuels=[f for f in data['fuel_records'] if all(f[k]==row[k] for k in ('entity_id','time_start','time_end','boundary_id'))]
        if row['emission_mode']=='record' and fuels:issue('EMISSION_MODE_CONFLICT',row['record_id'],'同机组小时同时有CO2和燃料输入')
    for fuel in data['fuel_records']:
        gens=[g for g in data['generation_records'] if all(g[k]==fuel[k] for k in ('entity_id','time_start','time_end','boundary_id'))]
        if len(gens)!=1 or gens[0]['emission_mode']!='fuel':issue('ORPHAN_FUEL_RECORD',fuel['record_id'],'燃料记录必须对应同机组小时的燃料模式')
        if (fuel['entity_id'],fuel['fuel_id']) not in fuel_links:issue('FUEL_INVENTORY',fuel['record_id'],'燃料记录缺机组燃料关系')
    for inv in data['fuel_inventory']:
        proof(inv,inv['id'])
        if kind(inv['unit_id'])!='unit' or not inv['fuel_ids'] or len(set(inv['fuel_ids']))!=len(inv['fuel_ids']):issue('FUEL_INVENTORY',inv['id'],'燃料清单不完整或重复')
        if clock(inv['time_end'])<=clock(inv['time_start']):issue('TIME_INVALID',inv['id'],'燃料清单有效期非法')
        for fid in inv['fuel_ids']:
            if (inv['unit_id'],fid) not in fuel_links:issue('FUEL_INVENTORY',inv['id'],'清单燃料未关联机组')
    for decl in data['scope_declarations']:
        proof(decl,decl['id'])
        if decl['scope_id'] not in entities or kind(decl['scope_id']) not in ('region','plant'):issue('SCOPE_DECLARATION',decl['id'],'范围实体不存在或类型错误')
        if len(decl['member_ids'])!=len(set(decl['member_ids'])):issue('SCOPE_DECLARATION',decl['id'],'清单成员重复')
        lookup=entities if decl['kind']=='unit_inventory' else indexes['relations']
        if any(i not in lookup for i in decl['member_ids']):issue('SCOPE_DECLARATION',decl['id'],'清单引用不存在')
        if decl['kind']=='unit_inventory' and any(kind(i)!='unit' for i in decl['member_ids']):issue('SCOPE_DECLARATION',decl['id'],'机组清单只能包含机组')
        if decl['kind']=='incoming_link_inventory' and any(indexes['relations'].get(i,{}).get('relation')!='IMPORTS_FROM' or indexes['relations'].get(i,{}).get('source_id')!=decl['scope_id'] for i in decl['member_ids']):issue('SCOPE_DECLARATION',decl['id'],'调入清单必须是该接收地区的调入边')
        if clock(decl['time_end'])<=clock(decl['time_start']):issue('TIME_INVALID',decl['id'],'清单有效期非法')
    if failures:return {'schema_valid':True,'semantic_valid':False,'errors':failures,'profiles':[],'runtime_compatible':'not_assessed'}

    def within(eid,target):
        visited=set()
        while eid not in visited:
            if eid==target:return True
            visited.add(eid)
            eid=parents.get(eid)
            if eid is None:return False
        return False
    def units(target):return {u for u,p in unit_parent.items() if within(p,target)}
    def find(collection,eid,h,boundary):
        return [r for r in data[collection] if r['entity_id']==eid and r['time_start']==h and r['boundary_id']==boundary]
    profiles=[]
    for case in data['use_cases']:
        missing=[]
        def need(ok,code,message):
            if not ok:missing.append({'code':code,'message':message})
        target=case['target_id'];profile=case['profile'];boundary=boundaries.get(case['boundary_id']);local=units(target)
        need(target in entities,'TARGET_MISSING','目标实体不存在')
        need(bool(local),'LOCAL_UNITS_MISSING','目标没有完整归属的机组')
        need(kind(target)=='region' if profile!='direct_factor' else kind(target) in ('region','plant'),'TARGET_TYPE','目标类型不支持')
        need(bool(boundary) and (boundary['gas'],boundary['scope'])==(('CO2e','dispatch_comparable') if profile=='dispatch' else ('CO2','generation_direct')),'BOUNDARY_MISMATCH','口径不符，不能转换CO2e和CO2')
        start,end=clock(case['time_start']),clock(case['time_end']);need(HOUR<=end-start<=timedelta(days=7),'QUERY_TIME_RANGE','当前消费者查询为正小时且最多7天')
        def declared(scope,typ,members):
            decl=[d for d in data['scope_declarations'] if d['scope_id']==scope and d['kind']==typ and clock(d['time_start'])<=start and clock(d['time_end'])>=end]
            need(len(decl)==1 and set(decl[0]['member_ids'])==set(members),'SCOPE_DECLARATION_MISSING',scope+'缺唯一完整'+typ+'清单')
        declared(target,'unit_inventory',local)
        for rel in data['relations']:
            if rel['relation']!='RELATED_TO' and 'valid_from' in rel:
                need(clock(rel['valid_from'])<=start and clock(rel['valid_to'])>=end,'RELATION_TIME_SCOPE','v1范围快照的业务关系必须覆盖整个查询时段')
        need(case['granularity']!='day' or start.hour==end.hour==0,'QUERY_DAY_ALIGNMENT','日粒度需零点边界')
        if profile=='dispatch':
            order=case.get('unit_order',[]);need(len(order)==len(set(order)) and set(order)==local,'UNIT_ORDER','需要全部机组的显式稳定顺序')
        hour=start
        while hour<end and hour<start+timedelta(days=7):
            h=hour.isoformat();endh=hour+HOUR
            for uid in local:
                need(uid in energy,'ENERGY_MISSING',uid+'未关联能源')
            if profile=='dispatch':
                need(len(find('demand_records',target,h,case['boundary_id']))==1,'DEMAND_MISSING',h+'缺需求')
                plants={unit_parent[u] for u in local}
                for eid in local|plants:
                    caps=find('capacity_records',eid,h,case['boundary_id'])
                    need(len(caps)==1 and caps[0]['capacity_basis']=='available_energy' and caps[0]['measurement_role']=='availability','CAPACITY_MISSING',eid+'缺可用能力')
                for uid in local:
                    params=[r for r in data['emission_parameter_records'] if r['entity_id']==uid and r['boundary_id']==case['boundary_id'] and clock(r['time_start'])<=hour and clock(r['time_end'])>=endh]
                    need(len(params)==1,'EMISSION_PARAMETER_MISSING',uid+'缺唯一适用排放参数')
                    if params and uid in energy:
                        thermal=entities[energy[uid]].get('energy_type')=='thermal'
                        need(params[0]['model']==('thermal_nonlinear' if thermal else 'linear'),'EMISSION_MODEL_TYPE',uid+'排放模型与能源类型不符')
            else:
                required=set(local);used_flows=[]
                if profile=='average_factor':
                    districts={i for i,e in entities.items() if e['kind']=='region' and e.get('region_level')=='district' and within(i,target)}
                    for district in districts:declared(district,'incoming_link_inventory',{r['id'] for r in data['relations'] if r['relation']=='IMPORTS_FROM' and r['source_id']==district})
                    incoming=[(a,b) for a,b in imports if b in districts and a not in districts]
                    for a,b in incoming:
                        flows=[r for r in data['transfer_records'] if (r['source_region_id'],r['target_region_id'],r['time_start'],r['boundary_id'])==(a,b,h,case['boundary_id'])]
                        need(len(flows)==1,'IMPORT_COVERAGE_MISSING',a+'→'+b+' '+h+'缺流量；缺失不等于0')
                        if not flows:continue
                        used_flows+=flows
                        if flows[0]['energy_kwh']>0:
                            if entities[a].get('region_level')=='external':
                                factors=find('external_factor_records',a,h,case['boundary_id'])
                                need(len(factors)==1,'SOURCE_FACTOR_MISSING',a+'缺同小时直接因子')
                                if factors:need(factors[0]['measurement_role']!='forecast','FORECAST_NOT_HISTORICAL','预测因子不能冒充历史记录')
                            else:
                                source_units=units(a);need(bool(source_units),'SOURCE_UNITS_MISSING',a+'来源机组缺失');required|=source_units
                                declared(a,'unit_inventory',source_units)
                                declared(a,'incoming_link_inventory',{r['id'] for r in data['relations'] if r['relation']=='IMPORTS_FROM' and r['source_id']==a})
                                for pair in imports:
                                    if a not in pair:continue
                                    context=[r for r in data['transfer_records'] if (r['source_region_id'],r['target_region_id'],r['time_start'],r['boundary_id'])==(*pair,h,case['boundary_id'])]
                                    need(len(context)==1,'SOURCE_FLOW_CONTEXT_MISSING',a+'来源进出流上下文缺失')
                    positive=[r for r in data['transfer_records'] if r['time_start']==h and r['boundary_id']==case['boundary_id'] and r['energy_kwh']>0]
                    transit={r['source_region_id'] for r in positive}&{r['target_region_id'] for r in positive}
                    need(not transit,'TRANSIT_UNSUPPORTED','现有消费者不支持同小时转供')
                    need(all(r['measurement_role']!='forecast' for r in used_flows),'FORECAST_NOT_HISTORICAL','预测流量不能冒充历史记录')
                energy_sum=0
                for uid in required:
                    rows=find('generation_records',uid,h,case['boundary_id'])
                    need(len(rows)==1,'GENERATION_MISSING',uid+' '+h+'缺原子机组发电记录')
                    if not rows:continue
                    row=rows[0];need(row['aggregation_level']=='unit','ATOMIC_UNIT_REQUIRED','只汇总原子机组，不叠加电厂总量')
                    need(row['measurement_role']!='forecast','FORECAST_NOT_HISTORICAL','预测发电量不能直接用于历史核算')
                    need(row['emission_mode'] in ('record','fuel'),'EMISSION_INPUT_MISSING','排放输入模式未确定')
                    if uid in local:energy_sum+=row['generation_kwh']
                    if row['emission_mode']=='fuel':
                        inventories=[f for f in data['fuel_inventory'] if f['unit_id']==uid and clock(f['time_start'])<=hour and clock(f['time_end'])>=endh]
                        need(len(inventories)==1,'FUEL_INVENTORY_MISSING',uid+'缺唯一完整燃料清单')
                        fuels=[f for f in data['fuel_records'] if f['entity_id']==uid and f['time_start']==h and f['boundary_id']==case['boundary_id']]
                        need(bool(fuels),'FUEL_MISSING',uid+'缺燃料输入')
                        if inventories:need({f['fuel_id'] for f in fuels}==set(inventories[0]['fuel_ids']),'FUEL_COVERAGE_MISSING',uid+'燃料清单不完整')
                if profile=='direct_factor':need(energy_sum>0,'ZERO_DENOMINATOR','直接因子分母为0，不能发布数值因子')
                if profile=='average_factor':need(energy_sum+sum(r['energy_kwh'] for r in used_flows)>0,'ZERO_DENOMINATOR','平均因子分母为0')
            hour+=HOUR
        profiles.append({'id':case['id'],'profile':profile,'data_complete':not missing,'missing':missing,
            'runtime_compatible':'not_assessed','constraint_feasible':'not_evaluated','publication_allowed':False})
    return {'schema_valid':True,'semantic_valid':True,'errors':[], 'profiles':profiles,'runtime_compatible':'not_assessed',
        'scope':'Offline stage-2 conformance probe; production coverage/retrieval/model binding and publication are NOT implemented.'}

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('file',type=Path);args=p.parse_args()
    result=inspect(json.loads(args.file.read_text(encoding='utf-8')))
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(0 if result['schema_valid'] and result['semantic_valid'] else 1)
