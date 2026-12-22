"""Deterministic simulation, no measured power-system data."""
import hashlib
import json
import math
import random
from datetime import datetime, timedelta

GENERATOR_VERSION = 'simulation-v1.1'
SCENARIO_TYPES = ('normal', 'peak', 'low_renewable', 'unit_derating', 'infeasible')
ENERGIES = ('thermal', 'hydro', 'wind', 'solar')


def generate(seed=20261208, period_count=168, scenario_types=None, generator_version=GENERATOR_VERSION):
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError('seed 必须是 0..4294967295 的整数')
    if type(period_count) is not int or not 1 <= period_count <= 8760:
        raise ValueError('period_count 必须是 1..8760 的整数')
    types = list(SCENARIO_TYPES if scenario_types is None else scenario_types)
    if not types or len(types) != len(set(types)) or any(t not in SCENARIO_TYPES for t in types):
        raise ValueError('scenario_types 必须是非空、不重复的合法场景类型列表')
    if generator_version != GENERATOR_VERSION:
        raise ValueError('不支持的 generator_version')
    config = dict(seed=seed, period_count=period_count, scenario_types=types, generator_version=generator_version)
    digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:12]
    rng = random.Random(seed)
    data = dict(contract_version='1.0', dataset_id=f'sim-{seed}-{digest}', version=1,
                source_type='simulation', generator_version=generator_version, seed=seed,
                generation_config=config, regions=[dict(id='region-01', name='仿真示范区域')],
                energies=[dict(id=e, name=n) for e, n in zip(ENERGIES, ('火电', '水电', '风电', '光伏'))],
                plants=[], units=[], relations=[], scenarios=[], unit_periods=[], plant_periods=[])
    for k in range(1, 4):
        plant = f'plant-{k:02}'
        data['plants'].append(dict(id=plant, name=f'仿真综合电厂{k}', region_id='region-01'))
        data['relations'].append(dict(source_id='region-01', type='CONTAINS_PLANT', target_id=plant))
        for e in ENERGIES:
            uid = f'unit-{k:02}-{e}'
            emission = dict(boundary='simulation_comparable', parameter_source=GENERATOR_VERSION)
            if e == 'thermal':
                emission.update(model='thermal_nonlinear', alpha=round(rng.uniform(.00001, .00003), 8),
                                beta=round(rng.uniform(.55, .8), 5), gamma=1., delta=.1, epsilon=.0001)
            else:
                emission.update(model='linear', factor_kg_per_kwh={'hydro': .015, 'wind': .025, 'solar': .045}[e])
            data['units'].append(dict(id=uid, name=f'{k}厂{dict(zip(ENERGIES, ("火电", "水电", "风电", "光伏")))[e]}机组',
                                     plant_id=plant, energy_type=e, emission=emission))
            data['relations'] += [dict(source_id=plant, type='HAS_UNIT', target_id=uid),
                                  dict(source_id=uid, type='USES_ENERGY', target_id=e)]
    start = datetime.fromisoformat('2026-01-01T00:00:00+08:00')
    for t in range(period_count):
        now = start + timedelta(hours=t)
        sid, kind = f'scene-{t+1:05}', types[t % len(types)]
        rows = []
        candidates = [u for u in data['units'] if u['energy_type'] != 'solar']
        affected = candidates[t % len(candidates)]['id'] if kind == 'unit_derating' else None
        for unit in data['units']:
            energy = unit['energy_type']
            capacity = {'thermal': 1000., 'hydro': 650., 'wind': 650., 'solar': 700.}[energy]
            availability = {'thermal': 1., 'hydro': rng.uniform(.6, .95), 'wind': rng.uniform(.15, .9),
                            'solar': max(0., math.sin(math.pi * (now.hour - 6) / 12)) if 6 <= now.hour <= 18 else 0.}[energy]
            if kind == 'low_renewable' and energy in ('wind', 'solar'):
                availability *= .15
            if unit['id'] == affected:
                availability *= .45
            upper = round(capacity * availability, 3)
            lower = round(upper * .2, 3) if energy == 'thermal' else 0.
            rows.append(dict(scenario_id=sid, unit_id=unit['id'], min_energy_kwh=lower, max_energy_kwh=upper))
        effective_capacity = 0.
        for plant in data['plants']:
            ids = {u['id'] for u in data['units'] if u['plant_id'] == plant['id']}
            selected = [r for r in rows if r['unit_id'] in ids]
            lower = round(sum(r['min_energy_kwh'] for r in selected), 3)
            upper = round(sum(r['max_energy_kwh'] for r in selected) * .92, 3)
            effective_capacity += upper
            data['plant_periods'].append(dict(scenario_id=sid, plant_id=plant['id'], min_energy_kwh=lower, max_energy_kwh=upper))
        ratio = 1.12 if kind == 'infeasible' else (.95 if kind == 'peak' else rng.uniform(.58, .78))
        data['scenarios'].append(dict(scenario_id=sid, region_id='region-01', time_start=now.isoformat(),
                                     time_end=(now+timedelta(hours=1)).isoformat(), scenario_type=kind,
                                     affected_unit_id=affected, demand_kwh=round(effective_capacity * ratio, 3)))
        data['unit_periods'].extend(rows)
    data['unit_order'] = [u['id'] for u in data['units']]
    return data
