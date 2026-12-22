"""CPU worker for the temporal graph and extended TCN described in the generation patent."""

import argparse
import json
import math
import sys
import warnings

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
import torch
from torch import nn
from torch.nn import functional as F


WIDTH = 16
MAX_HISTORY = 6000
MIN_ORIGINS = 40
# Hampel screen: a reading this many robust deviations from its local median is treated as abnormal.
OUTLIER_RADIUS = 12
OUTLIER_LIMIT = 5.0
OUTLIER_MIN_POINTS = 7


def mark_outliers(values):
    """Turn abnormal readings into gaps, so the Lagrange step corrects them (patent step 1.1).

    Plateaus (zero local spread), such as unit counts or night-time solar output, are never flagged.
    """
    values = np.asarray(values, dtype=np.float64).copy()
    if len(values) < OUTLIER_MIN_POINTS:
        return values, 0
    windows = sliding_window_view(np.pad(values, OUTLIER_RADIUS, constant_values=np.nan), 2 * OUTLIER_RADIUS + 1)
    counts = np.isfinite(windows).sum(axis=1)
    with warnings.catch_warnings(), np.errstate(all='ignore'):
        warnings.simplefilter('ignore', RuntimeWarning)
        median = np.nanmedian(windows, axis=1)
        spread = 1.4826 * np.nanmedian(np.abs(windows - median[:, None]), axis=1)
        flagged = (np.isfinite(values) & (counts >= OUTLIER_MIN_POINTS) & (spread > 0)
                   & (np.abs(values - median) > OUTLIER_LIMIT * spread))
    values[flagged] = np.nan
    return values, int(flagged.sum())


def fill_measurements(values):
    """Local Lagrange interpolation for gaps, using only the current training prefix."""
    values = values.copy()
    seen = np.flatnonzero(np.isfinite(values))
    for index in np.flatnonzero(~np.isfinite(values)):
        at = np.searchsorted(seen, index)
        if at < 2 or len(seen) - at < 2:
            values[index] = values[seen[:at]].mean() if at else values[seen].mean()
            continue
        points = seen[at - 2:at + 2]
        basis = [math.prod((index - other) / (point - other) for other in points if point != other)
                 for point in points]
        neighbors = values[points]
        values[index] = np.clip(neighbors @ basis, neighbors.min(), neighbors.max())
    return values


def historical_mean(values, fallback):
    valid = np.isfinite(values)
    counts = valid.cumsum()
    sums = np.where(valid, values, 0).cumsum()
    return np.where(valid, values, np.where(counts, sums / counts.clip(min=1), fallback))


def bilinear_readout(features, time_weight, feature_weight):
    return torch.einsum('hw,bnwd,nd->bnh', time_weight, features, feature_weight)


def distmult(triples, nodes, relations, width=WIDTH):
    entity = nn.Embedding(nodes, width)
    relation = nn.Embedding(relations, width)
    nn.init.normal_(entity.weight, std=.45)
    nn.init.normal_(relation.weight, std=.45)
    known = set(map(tuple, triples))
    negatives = []
    positives = []
    for head, predicate, tail in triples:
        for wrong in range(nodes):
            for edge in ((wrong, predicate, tail), (head, predicate, wrong)):
                if edge not in known:
                    positives.append((head, predicate, tail))
                    negatives.append(edge)
    if negatives:
        positive, negative = torch.tensor(positives).T, torch.tensor(negatives).T
        optimizer = torch.optim.Adam([*entity.parameters(), *relation.parameters()], lr=.035)

        def score(edges):
            head, predicate, tail = edges
            return (entity(head) * relation(predicate) * entity(tail)).sum(dim=-1)

        for _ in range(40):
            loss = F.relu(1 - score(positive) + score(negative)).mean()
            loss = loss + .003 * (entity.weight.square().mean() + relation.weight.square().mean())
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
    return entity.weight.detach(), relation.weight.detach()


class TemporalGraphTCN(nn.Module):
    """Unified patent architecture (formulas 7-24) with DistMult init and extended TCN readout."""

    def __init__(self, graph, window, horizon=24, statistics=None, width=WIDTH, shared_relation_gate=False,
                 init_embeddings=True):
        super().__init__()
        self.window = window
        self.width = width
        self.shared_relation_gate = shared_relation_gate
        triples, nodes, relations = graph
        if init_embeddings:
            entity, relation = distmult(triples, nodes, relations, width=width)
        else:
            entity, relation = torch.zeros(nodes, width), torch.zeros(relations, width)
        self.entity = nn.Parameter(entity)
        self.relation = nn.Parameter(relation)
        head, predicate, tail = torch.tensor(triples).T
        self.register_buffer('head', head)
        self.register_buffer('predicate', predicate)
        self.register_buffer('tail', tail)
        self.register_buffer('incident', (F.one_hot(head, nodes) | F.one_hot(tail, nodes)).T.bool())
        self.entity_gate = nn.Parameter(torch.randn(nodes, width) * .35)
        self.entity_bias = nn.Parameter(torch.zeros(nodes, width))
        if not shared_relation_gate:
            self.relation_head_gate = nn.Parameter(torch.randn(nodes, width) * .35)
            self.relation_head_bias = nn.Parameter(torch.zeros(nodes, width))
            self.relation_tail_gate = nn.Parameter(torch.randn(nodes, width) * .35)
            self.relation_tail_bias = nn.Parameter(torch.zeros(nodes, width))
        if statistics is not None:
            mean, deviation = statistics
            init_gate = deviation.clamp(min=.15).reciprocal()[:, None]
            init_bias = -mean[:, None] * init_gate
            with torch.no_grad():
                self.entity_gate.copy_(init_gate)
                self.entity_bias.copy_(init_bias)
                if not shared_relation_gate:
                    self.relation_head_gate.copy_(init_gate)
                    self.relation_head_bias.copy_(init_bias)
                    self.relation_tail_gate.copy_(init_gate)
                    self.relation_tail_bias.copy_(init_bias)
        self.relation_map = nn.Linear(2 * width, width)
        self.triple_map = nn.Linear(3 * width, width)
        self.fusion = nn.Sequential(nn.Linear(2 * width, width), nn.Tanh(), nn.Linear(width, width))
        self.convolution = nn.Conv2d(1, 1, (3, 3), dilation=(2, 2))
        self.normalize = nn.BatchNorm1d(width)
        self.query = nn.Linear(width, width, bias=False)
        self.key = nn.Linear(width, width, bias=False)
        self.value = nn.Linear(width, width, bias=False)
        self.feature_readout = nn.Parameter(torch.randn(nodes, width) / math.sqrt(width))
        self.time_weight = nn.Parameter(torch.full((horizon, window), 1 / window))
        initial_bias = float(statistics[0][0]) if statistics is not None else .5
        self.bias = nn.Parameter(torch.tensor(initial_bias, dtype=torch.float32))

    def graph_features(self, observations, active):
        measurement = observations.unsqueeze(-1)
        # Formulas (7)-(8): temporal entity embeddings.
        temporal = self.entity * torch.sigmoid(measurement * self.entity_gate + self.entity_bias)
        relation = self.relation[self.predicate]
        # Formulas (9)-(11): dynamic relation embeddings from head/tail measurements.
        if self.shared_relation_gate:
            updates = torch.sigmoid(measurement * self.entity_gate + self.entity_bias)
            head, tail = relation * updates[:, :, self.head], relation * updates[:, :, self.tail]
        else:
            head_gate = torch.sigmoid(measurement * self.relation_head_gate + self.relation_head_bias)
            tail_gate = torch.sigmoid(measurement * self.relation_tail_gate + self.relation_tail_bias)
            head, tail = relation * head_gate[:, :, self.head], relation * tail_gate[:, :, self.tail]
        dynamic_relation = self.relation_map(torch.cat((head, tail), dim=-1))
        # Formulas (12)-(15): triple embeddings and attention-weighted structural embeddings.
        triples = self.triple_map(torch.cat((temporal[:, :, self.head], dynamic_relation,
                                            temporal[:, :, self.tail]), dim=-1))
        score = F.leaky_relu(temporal @ triples.transpose(-2, -1))
        mask = self.incident & active.unsqueeze(-2)
        weights = score.masked_fill(~mask, -1e4).softmax(dim=-1) * mask
        structure = torch.sigmoid(weights @ triples).transpose(1, 2)
        # Formulas (16)-(18): cross-time structural attention and two-layer MLP fusion.
        temporal = temporal.transpose(1, 2)
        across_time = (temporal @ structure.transpose(-2, -1)).softmax(dim=-1)
        return self.fusion(torch.cat((temporal, across_time @ structure), dim=-1))

    def forward(self, observations, active, leads):
        fused = self.graph_features(observations, active)
        batch, nodes, window, width = fused.shape
        # Formulas (19)-(20): dilated causal matrix convolution and batch normalization.
        local = self.convolution(F.pad(fused.reshape(-1, 1, window, width), (4, 0, 4, 0))).squeeze(1)
        local = self.normalize(local.transpose(1, 2)).transpose(1, 2)
        # Formulas (21)-(22): self-attention over time steps.
        score = self.query(local) @ self.key(local).transpose(-2, -1) / math.sqrt(self.width)
        attended = (score.softmax(dim=-1) @ self.value(local)).reshape(batch, nodes, window, width)
        # Formulas (23)-(24): bilinear readout per entity, summed over all entities by the caller.
        base = F.one_hot(torch.tensor(0), nodes).reshape(1, nodes, 1)
        return bilinear_readout(attended, self.time_weight[leads], self.feature_readout) + base * self.bias


def prepare(raw, factors, anchor, training_end, available_edges, provenance=None, context=(), scaler=None):
    provenance = provenance or {}
    names, columns, edges, dropped = [anchor], [0], {}, []
    column_of = {factor['key']: factor.get('column') for factor in factors}
    for index, factor in enumerate(factors, 1):
        values = raw[:training_end, index]
        observed = values[np.isfinite(values)]
        detail = {'key': factor['key'], 'column': factor.get('column')}
        if len(names) > 8:
            dropped.append({**detail, 'reason': 'factor_cap', 'detail': '最多容纳 8 个因素'})
            continue
        if len(observed) < .75 * training_end:
            dropped.append({**detail, 'reason': 'coverage', 'detail': '训练窗口内有效观测 %.0f%%'
                            % (100 * len(observed) / max(1, training_end))})
            continue
        if observed.min() == observed.max():
            dropped.append({**detail, 'reason': 'constant', 'detail': '训练窗口内为常量'})
            continue
        path = [tuple(edge) for edge in factor['path']]
        if not all(edge in available_edges for edge in path):
            dropped.append({**detail, 'reason': 'edge_inactive', 'detail': '关系在训练窗口内无效'})
            continue
        name = factor['key']
        if name in names:
            dropped.append({**detail, 'reason': 'duplicate', 'detail': '与已选实体重名'})
            continue
        names.append(name)
        columns.append(index)
        for edge in path:
            edges[edge] = available_edges[edge]
    for edge in context:
        edge = tuple(edge)
        if edge in edges:
            continue
        edges[edge] = np.ones(len(raw), dtype=bool)
    if not edges:
        return None
    for head, _, tail in edges:
        for node in (head, tail):
            if node not in names:
                names.append(node)
    predicates = list(dict.fromkeys(predicate for _, predicate, _ in edges))
    triples = [(names.index(head), predicates.index(predicate), names.index(tail)) for head, predicate, tail in edges]
    # Patent step 1.1: outlier screen + local Lagrange interpolation on the training prefix,
    # and historical mean for missing values at prediction time (step 2.1).
    training = np.stack([fill_measurements(mark_outliers(raw[:training_end, column])[0])
                         for column in columns], axis=1)
    screened = [mark_outliers(raw[:, column]) for column in columns]
    corrected = sum(count for _, count in screened)
    measured = np.stack([historical_mean(values, np.nanmean(training[:, i]))
                         for i, (values, _) in enumerate(screened)], axis=1)
    low = training.min(axis=0)
    scale = (training.max(axis=0) - low).clip(min=1e-6)
    if scaler is not None:
        low = np.asarray(scaler[0], dtype=np.float64)
        scale = np.asarray(scaler[1], dtype=np.float64).clip(min=1e-6)
    if scale[0] <= 1e-6:
        return None
    normalized = np.full((len(raw), len(names)), .5, dtype=np.float32)
    normalized[:, :len(columns)] = (measured - low) / scale
    active = np.stack(list(edges.values()), axis=1)
    nodes = []
    for position, name in enumerate(names):
        node = {'name': name, 'role': 'context', 'column': column_of.get(name)}
        if position < len(columns):
            prefix = raw[:training_end, columns[position]]
            screened_prefix, flagged = mark_outliers(prefix)
            observed = int(np.isfinite(prefix).sum())
            node.update({'role': 'target' if position == 0 else 'factor', 'observed': observed,
                         'outliers': int(flagged), 'filled': int((~np.isfinite(screened_prefix)).sum()),
                         'coverage': round(observed / max(1, training_end), 4)})
        nodes.append(node)
    edge_trace = []
    for edge, mask in edges.items():
        runs, start = [], None
        for position, flag in enumerate(mask.tolist()):
            if flag and start is None:
                start = position
            elif not flag and start is not None:
                runs.append([start, position])
                start = None
        if start is not None:
            runs.append([start, len(mask)])
        edge_trace.append({'head': edge[0], 'predicate': edge[1], 'tail': edge[2],
                           'ranges': runs, 'provenance': provenance.get(edge, {})})
    audit = {'training_rows': int(training_end), 'nodes': nodes, 'edges': edge_trace, 'dropped': dropped,
             'scaler': {'low': low.tolist(), 'scale': scale.tolist()},
             'counts': {'graph_edges': len(provenance) or len(edge_trace), 'used_edges': len(edges),
                        'used_nodes': len(names), 'factors_in': max(0, len(columns) - 1),
                        'factors_dropped': len(dropped)}}
    return (torch.from_numpy(normalized), torch.from_numpy(active), (triples, len(names), len(predicates)), names,
            low[0], scale[0], corrected, audit)


def fit(raw, factors, anchor, origins, edge_ranges, window, periods, horizon,
        provenance=None, clock=None, context=(), save_to=None, steps=108, width=WIDTH):
    clock = clock or {}
    first, origin = origins
    count = origin - first
    if count < window + horizon + MIN_ORIGINS:
        return None
    validation = min(horizon, max(12, count // 8), count - window - horizon - MIN_ORIGINS)
    validation = validation if validation >= 12 else 0
    training_end = count - validation
    # An edge in a calibration or outer holdout window cannot initialize training embeddings.
    active_edges = {}
    for edge, ranges in edge_ranges.items():
        mask = np.zeros(count, dtype=bool)
        for start, end, *known in ranges:
            if known and known[0] > first + training_end:
                continue
            if max(start, first) < min(end, origin):
                mask[max(start, first) - first:min(end, origin) - first] = True
        if mask[:training_end].any():
            active_edges[edge] = mask
    prepared = prepare(raw[first:origin], factors, anchor, training_end, active_edges, provenance, context)
    if prepared is None:
        return None
    observed, active, graph, names, low, scale, corrected, audit = prepared
    torch.manual_seed(457)
    statistics = observed[:training_end].mean(0), observed[:training_end].std(0, unbiased=False)
    model = TemporalGraphTCN(graph, window, horizon, statistics, width=width)
    torch.manual_seed(458)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.002, weight_decay=.001)
    window_indices = torch.arange(-window, 0)
    all_leads = torch.arange(horizon)
    best_state, best_mae = None, math.inf
    heldout_end = torch.tensor([training_end])
    heldout_leads = torch.arange(validation)
    for step in range(steps):
        ends = torch.randint(window, training_end - horizon + 1, (8,))
        if step % 3 == 0:
            ends[0] = training_end - horizon
        leads = all_leads
        inputs = ends[:, None] + window_indices
        expected = observed[ends[:, None] + leads, 0]
        components = model(observed[inputs], active[inputs], leads)
        prediction = components.sum(dim=1)
        loss = F.smooth_l1_loss(prediction, expected, beta=.18)
        step_period = periods[0] if periods else 24
        if horizon >= step_period >= 4:
            # Match normal-day intraday spread (excluding outage days) and penalize out-of-range spikes.
            days_count = horizon // step_period
            p_days = prediction[:, :days_count * step_period].reshape(-1, days_count, step_period)
            e_days = expected[:, :days_count * step_period].reshape(-1, days_count, step_period)
            normal = e_days.min(dim=-1).values > .25
            if normal.any():
                loss = loss + .25 * F.l1_loss(p_days[normal].std(dim=-1, unbiased=False),
                                              e_days[normal].std(dim=-1, unbiased=False))
            loss = loss + .2 * (F.relu(-prediction) + F.relu(prediction - 1.15)).mean()
        optimizer.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(model.parameters(), 1)
        optimizer.step()
        if validation and (step + 1) % 12 == 0:
            model.eval()
            with torch.inference_mode():
                indices = heldout_end[:, None] + window_indices
                estimate = model(observed[indices], active[indices], heldout_leads)
                mae = (estimate.sum(dim=1)[0] - observed[training_end:, 0]).abs().mean().item()
                if mae < best_mae:
                    best_mae = mae
                    best_state = {key: value.clone() for key, value in model.state_dict().items()}
            model.train()
    if best_state:
        model.load_state_dict(best_state)
    model.eval()
    with torch.inference_mode():
        future = torch.arange(horizon)
        parts = model(observed[-window:][None], active[-window:][None], future)[0]
        parts *= scale
        parts[0] += low
    if not torch.isfinite(parts).all():
        return None
    values = parts.sum(dim=0)
    means = parts.mean(dim=1)
    deviations = parts.std(dim=1, unbiased=False)
    total = float(parts.abs().mean(dim=1).sum()) or 1.0
    for position, node in enumerate(audit['nodes']):
        node['contribution_mean'] = round(float(means[position]), 4)
        node['contribution_std'] = round(float(deviations[position]), 4)
        node['share'] = round(abs(float(means[position])) / total, 4)
    trace = dict(audit, window=window, validation_rows=validation, origin_time=clock.get('origin_time'),
                 interval_seconds=clock.get('interval_seconds'), anchor=anchor, readout='bilinear_entity_sum')
    if save_to:
        torch.save({'state': model.state_dict(), 'names': names, 'triples': graph[0], 'predicates': graph[2],
                    'low': audit['scaler']['low'], 'scale': audit['scaler']['scale'],
                    'window': window, 'periods': list(periods), 'width': width, 'horizon': horizon,
                    'training_rows': int(training_end),
                    'columns': [node.get('column') for node in
                                audit['nodes'][:audit['counts']['factors_in'] + 1]]}, save_to)
    return {'values': values.tolist(), 'entities': names, 'contributions': parts.tolist(),
            'edges': len(graph[0]), 'window': window, 'width': width, 'training_rows': training_end,
            'validation_rows': validation, 'corrected_outliers': corrected,
            'readout': 'bilinear_entity_sum', 'trace': trace}


def _raw(payload):
    return np.asarray([[np.nan if value is None else value for value in row] for row in payload['values']],
                      dtype=np.float64)


def _edge_masks(payload, first, origin):
    masks = {}
    for edge in payload['edges']:
        triple = tuple(edge['triple'])
        mask = masks.setdefault(triple, np.zeros(origin - first, dtype=bool))
        for start, stop, *known in edge['ranges']:
            if known and known[0] > first + mask.size:
                continue
            if max(start, first) < min(stop, origin):
                mask[max(start, first) - first:min(stop, origin) - first] = True
    return masks


def run(payload, progress_stderr=False):
    raw = _raw(payload)
    period, per_day = payload['period'], payload['steps_per_day']
    window = min(72, max(24, per_day * 2))
    periods = (period, max(period, 7 * per_day))
    graph_ranges = {}
    provenance = {}
    for edge in payload['edges']:
        graph_ranges.setdefault(tuple(edge['triple']), []).extend(edge['ranges'])
        provenance.setdefault(tuple(edge['triple']), edge.get('provenance') or {})
    clock = {'origin_time': payload.get('origin_time'), 'interval_seconds': payload.get('interval_seconds')}
    context = [tuple(item['triple']) for item in payload.get('context', [])]
    jobs = list(dict.fromkeys(map(tuple, payload['jobs'])))
    total = len(jobs)
    results = {}
    for done, (origin, horizon) in enumerate(jobs, 1):
        start = max(0, origin - MAX_HISTORY)
        if progress_stderr:
            is_main = origin == len(raw)
            print('PROGRESS ' + json.dumps({
                'done': done - 1, 'total': total, 'origin': origin, 'horizon': horizon, 'main': is_main
            }, ensure_ascii=True), file=sys.stderr, flush=True)
        result = fit(raw, payload['factors'], payload['anchor'], (start, origin), graph_ranges,
                     window, periods, horizon, provenance, clock, context)
        if result:
            results[f'{origin}:{horizon}'] = result
        if progress_stderr:
            print('PROGRESS ' + json.dumps({
                'done': done, 'total': total, 'origin': origin, 'horizon': horizon, 'main': origin == len(raw)
            }, ensure_ascii=True), file=sys.stderr, flush=True)
    return results


def train_model(payload, path):
    """Fit once on the whole history and persist weights + scaler + graph layout."""
    raw = _raw(payload)
    origin, horizon = len(raw), int(payload.get('train_horizon') or 168)
    period, per_day = payload['period'], payload['steps_per_day']
    window = min(72, max(24, per_day * 2))
    periods = (period, max(period, 7 * per_day))
    graph_ranges = {}
    provenance = {}
    for edge in payload['edges']:
        graph_ranges.setdefault(tuple(edge['triple']), []).extend(
            [list(item) for item in edge['ranges']])
        provenance.setdefault(tuple(edge['triple']), edge.get('provenance') or {})
    context = [tuple(item['triple']) for item in payload.get('context', [])]
    return fit(raw, payload['factors'], payload['anchor'], (0, origin), graph_ranges, window, periods,
               horizon, provenance,
               {'origin_time': payload.get('origin_time'), 'interval_seconds': payload.get('interval_seconds')},
               context, save_to=path, steps=int(payload.get('train_steps') or 108),
               width=int(payload.get('train_width') or WIDTH))


def _load_compatible_state(model, saved_state):
    """Load matching tensors from a checkpoint; return False if any required layer is missing or mismatched."""
    target = model.state_dict()
    filtered = {}
    for key, expected in target.items():
        tensor = saved_state.get(key)
        if tensor is None or tuple(tensor.shape) != tuple(expected.shape):
            return False
        filtered[key] = tensor
    model.load_state_dict(filtered, strict=True)
    return True


def predict_saved(payload, path):
    """Reuse a saved checkpoint if and only if the CSV columns, graph layout and horizon match."""
    try:
        saved = torch.load(path, map_location='cpu', weights_only=False)
    except (OSError, ValueError, RuntimeError):
        return None
    if not isinstance(saved, dict) or 'state' not in saved:
        return None
    expected_columns = len(saved.get('low') or [])
    actual_columns = len(payload['factors']) + 1
    if expected_columns and actual_columns != expected_columns:
        return None
    raw = _raw(payload)
    origin = len(raw)
    horizon = int(payload.get('horizon') or payload['jobs'][-1][1] or saved['horizon'])
    window = int(saved.get('window') or 0)
    if window <= 0 or origin < window or horizon > int(saved.get('horizon') or 0):
        return None
    first = max(0, origin - MAX_HISTORY)
    masks = _edge_masks(payload, first, origin)
    active_edges = {edge: mask for edge, mask in masks.items() if mask.any()}
    context = [tuple(item['triple']) for item in payload.get('context', [])]
    provenance = {tuple(edge['triple']): edge.get('provenance') or {} for edge in payload['edges']}
    prepared = prepare(raw[first:origin], payload['factors'], payload['anchor'], origin - first, active_edges,
                       provenance, context, scaler=(saved['low'], saved['scale']))
    if prepared is None:
        return None
    observed, active, graph, names, low, scale, corrected, audit = prepared
    if (len(names) != len(saved.get('names') or ())
            or graph[2] != saved.get('predicates')
            or len(graph[0]) != len(saved.get('triples') or ())):
        return None
    saved_state = saved['state']
    shared_relation_gate = 'relation_head_gate' not in saved_state
    width = int(saved.get('width') or WIDTH)
    torch.manual_seed(457)
    model = TemporalGraphTCN(graph, window, int(saved['horizon']),
                             width=width, shared_relation_gate=shared_relation_gate, init_embeddings=False)
    if not _load_compatible_state(model, saved_state):
        return None
    model.eval()
    with torch.inference_mode():
        future = torch.arange(horizon)
        parts = model(observed[-window:][None], active[-window:][None], future)[0]
        parts *= float(scale)
        parts[0] += float(low)
    if not torch.isfinite(parts).all():
        return None
    means = parts.mean(dim=1)
    deviations = parts.std(dim=1, unbiased=False)
    total = float(parts.abs().mean(dim=1).sum()) or 1.0
    for position, node in enumerate(audit['nodes']):
        node['contribution_mean'] = round(float(means[position]), 4)
        node['contribution_std'] = round(float(deviations[position]), 4)
        node['share'] = round(abs(float(means[position])) / total, 4)
    trace = dict(audit, window=window, origin_time=payload.get('origin_time'),
                 interval_seconds=payload.get('interval_seconds'), anchor=payload['anchor'],
                 readout='bilinear_entity_sum', reused_weights=True)
    return {'values': parts.sum(dim=0).tolist(), 'entities': names, 'contributions': parts.tolist(),
            'edges': len(graph[0]), 'window': window, 'width': width,
            'training_rows': int(saved.get('training_rows') or 0), 'validation_rows': 0,
            'corrected_outliers': corrected, 'readout': 'bilinear_entity_sum',
            'trace': trace, 'model': str(path), 'reused_weights': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--train')
    parser.add_argument('--load')
    parser.add_argument('--progress-stderr', action='store_true')
    options = parser.parse_args()
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    payload = json.load(sys.stdin)
    if options.train:
        result = train_model(payload, options.train)
        print(json.dumps({'saved': options.train, 'values': (result or {}).get('values', [])},
                         ensure_ascii=True, allow_nan=False))
    elif options.load:
        result = predict_saved(payload, options.load)
        requested = int(payload.get('horizon') or payload['jobs'][-1][1])
        output = {f'{len(payload["values"])}:{requested}': result} if result else {}
        print(json.dumps(output, ensure_ascii=True, allow_nan=False))
    else:
        print(json.dumps(run(payload, progress_stderr=options.progress_stderr), ensure_ascii=True, allow_nan=False))
