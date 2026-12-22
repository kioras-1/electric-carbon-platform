"""Bind verified stage-5 record snapshots to F01-F09 instances and execute their DAG."""
from math import fsum
from factor.knowledge.generator import digest
from factor.contracts import validate_query
from factor.attributes.prepare import windows
from factor.attributes.checks import clock,HOUR,check_units,number,PreparationError
from .engine import Graph,Catalog,FormulaError,need,ref

def near(a,b):return abs(a-b)<=1e-6+1e-9*abs(b)

class Builder:
    def __init__(self,attributes,catalog):
        self.a=attributes;self.catalog=catalog;self.graph=Graph();self.records={};self.unit_cache={};self.source_cache={};self.source_bindings={}
        self.hour_nodes={};self.flow_nodes={};self.external=set();self.source_exports={}
        need(isinstance(attributes,dict) and attributes.get('attribute_version')=='factor-attributes-v1','SNAPSHOT_MISMATCH','需要第五阶段属性快照')
        need(attributes.get('attributes_sha256')==digest({k:v for k,v in attributes.items() if k!='attributes_sha256'}),'SNAPSHOT_MISMATCH','属性快照摘要不一致')
        need(attributes.get('ready_for_formula') is True and attributes.get('coverage',{}).get('complete') is True,'DATA_COVERAGE_INCOMPLETE','属性覆盖未通过')
        need(attributes.get('boundary_id')==catalog.document['boundary_id'],'BOUNDARY_MISMATCH','属性和公式口径不一致')
        self.q=validate_query(attributes['query']);self.sources={s['id']:s for s in attributes['sources']}
        need(self.q['boundary_id']==attributes['boundary_id'] and attributes.get('source_type')=='simulation','BOUNDARY_MISMATCH','查询或来源类型不符')
        for wrapper in attributes['records']:
            rid=wrapper['record_id'];row=wrapper['record']
            need(rid not in self.records and row.get('record_id')==rid,'DUPLICATE_RECORD','属性记录ID重复或错配',record_id=rid)
            check_units(row,{},attributes['boundary_id'],self.sources)
            a,b=clock(row['time_start']),clock(row['time_end']);need(b-a==HOUR,'RESOLUTION_MISMATCH','计算只接收小时原始记录')
            self.records[rid]=wrapper
            if wrapper['collection']=='transfer_records':
                value=number(row,'energy_kwh')
                if any(role in wrapper['roles'] for role in ('source_no_transit_check','recipient_no_transit_check')):
                    need(value==0,'UNSUPPORTED_TRANSIT','校验上下文存在未支持的同小时转供',record_id=rid)
        self.hours={row['time_start']:row for row in attributes['hourly_inputs']}
        expected=[];t=clock(self.q['time_start']);end=clock(self.q['time_end'])
        while t<end:expected.append(t.isoformat());t+=HOUR
        need(len(self.hours)==len(attributes['hourly_inputs']) and sorted(self.hours)==expected,'DATA_COVERAGE_INCOMPLETE','属性小时缺失、重复或越界')
        first_local=None
        for h,hour in self.hours.items():
            need(clock(hour['time_end'])==clock(h)+HOUR,'RESOLUTION_MISMATCH','属性小时边界不一致')
            local=hour['local_unit_ids'];need(local and len(local)==len(set(local)),'DUPLICATE_RECORD','本地原子机组集合为空或重复')
            if first_local is None:first_local=set(local)
            need(set(local)==first_local,'SNAPSHOT_MISMATCH','同一查询的本地空间范围发生变化')
            required=set(local)
            for source,units in hour['source_unit_ids'].items():
                need(units and len(units)==len(set(units)) and not set(units)&set(local),'DUPLICATE_RECORD','来源机组重复或混入本地范围')
                required.update(units)
            need(set(hour['units'])==required,'DATA_COVERAGE_INCOMPLETE','小时机组变量缺失或多余')

    def raw(self,rid,collection,h,**owners):
        need(rid in self.records,'MISSING_VARIABLE','原始记录引用缺失',record_id=rid)
        wrapper=self.records[rid];row=wrapper['record']
        need(wrapper['collection']==collection and row['time_start']==h and all(row.get(k)==v for k,v in owners.items()),
             'REFERENCE_MISMATCH','原始记录集合、实体或时段不符',record_id=rid)
        return row

    def leaf(self,row,field,unit_name):
        node='n-'+digest(['input',row['record_id'],field])[:24]
        self.graph.add(node,unit_name,value=number(row,field),metadata=dict(variable=field,record_ids=[row['record_id']],source_id=row['source_id'],time_start=row['time_start']))
        return node

    def formula(self,fid,scope,bindings,*,metadata=None,zero_code=None,allow_empty=False,expression=None):
        entry=self.catalog.entries[fid];node='n-'+digest([fid,scope])[:24]
        self.graph.add(node,entry['output_unit'],expression=self.catalog.expression(fid,bindings,allow_empty=allow_empty) if expression is None else expression,
            formula_id=fid,metadata=dict(scope=scope,variable=entry['output'],**(metadata or {})),zero_code=zero_code)
        return node

    def unit(self,uid,h):
        if (uid,h) in self.unit_cache:return self.unit_cache[(uid,h)]
        hint=self.hours[h]['units'][uid];row=self.raw(hint['generation_record_id'],'generation_records',h,unit_id=uid)
        check_units(row,{'energy_unit':'kWh','co2_unit':'kgCO2'},self.a['boundary_id'],self.sources)
        need(hint['generation_kwh']==row['generation_kwh'] and hint['emission_mode']==row['emission_mode'],'SNAPSHOT_MISMATCH','小时发电或排放模式与原始记录不一致')
        cap=self.raw(hint['capacity_record_id'],'capacity_records',h,entity_id=uid)
        check_units(cap,{'energy_unit':'kWh'},self.a['boundary_id'],self.sources)
        need(row['capacity_record_id']==cap['record_id'] and number(cap,'min_energy_kwh')-1e-6<=number(row,'generation_kwh')<=number(cap,'max_energy_kwh')+1e-6,
             'CAPACITY_VIOLATION','发电与能力参照不一致')
        gen=self.leaf(row,'generation_kwh',row['energy_unit'])
        fuel_records={rid for rid,w in self.records.items() if w['collection']=='fuel_records' and w['record'].get('unit_id')==uid and w['record']['time_start']==h}
        if row['emission_mode']=='record':
            need(not fuel_records and not hint['fuel_inputs'],'EMISSION_INPUT_CONFLICT','同小时记录与燃料模式冲突')
            need(hint['unit_co2_kg']==row.get('co2_kg'),'SNAPSHOT_MISMATCH','CO2小时值与原始记录不一致')
            co2_input=self.leaf(row,'co2_kg',row['co2_unit'])
            co2=self.formula('F02',['unit',uid,h],{},expression=ref(co2_input),metadata=dict(mode='read_compatible_record',unit_id=uid,time_start=h))
        else:
            need(row['emission_mode']=='fuel' and 'co2_kg' not in row and hint['unit_co2_kg'] is None,'EMISSION_INPUT_CONFLICT','燃料模式不能再叠加CO2记录')
            inputs=hint['fuel_inputs'];ids=[f['record_id'] for f in inputs]
            need(ids and len(ids)==len(set(ids)) and set(ids)==fuel_records,'MISSING_VARIABLE','燃料记录缺失或重复',unit_id=uid,time_start=h)
            fuel_nodes=[]
            for fuel in inputs:
                raw=self.raw(fuel['record_id'],'fuel_records',h,unit_id=uid,fuel_id=fuel['fuel_id'])
                check_units(raw,{'mass_unit':'kg'},self.a['boundary_id'],self.sources)
                for key in ('fuel_mass_kg','carbon_fraction','oxidation_fraction'):
                    need(fuel[key]==raw.get(key),'SNAPSHOT_MISMATCH','燃料参数与原始记录不一致',field=key)
                number(raw,'carbon_fraction',maximum=1);number(raw,'oxidation_fraction',maximum=1)
                bindings={key:self.leaf(raw,key,raw['mass_unit'] if key=='fuel_mass_kg' else '1') for key in ('fuel_mass_kg','carbon_fraction','oxidation_fraction')}
                fuel_nodes.append(self.formula('F01',['fuel',uid,h,raw['fuel_id']],bindings,metadata=dict(unit_id=uid,fuel_id=raw['fuel_id'],time_start=h)))
            co2=self.formula('F02',['unit',uid,h],{'fuel_co2_kg':fuel_nodes},metadata=dict(mode='sum_fuel_co2',unit_id=uid,time_start=h))
        self.unit_cache[(uid,h)]=(gen,co2);return gen,co2

    def source(self,flow,h):
        source=flow['source_region_id'];key=(source,h)
        binding=(flow['source_factor_mode'],flow['source_factor_record_id'],flow['source_direct_factor'],tuple(flow['source_unit_ids']))
        if key in self.source_cache:
            need(binding==self.source_bindings[key],'SNAPSHOT_MISMATCH','同一来源小时的直接因子绑定不一致')
            return self.source_cache[key]
        if flow['source_factor_mode']=='observed_direct_factor':
            row=self.raw(flow['source_factor_record_id'],'external_factor_records',h,region_id=source)
            check_units(row,{'factor_unit':'kgCO2/kWh'},self.a['boundary_id'],self.sources)
            need(flow['source_direct_factor']==row['direct_factor_kg_per_kwh'] and not flow['source_unit_ids'],'SNAPSHOT_MISMATCH','来源直接因子与原记录不一致')
            node=self.leaf(row,'direct_factor_kg_per_kwh',row['factor_unit']);self.external.add(source)
        else:
            need(flow['source_factor_mode']=='derive_source_direct_factor' and flow['source_direct_factor'] is None,'MISSING_VARIABLE','来源直接因子模式错误')
            units=self.hours[h]['source_unit_ids'].get(source)
            need(units and sorted(units)==sorted(flow['source_unit_ids']),'MISSING_VARIABLE','来源机组变量集合不完整')
            pairs=[self.unit(uid,h) for uid in sorted(units)]
            generation=self.formula('F04',['source-generation',source,h],{'generation_kwh':[p[0] for p in pairs]})
            co2=self.formula('F03',['source-co2',source,h],{'unit_co2_kg':[p[1] for p in pairs]})
            node=self.formula('F05',['source-direct',source,h],{'local_co2_kg':co2,'local_generation_kwh':generation},
                zero_code='ZERO_SOURCE_GENERATION',metadata=dict(source_region_id=source,time_start=h))
            self.source_exports[(source,h)]=generation
        self.source_cache[key]=node;self.source_bindings[key]=binding;return node

    def build(self):
        average=self.q['factor_type'] in ('average','both')
        for h,hour in sorted(self.hours.items()):
            pairs=[self.unit(uid,h) for uid in sorted(hour['local_unit_ids'])]
            local_gen=self.formula('F04',['local-generation',self.q['target_id'],h],{'generation_kwh':[p[0] for p in pairs]})
            local_co2=self.formula('F03',['local-co2',self.q['target_id'],h],{'unit_co2_kg':[p[1] for p in pairs]})
            energy_nodes=[];emission_nodes=[];flow_ids=[]
            if average:
                expected={rid for rid,w in self.records.items() if w['collection']=='transfer_records' and w['record']['time_start']==h and 'incoming_coverage' in w['roles']}
                actual=[f['record_id'] for f in hour['import_flows']]
                need(actual and len(actual)==len(set(actual)) and set(actual)==expected,'DATA_COVERAGE_INCOMPLETE','调入小时记录缺失或重复；不能猜测无调入')
                excluded=set(hour['excluded_internal_flow_record_ids'])
                need(not excluded&set(actual),'DUPLICATE_RECORD','内部交换不能计入调入')
                for flow in hour['import_flows']:
                    row=self.raw(flow['record_id'],'transfer_records',h,source_region_id=flow['source_region_id'],target_region_id=flow['target_region_id'])
                    check_units(row,{'energy_unit':'kWh'},self.a['boundary_id'],self.sources)
                    need(row['energy_kwh']==flow['import_energy_kwh'],'SNAPSHOT_MISMATCH','调入电量与记录不一致')
                    energy=self.leaf(row,'energy_kwh',row['energy_unit']);energy_nodes.append(energy);flow_ids.append(row['record_id'])
                    if row['energy_kwh']>0:
                        factor=self.source(flow,h)
                        emission_nodes.append(self.formula('F06',['flow',row['record_id']],{'source_direct_factor':factor,'import_energy_kwh':energy},
                            metadata=dict(source_region_id=flow['source_region_id'],target_region_id=flow['target_region_id'],time_start=h,record_ids=[row['record_id']])))
                    else:need(flow['source_factor_mode']=='zero_flow_no_factor_required','SNAPSHOT_MISMATCH','零调入状态不符')
            else:need(not hour['import_flows'],'SNAPSHOT_MISMATCH','直接查询不能混入调入变量')
            self.hour_nodes[h]=dict(local_generation=local_gen,local_co2=local_co2,import_energy=energy_nodes,import_co2=emission_nodes,flow_ids=flow_ids)
        used={uid for uid,h in self.unit_cache}|self.external
        need(used==set(self.a['coverage']['required_entities'])==set(self.a['coverage']['selected_entity_ids']),
             'RETRIEVAL_INCOMPLETE','公式变量覆盖与模型选中实体不一致')
        spans=windows(self.q);buckets=self.a['variable_buckets']
        need(len(spans)==len(buckets),'DATA_COVERAGE_INCOMPLETE','变量桶数量与查询粒度不一致')
        outputs=[]
        for (start,end),bucket in zip(spans,buckets):
            need(bucket['time_start']==start.isoformat() and bucket['time_end']==end.isoformat(),'SNAPSHOT_MISMATCH','变量桶时间边界不一致')
            hours=[h for h in sorted(self.hours) if start<=clock(h)<end]
            need(bucket['required_hour_starts']==hours and bucket['hours']==len(hours),'DATA_COVERAGE_INCOMPLETE','变量桶小时引用缺失')
            scope=[self.q['target_id'],start.isoformat(),end.isoformat()]
            gen=self.formula('F04',['bucket-generation',*scope],{'generation_kwh':[self.hour_nodes[h]['local_generation'] for h in hours]})
            co2=self.formula('F03',['bucket-co2',*scope],{'unit_co2_kg':[self.hour_nodes[h]['local_co2'] for h in hours]})
            direct=self.formula('F05',['bucket-direct',*scope],{'local_co2_kg':co2,'local_generation_kwh':gen},zero_code='ZERO_LOCAL_GENERATION')
            roots=dict(local_generation_kwh=gen,local_co2_kg=co2,direct_factor=direct)
            if average:
                flows=[node for h in hours for node in self.hour_nodes[h]['import_co2']]
                imp_co2=self.formula('F07',['bucket-import-co2',*scope],{'flow_co2_kg':flows},allow_empty=not flows,
                    metadata=dict(empty_reason='NO_IMPORT_CONFIRMED' if not flows else None,flow_record_ids=[r for h in hours for r in self.hour_nodes[h]['flow_ids']]))
                imp_gen=self.formula('F08',['bucket-import-energy',*scope],{'import_energy_kwh':[n for h in hours for n in self.hour_nodes[h]['import_energy']]})
                avg=self.formula('F09',['bucket-average',*scope],{'local_co2_kg':co2,'import_co2_kg':imp_co2,'local_generation_kwh':gen,'total_import_kwh':imp_gen},zero_code='ZERO_TOTAL_SUPPLY')
                roots.update(import_co2_kg=imp_co2,total_import_kwh=imp_gen,average_factor=avg)
            outputs.append(dict(time_start=start.isoformat(),time_end=end.isoformat(),nodes=roots,quality_flags=list(bucket['quality_flags'])))
        return outputs

def calculate(attributes,catalog_path):
    try:return _calculate(attributes,Catalog(catalog_path))
    except PreparationError as error:raise FormulaError(error.code,str(error),**error.details) from error
    except KeyError as error:raise FormulaError('MISSING_VARIABLE','属性或公式缺少关键字段',field=str(error.args[0])) from error

def _calculate(attributes,catalog):
    builder=Builder(attributes,catalog);outputs=builder.build();values,trace,order,flags=builder.graph.execute();results=[]
    for (source,h),generation_node in builder.source_exports.items():
        exported=fsum(w['record']['energy_kwh'] for w in builder.records.values() if w['collection']=='transfer_records' and w['record']['source_region_id']==source and w['record']['time_start']==h and 'source_total_export_check' in w['roles'])
        need(exported<=values[generation_node]+1e-6,'SOURCE_ENERGY_INSUFFICIENT','来源调出量超过同小时发电')
    for output,bucket in zip(outputs,attributes['variable_buckets']):
        numbers={name:values[node] for name,node in output['nodes'].items()}
        need(near(numbers['local_generation_kwh'],bucket['variables']['local_generation_kwh']),'SNAPSHOT_MISMATCH','发电求和与属性桶不一致')
        if bucket['variables']['local_co2_kg'] is not None:need(near(numbers['local_co2_kg'],bucket['variables']['local_co2_kg']),'SNAPSHOT_MISMATCH','记录排放求和与属性桶不一致')
        if 'total_import_kwh' in numbers:need(near(numbers['total_import_kwh'],bucket['variables']['total_import_kwh']),'SNAPSHOT_MISMATCH','调入求和与属性桶不一致')
        requested=['direct_factor'] if builder.q['factor_type']=='direct' else ['average_factor'] if builder.q['factor_type']=='average' else ['direct_factor','average_factor']
        quality=set(output['quality_flags'])|{flags[n] for n in output['nodes'].values() if n in flags}
        valid=[numbers[name] is not None for name in requested];complete=all(valid)
        status=('succeeded_with_flags' if quality else 'succeeded') if complete else 'partial' if any(valid) else 'undefined'
        results.append(dict(target_id=builder.q['target_id'],time_start=output['time_start'],time_end=output['time_end'],**numbers,
            requested_factors=requested,average_factor_status='not_requested' if 'average_factor' not in numbers else 'defined' if numbers['average_factor'] is not None else 'undefined',
            direct_factor_status='defined' if numbers['direct_factor'] is not None else 'undefined',status=status,complete=complete,
            quality_flags=sorted(quality),units=dict(local_generation_kwh='kWh',local_co2_kg='kgCO2',total_import_kwh='kWh',import_co2_kg='kgCO2',direct_factor='kgCO2/kWh',average_factor='kgCO2/kWh'),
            formula_root_ids=output['nodes']))
    dag=builder.graph.as_dict();shared=set();trees=[]
    for output in outputs:
        for name in ('direct_factor','average_factor'):
            if name in output['nodes']:trees.append(dict(variable=name,time_start=output['time_start'],tree=builder.graph.tree_view(output['nodes'][name],shared)))
    result=dict(stage=6,query=builder.q,formula_version=catalog.version,formula_catalog_sha256=catalog.sha256,
        attribute_snapshot_id=attributes['snapshot_id'],attributes_sha256=attributes['attributes_sha256'],dataset_sha256=attributes['dataset_sha256'],
        model_version=attributes['model_version'],checkpoint_sha256=attributes['checkpoint_sha256'],boundary_id=attributes['boundary_id'],source_type='simulation',
        results=results,complete=all(r['complete'] for r in results),status='completed' if all(r['complete'] for r in results) else 'completed_with_undefined_factors',
        formula_executed=True,factor_computed=any(r[name] is not None for r in results for name in r['requested_factors']),
        dag=dag,formula_trees=trees,trace=trace,plan_sha256=digest(dag),
        input_snapshot=dict(coverage=attributes['coverage'],sources=attributes['sources'],record_ids=[w['record_id'] for w in attributes['records']],
            scope_entity_ids=attributes['scope_entity_ids'],scope_relation_ids=attributes['scope_relation_ids'],incoming_relation_ids=attributes['incoming_relation_ids'],
            excluded_internal_flow_record_ids=sorted({rid for h in attributes['hourly_inputs'] for rid in h['excluded_internal_flow_record_ids']})),
        annotation_used=False,job_created=False,business_ready=False)
    result['calculation_sha256']=digest(result);return result
