"""Read-only graph/result bindings. Never alters inference, formulas or saved jobs."""
from math import fsum
import hashlib,json

PALETTE={'thermal':'#c77935','hydro':'#2987bd','wind':'#159f9a','solar':'#b98b16','mixed':'#6b8493'}
ASSETS={'region':0,'thermal':1,'hydro':2,'wind':3,'solar':4,'transmission':5,'plant':6,'unit':7}
def identity(node,energy=None):
    category=energy or (node['id'] if node.get('kind')=='energy' else None)
    icon=category if category in PALETTE and category!='mixed' else ('transmission' if node.get('region_level')=='external' else node.get('kind','unit'))
    return dict(entity_id=node['id'],kind=node.get('kind'),energy_type=category,
                color=PALETTE.get(category,PALETTE['mixed']),asset_index=ASSETS.get(icon,7),
                metrics={},scope='snapshot_entity')
def envelope(job,module,provenance):
    state=job['state']
    return dict(version=1,module=module,run_id=job['id'],state=state,
        phase='result' if state=='succeeded' else state if state in ('failed','cancelled','interrupted','queued') else job.get('stage') or 'computation',
        terminal=state in ('succeeded','failed','cancelled') or state=='interrupted' and module=='dispatch',result_available=state=='succeeded' and bool(job.get('result')),
        provenance=provenance,nodes=[],edges=[],buckets=[],palette=PALETTE,
        asset=dict(url='/graph-assets/power-nodes.png',columns=4,rows=2,synthetic=True),
        animation_semantics='task_stage_only_not_attention_or_physical_flow',error=job.get('error'))

def dispatch_binding(job,snapshot):
    provenance=dict(dataset_id=snapshot['dataset_id'],dataset_version=snapshot['dataset_version'],scenario_id=snapshot['scenario']['scenario_id'],
        input_sha256=hashlib.sha256(json.dumps(snapshot,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest(),
        source='immutable_dispatch_input',emission_unit='kgCO2e')
    view=envelope(job,'dispatch',provenance);view['checks_preserved']=True
    units={u['id']:u for u in snapshot['units']}
    snapshot=dict(snapshot,regions=[dict(id=snapshot['scenario']['region_id'])],energies=[dict(id=e) for e in sorted({u['energy_type'] for u in units.values()})])
    plan=job['result']['plans']['model_raw'] if view['result_available'] else None
    for collection,kind in [('regions','region'),('plants','plant'),('units','unit'),('energies','energy')]:
        for raw in snapshot.get(collection,[]):
            node=dict(raw,kind=kind);energy=raw.get('energy_type') or (raw['id'] if kind=='energy' else None)
            item=identity(node,energy)
            selected=[uid for uid,u in units.items() if kind=='region' or kind=='unit' and uid==raw['id'] or kind=='plant' and u['plant_id']==raw['id'] or kind=='energy' and u['energy_type']==raw['id']]
            if plan and selected:
                item['metrics']=dict(energy_kwh=fsum(plan['energy_kwh'][uid] for uid in selected),
                    emission_kg_co2e=fsum(plan['emissions_kg_co2e'][uid] for uid in selected))
                item['scope']='model_allocation';item['contributing_unit_ids']=selected
            view['nodes'].append(item)
    if plan:view['summary']=dict(energy_kwh=plan['total_energy_kwh'],emission_kg_co2e=plan['total_emission_kg_co2e'],reduction_percent=job['result']['reduction_percent'])
    return view

def factor_binding(job,data,attributes,calculation):
    view=envelope(job,'carbon-factor',dict(dataset_id=data['dataset_id'],dataset_version=data['version'],source='immutable_factor_job',emission_unit='kgCO2'))
    entities={e['id']:e for e in data['entities']}
    energy={r['source_id']:r['target_id'] for r in data['relations'] if r['relation']=='USES_ENERGY'}
    parents={r['source_id']:r['target_id'] for r in data['relations'] if r['relation']=='BELONGS_TO'}
    for r in data['relations']:
        if r['relation']=='HAS_UNIT':parents[r['target_id']]=r['source_id']
    view['nodes']=[identity(e,energy.get(e['id'])) for e in data['entities']]
    if not view['result_available'] or not calculation or not attributes:return view
    for result in job['result']['results']:
        start,end=result['time_start'],result['time_end']
        hours=[h for h in attributes['hourly_inputs'] if start<=h['time_start']<end]
        uid_set={uid for h in hours for uid in h['units']};bindings={}
        for uid in sorted(uid_set):
            generation=fsum(h['units'][uid]['generation_kwh'] for h in hours if uid in h['units'])
            traces=[t for t in calculation['trace'] if t['formula_id']=='F02' and t['metadata'].get('unit_id')==uid and start<=t['metadata'].get('time_start','')<end]
            if len(traces)!=sum(uid in h['units'] for h in hours) or any(t['value'] is None for t in traces):continue
            bindings[uid]=dict(generation_kwh=generation,co2_kg=fsum(t['value'] for t in traces))
        node_rows=[]
        for eid,entity in entities.items():
            selected=[]
            for uid in bindings:
                parent=uid;ancestors=set()
                while parent and parent not in ancestors:ancestors.add(parent);parent=parents.get(parent)
                if eid in ancestors or entity['kind']=='energy' and energy.get(uid)==eid:selected.append(uid)
            metrics={key:fsum(bindings[uid][key] for uid in selected) for key in ('generation_kwh','co2_kg')} if selected else {}
            if eid==job['query']['target_id']:
                metrics={key:result[key] for key in ['local_generation_kwh','local_co2_kg','total_import_kwh','import_co2_kg','direct_factor','average_factor'] if key in result and (key not in ('direct_factor','average_factor') or key in result['requested_factors'])}
            if metrics:node_rows.append(dict(entity_id=eid,metrics=metrics,scope='query_target' if eid==job['query']['target_id'] else 'participating_units_only',contributing_unit_ids=selected))
        flows=[]
        for h in hours:
            for flow in h['import_flows']:
                matches=[t for t in calculation['trace'] if t['formula_id']=='F06' and flow['record_id'] in t['metadata'].get('record_ids',[])]
                flows.append(dict(source_id=flow['source_region_id'],target_id=flow['target_region_id'],record_id=flow['record_id'],
                    energy_kwh=flow['import_energy_kwh'],co2_kg=matches[0]['value'] if matches else 0 if flow['import_energy_kwh']==0 else None,
                    direction='physical_supply_source_to_recipient'))
        for source in sorted({flow['source_id'] for flow in flows if entities[flow['source_id']].get('region_level')=='external'}):
            incoming=[flow for flow in flows if flow['source_id']==source]
            metrics=dict(source_import_energy_kwh=fsum(flow['energy_kwh'] for flow in incoming))
            if all(flow['co2_kg'] is not None for flow in incoming):metrics['source_import_co2_kg']=fsum(flow['co2_kg'] for flow in incoming)
            factors={flow['source_direct_factor'] for hour in hours for flow in hour['import_flows'] if flow['source_region_id']==source and flow['source_direct_factor'] is not None}
            if len(factors)==1:metrics['source_direct_factor']=next(iter(factors))
            node_rows.append(dict(entity_id=source,metrics=metrics,scope='imports_to_query_only',contributing_unit_ids=[]))
        view['buckets'].append(dict(time_start=start,time_end=end,nodes=node_rows,flows=flows))
    return view
