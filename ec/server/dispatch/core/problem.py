"""Physical-unit objectives and independent constraint evaluation."""
import math
import time
import copy

ENERGY_TOLERANCE = 1e-4


def unit_emission(unit, energy):
    if type(energy) not in (float,int) or not math.isfinite(energy) or energy < 0:
        raise ValueError('发电量必须是有限非负数')
    e=unit['emission']
    if e['model']=='linear':
        return e['factor_kg_per_kwh']*energy
    return e['alpha']*energy**2+e['beta']*energy+e['gamma']+e['delta']*math.exp(e['epsilon']*energy)


def emission_derivative(unit, energy):
    e=unit['emission']
    if e['model']=='linear':
        return e['factor_kg_per_kwh']
    return 2*e['alpha']*energy+e['beta']+e['delta']*e['epsilon']*math.exp(e['epsilon']*energy)


def evaluate(snapshot, energies, source='model_raw'):
    start=time.perf_counter()
    ids=snapshot['unit_order']
    if not isinstance(energies,dict) or set(energies)!=set(ids):
        raise ValueError('方案必须且只能包含当前全部机组 ID')
    for value in energies.values():
        if type(value) not in (float,int) or not math.isfinite(value) or abs(value)>1e7:
            raise ValueError('方案电量必须是有限数且在检查范围内')
    units={u['id']:u for u in snapshot['units']}
    checks=[]
    def add(cid,group,residual):
        checks.append(dict(constraint_id=cid,group=group,residual_kwh=float(residual),
                           violation_kwh=max(float(residual),0.),satisfied=residual<=ENERGY_TOLERANCE))
    for row in snapshot['unit_periods']:
        uid=row['unit_id'];p=energies[uid]
        add(uid+':min','unit',row['min_energy_kwh']-p)
        add(uid+':max','unit',p-row['max_energy_kwh'])
    for row in snapshot['plant_periods']:
        pid=row['plant_id'];p=sum(energies[u] for u in ids if units[u]['plant_id']==pid)
        add(pid+':min','plant',row['min_energy_kwh']-p)
        add(pid+':max','plant',p-row['max_energy_kwh'])
    total=sum(energies.values())
    add('system:demand','demand',snapshot['scenario']['demand_kwh']-total)
    # Negative neural outputs are checked as constraint violations, never silently clipped.
    # Physical emissions are undefined for negative energy and therefore left null.
    physical=all(p>=0 for p in energies.values())
    emissions={u:unit_emission(units[u],energies[u]) for u in ids} if physical else None
    total_emission=sum(emissions.values()) if physical else None
    return dict(plan_source=source,energy_kwh=dict(energies),total_energy_kwh=total,
                emissions_kg_co2e=emissions,total_emission_kg_co2e=total_emission,
                emission_intensity_kg_per_kwh=total_emission/total if physical and total>0 else None,
                feasible=all(c['satisfied'] for c in checks),constraint_checks=checks,
                max_violation_kwh=max(c['violation_kwh'] for c in checks),
                tolerance_kwh=ENERGY_TOLERANCE,evaluation_seconds=time.perf_counter()-start)


def prepare_snapshot(data, scenario_id, overrides=None):
    from dispatch.knowledge.store import scenario_snapshot
    from dispatch.knowledge.validation import validate_dataset
    data=copy.deepcopy(data)
    overrides={} if overrides is None else overrides
    if not isinstance(overrides,dict) or set(overrides)-{'demand_kwh','unit_limits','plant_limits'}:
        raise ValueError('只支持 demand_kwh、unit_limits、plant_limits 覆盖参数')
    scenario=next((s for s in data['scenarios'] if s['scenario_id']==scenario_id),None)
    if scenario is None:
        raise KeyError('场景不存在')
    if 'demand_kwh' in overrides:
        scenario['demand_kwh']=overrides['demand_kwh']
    for key,collection,field in [('unit_limits','unit_periods','unit_id'),('plant_limits','plant_periods','plant_id')]:
        values=overrides.get(key,{})
        if not isinstance(values,dict):
            raise ValueError(key+' 必须是按实体 ID 索引的对象')
        rows={r[field]:r for r in data[collection] if r['scenario_id']==scenario_id}
        for eid,limits in values.items():
            if eid not in rows or not isinstance(limits,dict) or set(limits)-{'min_energy_kwh','max_energy_kwh'}:
                raise ValueError('覆盖参数引用或字段不合法')
            rows[eid].update(limits)
    validate_dataset(data)
    result=scenario_snapshot(data,scenario_id)
    result['overrides']=copy.deepcopy(overrides)
    return result
