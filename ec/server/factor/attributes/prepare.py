"""Stage-5 hourly acquisition/coverage and variable sums. No emission formulas or factors."""
from collections import defaultdict
from datetime import timedelta
from math import fsum
from factor.knowledge.generator import digest
from factor.retrieval.queries import normalize_query
from .checks import PreparationError,require,Topology,Records,clock,number,HOUR

VERSION='factor-attributes-v1'

def windows(query):
    a=clock(query['time_start']);end=clock(query['time_end']);step=HOUR if query['granularity']=='hour' else timedelta(days=1)
    if query['granularity']=='interval':return [(a,end)]
    result=[]
    while a<end:
        b=min(a+step,end);result.append((a,b));a=b
    return result

def prepare_attributes(data,body,retrieval):
    query=normalize_query(data,body);sha=digest(data)
    require(isinstance(retrieval,dict) and retrieval.get('model_trained') is True,'MODEL_NOT_READY','必须先执行真实训练模型检索')
    require(retrieval.get('dataset_sha256')==sha,'SNAPSHOT_MISMATCH','检索和时序取数使用的图谱快照不一致')
    require(normalize_query(data,retrieval.get('query'))==query,'SNAPSHOT_MISMATCH','检索查询与取数查询不一致')
    require(isinstance(retrieval.get('checkpoint_sha256'),str) and len(retrieval['checkpoint_sha256'])==64,'MODEL_NOT_READY','检索缺少检查点身份')
    selected=retrieval.get('selected_entity_ids')
    require(isinstance(selected,list) and all(isinstance(i,str) for i in selected),'RETRIEVAL_INCOMPLETE','检索结果不是实体集合')
    unique=set(selected);duplicates=sorted({i for i in selected if selected.count(i)>1})
    start,end=clock(query['time_start']),clock(query['time_end']);hours=[];t=start
    while t<end:hours.append(t.isoformat());t+=HOUR
    topology=Topology(data);records=Records(data,start,end);local=topology.units(query['target_id'])
    require(local,'DATASET_TOPOLOGY_INVALID','目标范围没有原子机组')
    required_units={u:set(hours) for u in local};roles={u:{'local_generation'} for u in local}
    districts=topology.districts(query['target_id']);include_import=query['factor_type'] in ('average','both')
    flows_by_hour=defaultdict(list);internal_by_hour=defaultdict(list);factor_hours=defaultdict(set);source_units={}
    source_requirements=defaultdict(set);flow_relation_ids=[];verified_exports=defaultdict(float)
    if include_import:
        pairs={pair for pair in topology.flow_relations if pair[1] in districts}
        require(pairs,'DATASET_TOPOLOGY_INVALID','区域缺少声明的调入关联，不能据此推断无调入')
        flow_index=records.index('transfer_records',pairs,('source_region_id','target_region_id','time_start'))
        for pair in sorted(pairs):
            source,target=pair;flow_relation_ids.append(topology.flow_relations[pair])
            for h in hours:
                row=records.need(flow_index,(*pair,h),'transfer_records','internal_exchange_exclusion' if source in districts else 'incoming_coverage')
                if row is None:continue
                records.validate(row,{'energy_unit':'kWh'});energy=number(row,'energy_kwh')
                if source in districts:
                    internal_by_hour[h].append(row['record_id']);continue
                flow=dict(source_region_id=source,target_region_id=target,import_energy_kwh=energy,record_id=row['record_id'],
                    source_direct_factor=None,source_factor_record_id=None,source_unit_ids=[],
                    source_factor_mode='zero_flow_no_factor_required')
                if energy>0:
                    if topology.entities[source].get('region_level')=='external':
                        factor_hours[source].add(h);flow['source_factor_mode']='observed_direct_factor'
                    else:
                        units=topology.units(source);require(units,'DATASET_TOPOLOGY_INVALID','调入来源缺少原子机组',source=source)
                        source_units[source]=units;source_requirements[source].add(h);flow['source_factor_mode']='derive_source_direct_factor'
                        flow['source_unit_ids']=sorted(units)
                        for uid in units:required_units.setdefault(uid,set()).add(h);roles.setdefault(uid,set()).add('import_source_generation')
                flows_by_hour[h].append(flow)
        records.finish_coverage()
        # Check recipient districts that also export; do not silently accept transit.
        for district in sorted(districts):
            incoming_positive={h for h in hours if any(f['target_region_id']==district and f['import_energy_kwh']>0 for f in flows_by_hour[h])}
            if not incoming_positive:continue
            outgoing={pair for pair in topology.flow_relations if pair[0]==district}
            index=records.index('transfer_records',outgoing,('source_region_id','target_region_id','time_start'))
            for pair in sorted(outgoing):
                for h in sorted(incoming_positive):
                    row=records.need(index,(*pair,h),'transfer_records','recipient_no_transit_check')
                    if row is not None:
                        records.validate(row,{'energy_unit':'kWh'})
                        require(number(row,'energy_kwh')==0,'UNSUPPORTED_TRANSIT','目标分区同小时存在调入和调出，首版不支持转供',region_id=district,time_start=h)
        records.finish_coverage()
        # A local supplying district must not relay incoming electricity in the same hour.
        for source,required_hours in sorted(source_requirements.items()):
            incoming={pair for pair in topology.flow_relations if pair[1]==source}
            index=records.index('transfer_records',incoming,('source_region_id','target_region_id','time_start'))
            for pair in sorted(incoming):
                for h in sorted(required_hours):
                    row=records.need(index,(*pair,h),'transfer_records','source_no_transit_check')
                    if row is not None:
                        records.validate(row,{'energy_unit':'kWh'})
                        require(number(row,'energy_kwh')==0,'UNSUPPORTED_TRANSIT','来源区域同小时存在调入和调出，首版不支持转供',source_region_id=source,time_start=h)
            outgoing={pair for pair in topology.flow_relations if pair[0]==source}
            index=records.index('transfer_records',outgoing,('source_region_id','target_region_id','time_start'))
            for pair in sorted(outgoing):
                for h in sorted(required_hours):
                    row=records.need(index,(*pair,h),'transfer_records','source_total_export_check')
                    if row is not None:
                        records.validate(row,{'energy_unit':'kWh'});verified_exports[(source,h)]+=number(row,'energy_kwh')
        records.finish_coverage()
    required_entities=set(required_units)|set(factor_hours)
    missing=sorted(required_entities-unique);extra=sorted(unique-required_entities)
    if missing or extra:
        raise PreparationError('RETRIEVAL_INCOMPLETE' if missing else 'RETRIEVAL_SCOPE_MISMATCH',
            '模型选中实体与计算属性覆盖要求不一致；未自动补齐或静默删除',missing_entity_ids=missing,unexpected_entity_ids=extra,
            selected_entity_ids=sorted(unique),required_entity_ids=sorted(required_entities),selection_modified=False,
            checker='independent KG attribute dependency coverage, not model inference or training annotation')
    # Global source factors are read only when a positive incoming flow needs that hour.
    factor_index=records.index('external_factor_records',{(i,) for i in factor_hours},('region_id','time_start'))
    for source,needed in sorted(factor_hours.items()):
        for h in sorted(needed):
            row=records.need(factor_index,(source,h),'external_factor_records','external_source_direct_factor')
            if row is None:continue
            records.validate(row,{'factor_unit':'kgCO2/kWh'});value=number(row,'direct_factor_kg_per_kwh')
            for flow in flows_by_hour[h]:
                if flow['source_region_id']==source and flow['import_energy_kwh']>0:
                    flow['source_direct_factor']=value;flow['source_factor_record_id']=row['record_id']
    gen_index=records.index('generation_records',{(i,) for i in required_units},('unit_id','time_start'))
    cap_index=records.index('capacity_records',{(i,) for i in required_units},('entity_id','time_start'))
    fuel_owners={(row.get('unit_id'),row.get('fuel_id')) for row in data['fuel_records'] if row.get('unit_id') in required_units}
    fuel_index=records.index('fuel_records',fuel_owners,('unit_id','fuel_id','time_start'));fuels=defaultdict(list)
    for (uid,fid,h),row in fuel_index.items():fuels[(uid,h)].append(row)
    unit_inputs=defaultdict(dict)
    for uid,needed in sorted(required_units.items()):
        for h in sorted(needed):
            row=records.need(gen_index,(uid,h),'generation_records','+'.join(sorted(roles[uid])))
            if row is None:continue
            records.validate(row,{'energy_unit':'kWh','co2_unit':'kgCO2'});energy=number(row,'generation_kwh')
            cap=records.need(cap_index,(uid,h),'capacity_records','generation_capacity_reference_only')
            if cap is not None:
                records.validate(cap,{'energy_unit':'kWh'})
                require(row.get('capacity_record_id')==cap['record_id'] and cap.get('entity_kind')=='unit',
                        'REFERENCE_MISMATCH','发电量的能力参照ID、机组或时段不匹配',record_id=row['record_id'])
                low,high=number(cap,'min_energy_kwh'),number(cap,'max_energy_kwh')
                require(low<=high and low-1e-6<=energy<=high+1e-6,'CAPACITY_VIOLATION','实际仿真发电量不满足能力参照',record_id=row['record_id'])
            mode=row.get('emission_mode');raw_fuels=sorted(fuels[(uid,h)],key=lambda f:str(f['fuel_id']));fuel_inputs=[]
            require(mode in ('record','fuel'),'EMISSION_INPUT_CONFLICT','未知排放输入模式',record_id=row['record_id'])
            if mode=='record':
                require(not raw_fuels,'EMISSION_INPUT_CONFLICT','同一机组小时不能同时采用排放记录和燃料输入',record_id=row['record_id'])
                co2=number(row,'co2_kg')
            else:
                require('co2_kg' not in row,'EMISSION_INPUT_CONFLICT','燃料模式不能叠加CO2记录',record_id=row['record_id'])
                co2=None;records.checked['fuel_records'].add((uid,h))
                if not raw_fuels:records.missing.append(dict(collection='fuel_records',key=[uid,h],role='fuel_mode_emission_inputs'))
                for fuel in raw_fuels:
                    records.keep('fuel_records',fuel,'fuel_mode_emission_inputs');records.validate(fuel,{'mass_unit':'kg'})
                    require(isinstance(fuel.get('fuel_id'),str) and fuel['fuel_id'],'INVALID_VALUE','燃料ID为空',record_id=fuel['record_id'])
                    fuel_inputs.append(dict(fuel_id=fuel['fuel_id'],fuel_mass_kg=number(fuel,'fuel_mass_kg'),
                        carbon_fraction=number(fuel,'carbon_fraction',maximum=1),oxidation_fraction=number(fuel,'oxidation_fraction',maximum=1),
                        record_id=fuel['record_id'],units=dict(fuel_mass_kg='kg',carbon_fraction='1',oxidation_fraction='1')))
            unit_inputs[h][uid]=dict(unit_id=uid,roles=sorted(roles[uid]),generation_kwh=energy,emission_mode=mode,
                unit_co2_kg=co2,recorded_co2_kg=co2 if mode=='record' else None,fuel_inputs=fuel_inputs,
                generation_record_id=row['record_id'],capacity_record_id=row.get('capacity_record_id'))
    records.finish_coverage()
    hourly=[]
    for h in hours:
        source_groups={s:sorted(units) for s,units in source_units.items() if h in source_requirements[s]}
        for source,units in source_groups.items():
            source_generation=fsum(unit_inputs[h][u]['generation_kwh'] for u in units)
            exported=verified_exports[(source,h)]
            require(exported<=source_generation+1e-6,'SOURCE_ENERGY_INSUFFICIENT','本地来源调出量超过同小时本地发电量',source_region_id=source,time_start=h)
        hourly.append(dict(time_start=h,time_end=(clock(h)+HOUR).isoformat(),local_unit_ids=sorted(local),
            source_unit_ids=source_groups,units=unit_inputs[h],import_flows=flows_by_hour[h] if include_import else [],
            excluded_internal_flow_record_ids=sorted(internal_by_hour[h])))
    buckets=[]
    for a,b in windows(query):
        rows=[hour for hour in hourly if a<=clock(hour['time_start'])<b];bucket_units={}
        for uid in sorted(local):
            entries=[hour['units'][uid] for hour in rows];grouped=defaultdict(list)
            for entry in entries:
                for fuel in entry['fuel_inputs']:grouped[(fuel['fuel_id'],fuel['carbon_fraction'],fuel['oxidation_fraction'])].append(fuel)
            aggregated_fuels=[dict(fuel_id=fid,carbon_fraction=carbon,oxidation_fraction=oxidation,
                fuel_mass_kg=fsum(f['fuel_mass_kg'] for f in items),record_ids=sorted(f['record_id'] for f in items))
                for (fid,carbon,oxidation),items in sorted(grouped.items())]
            all_record=all(entry['emission_mode']=='record' for entry in entries)
            known=fsum(entry['recorded_co2_kg'] for entry in entries if entry['recorded_co2_kg'] is not None)
            bucket_units[uid]=dict(generation_kwh=fsum(e['generation_kwh'] for e in entries),recorded_co2_kg=known,
                unit_co2_kg=known if all_record else None,emission_complete_without_formula=all_record,fuel_inputs=aggregated_fuels,
                generation_record_ids=sorted(e['generation_record_id'] for e in entries))
        all_complete=all(u['emission_complete_without_formula'] for u in bucket_units.values())
        known_co2=fsum(u['recorded_co2_kg'] for u in bucket_units.values());energy=fsum(u['generation_kwh'] for u in bucket_units.values())
        total_import=fsum(flow['import_energy_kwh'] for hour in rows for flow in hour['import_flows']) if include_import else None
        flags=[]
        if energy==0:flags.append('ZERO_LOCAL_GENERATION')
        if include_import and total_import==0:flags.append('NO_IMPORT_CONFIRMED')
        if include_import and energy==total_import==0:flags.append('ZERO_TOTAL_SUPPLY')
        pending=['direct_factor']
        if not all_complete:pending+=['unit_co2_kg','local_co2_kg']
        if include_import:
            pending+=['import_co2_kg','average_factor']
            if any(f['import_energy_kwh']>0 for hour in rows for f in hour['import_flows']):pending.append('flow_co2_kg')
            if any(hour['source_unit_ids'] for hour in rows):pending.append('source_direct_factor')
        buckets.append(dict(time_start=a.isoformat(),time_end=b.isoformat(),hours=len(rows),unit_variables=bucket_units,
            variables=dict(local_generation_kwh=energy,local_co2_kg=known_co2 if all_complete else None,
                known_local_co2_kg=known_co2,total_import_kwh=total_import),
            units=dict(local_generation_kwh='kWh',local_co2_kg='kgCO2',known_local_co2_kg='kgCO2',total_import_kwh='kWh'),
            local_co2_complete=all_complete,import_status='not_requested' if not include_import else 'positive' if total_import>0 else 'confirmed_zero',
            required_hour_starts=[row['time_start'] for row in rows],quality_flags=flags,
            pending_variables=sorted(pending),
            formula_executed=False))
    coverage=dict(complete=True,required_entities=sorted(required_entities),selected_entity_ids=sorted(unique),missing_entity_ids=[],unexpected_entity_ids=[],
        duplicate_selection_ids_removed=duplicates,required_unit_hours=sum(map(len,required_units.values())),
        generation_hours_read=sum(len(h['units']) for h in hourly),required_external_factor_hours=sum(map(len,factor_hours.values())),
        checked_cells={key:len(value) for key,value in sorted(records.checked.items())},missing_cells=[],units_checked=True,
        boundary_checked=True,resolution='hour',model_selection_modified=False)
    used=[dict(record_id=rid,**entry,roles=sorted(records.roles[rid])) for rid,entry in sorted(records.used.items())]
    scope_nodes=required_entities|districts|{query['target_id']}|set(source_units)
    for uid in required_units:
        node=topology.unit_parent[uid];scope_nodes.add(node)
        while node in topology.parent:node=topology.parent[node];scope_nodes.add(node)
    snapshot=digest(dict(dataset_sha256=sha,query=query,checkpoint_sha256=retrieval['checkpoint_sha256'],selected=sorted(unique),attribute_version=VERSION))
    result=dict(attribute_version=VERSION,stage=5,query=query,dataset_sha256=sha,source_type='simulation',boundary_id=data['boundary_id'],
        model_version=retrieval.get('model_version'),checkpoint_sha256=retrieval['checkpoint_sha256'],snapshot_id='attr-'+snapshot[:24],
        coverage=coverage,hourly_inputs=hourly,variable_buckets=buckets,records=used,sources=[records.sources[s] for s in sorted({e['record']['source_id'] for e in used})],
        scope_entity_ids=sorted(scope_nodes),
        scope_relation_ids=sorted(r['id'] for r in data['relations'] if r['relation'] in ('BELONGS_TO','HAS_UNIT') and r['source_id'] in scope_nodes and r['target_id'] in scope_nodes),
        incoming_relation_ids=sorted(flow_relation_ids),ready_for_formula=True,formula_resolution='hour',formula_executed=False,factor_computed=False,
        no_capacity_substitution=True,no_factor_averaging=True,no_interpolation=True,annotation_used=False)
    result['attributes_sha256']=digest(result);return result
