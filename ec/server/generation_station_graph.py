"""Validate and resolve IDs in an imported hydropower station graph."""

from datetime import timedelta, timezone
import re


def station_timezone(value):
    if value == 'UTC':
        return timezone.utc
    match = re.fullmatch(r'UTC([+-])(0\d|1[0-4]):([0-5]\d)', value or '')
    if match is None or (match[2] == '14' and match[3] != '00'):
        raise ValueError('水电站时区请填写 UTC 或 UTC±HH:MM。')
    return timezone(timedelta(hours=int(match[2]), minutes=int(match[3])) * (-1 if match[1] == '-' else 1))


def station_graph(graph, normalize):
    station = graph.get('station')
    nodes = graph.get('nodes')
    if not isinstance(station, dict) or not isinstance(nodes, list):
        raise ValueError('水电时序图谱需要 station 和 nodes。')
    station_id = station.get('id')
    if not isinstance(station_id, str) or not station_id or not isinstance(station.get('label'), str):
        raise ValueError('请填写水电站的稳定 ID 和名称。')
    zone = station.get('timezone')
    if zone is not None:
        if not isinstance(zone, str):
            raise ValueError('水电站时区必须是文本。')
        station_timezone(zone)
    by_id, names = {}, set()
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError('图谱节点必须提供有效的 ID、名称和类型。')
        key, title, kind = (node.get(field) for field in ('id', 'label', 'type'))
        if (not all(isinstance(item, str) and item.strip() for item in (key, title, kind))
                or key in by_id or normalize(title) in names):
            raise ValueError('站内实体的 ID 和名称须分别唯一。')
        if kind in {'unit', 'measurement'} and node.get('station_id') != station_id:
            raise ValueError('机组和测点必须归属于当前水电站。')
        by_id[key] = node
        names.add(normalize(title))
    if by_id.get(station_id, {}).get('type') != 'station':
        raise ValueError('nodes 中缺少与 station.id 对应的水电站。')

    columns = {}
    for key, node in by_id.items():
        if node['type'] != 'measurement':
            continue
        owner = node.get('unit_id', station_id)
        column = node.get('csv_column')
        if not isinstance(owner, str) or (owner != station_id and by_id.get(owner, {}).get('type') != 'unit'):
            raise ValueError('测点必须归属于当前电站或其机组。')
        if not isinstance(column, str) or not column.strip() or column in columns.values():
            raise ValueError('每个测点须绑定一个独立的 CSV 列。')
        columns[normalize(node['label'])] = column

    edges = []
    for edge in graph['edges']:
        if not isinstance(edge, dict):
            raise ValueError('时序关系必须是对象。')
        head, tail = (edge.get(field) for field in ('subject_id', 'object_id'))
        if not all(isinstance(key, str) and key in by_id for key in (head, tail)):
            raise ValueError('关系端点 ID 必须存在于当前站点图谱。')
        edges.append({**edge, 'subject': by_id[head]['label'], 'object': by_id[tail]['label']})

    events = graph.get('events', [])
    if not isinstance(events, list):
        raise ValueError('events 必须是机组事件列表。')
    event_ids = set()
    for event in events:
        if not isinstance(event, dict):
            raise ValueError('机组事件必须是对象。')
        key, unit, state, target = (event.get(field) for field in ('id', 'unit_id', 'state_id', 'target_id'))
        fields = ('valid_from', 'valid_to', 'known_at', 'source')
        if (not all(isinstance(item, str) and item.strip() for item in (key, unit, state, target))
                or key in event_ids or not all(isinstance(event.get(field), str) and event[field].strip() for field in fields)
                or by_id.get(unit, {}).get('type') != 'unit' or by_id.get(state, {}).get('unit_id') != unit
                or state == target or by_id[state]['type'] != 'measurement' or by_id.get(target, {}).get('type') != 'measurement'):
            raise ValueError('每个机组事件需要独立 ID、归属机组、机组状态测点、发电量测点、起止时间、获知时间和来源。')
        event_ids.add(key)
        edges.append({'subject': by_id[state]['label'], 'predicate': '影响', 'object': by_id[target]['label'],
                      **{field: event[field] for field in fields}})
    if len(edges) > 10_000:
        raise ValueError('水电时序图谱最多支持 10000 条关系（含事件）。')
    summary = {'id': station_id, 'label': station['label'], 'units': sum(node['type'] == 'unit' for node in by_id.values()),
               'measurements': len(columns), 'events': len(events), 'timezone': zone}
    return summary, columns, edges
