"""Optional one-way Neo4j projection layer for the SQLite unified draft authority.

SQLite (`authority.sqlite3`) remains the single source of truth for drafts,
revisions, immutable sources, and downstream dispatch/factor releases.
When Neo4j is enabled and reachable, draft writes/edits/deletes are mirrored
into Neo4j automatically; when Neo4j is disabled or unreachable, primary writes
continue cleanly without error.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import time

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = Path(os.getenv('EC_CONFIG_DIR', str(PROJECT_ROOT / 'config'))) / 'app-config.json'

CATEGORY_LABEL = {
    'factor': 'FactorEntity',
    'variable': 'VariableEntity',
    'table': 'TableNode',
}

REL_TYPE_MAP = {
    'table': 'TABLE_REL',
    'formula': 'FORMULA_REL',
    'text': 'TEXT_REL',
}

_STATUS_CACHE = {'ts': 0.0, 'value': None}
_STATUS_TTL_SEC = 5.0


def load_neo4j_config() -> dict:
    cfg = {}
    if CONFIG_PATH.is_file():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
            if isinstance(raw, dict) and isinstance(raw.get('neo4j'), dict):
                cfg = raw['neo4j']
        except Exception:
            cfg = {}
    env_enabled = os.getenv('NEO4J_PROJECTION_ENABLED')
    if env_enabled is not None:
        enabled = env_enabled.strip().lower() in {'1', 'true', 'yes', 'on'}
    else:
        enabled = bool(cfg.get('enabled', True))
    uri = (os.getenv('NEO4J_URI') or cfg.get('uri') or 'bolt://127.0.0.1:7687').strip()
    user = (os.getenv('NEO4J_USER') or cfg.get('user') or 'neo4j').strip()
    password = os.getenv('NEO4J_PASSWORD')
    if password is None:
        password = str(cfg.get('password') or '')
    database = (os.getenv('NEO4J_DATABASE') or cfg.get('database') or 'neo4j').strip()
    return {
        'enabled': enabled,
        'uri': uri,
        'user': user,
        'password': password,
        'database': database,
    }


def _open_driver(cfg: dict):
    from neo4j import GraphDatabase

    return GraphDatabase.driver(
        cfg['uri'],
        auth=(cfg['user'], cfg['password']),
        connection_timeout=2.5,
    )


def probe_status(force: bool = False) -> dict:
    now = time.monotonic()
    if not force and _STATUS_CACHE['value'] is not None and (now - _STATUS_CACHE['ts']) < _STATUS_TTL_SEC:
        return dict(_STATUS_CACHE['value'])

    cfg = load_neo4j_config()
    if not cfg['enabled']:
        res = {
            'enabled': False,
            'connected': False,
            'driver_installed': True,
            'uri': cfg['uri'],
            'database': cfg['database'],
            'projection': 'disabled',
            'message': 'Neo4j 自动投影已关闭（仅使用 SQLite 主库）。',
        }
        _STATUS_CACHE.update(ts=now, value=res)
        return dict(res)

    if not cfg['password']:
        res = {
            'enabled': True,
            'connected': False,
            'driver_installed': True,
            'uri': cfg['uri'],
            'database': cfg['database'],
            'projection': 'unconfigured',
            'message': '未在 app-config.json 配置 neo4j.password，当前仅落盘 SQLite 主库。',
        }
        _STATUS_CACHE.update(ts=now, value=res)
        return dict(res)

    try:
        driver = _open_driver(cfg)
    except ImportError:
        res = {
            'enabled': True,
            'connected': False,
            'driver_installed': False,
            'uri': cfg['uri'],
            'database': cfg['database'],
            'projection': 'driver_missing',
            'message': '未安装 neo4j Python 驱动（pip install neo4j），当前仅落盘 SQLite 主库。',
        }
        _STATUS_CACHE.update(ts=now, value=res)
        return dict(res)
    except Exception as exc:
        res = {
            'enabled': True,
            'connected': False,
            'driver_installed': True,
            'uri': cfg['uri'],
            'database': cfg['database'],
            'projection': 'offline',
            'message': f'Neo4j 未连接（{exc}），已自动降级仅落盘 SQLite 主库。',
        }
        _STATUS_CACHE.update(ts=now, value=res)
        return dict(res)

    try:
        driver.verify_connectivity()
        res = {
            'enabled': True,
            'connected': True,
            'driver_installed': True,
            'uri': cfg['uri'],
            'database': cfg['database'],
            'projection': 'active',
            'message': f'SQLite 主库 + Neo4j 自动投影已连接（{cfg["uri"]} / {cfg["database"]}）。',
        }
    except Exception as exc:
        res = {
            'enabled': True,
            'connected': False,
            'driver_installed': True,
            'uri': cfg['uri'],
            'database': cfg['database'],
            'projection': 'offline',
            'message': f'Neo4j 连接失败（{exc}），已自动降级仅落盘 SQLite 主库。',
        }
    finally:
        try:
            driver.close()
        except Exception:
            pass

    _STATUS_CACHE.update(ts=now, value=res)
    return dict(res)


def _node_label_for(node: dict) -> str:
    if node.get('type') == 'value':
        return 'TableValue'
    cat = str(node.get('category') or '').lower()
    if cat in CATEGORY_LABEL:
        return CATEGORY_LABEL[cat]
    labels = node.get('neo4j_labels') or []
    for candidate in ('VariableEntity', 'TableNode', 'FactorEntity', 'TableValue'):
        if candidate in labels:
            return candidate
    return 'FactorEntity'


def sync_draft(draft: dict, owner_id: str = '') -> dict:
    """Mirror a draft (entities + optional graph relations) to Neo4j safely."""
    info = probe_status()
    if not info.get('connected'):
        return {'saved_to_neo4j': False, 'reason': info.get('projection', 'offline'), 'message': info.get('message', '')}

    cfg = load_neo4j_config()
    dataset_id = str(draft.get('id') or '').strip()
    if not dataset_id:
        return {'saved_to_neo4j': False, 'reason': 'missing_id', 'message': '缺少数据集 ID。'}

    entities = draft.get('entities') or []
    graph = draft.get('graph') or {}
    nodes = graph.get('nodes') or []
    edges = graph.get('edges') or []
    has_complete_graph = bool(edges)

    driver = None
    try:
        driver = _open_driver(cfg)
        with driver.session(database=cfg['database']) as session:
            # Clear previous projected entities/relations for this dataset to avoid stale edges
            session.run(
                """
                MATCH (d:EntityDataset {id: $did})-[:HAS_ENTITY]->(n:CarbonEntity)
                DETACH DELETE n
                """,
                did=dataset_id,
            )

            # Upsert EntityDataset (and toggle :CompleteGraph label)
            session.run(
                """
                MERGE (d:EntityDataset {id: $did})
                SET d.name = $name,
                    d.category = $category,
                    d.description = $description,
                    d.owner_id = $owner_id,
                    d.revision = $revision,
                    d.source_filename = $source_filename,
                    d.entity_count = $entity_count,
                    d.table_relation_count = $table_rel,
                    d.formula_relation_count = $formula_rel,
                    d.text_relation_count = $text_rel,
                    d.updated_at = $updated_at,
                    d.projection_source = 'sqlite_authority'
                """,
                did=dataset_id,
                name=str(draft.get('name') or dataset_id),
                category=str(draft.get('category') or 'mixed'),
                description=str(draft.get('description') or ''),
                owner_id=str(owner_id or draft.get('owner_id') or ''),
                revision=int(draft.get('revision') or 1),
                source_filename=str(draft.get('source_filename') or ''),
                entity_count=len(entities),
                table_rel=int(draft.get('table_relation_count') or 0),
                formula_rel=int(draft.get('formula_relation_count') or 0),
                text_rel=int(draft.get('text_relation_count') or 0),
                updated_at=str(draft.get('updated_at') or ''),
            )
            if has_complete_graph:
                session.run("MATCH (d:EntityDataset {id: $did}) SET d:CompleteGraph", did=dataset_id)
            else:
                session.run("MATCH (d:EntityDataset {id: $did}) REMOVE d:CompleteGraph", did=dataset_id)

            # Project entities grouped by label
            ent_by_label: dict[str, list[dict]] = {}
            node_key_by_name: dict[str, str] = {}
            for idx, ent in enumerate(entities):
                name = str(ent.get('name') or '').strip()
                if not name:
                    continue
                cat = str(ent.get('category') or 'factor').lower()
                lbl = CATEGORY_LABEL.get(cat, 'FactorEntity')
                nid = str(ent.get('id') or f'ent_{idx}')
                node_key_by_name[name] = nid
                ent_by_label.setdefault(lbl, []).append({
                    'node_id': nid,
                    'name': name,
                    'category': cat,
                    'description': str(ent.get('description') or ''),
                    'unit': str(ent.get('unit') or ''),
                    'source': str(ent.get('source') or ''),
                })

            for lbl, rows in ent_by_label.items():
                session.run(
                    f"""
                    MATCH (d:EntityDataset {{id: $did}})
                    UNWIND $rows AS row
                    MERGE (n:CarbonEntity:{lbl} {{dataset_id: $did, node_id: row.node_id}})
                    SET n.name = row.name,
                        n.category = row.category,
                        n.description = row.description,
                        n.unit = row.unit,
                        n.source = row.source
                    MERGE (d)-[:HAS_ENTITY]->(n)
                    """,
                    did=dataset_id,
                    rows=rows,
                )

            # Project graph nodes not already created by entity list
            graph_nodes_by_label: dict[str, list[dict]] = {}
            graph_id_map: dict[str, str] = {}
            for node in nodes:
                gid = str(node.get('id') or '')
                label_text = str(node.get('label') or gid).strip()
                if not gid:
                    continue
                if label_text in node_key_by_name and node.get('type') != 'value':
                    graph_id_map[gid] = node_key_by_name[label_text]
                    continue
                graph_id_map[gid] = gid
                lbl = _node_label_for(node)
                graph_nodes_by_label.setdefault(lbl, []).append({
                    'node_id': gid,
                    'name': label_text,
                    'category': str(node.get('category') or ('value' if node.get('type') == 'value' else 'factor')),
                    'description': str(node.get('description') or ''),
                    'unit': str(node.get('unit') or ''),
                    'source': 'graph_node',
                })

            for lbl, rows in graph_nodes_by_label.items():
                session.run(
                    f"""
                    MATCH (d:EntityDataset {{id: $did}})
                    UNWIND $rows AS row
                    MERGE (n:CarbonEntity:{lbl} {{dataset_id: $did, node_id: row.node_id}})
                    SET n.name = row.name,
                        n.category = row.category,
                        n.description = row.description,
                        n.unit = row.unit,
                        n.source = row.source
                    MERGE (d)-[:HAS_ENTITY]->(n)
                    """,
                    did=dataset_id,
                    rows=rows,
                )

            # Project graph edges grouped by relation type
            edges_by_type: dict[str, list[dict]] = {}
            for edge in edges:
                src_id = graph_id_map.get(str(edge.get('from') or ''), str(edge.get('from') or ''))
                dst_id = graph_id_map.get(str(edge.get('to') or ''), str(edge.get('to') or ''))
                if not src_id or not dst_id:
                    continue
                kinds = edge.get('kinds') or ['table']
                primary_kind = str(kinds[0] if kinds else 'table')
                rel_type = REL_TYPE_MAP.get(primary_kind, 'TABLE_REL')
                edges_by_type.setdefault(rel_type, []).append({
                    'src_id': src_id,
                    'dst_id': dst_id,
                    'predicate': str(edge.get('refined_predicate') or edge.get('predicate') or ''),
                    'raw_predicate': str(edge.get('predicate') or ''),
                    'kinds': [str(k) for k in kinds],
                    'evidence_json': json.dumps((edge.get('evidence') or [])[:3], ensure_ascii=False)[:2000],
                })

            for rel_type, rows in edges_by_type.items():
                session.run(
                    f"""
                    UNWIND $rows AS row
                    MATCH (a:CarbonEntity {{dataset_id: $did, node_id: row.src_id}})
                    MATCH (b:CarbonEntity {{dataset_id: $did, node_id: row.dst_id}})
                    MERGE (a)-[r:{rel_type} {{dataset_id: $did, predicate: row.predicate}}]->(b)
                    SET r.raw_predicate = row.raw_predicate,
                        r.kinds = row.kinds,
                        r.evidence_json = row.evidence_json
                    """,
                    did=dataset_id,
                    rows=rows,
                )

        return {
            'saved_to_neo4j': True,
            'dataset_id': dataset_id,
            'entity_count': len(entities),
            'edge_count': len(edges),
            'complete_graph': has_complete_graph,
            'message': f'已同步投影至 Neo4j（{len(entities)} 实体 · {len(edges)} 关系）。',
        }
    except Exception as exc:
        logging.warning('Neo4j projection sync skipped for %s: %s', dataset_id, exc)
        _STATUS_CACHE['ts'] = 0.0
        return {'saved_to_neo4j': False, 'reason': 'sync_error', 'message': f'Neo4j 投影失败（不影响 SQLite 主库）：{exc}'}
    finally:
        if driver is not None:
            try:
                driver.close()
            except Exception:
                pass


def delete_draft(dataset_id: str) -> dict:
    info = probe_status()
    if not info.get('connected') or not dataset_id:
        return {'deleted_in_neo4j': False, 'reason': info.get('projection', 'offline')}
    cfg = load_neo4j_config()
    driver = None
    try:
        driver = _open_driver(cfg)
        with driver.session(database=cfg['database']) as session:
            session.run(
                """
                MATCH (d:EntityDataset {id: $did})
                OPTIONAL MATCH (d)-[:HAS_ENTITY]->(n:CarbonEntity)
                DETACH DELETE n, d
                """,
                did=dataset_id,
            )
        return {'deleted_in_neo4j': True, 'dataset_id': dataset_id}
    except Exception as exc:
        logging.warning('Neo4j projection delete skipped for %s: %s', dataset_id, exc)
        return {'deleted_in_neo4j': False, 'reason': 'delete_error', 'message': str(exc)}
    finally:
        if driver is not None:
            try:
                driver.close()
            except Exception:
                pass


def sync_all(drafts: list[dict], owner_id: str = '') -> dict:
    info = probe_status(force=True)
    if not info.get('connected'):
        return {
            'synced': 0,
            'failed': len(drafts),
            'total': len(drafts),
            'neo4j_connected': False,
            'message': info.get('message', 'Neo4j 未连接。'),
        }
    synced = 0
    failed = 0
    errors = []
    for draft in drafts:
        res = sync_draft(draft, owner_id=owner_id)
        if res.get('saved_to_neo4j'):
            synced += 1
        else:
            failed += 1
            errors.append({'id': draft.get('id'), 'message': res.get('message')})
    return {
        'synced': synced,
        'failed': failed,
        'total': len(drafts),
        'neo4j_connected': True,
        'errors': errors[:10],
        'message': f'已同步 {synced}/{len(drafts)} 个数据集到 Neo4j。',
    }
