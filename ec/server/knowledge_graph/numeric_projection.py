"""Complete-record numerical projection, retaining a separately identified model topology.

No absent operand is supplied from the trained dataset. The original strict alignment
validator runs against the constructed result, not against the old numerical values.
This first compatibility contract retains the teaching simulation boundary and identities.
"""
import copy
from .native_views import aligned
from .releases import fail

FIELDS={
 'capacity_records':('entity_kind','min_energy_kwh','max_energy_kwh','energy_unit'),
 'generation_records':('generation_kwh','emission_mode','co2_kg','energy_unit','co2_unit'),
 'fuel_records':('fuel_mass_kg','carbon_fraction','oxidation_fraction','mass_unit'),
 'transfer_records':('energy_kwh','energy_unit'),
 'external_factor_records':('direct_factor_kg_per_kwh','factor_unit'),
}

def project(canonical,base,consumer,version):
    native=copy.deepcopy(base);native['version']=version
    mapping={r['external_id']:r['entity_id'] for r in canonical['legacy_bindings'] if r['namespace']==consumer+'_v1' and r['external_dataset_id']==base['dataset_id'] and r['status']=='confirmed'}
    def cid(eid):return mapping.get(eid,'kg-fuel-simulation-coal' if eid=='simulation-coal' else None)
    trace={};boundary='dispatch-comparable-v1' if consumer=='dispatch' else base['boundary_id']
    def find(collection,identity,start,end):
        rows=[r for r in canonical[collection] if r['boundary_id']==boundary and r['time_start']==start and r['time_end']==end and all(r.get(k)==v and v is not None for k,v in identity.items())]
        if len(rows)!=1:fail('PROJECTED_RECORD_MISSING',f'{collection}在{start}缺少唯一记录；不能用旧数值补齐。')
        return rows[0]
    if consumer=='factor':
        for collection,fields in FIELDS.items():
            for row in native[collection]:
                if collection=='transfer_records':identity={k:cid(row[k]) for k in ('source_region_id','target_region_id')}
                else:
                    key=next(k for k in ('entity_id','unit_id','region_id') if k in row);identity={'entity_id':cid(row[key])}
                    if collection=='fuel_records':identity['fuel_id']=cid(row['fuel_id'])
                original=find(collection,identity,row['time_start'],row['time_end'])
                for field in fields:
                    if field in original:row[field]=original[field]
                    else:row.pop(field,None)
                row['source_id']=original['source_id'];trace[row['record_id']]=original.get('id')
        known={s['id'] for s in native['sources']}
        native['sources'] += [{'id':s['id'],'description':s['title'],'origin':'统一发布资料投影 / '+str(s.get('origin','document')),'sha256':s['sha256']} for s in canonical['sources'] if s['id'] not in known]
    else:
        scenes={s['scenario_id']:s for s in native['scenarios']};scope=next((c['target_id'] for c in canonical['use_cases'] if c['profile']=='dispatch'),None)
        for collection,source,key in [('capacity_records','unit_periods','unit_id'),('capacity_records','plant_periods','plant_id')]:
            for row in native[source]:
                scene=scenes[row['scenario_id']];r=find(collection,{'entity_id':cid(row[key])},scene['time_start'],scene['time_end'])
                for field in ('min_energy_kwh','max_energy_kwh'):row[field]=r[field]
        for scene in native['scenarios']:
            r=find('demand_records',{'entity_id':scope},scene['time_start'],scene['time_end']);scene['demand_kwh']=r['demand_kwh']
        for unit in native['units']:
            rows=[r for r in canonical['emission_parameter_records'] if r['boundary_id']==boundary and r['entity_id']==cid(unit['id'])]
            unique={(r['model'],str(sorted(r['parameters'].items()))) for r in rows}
            if len(unique)!=1:fail('STATIC_PARAMETER_CONFLICT','当前模型需要每个机组明确且一致的静态排放参数。')
            preserved={k:v for k,v in unit['emission'].items() if k in ('boundary','parameter_source')}
            unit['emission']={**preserved,'model':rows[0]['model'],**rows[0]['parameters']}
    report=aligned(canonical,native,consumer)
    if not report['matched']:fail('PROJECTED_DATA_INCOMPATIBLE',str(report['gaps']))
    return native,{'numerical_projection':True,'record_mapping':trace,'alignment':report,'changes_original_model':False,'scope':'complete numeric records; confirmed existing model identities/topology; no missing-value supplements'}
