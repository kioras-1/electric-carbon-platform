"""Local Ollama Vision LLM (Qwen2.5-VL) fallback for table & scanned-table recognition."""

from __future__ import annotations

import base64
from dataclasses import replace
import hashlib
import json
import logging
from pathlib import Path
import re
from threading import Lock

from formula_vision_fallback import (
    _direct_session,
    _render_pdf_page_png,
    _vision_settings,
    choose_vision_model,
)


SERVER_ROOT = Path(__file__).resolve().parent
CACHE_PATH = SERVER_ROOT / 'data' / 'table_vision_cache.json'
_CACHE_LOCK = Lock()

TABLE_CUE_RE = re.compile(
    r'表\s*[A-Za-z]?\d+(?:[.\-－]\d+)?|附表\s*\d*|如表|见下表|下表|汇总表|一览表|明细表|参数表|缺省值表|'
    r'排放因子\s*[（(].{1,24}[）)]'
)
CIRCLED_FOOTNOTE_RE = re.compile(r'[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]')
BARE_PERIOD_HEADER_RE = re.compile(
    r'^(?:(?:19|20)\d{2}\s*年(?:\s*\d{1,2}\s*月)?|\d+\s*年(?:加权)?平均(?:值)?\*?|平均(?:值)?\*?|合计|总计)$'
)
METRIC_HINT_RE = re.compile(r'率|因子|排放|电量|发电|用电|耗|热值|含碳|容量|占比|比例|指标|系数|值')


def _load_cache() -> dict:
    try:
        if CACHE_PATH.is_file():
            data = json.loads(CACHE_PATH.read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def _save_cache(cache: dict) -> None:
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        if len(cache) > 800:
            keys = list(cache.keys())[-800:]
            cache = {k: cache[k] for k in keys}
        CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding='utf-8')
    except OSError:
        pass


def _cache_key(model: str, png_bytes: bytes) -> str:
    digest = hashlib.sha256(png_bytes).hexdigest()[:24]
    return hashlib.sha256(f'tbl-v3|{model}|{digest}'.encode('utf-8')).hexdigest()[:24]


def _clean_cell(value) -> str:
    s = '' if value is None else str(value)
    s = CIRCLED_FOOTNOTE_RE.sub('', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s


def is_table_malformed(table) -> bool:
    """Return True if an extracted PDF table looks severely broken (e.g. merged into 1 column)."""
    if not isinstance(table, list) or len(table) < 2:
        return True
    widths = [len(r) for r in table if isinstance(r, list)]
    if not widths or max(widths) < 2:
        return True
    non_empty = 0
    total = 0
    for r in table:
        if not isinstance(r, list):
            continue
        for c in r:
            total += 1
            if str(c or '').strip():
                non_empty += 1
    if total == 0 or (non_empty / total) < 0.30:
        return True
    if not any(any(str(c or '').strip() for c in r) for r in table[1:] if isinstance(r, list)):
        return True
    return False


def select_vision_table_pages(
    pages,
    *,
    force: bool = False,
    is_image: bool = False,
    max_pages: int = 8,
) -> list[tuple[int, str]]:
    """Decide which PDF pages should invoke Qwen2.5-VL table vision fallback."""
    selected: list[tuple[int, str]] = []
    for page in pages or []:
        text = (page.text or '').strip()
        num = int(page.number)
        tables = list(getattr(page, 'tables', None) or [])
        reason = ''
        if is_image:
            reason = 'image_table_input'
        elif tables and all(is_table_malformed(t) for t in tables):
            reason = 'malformed_table'
        elif not tables and TABLE_CUE_RE.search(text):
            reason = 'cue_missing_table'
        elif not tables and len(text) < 60:
            reason = 'scanned_page'
        elif force and (is_image or tables or len(text) < 60 or TABLE_CUE_RE.search(text)):
            reason = 'force_vision'
        if reason:
            selected.append((num, reason))
        if len(selected) >= max_pages:
            break
    return selected


def _infer_parent_metric(title: str, page_text: str, existing_tables: list) -> str:
    """Recover a spanning parent metric header (e.g. '低成本/必须运行的发电机组...贡献率(%)')."""
    # 1. Check existing PDF-extracted multi-row table headers first (exact match!)
    for tbl in (existing_tables or []):
        if not isinstance(tbl, list) or len(tbl) < 3 or not isinstance(tbl[0], list) or not isinstance(tbl[1], list):
            continue
        row1_periods = sum(1 for c in tbl[1] if BARE_PERIOD_HEADER_RE.fullmatch(_clean_cell(c)))
        if row1_periods >= 2:
            for cell in tbl[0][1:]:
                c = _clean_cell(cell)
                if len(c) >= 4 and METRIC_HINT_RE.search(c) and not BARE_PERIOD_HEADER_RE.fullmatch(c):
                    return c
    # 2. Check page text lines matching a spanning header line (e.g. ending with '(%)')
    for line in (page_text or '').splitlines():
        s = _clean_cell(line)
        if not 6 <= len(s) <= 60:
            continue
        if re.search(r'[（(][%‰A-Za-z0-9/²₂]+[）)]\s*$', s) and METRIC_HINT_RE.search(s):
            if not re.match(r'^(?:表\s*\d+|注[：:]|附表)', s):
                return s
    # 3. Derive from table title if available
    clean_title = _clean_cell(title)
    if clean_title and METRIC_HINT_RE.search(clean_title):
        stripped = re.sub(r'^表\s*[A-Za-z]?\d+(?:[.\-－]\d+)?\s*', '', clean_title)
        stripped = re.sub(r'^(?:19|20)\d{2}\s*[-~至–—]\s*(?:19|20)\d{2}\s*年\s*', '', stripped)
        stripped = re.sub(r'^中国[^中]{0,12}电网中', '', stripped).strip()
        if len(stripped) >= 4:
            return stripped
    return ''


def _repair_bare_period_headers(
    matrix: list[list[str]],
    parent_header: str = '',
    title: str = '',
    page_text: str = '',
    existing_tables: list | None = None,
) -> list[list[str]]:
    """Attach spanning parent metric name to bare year/period headers like '2018年'."""
    if not matrix or len(matrix) < 2:
        return matrix
    headers = list(matrix[0])
    bare_indices = [idx for idx in range(1, len(headers)) if BARE_PERIOD_HEADER_RE.fullmatch(headers[idx])]
    if len(bare_indices) < 2:
        return matrix
    candidate_parent = _clean_cell(parent_header)
    if candidate_parent and (candidate_parent == headers[0] or not METRIC_HINT_RE.search(candidate_parent)):
        candidate_parent = ''
    metric = candidate_parent or _infer_parent_metric(title, page_text, existing_tables or [])
    if not metric:
        return matrix
    # Keep unit after metric so kg_extract._header extracts both unit and trailing period cleanly
    repaired = list(headers)
    for idx in bare_indices:
        period = repaired[idx]
        if metric not in period:
            repaired[idx] = f'{metric} {period}'.strip()
    return [repaired, *matrix[1:]]


def parse_vision_tables(
    content: str,
    *,
    page_text: str = '',
    existing_tables: list | None = None,
) -> list[list[list[str]]]:
    """Parse JSON response from Ollama vision model into normalized 2D table matrices."""
    cleaned = re.sub(r'<think>[\s\S]*?</think>', '', content or '', flags=re.I).strip()
    fenced = re.search(r'```(?:json)?\s*([\s\S]*?)```', cleaned, re.I)
    if fenced:
        cleaned = fenced.group(1).strip()

    parsed = None
    for open_c, close_c in (('{', '}'), ('[', ']')):
        start = cleaned.find(open_c)
        end = cleaned.rfind(close_c)
        if start >= 0 and end > start:
            try:
                parsed = json.loads(cleaned[start:end + 1])
                break
            except ValueError:
                continue

    raw_tables = []
    if isinstance(parsed, dict):
        cand = parsed.get('tables') or parsed.get('items') or []
        if isinstance(cand, list):
            raw_tables = cand
        elif isinstance(parsed.get('headers'), list) and isinstance(parsed.get('rows'), list):
            raw_tables = [parsed]
    elif isinstance(parsed, list):
        raw_tables = parsed

    normalized: list[list[list[str]]] = []
    for entry in raw_tables:
        matrix: list[list[str]] = []
        parent_header = ''
        title = ''
        if isinstance(entry, dict):
            parent_header = _clean_cell(entry.get('parent_header') or entry.get('group_header') or '')
            title = _clean_cell(entry.get('title') or '')
            headers = entry.get('headers') or entry.get('columns') or []
            rows = entry.get('rows') or entry.get('data') or []
            if isinstance(headers, list) and headers and isinstance(headers[0], list):
                # Multi-row headers: merge parent + child labels per column
                width = max(len(h) for h in headers if isinstance(h, list))
                merged_head = []
                for c in range(width):
                    parts = []
                    for h_row in headers:
                        if isinstance(h_row, list) and c < len(h_row):
                            val = _clean_cell(h_row[c])
                            if val and val not in parts:
                                parts.append(val)
                    merged_head.append(' '.join(parts).strip())
                if any(merged_head):
                    matrix.append(merged_head)
            elif isinstance(headers, list) and any(_clean_cell(c) for c in headers):
                matrix.append([_clean_cell(c) for c in headers])
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, list):
                        cells = [_clean_cell(c) for c in row]
                        if any(cells):
                            matrix.append(cells)
        elif isinstance(entry, list) and entry and isinstance(entry[0], list):
            for row in entry:
                if isinstance(row, list):
                    cells = [_clean_cell(c) for c in row]
                    if any(cells):
                        matrix.append(cells)

        if len(matrix) < 2:
            continue
        col_count = max(len(r) for r in matrix)
        if col_count < 2 or col_count > 24:
            continue
        padded = [r[:col_count] + [''] * (col_count - len(r)) for r in matrix]
        # Drop completely empty columns
        keep_cols = [c for c in range(col_count) if any(row[c] for row in padded)]
        if len(keep_cols) < 2:
            continue
        compact = [[row[c] for c in keep_cols] for row in padded]
        compact = _repair_bare_period_headers(
            compact,
            parent_header=parent_header,
            title=title,
            page_text=page_text,
            existing_tables=existing_tables,
        )
        # Ensure at least header + 1 valid data row
        if len(compact) >= 2 and any(compact[0]) and any(any(r) for r in compact[1:]):
            normalized.append(compact)

    return normalized


def _call_ollama_table_vision(
    png_bytes: bytes,
    settings: dict,
    *,
    page_text: str = '',
    existing_tables: list | None = None,
) -> list[list[list[str]]]:
    b64 = base64.b64encode(png_bytes).decode('ascii')
    system_prompt = (
        '你是高精度中文文档表格视觉识别专家。请严格忠实于图片实际内容，提取页面中所有结构化数据表格。\n'
        '严格要求：\n'
        '1. 只提取图片里真实存在的文字与数字，严禁编造或套用任何未在图中出现的数据！\n'
        '2. 若表格存在跨列的上层合并母表头（如某指标名称与单位跨越多列年份），请把该母表头填入 parent_header，'
        '并在 headers 中把“母表头 + 子表头”拼完整，不要只留孤立年份。\n'
        '3. 若左侧第一列存在纵向合并单元格，请把合并的主体名称向下补全到对应的每一行，不要留空。\n'
        '4. 准确保留所有中文名称、数值、小数点、区间与单位，去掉数字末尾的圆圈脚注（①②③）。\n'
        '5. 如果页面中没有数据表格（例如只有正文或纯公式），必须返回 {"tables": []}。\n'
        '6. 严格按如下 JSON 结构输出：\n'
        '{"tables": [{"title": "", "parent_header": "", "headers": ["列1", "列2"], "rows": [["行1列1", "行1列2"]]}]}'
    )
    payload = {
        'model': settings['model'],
        'stream': False,
        'format': 'json',
        'options': {'temperature': 0.05},
        'messages': [
            {'role': 'system', 'content': system_prompt},
            {
                'role': 'user',
                'content': '请识别这张页面中的所有数据表格并还原为包含完整母表头的 headers 和 rows，严格输出 JSON。',
                'images': [b64],
            },
        ],
    }
    session = _direct_session()
    resp = session.post(f"{settings['base_url']}/api/chat", json=payload, timeout=settings['timeout'])
    resp.raise_for_status()
    data = resp.json()
    content = (data.get('message') or {}).get('content') or ''
    return parse_vision_tables(content, page_text=page_text, existing_tables=existing_tables)


def iter_vision_fallback_tables(
    pdf_bytes: bytes,
    pages,
    *,
    force: bool = False,
    is_image: bool = False,
    max_pages: int = 8,
    progress_callback=None,
):
    """Generator that yields ('progress', idx, total, page_num) per page and returns (updated_pages, summary)."""
    target_pages = select_vision_table_pages(pages, force=force, is_image=is_image, max_pages=max_pages)
    settings = _vision_settings()
    summary = {
        'enabled': False,
        'model': '',
        'configured_model': settings['model'],
        'candidate_pages': [p for p, _ in target_pages],
        'page_reasons': {str(p): r for p, r in target_pages},
        'processed_pages': 0,
        'recovered_tables': 0,
        'cache_hits': 0,
        'fallback_reason': '',
    }
    if not target_pages or not pdf_bytes:
        return list(pages or []), summary

    chosen_model = ''
    try:
        probe = _direct_session().get(f"{settings['base_url']}/api/tags", timeout=2.0)
        if probe.ok:
            available = [m.get('name', '') for m in (probe.json().get('models') or []) if isinstance(m, dict)]
            chosen_model = choose_vision_model(settings['model'], available)
            if not chosen_model:
                summary['fallback_reason'] = f"Ollama 未安装视觉模型（推荐执行 ollama pull {settings['model']}）"
                return list(pages or []), summary
        else:
            summary['fallback_reason'] = f'Ollama HTTP {probe.status_code}'
            return list(pages or []), summary
    except Exception as exc:
        summary['fallback_reason'] = f'Ollama 服务不可用：{exc}'
        logging.info('Ollama table vision fallback unavailable: %s', exc)
        return list(pages or []), summary

    summary['enabled'] = True
    summary['model'] = chosen_model
    call_settings = {**settings, 'model': chosen_model}
    page_by_num = {int(p.number): p for p in (pages or [])}

    with _CACHE_LOCK:
        cache = _load_cache()
    new_cache_entries = {}
    recovered_by_page: dict[int, tuple[str, list[list[list[str]]]]] = {}

    for idx, (page_num, reason) in enumerate(target_pages, 1):
        if progress_callback:
            progress_callback(idx, len(target_pages), page_num)
        yield ('progress', idx, len(target_pages), page_num)
        try:
            png_bytes = _render_pdf_page_png(pdf_bytes, page_num)
            if not png_bytes:
                continue
            page_obj = page_by_num.get(page_num)
            page_text = (page_obj.text or '') if page_obj else ''
            existing_tables = list(getattr(page_obj, 'tables', None) or []) if page_obj else []
            ckey = _cache_key(chosen_model, png_bytes)
            cached = cache.get(ckey)
            if isinstance(cached, dict) and 'tables' in cached:
                tables = [
                    _repair_bare_period_headers(t, page_text=page_text, existing_tables=existing_tables)
                    for t in (cached.get('tables') or [])
                ]
                summary['cache_hits'] += 1
            else:
                tables = _call_ollama_table_vision(
                    png_bytes, call_settings, page_text=page_text, existing_tables=existing_tables
                )
                new_cache_entries[ckey] = {'tables': tables}
            summary['processed_pages'] += 1
            if tables:
                recovered_by_page[page_num] = (reason, tables)
                summary['recovered_tables'] += len(tables)
        except Exception as exc:
            logging.warning('Ollama table vision fallback failed on page %s: %s', page_num, exc)

    if new_cache_entries:
        with _CACHE_LOCK:
            merged = _load_cache()
            merged.update(new_cache_entries)
            _save_cache(merged)

    if not recovered_by_page:
        return list(pages or []), summary

    updated_pages = []
    for page in pages:
        hit = recovered_by_page.get(int(page.number))
        if not hit:
            updated_pages.append(page)
            continue
        reason, v_tables = hit
        if reason in ('image_table_input', 'malformed_table', 'force_vision') or not page.tables:
            updated_pages.append(replace(page, tables=v_tables))
        else:
            updated_pages.append(replace(page, tables=list(page.tables) + v_tables))
    return updated_pages, summary


def extract_vision_fallback_tables(
    pdf_bytes: bytes,
    pages,
    *,
    force: bool = False,
    is_image: bool = False,
    max_pages: int = 8,
    progress_callback=None,
) -> tuple[list, dict]:
    """Run local Ollama vision LLM (Qwen2.5-VL) to recover missing/scanned/malformed tables."""
    gen = iter_vision_fallback_tables(
        pdf_bytes, pages, force=force, is_image=is_image, max_pages=max_pages, progress_callback=progress_callback
    )
    try:
        while True:
            next(gen)
    except StopIteration as done:
        return done.value
