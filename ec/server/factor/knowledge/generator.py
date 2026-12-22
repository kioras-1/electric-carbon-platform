"""Deterministic stage-2 fixtures derived from a packaged legacy KG snapshot.

No dependency on a running A2/dispatch process, no CO2e coefficients reused.
This prepares data, not learned retrieval or production factor computation.
"""
from datetime import datetime,timedelta
import hashlib
import json
import math
from pathlib import Path
import random

def canonical(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)

def digest(data):return hashlib.sha256(canonical(data).encode()).hexdigest()

CASES=[
 ('no-import','无调入','所有已声明交换记录为零，明确区分零调入与缺记录'),
 ('low-import','低因子外部调入','外部区域直接因子为低值，各区域调入本地发电量的一部分'),
 ('high-import','高因子外部调入','外部区域直接因子为高值，其他结构保持可对比'),
 ('multi-source','多来源调入','B 同时从外部 D 与本地 A 调入；A 当日不从外部调入，避免转供'),
 ('internal-transfer','内部区域交换','仅 A 向 B 调入；父城市汇总时不再计为外部调入'),
 ('variable-import','时变外部调入','外部来源因子与调入量随小时变化'),
 ('capacity-response','能力变化场景','沿用来源图谱逐时变化的能力参照，生成可行的仿真发电记录')]

def generate(resources,dataset_id='factor-demo-v1',version=1):
    resources=Path(resources)
    legacy_path=resources/'legacy-graph-v1.json'
    rules_path=resources/'simulation-rules-v1.json'
    legacy=json.loads(legacy_path.read_text(encoding='utf-8'))
    origin=json.loads((resources/'legacy-source-manifest.json').read_text(encoding='utf-8'))
    rules=json.loads(rules_path.read_text(encoding='utf-8'))
    if hashlib.sha256(legacy_path.read_bytes()).hexdigest()!=origin['snapshot_sha256']:
        raise ValueError('来源图谱快照摘要不一致')
    if type(version) is not int or version<1:raise ValueError('version 必须为正整数')
    rng=random.Random(rules['seed']);boundary=rules['boundary_id']
    start=datetime.fromisoformat(rules['period_start']);end=datetime.fromisoformat(rules['period_end'])
    source_scenarios=sorted(legacy['scenarios'],key=lambda s:s['time_start'])
    if len(source_scenarios)!=168 or start!=datetime.fromisoformat(source_scenarios[0]['time_start']):
        raise ValueError('来源图谱时段与首版 168 小时约定不一致')
    data=dict(contract_version='1.0',dataset_id=dataset_id,version=version,boundary_id=boundary,source_type='simulation',
              period_start=start.isoformat(),period_end=end.isoformat(),entities=[],relations=[],generation_records=[],
              fuel_records=[],transfer_records=[],external_factor_records=[],capacity_records=[],scenarios=[],sources=[],
              generation_metadata=dict(generator_version=rules['generator_version'],seed=rules['seed'],
                  rules_sha256=hashlib.sha256(rules_path.read_bytes()).hexdigest(),
                  source_snapshot_sha256=origin['snapshot_sha256'],generator_code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()))
    source_defs=[('legacy-kg','既有知识图谱实体与能力参照，原 CO2e 排放字段已剔除','resources/legacy-graph-v1.json',origin['snapshot_sha256']),
                 ('simulation-rules','独立 CO2 仿真参数与交换规则，不代表真实记录','resources/simulation-rules-v1.json',data['generation_metadata']['rules_sha256']),
                 ('generator-code','可重复生成逻辑版本','factor/knowledge/generator.py',data['generation_metadata']['generator_code_sha256'])]
    data['sources']=[dict(id=i,description=d,origin=o,sha256=h) for i,d,o,h in source_defs]
    entities=data['entities']
    entities.append(dict(id='region-01',name='仿真城市',kind='region',region_level='city',legacy_id=legacy['regions'][0]['id']))
    for letter in 'abc':entities.append(dict(id='area-'+letter,name='仿真区域'+letter.upper(),kind='region',region_level='district',legacy_id=None))
    entities.append(dict(id='external-d',name='仿真外部供电区域D',kind='region',region_level='external',legacy_id=None))
    entities.extend(dict(id=p['id'],name=p['name'],kind='plant',legacy_id=p['id']) for p in legacy['plants'])
    entities.extend(dict(id=u['id'],name=u['name'],kind='unit',legacy_id=u['id']) for u in legacy['units'])
    entities.extend(dict(id=e['id'],name=e['name'],kind='energy',legacy_id=e['id']) for e in legacy['energies'])
    def relation(source,kind,target,ref):
        data['relations'].append(dict(id=f"rel-{len(data['relations'])+1:03}",source_id=source,relation=kind,target_id=target,source_reference=ref))
    plant_regions={p['id']:'area-'+letter for p,letter in zip(legacy['plants'],'abc')}
    for area in plant_regions.values():relation(area,'BELONGS_TO','region-01','simulation-rules')
    for plant,area in plant_regions.items():relation(plant,'BELONGS_TO',area,'simulation-rules')
    for unit in legacy['units']:
        relation(unit['plant_id'],'HAS_UNIT',unit['id'],'legacy-kg')
        relation(unit['id'],'USES_ENERGY',unit['energy_type'],'legacy-kg')
    flow_pairs=[('external-d','area-a'),('external-d','area-b'),('external-d','area-c'),('area-a','area-b')]
    for source,target in flow_pairs:relation(target,'IMPORTS_FROM',source,'simulation-rules')
    for day,(key,label,description) in enumerate(CASES):
        a=start+timedelta(days=day)
        data['scenarios'].append(dict(id=key,label=label,time_start=a.isoformat(),time_end=(a+timedelta(days=1)).isoformat(),description=description))
    unit_limits={(r['scenario_id'],r['unit_id']):r for r in legacy['unit_periods']}
    plant_limits={(r['scenario_id'],r['plant_id']):r for r in legacy['plant_periods']}
    for t,scene in enumerate(source_scenarios):
        a=start+timedelta(hours=t);b=a+timedelta(hours=1)
        if scene['time_start']!=a.isoformat():raise ValueError('来源图谱小时不连续')
        def common(record_id,source='simulation-rules'):
            return dict(record_id=record_id,time_start=a.isoformat(),time_end=b.isoformat(),source_id=source,source_type='simulation',boundary_id=boundary)
        totals={key:0. for key in plant_regions.values()}
        for unit in legacy['units']:
            uid=unit['id'];limits=unit_limits[(scene['scenario_id'],uid)];lower=limits['min_energy_kwh'];upper=limits['max_energy_kwh']
            capid=f'cap-{uid}-{t:03}'
            data['capacity_records'].append(dict(common(capid,'legacy-kg'),entity_id=uid,entity_kind='unit',
                min_energy_kwh=lower,max_energy_kwh=upper,energy_unit='kWh'))
            # All actual fixture generation is below capacity and distinct from its maximum.
            utilization=rng.uniform(.52,.82) if unit['energy_type']=='thermal' else rng.uniform(.62,.88)
            generated=round(lower+(upper-lower)*utilization,6)
            row=dict(common(f'gen-{uid}-{t:03}'),unit_id=uid,generation_kwh=generated,
                     emission_mode='fuel' if unit['energy_type']=='thermal' else 'record',capacity_record_id=capid,energy_unit='kWh',co2_unit='kgCO2')
            if row['emission_mode']=='record':row['co2_kg']=0.0
            else:
                rate=rules['thermal_fuel_kg_per_kwh'][unit['plant_id']]
                data['fuel_records'].append(dict(common(f'fuel-{uid}-{t:03}'),unit_id=uid,fuel_id='simulation-coal',
                    fuel_mass_kg=round(generated*rate,6),carbon_fraction=rules['fuel_carbon_fraction'],
                    oxidation_fraction=rules['fuel_oxidation_fraction'],mass_unit='kg'))
            data['generation_records'].append(row);totals[plant_regions[unit['plant_id']]]+=generated
        for plant in legacy['plants']:
            limits=plant_limits[(scene['scenario_id'],plant['id'])]
            data['capacity_records'].append(dict(common(f"cap-{plant['id']}-{t:03}",'legacy-kg'),entity_id=plant['id'],entity_kind='plant',
                min_energy_kwh=limits['min_energy_kwh'],max_energy_kwh=limits['max_energy_kwh'],energy_unit='kWh'))
        day=t//24;hour=t%24
        factor=rules['external_factor_low'] if day in (1,3) else rules['external_factor_high'] if day==2 else round(.2+.6*(1+math.sin(hour*math.pi/12))/2,6) if day==5 else .45
        data['external_factor_records'].append(dict(common(f'external-factor-{t:03}'),region_id='external-d',direct_factor_kg_per_kwh=factor,factor_unit='kgCO2/kWh'))
        amounts={pair:0. for pair in flow_pairs}
        if day in (1,2):
            for area,ratio in zip(plant_regions.values(),(.20,.12,.16)):amounts[('external-d',area)]=totals[area]*ratio
        elif day==3:
            amounts[('external-d','area-b')]=totals['area-b']*.15
            amounts[('external-d','area-c')]=totals['area-c']*.10
            amounts[('area-a','area-b')]=totals['area-a']*.12
        elif day==4:amounts[('area-a','area-b')]=totals['area-a']*.10
        elif day==5:
            for area in plant_regions.values():amounts[('external-d',area)]=totals[area]*(.08+.10*(1+math.cos(hour*math.pi/12))/2)
        elif day==6:amounts[('external-d','area-c')]=totals['area-c']*.08
        for index,(source,target) in enumerate(flow_pairs):
            data['transfer_records'].append(dict(common(f'flow-{index+1}-{t:03}'),source_region_id=source,target_region_id=target,
                energy_kwh=round(amounts[(source,target)],6),energy_unit='kWh'))
    return data
