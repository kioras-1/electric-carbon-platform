"""Column clustering and type-enhanced relation classification for electric-carbon tables."""

import csv
import re
from functools import lru_cache

import numpy as np


VERSION = 'rpcl-kmeans-semantic-columns-v3'
OTHER = '其他'
MODEL_NAME = 'RPCL–K-means 列类型与语义解码'
RELATION_NAME = '实体类型增强列对分类器'
NUMBER = re.compile(r'^[+−-]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)(?:[eE][+−-]?\d+)?\s*([^\d\s].*)?$')
UNIT_CONTEXT = {
    'tco2e': '吨二氧化碳当量，温室气体排放质量', 'kgco2/kwh': '每千瓦时千克二氧化碳，电力排放因子',
    'gwh': '吉瓦时，发电量或用电量', 'gw': '吉瓦，发电功率或装机容量',
    'twh': '太瓦时，大规模发电量或用电量', 'mt': '百万吨，碳排放量或燃料消耗质量',
    '%': '百分比，比例或率', '吨': '吨，物质质量', '万吨': '万吨，能源消耗或碳排放质量',
    'tce': '吨标准煤，综合能源消耗量', '万tce': '万吨标准煤，综合能源消耗量',
    'm3': '立方米，气体或燃料体积', 'm3/s': '立方米每秒，水电站径流量或下泄流量',
    'm/s': '米每秒，风速或水流速度', 'm': '米，水头高度或水库水位',
    'mm': '毫米，降水量或蒸发量', 'km3': '立方千米，流域径流总量',
    'w/m2': '瓦每平方米，太阳辐照度', '℃': '摄氏度，环境气温或水温',
    '千瓦时': '千瓦时，发电量或用电量', '兆瓦时': '兆瓦时，发电量或用电量',
    '亿千瓦时': '亿千瓦时，区域或企业发电量', '亿kwh': '亿千瓦时，区域或企业发电量',
    'kgco2': '千克二氧化碳，排放质量', 'gco2/kwh': '每千瓦时克二氧化碳，电力排放因子',
    'tco2e/mwh': '每兆瓦时吨二氧化碳当量，电力排放强度',
    'gce/kwh': '每千瓦时克标准煤，供电煤耗', 'kwh/t': '每吨千瓦时，单位产量电耗',
    'gcal': '吉卡，热量', 'gj': '吉焦，热量或能源投入', 'nm3': '标准立方米，气体体积',
    'mj/nm3': '每标准立方米兆焦，气体燃料热值', 'tco2/tce': '每吨标准煤吨二氧化碳，燃料排放因子',
    '万千瓦时': '万千瓦时，电能', '万千瓦': '万千瓦，装机或功率',
}
EXPLICIT_RELATION = re.compile(r'正相关|负相关|产生|消耗|使用')


def pair_evidence(left, right):
    """Explicit header references constrain the scope and direction of correlation labels."""
    left_name, right_name = left['name'], right['name']
    match = EXPLICIT_RELATION.search(right_name)
    if not match:
        return ''
    cleaned = re.sub(r'[（(].*?[）)]', '', left_name).strip()
    prefix = right_name[:match.start()].strip()
    if match[0] in ('正相关', '负相关'):
        return match[0] if cleaned and prefix in {f'{link}{cleaned}' for link in ('与', '同', '对', '相对于')} else ''
    return match[0] if cleaned and prefix in (cleaned, '由' + cleaned) else ''


def column_content(column, unit_meanings):
    values = [value.strip() for value in column.get('values', []) if value.strip()]
    numbers = [match for value in values if (match := NUMBER.fullmatch(value))]
    numeric = column.get('numeric', len(numbers) > len(values) / 2)
    if numeric:
        units = {match[1].strip() for match in numbers if match[1]}
        unit = column.get('unit') or column.get('observed_unit') or (next(iter(units)) if len(units) == 1 else '')
        key = unit.casefold().replace(' ', '').replace('₂', '2').replace('³', '3')
        description = unit_meanings.get(key) or UNIT_CONTEXT.get(key) or unit
        return '数值列', [f'计量单位 {description}' if description else '未标注单位的数值指标']
    return '文本列', values or ['空白文本列']


def column_vectors(columns, encode, unit_meanings):
    profiles = [column_content(column, unit_meanings) for column in columns]
    headers = [f"表头 {column['name']}" for column in columns]
    # Keep each cell's multiplicity, while encoding repeated text only once.
    from collections import Counter
    content = [Counter(values) for _, values in profiles]
    unique = list(dict.fromkeys(value for counts in content for value in counts))
    memberships = {}
    for index, counts in enumerate(content):
        for value, frequency in counts.items():
            memberships.setdefault(value, []).append((index, frequency))
    encoded_headers = encode(headers)
    body = np.zeros_like(encoded_headers)
    for offset in range(0, len(unique), 128):
        batch = unique[offset:offset + 128]
        for value, vector in zip(batch, encode(batch)):
            for column, frequency in memberships[value]:
                body[column] += vector * frequency
    body /= np.maximum(np.linalg.norm(body, axis=1, keepdims=True), 1e-9)
    features = np.concatenate((encoded_headers, body), axis=1)
    return features, [kind for kind, _ in profiles]


def squared_distances(points, centers):
    return np.maximum(np.sum(points ** 2, axis=1)[:, None] + np.sum(centers ** 2, axis=1)
                      - 2 * points @ centers.T, 0)


def rpcl_initial_centers(points, rng):
    """Competing winners approach observations and runners-up move away."""
    count = min(len(points), max(5, round(2 * np.sqrt(len(points)))))
    centers = points[rng.choice(len(points), count, replace=False)].copy()
    for epoch in range(32):
        rate = .16 / (1 + epoch / 12)
        for point in points[rng.permutation(len(points))]:
            closest = np.argsort(np.sum((centers - point) ** 2, axis=1))[:2]
            winner, rival = closest
            centers[winner] += rate * (point - centers[winner])
            centers[rival] -= rate * .28 * (point - centers[rival])
    assignments = squared_distances(points, centers).argmin(axis=1)
    support = np.bincount(assignments, minlength=count)
    active = support >= max(2, int(len(points) * .045))
    return centers[active] if active.any() else centers[[int(support.argmax())]], count


def kmeans(points, centers):
    previous = None
    for _ in range(100):
        labels = squared_distances(points, centers).argmin(axis=1)
        if np.array_equal(labels, previous):
            break
        groups = [points[labels == index] for index in range(len(centers))]
        centers = np.stack([group.mean(axis=0) for group in groups if len(group)])
        previous = labels
    return centers


def _project(vectors, params):
    return np.maximum((vectors - params['mean']) @ params['projection'] + params['projection_bias'], 0)


def _cluster_types(params):
    semantic = np.maximum(params['centers'] @ params['decoder'] + params['decoder_bias'], 0)
    return semantic / np.maximum(semantic.sum(axis=1, keepdims=True), 1e-9)


def _enhanced_columns(projected, memberships, probabilities, columns, params, kinds, lexical_features):
    types = probabilities[memberships].copy()
    for index, column in enumerate(columns):
        rule = column.get('rule_type', '')
        if rule:
            types[index] = np.eye(len(kinds))[kinds.index(rule) if rule in kinds else -1]
    projected = projected - params['projection_bias']
    fused = np.tanh(projected + .6 * (types @ params['type_vectors']))
    return np.column_stack((fused, types, np.stack([lexical_features(column) for column in columns])))


def _sigmoid(logits):
    return 1 / (1 + np.exp(-np.clip(logits, -40, 40)))


def _pair_inputs(features, columns, pairs):
    indices = np.asarray(pairs)
    signs = [pair_evidence(columns[left], columns[right]) for left, right in pairs]
    flags = np.asarray([[3.0 * (sign == label) for label in ('正相关', '负相关', '产生', '消耗', '使用')] for sign in signs])
    return np.column_stack((features[indices[:, 0]], features[indices[:, 1]], flags))


def _correlation(left, right):
    x, y = left - left.mean(), right - right.mean()
    scale = np.linalg.norm(x) * np.linalg.norm(y)
    return float(np.clip(x @ y / scale, -1., 1.)) if scale else 0.


def _ranks(values):
    _, ranked, counts = np.unique(values, return_inverse=True, return_counts=True)
    return (counts.cumsum() - .5 * counts)[ranked]


def numeric_evidence(left, right):
    if not left or not right or len(left) != len(right):
        return None
    series = np.asarray((left, right), dtype=float)
    valid = np.isfinite(series).all(axis=0)
    x, y = series[:, valid]
    if len(x) < 4 or valid.mean() < .75 or min(len(np.unique(x)), len(np.unique(y))) < 3:
        return None
    r = _correlation(x, y)
    sign = 1. if r >= 0 else -1.
    middle = len(x) // 2
    # Differences remove a shared rising/falling time trend before looking for co-movement.
    consecutive = valid[1:] & valid[:-1]
    dx, dy = np.diff(series, axis=1)[:, consecutive]
    change = _correlation(dx, dy) if len(dx) >= 3 else 0.
    rank = _correlation(_ranks(x), _ranks(y))
    stability = min(sign * _correlation(x[:middle], y[:middle]), sign * _correlation(x[middle:], y[middle:])) if middle >= 3 else abs(r)
    features = np.asarray([abs(r), sign * rank, sign * change, stability, min(1., len(x) / 24), valid.mean()])
    if len(x) < 10:
        # Small report tables (4-9 rows, as in patent fig. 3) rely on strong Pearson + Spearman agreement.
        sufficient = abs(r) >= .85 and sign * rank >= .75
    else:
        sufficient = abs(r) >= .75 and sign * rank >= .65 and sign * change >= .50 and stability >= .55
    return features, sufficient, {'samples': len(x), 'pearson': round(r, 4), 'spearman': round(rank, 4),
                                  'changes': round(change, 4), 'coverage': round(float(valid.mean()), 4)}


def _observation_head():
    rng = np.random.default_rng(1047)
    features, targets = [], []
    for i in range(320):
        n = int(rng.integers(10, 65))
        base = rng.normal(size=n)
        noise = rng.normal(size=n)
        sign = (-1) ** i
        scenario = i % 5
        if scenario == 0:
            other = sign * (1.65 * base + noise * rng.uniform(.12, .55))
        elif scenario == 1:
            other = noise
        elif scenario == 2:
            trend = np.linspace(0, 10, n)
            base = base + trend
            other = noise + sign * trend
        elif scenario == 3:
            other = sign * base + noise * 1.4
        else:
            other = sign * base + noise * .2
            other[n // 2:] *= -1
        evidence = numeric_evidence(base.tolist(), other.tolist())
        features.append(evidence[0])
        targets.append(scenario == 0)
    inputs, output = np.asarray(features), np.asarray(targets)
    center = inputs.mean(0)
    scale = inputs.std(0).clip(min=.05)
    inputs = (inputs - center) / scale
    weights, bias = np.zeros(inputs.shape[1]), 0.
    for _ in range(650):
        error = _sigmoid(inputs @ weights + bias) - output
        weights -= .17 * (inputs.T @ error / len(inputs) + .004 * weights)
        bias -= .17 * error.mean()
    return {'numeric_weights': weights, 'numeric_bias': bias, 'numeric_center': center, 'numeric_scale': scale}


def read_pairs(path):
    with path.open(encoding='utf-8-sig', newline='') as source:
        return list(csv.DictReader(source))


def _training_columns(rows, kinds):
    columns, classes, pair_indices = [], [], []
    seen = {}
    for row in rows:
        pair = []
        for role in ('left', 'right'):
            kind = row[f'{role}_type']
            key = tuple(row[f'{role}_{field}'] for field in ('name', 'unit', 'values', 'type'))
            if key not in seen:
                seen[key] = len(columns)
                columns.append({'name': key[0], 'unit': key[1], 'values': key[2].split('|'), 'rule_type': kind})
                classes.append(kinds.index(kind) if kind in kinds else len(kinds) - 1)
            pair.append(seen[key])
        pair_indices.append(pair)
    return columns, np.asarray(classes), np.asarray(pair_indices)


def train(rows, encode, unit_meanings, kinds, relations, lexical_features):
    kinds = (*kinds, OTHER)
    columns, classes, pairs = _training_columns(rows, kinds)
    present = {row['label'] for row in rows}
    if present != {*relations, '无关系'} or set(classes) != set(range(len(kinds))):
        raise ValueError('training requires examples for all column types, relation types and no relation')

    vectors, _ = column_vectors(columns, encode, unit_meanings)
    mean = vectors.mean(axis=0)
    _, _, basis = np.linalg.svd(vectors - mean, full_matrices=False)
    projection = basis[:min(32, len(vectors) - 1)].T
    projection_bias = np.maximum(-(vectors - mean).dot(projection).min(axis=0), .02)
    params = {'mean': mean, 'projection': projection, 'projection_bias': projection_bias}
    points = _project(vectors, params)
    initial, initial_count = rpcl_initial_centers(points, np.random.default_rng(1024))
    centers = kmeans(points, initial)
    members = squared_distances(points, centers).argmin(axis=1)

    # Decode each cluster center to a semantic vector using its labeled training members.
    type_counts = np.zeros((len(centers), len(kinds)))
    np.add.at(type_counts, (members, classes), 1)
    frequency = type_counts / type_counts.sum(axis=1, keepdims=True)
    center_mean = centers.mean(axis=0)
    centered = centers - center_mean
    decoder = centered.T @ np.linalg.solve(centered @ centered.T + .025 * np.eye(len(centers)),
                                            frequency - frequency.mean(axis=0))
    params.update(centers=centers, decoder=decoder, decoder_bias=frequency.mean(axis=0) - center_mean @ decoder,
                  initial_count=initial_count, support=type_counts.sum(axis=1).astype(int),
                  novelty=max(.12, float(np.quantile(squared_distances(points, centers).min(axis=1), .95) * 2.25)),
                  type_vectors=np.stack([(points[classes == i] - projection_bias).mean(axis=0) for i in range(len(kinds))]))

    # Use decoded types in the training inputs. Simulate usable rules only for a subset of the profiles.
    typed = [{**column, 'rule_type': column['rule_type'] if index % 3 == 0 else ''}
             for index, column in enumerate(columns)]
    enriched = _enhanced_columns(points, members, _cluster_types(params), typed, params, kinds, lexical_features)
    features = _pair_inputs(enriched, columns, pairs)
    targets = np.asarray([[row['label'] == label for label in relations] for row in rows], dtype=float)
    weights = np.zeros((features.shape[1], len(relations)))
    intercept = np.zeros(len(relations))
    for _ in range(650):
        error = (_sigmoid(features @ weights + intercept) - targets) / len(features)
        weights -= .25 * (features.T @ error + .015 * weights)
        intercept -= .25 * error.sum(axis=0)
    return {**params, **_observation_head(), 'weights': weights, 'intercept': intercept, 'kinds': np.asarray(kinds),
            'relations': np.asarray(relations), 'version': VERSION}


@lru_cache(maxsize=2)
def load(path, encoder):
    with np.load(path, allow_pickle=False) as artifact:
        if str(artifact['version']) != VERSION or str(artifact['encoder']) != encoder:
            raise ValueError('column model version or encoder disagrees with the trained artifact')
        return dict(artifact)


def predict(columns, params, encode, unit_meanings, lexical_features):
    kinds = tuple(params['kinds'])
    vectors, column_kinds = column_vectors(columns, encode, unit_meanings)
    projected = _project(vectors, params)
    distances = squared_distances(projected, params['centers'])
    members = distances.argmin(axis=1)
    probabilities = _cluster_types(params)
    types, selected = [], []
    usable_columns = []
    for index, (column, representation, member) in enumerate(zip(columns, column_kinds, members)):
        scores = probabilities[member]
        runner, first = np.argsort(scores)[-2:]
        plausible = distances[index, member] <= params['novelty']
        score = float(scores[first]) if plausible else 0.0
        margin = float(scores[first] - scores[runner]) if plausible else 0.0
        kind = str(kinds[first]) if score >= .55 and margin >= .08 else ''
        types.append({'type': kind, 'score': round(score, 4), 'margin': round(margin, 4),
                      'cluster': int(member) + 1, 'column_kind': representation})
        rule = column.get('rule_type') or ''
        selected.append(rule if rule in ('限定条件', '行政区划') else kind or rule)
        usable_columns.append({**column, 'rule_type': selected[-1] or OTHER})
    features = _enhanced_columns(projected, members, probabilities, usable_columns, params, kinds, lexical_features)
    pairs = [(left, right) for left in range(len(selected)) for right in range(len(selected))
             if left != right and '限定条件' not in (selected[left], selected[right])]
    relations = {}
    metrics = {'电力指标', '能源使用情况', '碳排放指标'}
    if pairs:
        scores = _sigmoid(_pair_inputs(features, columns, pairs) @ params['weights'] + params['intercept'])
        for (left, right), row in zip(pairs, scores):
            best = int(row.argmax())
            confidence = float(row[best])
            label = str(params['relations'][best]) if confidence >= .65 else '无关系'
            explicit = pair_evidence(columns[left], columns[right])
            # Patent section 1.3 threshold (epsilon = 0.80): allow high-confidence metric-pair semantics
            # even when headers do not literally contain the relation word.
            high_semantic = (confidence >= .80 and set((selected[left], selected[right])) <= metrics
                             and selected[left] != selected[right] and label in ('正相关', '负相关', '产生', '消耗'))
            if (label in ('正相关', '负相关') or selected[left] != '企业/部门') and label != explicit and not high_semantic:
                label = '无关系'
            info = {}
            # Observations are symmetric. Score each unordered numeric pair once, in table order.
            if left < right and set((selected[left], selected[right])) <= metrics and label == '无关系':
                evidence = numeric_evidence(columns[left].get('aligned_values'), columns[right].get('aligned_values'))
                if evidence and evidence[1]:
                    numbers, _, stat = evidence
                    if stat['samples'] < 10:
                        score = min(.95, round(.55 + .40 * abs(stat['pearson']), 4))
                    else:
                        z = (numbers - params['numeric_center']) / params['numeric_scale']
                        score = float(_sigmoid(z @ params['numeric_weights'] + params['numeric_bias']))
                    if score >= .70:
                        label = '观测正相关' if stat['pearson'] > 0 else '观测负相关'
                        confidence = score
                        info['numeric_evidence'] = stat
            if label == '无关系':
                confidence = 1 - confidence
            relations[f'{left}:{right}'] = {'label': label, 'score': round(confidence, 4), **info,
                                           **({'header_relation': explicit} if explicit else {})}
    return {'types': types, 'relations': relations, 'method': VERSION, 'type_model': MODEL_NAME,
            'relation_model': RELATION_NAME, 'all_pairs': True, 'numeric_pairs': True,
            'clusters': len(params['centers']),
            'initial_clusters': int(params['initial_count']), 'classifier_ready': True, 'encoder_ready': True}
