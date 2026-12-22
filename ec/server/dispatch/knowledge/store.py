"""Immutable versioned datasets in SQLite; no client-side duplicate parameters."""
import hashlib
import json
from pathlib import Path
import sqlite3
from contextlib import contextmanager
import copy

from .validation import validate_dataset


class DatasetConflict(ValueError):
    pass


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS datasets (id TEXT, version INTEGER, digest TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(id,version))')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(str(self.path), timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def put(self, data):
        try:
            summary = validate_dataset(data)
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError('数据集字段缺失或结构错误：' + str(error)) from error
        payload = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))
        digest = hashlib.sha256(payload.encode()).hexdigest()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT digest FROM datasets WHERE id=? AND version=?', (data['dataset_id'],data['version'])).fetchone()
            if old and old[0] != digest:
                raise DatasetConflict('同一数据集版本内容不可覆盖，请增加 version 或使用新的 dataset_id')
            if not old:
                db.execute('INSERT INTO datasets VALUES (?,?,?,?)', (data['dataset_id'],data['version'],digest,payload))
        return dict(dataset_id=data['dataset_id'],version=data['version'],sha256=digest,created=not bool(old),validation_summary=summary)

    def get(self, dataset_id, version=None):
        with self.connect() as db:
            row = db.execute('SELECT payload FROM datasets WHERE id=?' + (' AND version=?' if version is not None else '') + ' ORDER BY version DESC LIMIT 1',
                             (dataset_id,version) if version is not None else (dataset_id,)).fetchone()
        if row is None:
            raise KeyError('数据集或版本不存在')
        return json.loads(row[0])

    def list(self):
        with self.connect() as db:
            rows = db.execute('SELECT id,version,digest,payload FROM datasets ORDER BY id,version DESC').fetchall()
        return [dict(dataset_id=r[0],version=r[1],sha256=r[2],scenario_count=len(json.loads(r[3])['scenarios']),source_type='simulation') for r in rows]


def scenario_snapshot(data, scenario_id):
    scenario = next((s for s in data['scenarios'] if s['scenario_id'] == scenario_id), None)
    if scenario is None:
        raise KeyError('场景不存在')
    return copy.deepcopy(dict(dataset_id=data['dataset_id'],dataset_version=data['version'],source_type=data['source_type'],
                scenario=scenario,unit_order=data['unit_order'],units=data['units'],plants=data['plants'],
                unit_periods=[r for r in data['unit_periods'] if r['scenario_id'] == scenario_id],
                plant_periods=[r for r in data['plant_periods'] if r['scenario_id'] == scenario_id]))


def capacity_summary(snapshot):
    """Exact bounds for disjoint plants + continuous box constraints only.

    No optimized allocation, emissions, neural inference or reference solver.
    """
    capacities, issues = [], []
    for plant in snapshot['plants']:
        ids = {u['id'] for u in snapshot['units'] if u['plant_id'] == plant['id']}
        rows = [r for r in snapshot['unit_periods'] if r['unit_id'] in ids]
        p = next(r for r in snapshot['plant_periods'] if r['plant_id'] == plant['id'])
        lower = max(p['min_energy_kwh'],sum(r['min_energy_kwh'] for r in rows))
        upper = min(p['max_energy_kwh'],sum(r['max_energy_kwh'] for r in rows))
        if lower > upper + 1e-8:
            issues.append(f'{plant["id"]} 单机与电厂能力范围冲突')
        capacities.append(dict(plant_id=plant['id'],min_energy_kwh=round(lower,6),max_energy_kwh=round(upper,6)))
    maximum = sum(p['max_energy_kwh'] for p in capacities)
    if snapshot['scenario']['demand_kwh'] > maximum + 1e-8:
        issues.append('需求超过电厂与机组共同限制下的总可用能力')
    return dict(feasibility='infeasible' if issues else 'feasible',issues=issues,plants=capacities,
                effective_max_energy_kwh=round(maximum,6),method='continuous_disjoint_plant_capacity_bounds',
                note='仅当前连续三类约束的容量检查；未计算调度分配或排放')


def graph_view(data, scenario_id=None, region_id=None):
    if region_id is not None and region_id not in {r['id'] for r in data['regions']}:
        raise KeyError('区域不存在')
    nodes = []
    for collection, kind in [('regions','region'),('plants','plant'),('units','unit'),('energies','energy')]:
        nodes.extend(dict(row, kind=kind) for row in data[collection])
    result = dict(dataset_id=data['dataset_id'],dataset_version=data['version'],source_type='simulation',nodes=nodes,relations=data['relations'])
    if scenario_id:
        result['period_records'] = scenario_snapshot(data,scenario_id)
        result['capacity_summary'] = capacity_summary(result['period_records'])
    return result
