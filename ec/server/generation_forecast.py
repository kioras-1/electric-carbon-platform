"""Forecast energy generation using historical measurements and graph-selected factors."""

import csv
import hashlib
import io
import json
import logging
import math
import os
import queue
import random
import re
import subprocess
import sys
import threading
import unicodedata
from bisect import bisect_left
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec
from operator import mul
from pathlib import Path
from statistics import fmean
from time import perf_counter

from flask import Blueprint, Response, jsonify, request
from flask_jwt_extended import jwt_required
from generation_station_graph import station_graph, station_timezone


generation_api = Blueprint('generation_api', __name__, url_prefix='/api/generation-forecast')
MAX_ROWS = 20_000
MAX_HORIZON = 720
MAX_FACTORS = 8
BACKTEST_DAYS = (1, 7, 30)
INTERVALS = {15: (96, '15 分钟'), 30: (48, '30 分钟'), 60: (24, '1 小时'), 1440: (7, '1 天')}
UNIT_IN_KWH = {'kWh': 1, 'MWh': 1_000, 'GWh': 1_000_000}
TIME_KEYS = {'timestamp', 'datetime', 'date', 'time', '时间', '日期', '采样时间', '日期时间'}
ALIASES = {
    '发电量': ('发电电量', 'generation', 'energy generation', 'generated energy'),
    '径流量': ('入库流量', '入库径流', '流量', 'runoff', 'inflow', 'streamflow'),
    '水头高度': ('水头', '净水头', 'head', 'water head'),
    '降水量': ('降雨量', 'precipitation', 'rainfall'),
    '可用机组': ('开机台数', '可用机组数', '运行机组数', 'available units'),
    '风速': ('平均风速', '轮毂风速', 'wind speed'),
    '空气密度': ('air density',),
    '太阳辐照度': ('辐照度', '太阳辐射', 'irradiance', 'solar irradiance', 'ghi'),
    '组件温度': ('光伏组件温度', 'module temperature'),
    '云量': ('cloud cover',),
    '燃料供应量': ('给煤量', '燃煤量', '燃料流量', 'fuel flow'),
    '调度指令': ('调度计划', '计划出力', 'dispatch setpoint'),
}
BUILTIN_FACTORS = {
    'hydro': [('径流量', '发电量'), ('水头高度', '发电量'), ('可用机组', '发电量'), ('降水量', '径流量')],
    'wind': [('风速', '发电量'), ('空气密度', '发电量'), ('可用机组', '发电量')],
    'solar': [('太阳辐照度', '发电量'), ('组件温度', '发电量'), ('可用机组', '发电量'), ('云量', '太阳辐照度')],
    'thermal': [('燃料供应量', '发电量'), ('调度指令', '发电量'), ('可用机组', '发电量')],
    'general': [('可用机组', '发电量'), ('调度指令', '发电量')],
}
DRIVES = {'影响', '决定', '驱动', '制约', '导致', '供应', 'affects', 'influences'}
DEPENDS = {'依赖', '计算依赖', '取决于', 'depends on'}
RELATED = {'正相关', '负相关', '观测正相关', '观测负相关', '相关', 'correlates with'}
COLUMN_UNIT = re.compile(r'(?<![A-Za-z])([kmg]wh?)\s*[\])]?$', re.I)
GENERATION_NAME = re.compile(
    r'发电(?:电量|量)|产电量|^(?:(?:hydro|wind|solar|thermal)?(?:net|gross|total|actual|electricity|energy|power)*'
    r'generation(?:actual|energy|total|\d+)?|generatedenergy|energygenerated)$'
)


class ForecastInputError(ValueError):
    pass


class TemporalRelations(list):
    def __init__(self):
        super().__init__()
        self.validity = defaultdict(list)
        self.provenance = {}
        self.station = None
        self.columns = {}
        self.zone = None


TCN_SLOTS = threading.BoundedSemaphore(1)


def _key(value):
    value = unicodedata.normalize('NFKC', value).strip().casefold()
    value = re.sub(r'\([^()]*\)\s*$', '', value)
    value = re.sub(r'[_\s]+(?:kwh|mwh|gwh|m3/s|mm)$', '', value)
    return re.sub(r'[_\s]+', '', value)


ALIAS_KEYS = {_key(label): canonical for canonical, labels in ALIASES.items() for label in (canonical, *labels)}


def _entity(value):
    key = _key(value)
    return _key(ALIAS_KEYS.get(key, key))


def _csv_rows():
    file = request.files.get('file')
    if not file or not file.filename.lower().endswith('.csv'):
        raise ForecastInputError('请选择历史发电量 CSV 文件。')
    data = file.read()
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ForecastInputError('CSV 编码无法识别，请保存为 UTF-8 或 GB18030。')
    reader = csv.reader(io.StringIO(text), strict=True)
    columns = [column.strip() for column in next(reader, [])]
    if not 2 <= len(columns) <= 80 or any(not column or len(column) > 120 for column in columns):
        raise ForecastInputError('CSV 首行需要 2 至 80 个有效列名。')
    if len(set(columns)) != len(columns):
        raise ForecastInputError('CSV 存在重复列名，请为各列使用不同名称。')
    rows = []
    for row in reader:
        if not any(cell.strip() for cell in row):
            continue
        if len(row) != len(columns):
            raise ForecastInputError(f'CSV 第 {reader.line_num} 行的列数与表头不一致。')
        if len(rows) >= MAX_ROWS:
            raise ForecastInputError(f'最多支持 {MAX_ROWS} 条历史记录，请截取目标时间段。')
        rows.append((reader.line_num, row))
    if not rows:
        raise ForecastInputError('CSV 没有历史记录。')
    return columns, rows


def _builtin_graph(kind):
    return [(left, '影响', right) for left, right in BUILTIN_FACTORS[kind]]


def _infer_generation_type(columns, target):
    label = _key(target)
    for kind, aliases in (
        ('hydro', ('水电', '水力', 'hydro')), ('wind', ('风电', '风力', 'wind')),
        ('solar', ('光伏', '太阳能', 'solar')), ('thermal', ('火电', '火力', '燃煤', 'thermal')),
    ):
        if any((label.startswith(alias) if alias.isascii() else alias in label) for alias in aliases):
            return kind
    headers = {_entity(column) for column in columns} - {'可用机组', '调度指令'}
    matching = [kind for kind, edges in BUILTIN_FACTORS.items() if kind != 'general'
                and any(left in headers for left, _ in edges)]
    return matching[0] if len(matching) == 1 else 'general'


def _load_graph(kind):
    file = request.files.get('graph')
    if not file:
        return _builtin_graph(kind), '内置关系'
    data = file.stream.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024:
        raise ForecastInputError('图谱 JSON 最大支持 4 MiB。')
    try:
        graph = json.loads(data)
    except (ValueError, RecursionError):
        raise ForecastInputError('图谱 JSON 无法读取，请使用知识图谱构建模块导出的 KG JSON。')
    edges = graph.get('edges') if isinstance(graph, dict) else None
    if not isinstance(edges, list) or not edges or len(edges) > 10_000:
        raise ForecastInputError('图谱 JSON 需要包含 1 至 10000 条 edges 关系。')
    triples = TemporalRelations()
    if graph.get('schema') == 'hydro_station_v1':
        try:
            triples.station, triples.columns, edges = station_graph(graph, _entity)
            if triples.station['timezone']:
                triples.zone = station_timezone(triples.station['timezone'])
        except ValueError as error:
            raise ForecastInputError(str(error)) from error
    for edge in edges:
        fields = ('subject', 'predicate', 'object')
        if not isinstance(edge, dict) or any(not isinstance(edge.get(key), str) or not edge[key].strip()
                                              for key in fields):
            raise ForecastInputError('图谱关系需要包含 subject、predicate 和 object 三个文本字段。')
        triple = tuple(edge[key].strip() for key in fields)
        triples.append(triple)
        triples.provenance[_tcn_triple(triple)] = {
            key: edge[key] for key in ('id', 'source', 'evidence', 'valid_from', 'valid_to', 'timestamp', 'known_at')
            if edge.get(key) is not None}
        try:
            if edge.get('valid_from') is not None or edge.get('valid_to') is not None:
                start = _relation_time(edge.get('valid_from'), triples.zone)
                end = _relation_time(edge.get('valid_to'), triples.zone)
                if start is not None and end is not None and end <= start:
                    raise ValueError()
                window = (start, end, False)
            elif edge.get('timestamp') is not None:
                window = (_relation_time(edge['timestamp'], triples.zone), None, True)
            else:
                window = (None, None, False)
            known_at = _relation_time(edge.get('known_at'), triples.zone)
            triples.validity[_tcn_triple(triple)].append((*window, known_at) if known_at else window)
        except (ValueError, OverflowError, TypeError):
            raise ForecastInputError('图谱关系的 timestamp、valid_from、valid_to、known_at 需要使用有效的 ISO 日期时间。')
    return triples, '导入图谱'


def _relation_time(value, zone=None):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError()
    stamp = datetime.fromisoformat(value)
    if zone is not None and stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=zone)
    return stamp.astimezone(timezone.utc).replace(tzinfo=None) if stamp.tzinfo else stamp


def _tcn_triple(triple):
    head, predicate, tail = triple
    return _entity(head), predicate.casefold(), _entity(tail)


def _temporal_edges(factors, graph, times):
    zone = getattr(graph, 'zone', None)
    times = [_relation_time(stamp.isoformat(), zone) for stamp in times]
    result = {}
    validity = getattr(graph, 'validity', {})
    for factor in factors:
        path = [_tcn_triple(edge) for edge in factor['path']]
        factor['temporal_only'] = False
        for edge in path:
            windows = validity.get(edge, [(None, None, False)])
            # An open-ended window (no start, no end, not a point) keeps the factor usable;
            # known_at makes the tuple length 4, so compare fields instead of tuples.
            factor['temporal_only'] |= not any(start is None and end is None and not point
                                               for start, end, point, *known in windows)
            if edge in result:
                continue
            ranges = []
            for start, end, point, *known in windows:
                first = bisect_left(times, start) if start else 0
                stop = bisect_left(times, end) if end else len(times)
                if point:
                    stop = first + 1 if first < len(times) and times[first] == start else first
                if stop > first:
                    if known:
                        after_last_origin = len(times) > 1 and known[0] > times[-1] + (times[-1] - times[-2])
                        ranges.append((first, stop, len(times) + 1 if after_last_origin else bisect_left(times, known[0])))
                    else:
                        ranges.append((first, stop))
            result[edge] = {'triple': edge, 'ranges': ranges,
                            'provenance': getattr(graph, 'provenance', {}).get(edge, {})}
    return list(result.values())


CONTEXT_PREDICATES = {'属性', '连接', '供应', 'attribute', 'connected to', 'connects', 'supplies', 'supply'}


def _context_edges(triples, used, factor_edges=()):
    """Edges that touch model entities but cannot act as measured factors themselves."""
    context = []
    for head, predicate, tail in triples:
        edge = (head, predicate, tail)
        if edge in factor_edges:
            continue
        if _entity(head) not in used and _entity(tail) not in used:
            continue
        context.append(edge)
    return context


def _event_windows(graph, times):
    """Bounded, known relations become future-event masks over the forecast horizon."""
    zone = getattr(graph, 'zone', None)
    stamps = [_relation_time(stamp.isoformat(), zone) for stamp in times]
    events = []
    for triple, windows in getattr(graph, 'validity', {}).items():
        for window in windows:
            start, end, point, *known = window
            if point or start is None or end is None or not known:
                continue
            first, stop = bisect_left(stamps, start), bisect_left(stamps, end)
            if stop <= first:
                continue
            events.append({'key': '|'.join(triple), 'start': first, 'stop': stop,
                           'known': max(0, bisect_left(stamps, known[0])),
                           'source': (getattr(graph, 'provenance', {}).get(triple) or {}).get('source')})
    return events


def _factor_paths(triples, anchor):
    """Traverse incoming influence paths, with reversed dependencies and symmetric correlations."""
    ancestors = defaultdict(list)
    for head, predicate, tail in triples:
        predicate = predicate.casefold()
        left, right = _entity(head), _entity(tail)
        if left == right:
            continue
        if predicate in DRIVES | RELATED:
            ancestors[right].append((left, (head, predicate, tail), predicate in RELATED))
        if predicate in DEPENDS | RELATED:
            ancestors[left].append((right, (head, predicate, tail), predicate in RELATED))
    queue = deque([(anchor, (), 1.0)])
    found = {anchor: ((), 1.0)}
    while queue:
        node, path, weight = queue.popleft()
        if len(path) >= 2:
            continue
        for source, edge, correlation in ancestors[node]:
            if source in found:
                continue
            next_path = (edge, *path)
            next_weight = weight * (0.65 if path else 1) * (0.75 if correlation else 1)
            found[source] = (next_path, next_weight)
            queue.append((source, next_path, next_weight))
    del found[anchor]
    return found


def _graph_target_options(triples):
    nodes = {}
    for head, predicate, tail in triples:
        relation = predicate.casefold()
        if relation in DRIVES | RELATED:
            nodes.setdefault(_entity(tail), tail)
        if relation in DEPENDS | RELATED:
            nodes.setdefault(_entity(head), head)
    return nodes


def _choose_graph_target(nodes, target_column, requested):
    if requested:
        target = nodes.get(_entity(requested))
        if target is None:
            raise ForecastInputError('所选目标实体在图谱中没有可用于预测的关系。')
        return target
    default = nodes.get(_entity(target_column)) or nodes.get(_entity('发电量'))
    if default:
        return default
    generation = [label for label in nodes.values() if _is_generation_column(label)]
    return generation[0] if len(generation) == 1 else ''


def _factor_entity(key, path):
    left, _, right = path[0]
    return left if _entity(left) == key else right


def _imported_factor_columns(columns, paths, overrides, declared=None):
    # Reserve explicitly assigned columns before matching the remaining entities by name.
    manual = {}
    reserved = set()
    for label, column in overrides.items():
        if column is not None and (not isinstance(column, str) or column not in columns or column in reserved):
            raise ForecastInputError('每个图谱因素需要对应一个不同的有效 CSV 列。')
        key = _entity(label)
        if key not in paths or key in manual:
            raise ForecastInputError('列映射中的实体必须是所选目标的关联因素，且每个实体对应一列。')
        manual[key] = column or ''
        if column is not None:
            reserved.add(column)
    automatic = {}
    for key, column in (declared or {}).items():
        if key in paths and column in columns and column not in reserved:
            automatic[key] = column
            reserved.add(column)
    for column in columns:
        if column not in reserved:
            automatic.setdefault(_entity(column), column)
    return {key: manual.get(key, automatic.get(key, '')) for key in paths}


def _timestamp(value, line):
    value = value.strip()
    try:
        if not re.match(r'^\d{4}[-/]\d{2}[-/]\d{2}', value):
            raise ValueError
        return datetime.fromisoformat(value.replace('/', '-').replace('Z', '+00:00'))
    except ValueError:
        raise ForecastInputError(f'第 {line} 行时间无效，请使用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS。')


def _is_time_column(rows, index):
    try:
        for line, row in rows:
            _timestamp(row[index], line)
    except ForecastInputError:
        return False
    return True


def _is_generation_column(name):
    name = unicodedata.normalize('NFKC', name).strip()
    unit = COLUMN_UNIT.search(name)
    if unit and not unit[1].lower().endswith('h'):
        return False
    label = name[:unit.start()].rstrip(' ([_') if unit else name
    return bool(GENERATION_NAME.search(_key(label)) or _entity(label) == '发电量')


def _number(value):
    try:
        result = float(value.strip())
        return result if math.isfinite(result) and abs(result) <= 1e15 else None
    except ValueError:
        return None


def _sort_by_time(rows, time_index):
    ordered = [(_timestamp(row[time_index], line), line, row) for line, row in rows]
    zone = ordered[0][0].tzinfo
    if any((stamp.tzinfo is None) != (zone is None) for stamp, _, _ in ordered):
        raise ForecastInputError('时间列需要统一使用带时区或不带时区的格式。')
    ordered.sort(key=lambda record: record[0])
    times = [stamp.astimezone(zone) if zone else stamp for stamp, _, _ in ordered]
    return times, [(line, row) for _, line, row in ordered]


def _order_by_time(rows, time_index):
    times, ordered = _sort_by_time(rows, time_index)
    if len(times) < 2:
        raise ForecastInputError('至少需要两条时间记录来识别采样间隔。')
    step = times[1] - times[0]
    if any(a == b for a, b in zip(times, times[1:])):
        raise ForecastInputError('时间列包含重复时间，请为每个时刻保留一条记录。')
    if step.total_seconds() / 60 not in INTERVALS or any(b - a != step for a, b in zip(times, times[1:])):
        raise ForecastInputError('时间序列需要连续等间隔，支持 15 分钟、30 分钟、1 小时和 1 天。')
    return times, step, ordered


def _measurements(columns, rows, time_column, target, paths):
    time_index, target_index = columns.index(time_column), columns.index(target)
    times, step, ordered = _order_by_time(rows, time_index)
    generation = []
    for line, row in ordered:
        value = _number(row[target_index])
        if value is None or value < 0:
            raise ForecastInputError(f'第 {line} 行发电量需要是非负数值，且不能留空。')
        generation.append(value)
    data, factors = _match_measurements(columns, ordered, generation, {time_index, target_index}, paths)
    return times, step, data, factors


def _match_measurements(columns, rows, target_values, excluded, paths, *, imported=None):
    signals = [target_values]
    candidates = []
    mapped = {name: key for key, name in imported.items() if name} if imported is not None else {}
    matches = []
    for index, name in enumerate(columns):
        key = mapped.get(name) if imported is not None else _entity(name)
        if index not in excluded and key in paths:
            path, weight = paths[key]
            matches.append((index, name, key, path, weight))
    matches.sort(key=lambda item: (-item[4], item[0]))
    for index, name, key, path, weight in matches:
        signals.append([_number(row[index]) for _, row in rows])
        factor = {'column': name, 'path': path, 'weight': round(weight, 3), 'key': key}
        if imported is not None:
            factor['entity'] = _factor_entity(key, path)
        candidates.append(factor)
    return list(zip(*signals)), candidates


def _usable_factors(data, candidates):
    if not candidates:
        return data, [], []
    indices, matched, skipped = [0], [], []
    for index, factor in enumerate(candidates, 1):
        series = [row[index] for row in data]
        if (factor.get('temporal_only') or len(matched) >= MAX_FACTORS
                or any(value is None for value in series) or _factor_quality(series) != 'available'):
            skipped.append(factor['column'])
            continue
        indices.append(index)
        matched.append(factor)
    return [tuple(row[index] for index in indices) for row in data], matched, skipped


def _factor_quality(values):
    present = [value for value in values if value is not None]
    if not present:
        return 'missing'
    return 'constant' if min(present) == max(present) else 'available'


def _features(values, index, period, weekly_period):
    phase = (index % period) * (2 * math.pi / period)
    recent_lag = max(2, period // 4)
    trend = values[index - 1][0] - values[index - recent_lag][0]
    features = (math.sin(phase), math.cos(phase), trend, *values[index - 1], *values[index - period])
    if weekly_period:
        day = (index % weekly_period) // (weekly_period // 7)
        features += (*(float(day == other) for other in range(1, 7)), *values[index - weekly_period])
    return features


def _dot(left, right):
    return sum(map(mul, left, right))


def _solve_positive_definite(matrix, vector):
    """Solve the small, regularized normal equations by elimination and back-substitution."""
    size = len(vector)
    for i, row in enumerate(matrix):
        for j in range(i + 1, size):
            scale = matrix[j][i] / row[i]
            matrix[j][i + 1:] = [value - scale * pivot for value, pivot in zip(matrix[j][i + 1:], row[i + 1:])]
            vector[j] -= scale * vector[i]
    coefficients = [0.0] * size
    for i in reversed(range(size)):
        coefficients[i] = (vector[i] - _dot(matrix[i][i + 1:], coefficients[i + 1:])) / matrix[i][i]
    return coefficients


def _ridge_forecast(history, horizon, period, weights, *, weekly_period=0, future_factors=None,
                    bounds=(0, math.inf)):
    size = len(history)
    if weekly_period <= period or size < 2 * weekly_period:
        weekly_period = 0
    first = max(period, weekly_period)
    features = list(zip(*(_features(history, index, period, weekly_period) for index in range(first, size))))
    averages = [fmean(column) for column in features]
    scales = []
    normalized = []
    for column, average in zip(features, averages):
        scale = math.sqrt(fmean((value - average) ** 2 for value in column))
        scales.append(scale if scale >= 1e-8 else 1)
        normalized.append([(value - average) / scales[-1] for value in column])
    width = len(normalized)
    matrix = [[0.0] * width for _ in range(width)]
    for i, left in enumerate(normalized):
        for j in range(i, width):
            matrix[i][j] = matrix[j][i] = _dot(left, normalized[j])
    penalties = [1, 1, 0.75, *weights, *weights]
    if weekly_period:
        penalties.extend([0.75] * 6 + weights)
    for i, weight in enumerate(penalties):
        matrix[i][i] += 4 / weight ** 2
    actual = [row[0] for row in history[first:]]
    mean = fmean(actual)
    centered = [value - mean for value in actual]
    coefficients = _solve_positive_definite(matrix, [_dot(column, centered) for column in normalized])
    values = list(history)
    lower, upper = bounds
    # Guard against unstable feedback in long recursive forecasts using the training range.
    observed_low = min(row[0] for row in history)
    observed_high = max(row[0] for row in history)
    observed_span = observed_high - observed_low
    lower = max(lower, observed_low - observed_span)
    upper = min(upper, observed_high + observed_span)
    if future_factors is None:
        future_factors = [()] * horizon
    for index, factors in enumerate(future_factors, size):
        inputs = [(value - average) / scale for value, average, scale in
                  zip(_features(values, index, period, weekly_period), averages, scales)]
        estimate = min(upper, max(lower, mean + _dot(inputs, coefficients)))
        values.append((estimate, *factors))
    return [row[0] for row in values[size:]]


def _repeat_cycle(series, horizon, period):
    return [series[-period + index % period][0] for index in range(horizon)]


def _observed_cycle(data, steps_per_day):
    max_lag = min(720, 28 * steps_per_day, len(data) // 2)
    if max_lag < 4:
        return None
    window = min(480, 2 * max_lag, len(data) - max_lag)
    values = [row[0] for row in data[-(window + max_lag):]]
    offset = len(values) - window
    recent = values[offset:]
    center = fmean(recent)
    variance = fmean((value - center) ** 2 for value in recent)
    if not variance:
        return None

    # Find a clear minimum in the lag error, excluding the short-lag trend.
    scores = [fmean((a - b) ** 2 for a, b in zip(recent, values[offset - lag:offset - lag + window]))
              for lag in range(1, max_lag + 1)]
    candidates = [(lag, scores[lag - 1]) for lag in range(2, max_lag)
                  if scores[lag - 1] < scores[lag - 2] and scores[lag - 1] <= scores[lag]]
    if not candidates:
        return None
    best = min(error for _, error in candidates)
    if best > 0.4 * variance:
        return None
    return next(lag for lag, error in candidates if error <= best + 0.015 * variance)


def _factor_forecast(series, horizon, period, weekly_period, discrete):
    def lagged_regression(data, steps):
        levels = [row[0] for row in data]
        return _ridge_forecast(data, steps, period, [1], weekly_period=weekly_period,
                               bounds=(min(levels), max(levels)))

    candidates = {
        '延续最近观测': lambda data, steps: [data[-1][0]] * steps,
        '延续最近周期': lambda data, steps: _repeat_cycle(data, steps, period),
    }
    if not discrete:
        candidates['时序回归'] = lagged_regression
    steps = min(horizon, (len(series) - period - 12) // 2)
    if period < weekly_period <= len(series) - 2 * steps:
        candidates['延续最近一周'] = lambda data, steps: _repeat_cycle(data, steps, weekly_period)
    errors = {name: [] for name in candidates}
    for origin in range(len(series) - 2 * steps, len(series), steps):
        actual = series[origin:origin + steps]
        for name, predict in candidates.items():
            projected = predict(series[:origin], steps)
            errors[name].extend(abs(estimate - row[0]) for estimate, row in zip(projected, actual))
    chosen = min(errors, key=lambda name: fmean(errors[name]))
    return chosen, candidates[chosen](series, horizon)


def _graph_forecast(data, horizon, period, weekly_period, factors):
    choices, estimates = [], []
    for index, factor in enumerate(factors, 1):
        series = [(row[index],) for row in data]
        method, projection = _factor_forecast(series, horizon, period, weekly_period,
                                              _entity(factor.get('entity', factor['column'])) == '可用机组')
        choices.append(method)
        estimates.append(projection)
    weights = [1, *(factor['weight'] for factor in factors)]
    return _ridge_forecast(data, horizon, period, weights, weekly_period=weekly_period,
                           future_factors=zip(*estimates)), choices, estimates


def _backtest(values, methods, horizon, minimum, *, shared_origins=(), require_shared=False):
    # Each fold predicts the full horizon from data available at its forecast origin.
    folds = min(3, (len(values) - minimum) // horizon)
    if folds < 2:
        return {'steps': horizon, 'folds': 0, 'metrics': {}, 'selected': None}

    origins = list(range(len(values) - folds * horizon, len(values), horizon))
    comparable = [origin for origin in origins if origin in shared_origins]
    if require_shared and len(comparable) < 2:
        return {'steps': horizon, 'folds': 0, 'metrics': {}, 'selected': None}
    if len(comparable) >= 2:
        origins = comparable
    folds = len(origins)
    results = {method: [] for method in methods}
    for origin in origins:
        train = values[:origin]
        actual = [row[0] for row in values[origin:origin + horizon]]
        actual_high, actual_low = max(actual), min(actual)
        for method, predict in methods.items():
            estimates = predict(train, horizon)
            if estimates is None:
                continue
            errors = [estimate - measured for estimate, measured in zip(estimates, actual)]
            results[method].append((fmean(map(abs, errors)), fmean(error ** 2 for error in errors),
                                    abs(max(estimates) - actual_high), abs(min(estimates) - actual_low)))

    metrics = {}
    for method, scores in results.items():
        if len(scores) == folds:
            mae, mse, peak_mae, trough_mae = map(fmean, zip(*scores))
            metrics[method] = {'mae': mae, 'rmse': math.sqrt(mse), 'peak_mae': peak_mae, 'trough_mae': trough_mae}
    selected = min(metrics, key=lambda method: metrics[method]['mae']) if metrics else None
    return {'steps': horizon, 'folds': folds, 'metrics': metrics, 'selected': selected}


def _forecast_config():
    # This optional file keeps the local Torch interpreter available across API restarts.
    config_dir = Path(os.getenv('EC_CONFIG_DIR') or Path(__file__).resolve().parents[1] / 'config')
    config_file = config_dir / 'forecast-tcn.local.json'
    try:
        config = json.loads(config_file.read_text(encoding='utf-8-sig'))
        python, paths = config['python'], config.get('pythonpath', [])
        if not isinstance(python, str) or not isinstance(paths, list) or not all(isinstance(path, str) for path in paths):
            raise ValueError()
    except FileNotFoundError:
        config, python, paths = {}, None, []
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        logging.warning('Could not read local forecast TCN runtime settings')
        config, python, paths = {}, None, []
    python = os.getenv('FORECAST_TORCH_PYTHON') or python
    if not python and find_spec('torch') and find_spec('numpy'):
        python = sys.executable
    return python, os.getenv('FORECAST_TORCH_PATH') or os.pathsep.join(paths), config


@generation_api.post('/report-graph')
@jwt_required()
def report_graph():
    from kg_document import DocumentError, decode_text, read_pdf

    report = request.files.get('report')
    if report is None:
        return jsonify(message='请选择运行报告。'), 400
    name = Path(report.filename or '').name
    data = report.stream.read(8 * 1024 * 1024 + 1)
    if not data or len(data) > 8 * 1024 * 1024:
        return jsonify(message='运行报告须为 8 MiB 以内的 TXT 或 PDF 文件。'), 400
    try:
        if name.lower().endswith('.txt'):
            pages = [(1, decode_text(data))]
        elif name.lower().endswith('.pdf'):
            document, _ = read_pdf(data)
            pages = [(page.number, page.text) for page in document if page.text.strip()]
        else:
            return jsonify(message='运行报告须为 TXT 或 PDF 文件。'), 400
    except DocumentError as error:
        return jsonify(message=str(error)), 400
    if not pages or not any(text.strip() for _, text in pages):
        return jsonify(message='运行报告中没有可读取的文字。'), 400
    python, paths, config = _forecast_config()
    encoder = os.getenv('FORECAST_REPORT_ENCODER') or config.get('report_encoder')
    trained = Path(__file__).with_name('forecast-report.pt')
    if not python or not encoder or not trained.is_file():
        return jsonify(message='本机运行报告抽取模型尚未配置。'), 503
    environment = os.environ.copy()
    if paths:
        environment['PYTHONPATH'] = paths
    worker = Path(__file__).with_name('generation_report_model.py')
    try:
        output = subprocess.run([python, '-B', str(worker), '--encoder', str(encoder), '--model', str(trained)],
                                input=json.dumps({'pages': [(page, text[:50_000]) for page, text in pages[:30]]}),
                                encoding='utf-8', capture_output=True, check=True, timeout=60,
                                env=environment, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        graph = json.loads(output.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        logging.warning('Report graph extraction failed: %s %s', error, (getattr(error, 'stderr', '') or '')[-1600:])
        return jsonify(message='运行报告关系抽取未完成。'), 503
    if not graph.get('edges'):
        return jsonify(message='运行报告中没有达到置信阈值的电力关系。'), 422
    graph.update(document=name, report_dated_edges=sum(
        bool(edge.get('timestamp') or edge.get('valid_from')) for edge in graph['edges']))
    return jsonify(graph)


def _run_tcn_worker(command, payload_text, environment, timeout, progress=None):
    """Run the TCN worker subprocess; when progress is given, stream stderr PROGRESS lines live."""
    if progress is None:
        completed = subprocess.run(command, input=payload_text, encoding='utf-8', capture_output=True,
                                   check=True, timeout=timeout, env=environment,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return json.loads(completed.stdout)
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding='utf-8', env=environment,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    stdout_chunks = []

    def _read_stdout():
        stdout_chunks.append(proc.stdout.read())

    reader = threading.Thread(target=_read_stdout, daemon=True)
    reader.start()
    try:
        proc.stdin.write(payload_text)
        proc.stdin.close()
    except OSError:
        pass
    stderr_lines = []
    for raw_line in proc.stderr:
        line = raw_line.strip()
        if line.startswith('PROGRESS '):
            try:
                info = json.loads(line[9:])
                done, total = int(info.get('done', 0)), int(info.get('total', 1))
                horizon = info.get('horizon')
                if info.get('main'):
                    label = f'现场训练主预测模型（{horizon} 步，{done}/{total}）'
                else:
                    label = f'现场训练回测折（{horizon} 步，{done}/{total}）'
                progress('model', 'running', label, done=done, total=total)
            except (ValueError, TypeError):
                pass
        elif line:
            stderr_lines.append(line)
    reader.join(timeout=timeout)
    code = proc.wait(timeout=timeout)
    if code != 0:
        raise subprocess.CalledProcessError(code, command, output=''.join(stdout_chunks),
                                            stderr='\n'.join(stderr_lines))
    return json.loads(''.join(stdout_chunks))


def _tcn_predictions(values, factors, anchor, graph, times, period, per_day, spans, horizon, minimum,
                     *, context=(), model_path=None, progress=None):
    if not (times and anchor):
        return {}, None
    if not factors:
        return {}, '没有匹配到带历史测量值的图谱因素。'
    edges = _temporal_edges(factors, graph, times)
    if not any(edge['ranges'] for edge in edges):
        return {}, '预测起点前没有可用的时序图谱关系。'
    python, paths, _ = _forecast_config()
    if not python:
        return {}, '本机未配置图谱 TCN 运行环境。'
    jobs = []
    for size in spans:
        folds = min(3, (len(values) - minimum) // size)
        if size <= MAX_HORIZON and folds >= 2:
            jobs.extend((origin, size) for origin in range(len(values) - folds * size, len(values), size))
    jobs.append((len(values), horizon))
    window = min(72, max(24, per_day * 2))
    train_jobs = [(origin, size) for origin, size in jobs if origin >= window + size + 40]
    base_payload = {
        'values': values, 'period': period, 'steps_per_day': per_day, 'anchor': _entity(anchor),
        'edges': edges, 'horizon': horizon, 'origin_time': times[-1].isoformat(),
        'interval_seconds': (times[-1] - times[-2]).total_seconds() if len(times) > 1 else None,
        'factors': [{'key': factor['key'], 'column': factor.get('column'),
                     'path': [_tcn_triple(edge) for edge in factor['path']]}
                    for factor in factors],
        'context': [{'triple': list(_tcn_triple(edge)), 'provenance': getattr(graph, 'provenance', {}).get(
            _tcn_triple(edge), {})} for edge in context],
    }
    environment = os.environ.copy()
    if paths:
        environment['PYTHONPATH'] = paths
    worker = Path(__file__).with_name('generation_patent_tcn.py')
    if not TCN_SLOTS.acquire(timeout=75):
        return {}, '本机图谱 TCN 训练繁忙。'
    try:
        # Automatically reuse pre-trained weights when the graph layout and CSV columns match;
        # silently fall back to on-the-fly training otherwise.
        if model_path and Path(model_path).is_file():
            if progress:
                progress('model', 'running', '正在检查预训练权重匹配…')
            reuse_payload = {**base_payload, 'jobs': [(len(values), horizon)]}
            try:
                reused = subprocess.run([python, '-B', str(worker), '--load', str(model_path)],
                                        input=json.dumps(reuse_payload), encoding='utf-8',
                                        capture_output=True, check=True, timeout=60, env=environment,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                predictions = json.loads(reused.stdout)
                if f'{len(values)}:{horizon}' in predictions:
                    if progress:
                        width = predictions[f'{len(values)}:{horizon}'].get('width', '')
                        progress('model', 'done', f'已自动复用 {width} 维预训练权重', done=1, total=1)
                    return predictions, None
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                logging.info('Pre-trained TCN weights skipped, falling back to training: %s', error)
        if not train_jobs:
            return {}, '历史长度不足以训练请求跨度的图谱 TCN。'
        if progress:
            progress('model', 'running', f'开始现场训练专利图谱 TCN（共 {len(train_jobs)} 轮）…',
                     done=0, total=len(train_jobs))
        command = [python, '-B', str(worker)] + (['--progress-stderr'] if progress else [])
        predictions = _run_tcn_worker(command, json.dumps({**base_payload, 'jobs': train_jobs}),
                                      environment, timeout=120, progress=progress)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        tail = (getattr(error, 'stderr', '') or '').strip().splitlines()[-1:]
        logging.warning('Patent TCN forecast failed: %s %s', error, (getattr(error, 'stderr', '') or '')[-1800:])
        return {}, '本次图谱 TCN 训练未完成' + ('：' + tail[0][:180] if tail else '。')
    finally:
        TCN_SLOTS.release()
    if f'{len(values)}:{horizon}' not in predictions:
        needed = min(72, max(24, per_day * 2)) + horizon + 40
        return predictions, ('历史 %d 行不足以训练 %d 步的图谱 TCN（约需 %d 行：窗口 + 步长 + 40）；'
                             '请降低预测步长或补充历史数据。' % (len(values), horizon, needed))
    return predictions, None


def _forward_fill(values):
    """Baselines need numbers; gaps are only filled for them, the TCN worker does its own 1.1 pass."""
    lasts = [None] * (len(values[0]) if values else 0)
    filled = []
    for row in values:
        cells = []
        for index, value in enumerate(row):
            if value is None:
                cells.append(lasts[index] if lasts[index] is not None else 0.0)
            else:
                lasts[index] = value
                cells.append(value)
        filled.append(tuple(cells))
    return filled


def _compare_models(values, horizon, period, factors, *, steps_per_day=0, compare_days=False, include_all=False,
                    times=(), graph=(), anchor=None, trained_model=None, prefer_patent=False, progress=None):
    raw_values = values
    values = _forward_fill(values)
    weekly_period = 7 * steps_per_day
    minimum = 2 * period + 15

    def history_forecast(data, steps):
        target = [(row[0],) for row in data]
        lower = 0 if all(row[0] >= 0 for row in target) else -math.inf
        return _ridge_forecast(target, steps, period, [1], weekly_period=weekly_period, bounds=(lower, math.inf))

    def graph_forecast(data, steps):
        # Screen factor columns within each fold. Holdout values cannot determine eligibility.
        eligible, matched, _ = _usable_factors(raw_values[:len(data)], factors)
        if matched:
            return _graph_forecast(eligible, steps, period, weekly_period, matched)[0]

    def observed_cycle_forecast(data, steps):
        cycle = _observed_cycle(data, steps_per_day)
        if cycle is not None:
            return _repeat_cycle(data, steps, cycle)

    methods = {}
    if len(values) >= period:
        methods['seasonal'] = lambda data, steps: _repeat_cycle(data, steps, period)
    if len(values) >= period + 12:
        methods['history'] = history_forecast
    if factors and len(values) >= minimum:
        methods['graph'] = graph_forecast
    if steps_per_day and not compare_days and not include_all:
        methods['observed_cycle'] = observed_cycle_forecast
    if not include_all or not methods:
        methods['persistence'] = lambda data, steps: [data[-1][0]] * steps

    spans = {days * steps_per_day: days for days in BACKTEST_DAYS} if compare_days and steps_per_day else {}
    spans.setdefault(horizon, None)
    used = {_entity(anchor)} if anchor else set()
    used |= {factor['key'] for factor in factors if 'key' in factor}
    context = _context_edges(graph, used, {tuple(edge) for factor in factors for edge in factor.get('path', ())})
    patent, patent_note = _tcn_predictions(raw_values, factors, anchor, graph, times, period, steps_per_day,
                                           spans, horizon, minimum, context=context, model_path=trained_model,
                                           progress=progress)
    patent_result = patent.get(f'{len(values)}:{horizon}')
    if patent_result:
        names = {_entity(anchor): anchor}
        for factor in factors:
            for left, _, right in factor['path']:
                names.setdefault(_entity(left), left)
                names.setdefault(_entity(right), right)
        keys = patent_result['entities']
        patent_result['mapped_factors'] = [factor['column'] for factor in factors if factor['key'] in keys]
        patent_result['entities'] = [names.get(key, key) for key in keys]
    if patent:
        def patent_forecast(data, steps):
            return patent.get(f'{len(data)}:{steps}', {}).get('values')
        methods['patent_tcn'] = patent_forecast
    patent_origins = defaultdict(set)
    for key in patent:
        origin, steps = map(int, key.split(':')[:2])
        if origin != len(values):
            patent_origins[steps].add(origin)
    if progress:
        progress('backtest', 'running', '正在计算基线回测对照与预测曲线…')
    comparisons = {steps: dict(_backtest(values, methods, steps, minimum,
                                         shared_origins=patent_origins[steps]), days=days)
                   for steps, days in sorted(spans.items())}
    requested = comparisons[horizon]
    final_methods = dict(methods)
    if not patent_result:
        final_methods.pop('patent_tcn', None)
    cycle = _observed_cycle(values, steps_per_day) if 'observed_cycle' in final_methods else None
    if cycle is None:
        final_methods.pop('observed_cycle', None)
    else:
        final_methods['observed_cycle'] = lambda data, steps: _repeat_cycle(data, steps, cycle)
    graph_data, matched, skipped = _usable_factors(raw_values, factors)
    if not matched or 'graph' not in methods:
        final_methods.pop('graph', None)
        matched = []
    metrics = {method: scores.copy() for method, scores in requested['metrics'].items()}
    if prefer_patent and patent_result:
        chosen = 'patent_tcn'
    else:
        ranked = [method for method in metrics if method in final_methods]
        chosen = min(ranked, key=lambda method: metrics[method]['mae']) if ranked else next(
            method for method in ('patent_tcn', 'graph', 'history', 'seasonal', 'persistence') if method in final_methods)
    if not include_all:
        final_methods = {chosen: final_methods[chosen]}
    curves = {method: predict(values, horizon) for method, predict in final_methods.items() if method != 'graph'}
    if 'graph' in final_methods:
        curves['graph'], choices, estimates = _graph_forecast(graph_data, horizon, period, weekly_period, matched)
        matched = [dict(factor, forecast_method=method, last_observed=graph_data[-1][i], projection=projection)
                   for i, (factor, method, projection) in enumerate(zip(matched, choices, estimates), 1)]
    baseline_curve = _repeat_cycle(values, horizon, period) if len(values) >= period and chosen != 'seasonal' else None
    return curves, {'backtest_steps': horizon if requested['folds'] else 0, 'backtest_folds': requested['folds'],
                    'metrics': metrics, 'selected': chosen, 'factors': matched, 'skipped_factors': skipped,
                    'backtests': list(comparisons.values()), 'cycle_steps': cycle if chosen == 'observed_cycle' else None,
                    'patent_tcn': patent_result, 'patent_note': patent_note, 'baseline_curve': baseline_curve}


def _evaluate(times, step, values, factors, horizon, graph=(), anchor=None):
    period, interval = INTERVALS[int(step.total_seconds() / 60)]
    steps_per_day = int(timedelta(days=1) / step)
    curves, model = _compare_models(values, horizon, period, factors, steps_per_day=steps_per_day,
                                    compare_days=True, include_all=True, times=times, graph=graph, anchor=anchor)
    future = [{'time': (times[-1] + step * (i + 1)).isoformat(sep=' '),
               'values': {method: curve[i] for method, curve in curves.items()}} for i in range(horizon)]
    shown = min(len(times), period * 7, 500)
    history = [{'time': stamp.isoformat(sep=' '), 'value': row[0]}
               for stamp, row in zip(times[-shown:], values[-shown:])]
    return {'interval': interval, 'records': len(times), **model, 'history': history, 'forecast': future}


def _convert_result_units(result, source, output):
    scale = UNIT_IN_KWH[source] / UNIT_IN_KWH[output]
    if scale == 1:
        return
    for point in result['history']:
        point['value'] *= scale
    for point in result['forecast']:
        for method, estimate in point['values'].items():
            point['values'][method] = estimate * scale
    for comparison in [result, *result['backtests']]:
        for metric in comparison['metrics'].values():
            for key in metric:
                metric[key] *= scale
    patent = result.get('patent_tcn')
    if patent:
        patent['values'] = [value * scale for value in patent['values']]
        patent['contributions'] = [[value * scale for value in row] for row in patent['contributions']]


def _preferred_time_column(time_columns):
    return next((name for name in time_columns if _key(name) in TIME_KEYS), next(iter(time_columns), ''))


def _numeric_columns(columns, rows, excluded, *, include_empty=False):
    return [name for index, name in enumerate(columns) if name not in excluded
            and _key(name) not in TIME_KEYS and (any(_number(row[index]) is not None for _, row in rows)
                                                or (include_empty and all(not row[index].strip() for _, row in rows)))]


@generation_api.post('/columns')
@jwt_required()
def columns():
    try:
        names, rows = _csv_rows()
        time_columns = [name for index, name in enumerate(names) if _is_time_column(rows, index)]
        numeric = _numeric_columns(names, rows, set(time_columns))
        targets = [name for name in numeric if _is_generation_column(name)]
        return jsonify(columns=names, records=len(rows), time_columns=time_columns, target_columns=targets,
                       numeric_columns=numeric, time_column=_preferred_time_column(time_columns),
                       target_column=next(iter(targets), ''))
    except (ForecastInputError, csv.Error) as error:
        return jsonify(message=str(error)), 400


def _series_selection():
    columns, rows = _csv_rows()
    try:
        targets = json.loads(request.form.get('target_columns', '[]'))
    except (ValueError, RecursionError):
        raise ForecastInputError('预测列必须是 CSV 列名列表。')
    if (not isinstance(targets, list) or not targets or len(targets) > len(columns)
            or not all(isinstance(name, str) and name in columns for name in targets)
            or len(set(targets)) != len(targets)):
        raise ForecastInputError('请选择一个或多个不同的数值列。')
    time = request.form.get('time_column', '').strip()
    if time and time not in columns:
        raise ForecastInputError('所选时间列在 CSV 中找不到。')
    if not time:
        time = _preferred_time_column([name for index, name in enumerate(columns) if _is_time_column(rows, index)])
    if time in targets:
        raise ForecastInputError('请选择时间列以外的数值列进行预测。')
    return columns, rows, targets, time


def _series_history(columns, rows, targets, times):
    labels = [stamp.isoformat(sep=' ') for stamp in times] if times else [f'历史 {i + 1}' for i in range(len(rows))]
    values = {}
    for target in targets:
        index = columns.index(target)
        values[target] = [_number(row[index]) for _, row in rows]
    return {'labels': labels, 'values': values}


def _is_power_column(name):
    unit = COLUMN_UNIT.search(unicodedata.normalize('NFKC', name).strip())
    return bool(unit and not unit[1].lower().endswith('h'))


def _graph_configuration(columns, rows, time, target):
    if not time:
        raise ForecastInputError('使用导入图谱时，请在 CSV 中选择有效的时间列。')
    triples, _ = _load_graph('general')
    targets = _graph_target_options(triples)
    if not targets:
        raise ForecastInputError('图谱中没有可用于预测的影响、依赖或相关关系。')
    anchor = _choose_graph_target(targets, target, request.form.get('graph_target', '').strip())
    paths = _factor_paths(triples, _entity(anchor)) if anchor else {}
    options = _numeric_columns(columns, rows, {target, time}, include_empty=True)
    try:
        overrides = json.loads(request.form.get('factor_columns', '{}'))
    except (ValueError, RecursionError):
        raise ForecastInputError('关联因素的列映射必须为 JSON 对象。')
    if not isinstance(overrides, dict) or len(overrides) > len(paths):
        raise ForecastInputError('关联因素的列映射超出可用列范围。')
    mapped = _imported_factor_columns(options, paths, overrides, getattr(triples, 'columns', {}))
    return anchor, targets, options, paths, mapped, triples


@generation_api.post('/graph-mapping')
@jwt_required()
def graph_mapping():
    try:
        columns, rows, targets, time = _series_selection()
        if len(targets) != 1 or not request.files.get('graph'):
            raise ForecastInputError('请选定一个图谱对应的 CSV 发电量列，并上传知识图谱 JSON。')
        anchor, nodes, options, paths, mapped, triples = _graph_configuration(columns, rows, time, targets[0])
        quality = {name: _factor_quality([_number(row[index]) for _, row in rows])
                   for index, name in enumerate(columns) if name in options}
        graph_key = hashlib.sha256(json.dumps([sorted(triples), triples.station['id']] if triples.station
                                             else sorted(triples)).encode()).hexdigest()
        return jsonify(graph_target=anchor, graph_targets=list(nodes.values()), csv_columns=options,
                       column_quality=quality, graph_key=graph_key, target_is_power=_is_power_column(targets[0]),
                       station=getattr(triples, 'station', None),
                       factors=[{'entity': _factor_entity(key, path), 'column': mapped[key],
                                 'auto_columns': [name for name in options if _entity(name) == key
                                                  or triples.columns.get(key) == name]}
                                for key, (path, _) in paths.items()])
    except (ForecastInputError, csv.Error) as error:
        return jsonify(message=str(error)), 400


@generation_api.post('/history')
@jwt_required()
def series_history():
    """Recover observations from the input for forecasts supplied by the configured service."""
    try:
        columns, rows, targets, time = _series_selection()
        times, rows = _sort_by_time(rows, columns.index(time)) if time else ([], rows)
        step = times[1] - times[0] if len(times) >= 2 else timedelta(0)
        uniform_step = step.total_seconds() if all(b - a == step for a, b in zip(times, times[1:])) else 0
        return jsonify(history=_series_history(columns, rows, targets, times), step_seconds=uniform_step or None)
    except (ForecastInputError, csv.Error) as error:
        return jsonify(message=str(error)), 400


def _parse_series_request():
    columns, rows, targets, time = _series_selection()
    horizon = request.form.get('horizon', '24')
    if not re.fullmatch(r'\d{1,3}', horizon) or not 1 <= int(horizon) <= MAX_HORIZON:
        raise ForecastInputError(f'预测步数须为 1 至 {MAX_HORIZON}。')
    horizon = int(horizon)
    forecast_mode = request.form.get('forecast_mode')
    imported_target = None
    imported_bundle = None
    if request.files.get('graph'):
        imported_target = request.form.get('graph_generation_column') or next(
            (target for target in targets if _is_generation_column(target)), None)
        if imported_target not in targets:
            raise ForecastInputError('请为导入图谱指定一个已选中的 CSV 发电量列。')
        if _is_power_column(imported_target):
            raise ForecastInputError('请选择每个采样区间的发电量列，例如 MWh，功率列只能用于通用预测。')
        anchor, _, _, imported_paths, imported_mapping, imported_graph = _graph_configuration(
            columns, rows, time, imported_target)
        if not anchor:
            raise ForecastInputError('请确认图谱中对应发电量的目标实体。')
        imported_bundle = (imported_target, anchor, imported_paths, imported_mapping, imported_graph)
    return columns, rows, targets, time, horizon, forecast_mode, imported_bundle


def _execute_series(columns, rows, targets, time, horizon, forecast_mode, imported_bundle, progress=None):
    stage_started = {}

    def emit(stage, status, detail='', **extra):
        if not progress:
            return
        now = perf_counter()
        if status == 'running' and stage not in stage_started:
            stage_started[stage] = now
        seconds = round(now - stage_started[stage], 2) if status == 'done' and stage in stage_started else None
        payload = {'event': 'stage', 'stage': stage, 'status': status, 'detail': detail, **extra}
        if seconds is not None:
            payload['seconds'] = seconds
        progress(payload)

    emit('prepare', 'running', '正在对齐时间步长与历史观测序列…')
    if time:
        times, step, rows = _order_by_time(rows, columns.index(time))
        step_seconds = step.total_seconds()
        period, interval = INTERVALS[int(step_seconds / 60)]
        steps_per_day = int(timedelta(days=1) / step)
        labels = [(times[-1] + step * (index + 1)).isoformat(sep=' ') for index in range(horizon)]
    else:
        times = []
        step_seconds = None
        period, interval = 24, ''
        steps_per_day = 0
        labels = [f't+{index + 1}' for index in range(horizon)]
    history = _series_history(columns, rows, targets, times)
    emit('prepare', 'done', f'已读取 {len(rows)} 条历史记录' + (f' · 步长 {interval}' if interval else ''))

    patent_required = forecast_mode in {'patent', 'patent_formula', 'patent_trained'}
    trained_model = Path(__file__).with_name('patent-tcn-yunling.pt')
    auto_model = trained_model if trained_model.is_file() else None
    imported_target, anchor, imported_paths, imported_mapping, imported_graph = (
        imported_bundle if imported_bundle else (None, None, None, None, None)
    )
    predictions = {}
    models = {}
    for target in targets:
        values = history['values'][target]
        if None in values:
            line = rows[values.index(None)][0]
            raise ForecastInputError(f'「{target}」第 {line} 行需要有效的数值。')
        factors = []
        data = [(value,) for value in values]
        generation = target == imported_target or _is_generation_column(target)
        graph, graph_anchor = (), None
        emit('graph', 'running', f'正在为「{target}」对齐时序图谱与 CSV 测点…')
        if target == imported_target:
            if min(values) < 0:
                raise ForecastInputError(f'「{target}」包含负值，请确认所选列为发电量。')
            data, factors = _match_measurements(columns, rows, values, {columns.index(time), columns.index(target)},
                                                imported_paths, imported=imported_mapping)
            graph, graph_anchor = imported_graph, anchor
        elif times and generation and min(values) >= 0:
            kind = _infer_generation_type(columns, target)
            graph, graph_anchor = _builtin_graph(kind), '发电量'
            paths = _factor_paths(graph, _entity(graph_anchor))
            data, factors = _match_measurements(columns, rows, values,
                                                {columns.index(time), columns.index(target)}, paths)
        emit('graph', 'done', (f'已匹配 {len(factors)} 个图谱因素' if factors else '使用仅时序模式（无图谱因素）'))

        if not (generation and times and factors):
            emit('model', 'running', f'正在拟合「{target}」时序模型…')
        curves, model = _compare_models(data, horizon, period, factors, steps_per_day=steps_per_day,
                                        compare_days=generation, times=times, graph=graph, anchor=graph_anchor,
                                        trained_model=auto_model if generation else None,
                                        prefer_patent=generation, progress=emit if progress else None)
        if model.get('patent_tcn'):
            tcn = model['patent_tcn']
            note = (f"已复用 {tcn.get('width', '')} 维预训练权重" if tcn.get('reused_weights')
                    else f"专利图谱 TCN 训练完成（{tcn.get('width', '')} 维）")
            emit('model', 'done', note)
        else:
            emit('model', 'done', '已完成时序模型拟合')
        emit('backtest', 'done', (f"已完成 {model['backtest_folds']} 折回测对比"
                                  if model.get('backtest_folds') else '已生成预测曲线'))
        if patent_required and generation:
            if not model.get('patent_tcn'):
                reason = model['patent_note'] or '需要有时间戳的发电量序列与有效的图谱因素。'
                raise ForecastInputError(f'「{target}」无法使用专利图谱 TCN。{reason}')
            model['selected'] = 'patent_tcn'
            curves['patent_tcn'] = model['patent_tcn']['values']
        estimates = curves[model['selected']]
        predictions[target] = [{'timestamp': label, 'value': value} for label, value in zip(labels, estimates)]
        models[target] = model
        if target == imported_target:
            model.update(graph_source='导入图谱', graph_target=anchor)
            if imported_graph.station:
                model['station'] = imported_graph.station
    return {'predictions': predictions, 'target_columns': targets, 'history': history, 'models': models,
            'source': 'local', 'interval': interval, 'step_seconds': step_seconds}


@generation_api.post('/series')
@jwt_required()
def forecast_series():
    """Forecast CSV targets, using graph-related measurements for generation when available."""
    try:
        args = _parse_series_request()
        return jsonify(_execute_series(*args))
    except (ForecastInputError, csv.Error) as error:
        return jsonify(message=str(error)), 400


@generation_api.post('/series/stream')
@jwt_required()
def forecast_series_stream():
    """NDJSON stream emitting real pipeline stages followed by the forecast result."""
    try:
        args = _parse_series_request()
    except (ForecastInputError, csv.Error) as error:
        return jsonify(message=str(error)), 400
    events = queue.Queue()
    sentinel = object()

    def _worker():
        try:
            result = _execute_series(*args, progress=events.put)
            events.put({'event': 'result', 'data': result})
        except (ForecastInputError, csv.Error) as error:
            events.put({'event': 'error', 'message': str(error)})
        except Exception:
            logging.exception('Streaming generation forecast failed')
            events.put({'event': 'error', 'message': '预测计算失败，请检查数据后重试。'})
        finally:
            events.put(sentinel)

    threading.Thread(target=_worker, daemon=True).start()

    def _stream():
        while True:
            item = events.get()
            if item is sentinel:
                break
            yield (json.dumps(item, ensure_ascii=False) + '\n').encode('utf-8')

    return Response(_stream(), content_type='application/x-ndjson; charset=utf-8',
                    headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})


@generation_api.post('')
@jwt_required()
def forecast():
    try:
        columns, rows = _csv_rows()
        time = request.form.get('time_column')
        target = request.form.get('target_column')
        if time not in columns or target not in columns or time == target:
            raise ForecastInputError('请选择不同的时间列和发电量列。')
        kind = request.form.get('generation_type', 'general')
        unit = request.form.get('unit', 'MWh')
        horizon = request.form.get('horizon', '24')
        if kind not in BUILTIN_FACTORS or unit not in UNIT_IN_KWH or not re.fullmatch(r'\d{1,3}', horizon) or not 1 <= int(horizon) <= MAX_HORIZON:
            raise ForecastInputError(f'请检查发电类型、单位和预测步数，步数范围为 1 至 {MAX_HORIZON}。')
        declared = COLUMN_UNIT.search(unicodedata.normalize('NFKC', target).strip())
        if declared and not declared[1].lower().endswith('h'):
            raise ForecastInputError('所选列标注的是功率单位。请提供每个采样区间的发电量。')
        if not _is_generation_column(target):
            raise ForecastInputError('请选择发电量列，例如 发电量(MWh) 或 generation_kWh。')
        source_unit = next(name for name in UNIT_IN_KWH if name.casefold() == declared[1].casefold()) if declared else unit
        triples, source = _load_graph(kind)
        anchor = request.form.get('graph_target', '').strip() if request.files.get('graph') else ''
        if not anchor:
            anchor = target if source == '导入图谱' else '发电量'
        times, step, data, factors = _measurements(columns, rows, time, target, _factor_paths(triples, _entity(anchor)))
        missing = []
        if source == '内置关系':
            available = {_entity(name) for name in columns if name not in {time, target}}
            missing = list(dict.fromkeys(head for head, _, _ in triples if _entity(head) not in available))
        results = _evaluate(times, step, data, factors, int(horizon), triples, anchor)
        _convert_result_units(results, source_unit, unit)
        return jsonify(**results, target=target, unit=unit, source_unit=source_unit, graph_source=source, graph_target=anchor,
                       missing_factors=missing)
    except (ForecastInputError, csv.Error) as error:
        return jsonify(message=str(error)), 400


@generation_api.get('/example')
@jwt_required()
def example():
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer)
    writer.writerow(['时间', '发电量(MWh)', '径流量(m³/s)', '水头高度(m)', '降水量(mm)', '可用机组'])
    start = datetime(2025, 10, 1)
    generator = random.Random(2026)
    for i in range(24 * 35):
        inflow = 85 + 12 * math.sin(i / 14) + 10 * math.sin(i / 86)
        head = 38 + 3 * math.sin(i / 39)
        rain = max(0, 3 * math.sin(i / 23))
        units = 2 if i % 168 < 144 else 1
        generation = 0.17 * inflow + 0.48 * head + 7 * units + 3 * math.sin(i * math.pi / 12)
        writer.writerow([(start + timedelta(hours=i)).isoformat(sep=' '),
                         round(generation + generator.gauss(0, 0.55), 3), round(inflow, 3), round(head, 3), round(rain, 3), units])
    return Response('\ufeff' + buffer.getvalue(), content_type='text/csv; charset=utf-8')
