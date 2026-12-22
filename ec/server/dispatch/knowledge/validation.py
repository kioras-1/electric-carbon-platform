"""Data integrity validation; not the stage-3 scheduling solver."""
import math
from datetime import datetime, timedelta

from .generator import ENERGIES, SCENARIO_TYPES


def validate_dataset(data):
    def require(condition, message):
        if not condition:
            raise ValueError(message)

    def number(value, label):
        require(type(value) in (float, int) and math.isfinite(value) and value >= 0, f'{label} 必须是有限非负数')

    require(isinstance(data, dict), '数据集必须为对象')
    require(data.get('contract_version') == '1.0' and data.get('source_type') == 'simulation', '版本或仿真标识无效')
    require(isinstance(data.get('dataset_id'), str) and 0 < len(data['dataset_id']) <= 100, 'dataset_id 无效')
    require(type(data.get('version')) is int and data['version'] >= 1, 'version 无效')
    require(type(data.get('seed')) is int and isinstance(data.get('generator_version'), str), '缺少生成来源')
    collections = {}
    for name, key in [('regions','id'), ('plants','id'), ('units','id'), ('energies','id'), ('scenarios','scenario_id')]:
        rows = data.get(name)
        require(isinstance(rows, list) and 0 < len(rows) <= (8760 if name == 'scenarios' else 100), f'{name} 数量或类型无效')
        require(all(isinstance(r, dict) and isinstance(r.get(key), str) and r[key] for r in rows), f'{name} 标识无效')
        collections[name] = {r[key]: r for r in rows}
        require(len(collections[name]) == len(rows), f'{name} 标识重复')
        if name != 'scenarios':
            require(all(isinstance(r.get('name'), str) and r['name'].strip() for r in rows), f'{name} 缺少名称')
    regions, plants, units, energies, scenarios = (collections[n] for n in ('regions','plants','units','energies','scenarios'))
    require(len(regions) == 1 and len(plants) == 3 and len(units) == 12, '首版固定 1 区域、3 电厂、12 机组')
    require(set(energies) == set(ENERGIES), '能源实体必须覆盖四类能源')
    all_ids = list(regions) + list(plants) + list(units) + list(energies)
    require(len(all_ids) == len(set(all_ids)), '跨实体类型 ID 冲突')
    require(data.get('unit_order') == list(units), 'unit_order 必须与机组固定顺序一致')
    expected = set()
    for p in plants.values():
        require(p.get('region_id') in regions, '电厂区域引用无效')
        expected.add((p['region_id'], 'CONTAINS_PLANT', p['id']))
    for u in units.values():
        require(u.get('plant_id') in plants and u.get('energy_type') in energies, '机组引用无效')
        expected.update([(u['plant_id'], 'HAS_UNIT', u['id']), (u['id'], 'USES_ENERGY', u['energy_type'])])
        e = u.get('emission', {})
        require(isinstance(e, dict), '排放参数必须为对象')
        require(e.get('boundary') == 'simulation_comparable' and bool(e.get('parameter_source')), '排放口径或参数来源无效')
        thermal = u['energy_type'] == 'thermal'
        require(e.get('model') == ('thermal_nonlinear' if thermal else 'linear'), '排放模型与能源类型不一致')
        for field in (('alpha','beta','gamma','delta','epsilon') if thermal else ('factor_kg_per_kwh',)):
            number(e.get(field), field)
        if thermal:
            require(e['epsilon'] <= .01, '首版 epsilon 超出仿真数值范围')
    require(all(any(u['plant_id'] == p for u in units.values()) for p in plants), '存在无机组电厂')
    require({u['energy_type'] for u in units.values()} == set(ENERGIES), '机组需覆盖四类能源')
    rels = data.get('relations')
    require(isinstance(rels, list) and all(isinstance(r, dict) for r in rels), 'relations 无效')
    actual = [(r.get('source_id'),r.get('type'),r.get('target_id')) for r in rels]
    require(len(actual) == len(set(actual)) and set(actual) == expected, '图谱关系与实体引用不一致或重复')
    times = set()
    for s in scenarios.values():
        require(s.get('region_id') in regions and s.get('scenario_type') in SCENARIO_TYPES, '场景区域或类型无效')
        a, b = datetime.fromisoformat(s['time_start']), datetime.fromisoformat(s['time_end'])
        require(a.utcoffset() == b.utcoffset() == timedelta(hours=8) and b-a == timedelta(hours=1), '时段必须是 +08:00 的一小时')
        require(a.minute == a.second == a.microsecond == 0, '时段必须整点开始')
        require(s['time_start'] not in times, '场景时段重复')
        times.add(s['time_start'])
        number(s.get('demand_kwh'), 'demand_kwh')
        if s.get('affected_unit_id') is not None:
            require(s['affected_unit_id'] in units, '降额机组不存在')
    for name, id_key, entities in [('unit_periods','unit_id',units), ('plant_periods','plant_id',plants)]:
        rows = data.get(name)
        require(isinstance(rows, list) and len(rows) == len(scenarios)*len(entities), f'{name} 记录必须完整')
        seen = set()
        for row in rows:
            require(isinstance(row, dict), f'{name} 记录无效')
            sid, eid = row.get('scenario_id'), row.get(id_key)
            require(sid in scenarios and eid in entities, f'{name} 引用不存在')
            require((sid,eid) not in seen, f'{name} 记录重复')
            seen.add((sid,eid))
            for field in ('min_energy_kwh','max_energy_kwh'):
                number(row.get(field), field)
            require(row['min_energy_kwh'] <= row['max_energy_kwh'], '下限大于上限')
            require(row['max_energy_kwh'] <= 1e6, '能力超出首版仿真范围')
            if name == 'unit_periods':
                u = units[eid]
                if u['energy_type'] == 'thermal':
                    require(u['emission']['epsilon'] * row['max_energy_kwh'] < 100, '火电指数计算范围过大')
                hour = datetime.fromisoformat(scenarios[sid]['time_start']).hour
                if u['energy_type'] == 'solar' and (hour <= 6 or hour >= 18):
                    require(row['max_energy_kwh'] == 0, '夜间光伏能力必须为零')
                if 'baseline_energy_kwh' in row:
                    number(row['baseline_energy_kwh'], 'baseline_energy_kwh')
                    require(row['min_energy_kwh'] <= row['baseline_energy_kwh'] <= row['max_energy_kwh'], '基准发电量超过单机范围')
    return dict(input_valid=True, region_count=1, plant_count=3, unit_count=12, scenario_count=len(scenarios), relation_count=len(rels))
