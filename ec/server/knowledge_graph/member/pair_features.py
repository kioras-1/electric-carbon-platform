"""Member classifier feature functions; no server or remote encoder initialization."""

import re,hashlib

COLUMN_SEEDS = {
    '企业/部门': ['发电厂区，北方火电厂、某发电公司', '报告主体，省级电网、企业、机组所属部门', '区域电网，华北地区、西北地区'],
    '电力指标': ['发电量、上网电量，电能计量，兆瓦时 MWh', '装机容量、有功功率，兆瓦 MW', '购电量或供电量，千瓦时 kWh'],
    '碳排放指标': ['二氧化碳排放总量，吨二氧化碳 tCO2', '电网基准线排放因子，tCO2/MWh', '温室气体排放强度、碳氧化率、CO2 当量'],
    '能源使用情况': ['主要燃料、能源品种，煤炭、天然气、柴油', '锅炉燃料消耗量、入炉煤量，吨标煤', '燃料的低位热值、燃料使用量，MJ/kg'],
}

KINDS = tuple(COLUMN_SEEDS)

LABELS = ('属性', '使用', '消耗', '产生', '无关系')

PAIR_FEATURE_VERSION = 'kg-column-pair-v1'

PAIR_CUES = tuple(re.compile(pattern, re.I) for pattern in (
    '发电量|用电量|供电量|用电率|上网电量|装机|容量|功率|贡献率',
    '排放|温室气体|碳氧化|CO2|基准线', '消耗|耗用|煤耗|入炉煤|耗煤|标准煤',
    '燃料|燃用|煤种|燃油|能源品种|能源种类', '产品|副产物|废弃物|产出|生成物',
    '日期|年份|期间|备注|序号|编号|联系电话',
))

def _column_features(column):
    import numpy as np

    name, unit = column['name'], column.get('unit', '')
    values = column.get('values', [])
    text = re.sub(r'\s+', '', (name + ' ' + unit).casefold())
    vector = np.zeros(96, dtype=np.float32)
    for index in range(len(text)):
        for size in (1, 2):
            piece = text[index:index + size]
            bucket = int.from_bytes(hashlib.blake2s(piece.encode(), digest_size=2).digest(), 'little')
            vector[bucket % len(vector)] += 1
    vector /= max(np.linalg.norm(vector), 1)
    cues = [float(bool(pattern.search(name + ' ' + unit))) for pattern in PAIR_CUES]
    numeric = sum(bool(re.match(r'^[-+]?\d', value)) for value in values) / max(1, len(values))
    return np.concatenate((vector, np.asarray([*cues, numeric, bool(unit)], dtype=np.float32)))

def _pair_features(left, right, left_type, right_type):
    import numpy as np

    types = [float(value == kind) for value in (left_type, right_type) for kind in KINDS]
    return np.concatenate((left, right, np.asarray(types, dtype=np.float32)))
