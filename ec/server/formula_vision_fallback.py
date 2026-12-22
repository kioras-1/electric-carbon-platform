"""Local Ollama Vision LLM (Qwen2.5-VL) fallback for formula & scanned-page recognition."""

from __future__ import annotations

import base64
from contextlib import closing
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import re
from threading import Lock

import requests


SERVER_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = SERVER_ROOT.parent
CONFIG_PATH = Path(os.getenv('EC_CONFIG_DIR', str(PROJECT_ROOT / 'config'))) / 'app-config.json'
CACHE_PATH = SERVER_ROOT / 'data' / 'formula_vision_cache.json'
_CACHE_LOCK = Lock()

FORMULA_CUE_RE = re.compile(
    r'按公式|按下式|计算公式|公式\s*[（(]\s*[A-Za-z]?\d+(?:[.-]\d+)?\s*[）)]|式中(?:\s*[：:]|\s*(?:\n|$))|'
    r'(?:…{2,}|[\.·•]{3,})\s*[（(]\s*[A-Za-z]?\d+(?:[.-]\d+)?\s*[）)]'
)
NUMBERED_EQ_RE = re.compile(r'(?:…{2,}|[\.·•]{3,})\s*[（(]\s*([A-Za-z]?\d+(?:[.-]\d+)?)\s*[）)]')
BROKEN_2D_LINE_RE = re.compile(
    r'^\s*[A-Za-zΑ-Ωα-ω][A-Za-z0-9]*(?:_\{[^{}]+\})?\s*=\s*(?:1\s*[−-]\s*)?[\u4e00-\u9fff\s…\.·•（(0-9）)]+$|'
    r'^\s*[A-Za-zΑ-Ωα-ω\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff]*\s*=\s*[×÷*/+\-\s]+(?:…{2,}|\(|（|$)|'
    r'^\s*[A-Za-zΑ-Ωα-ω\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff]*\s*=\s*$'
)
DANGLING_FORMULA_RE = re.compile(r'=\s*[^\n]{6,}[×÷*+/]\s*$')
MATH_HINT_RE = re.compile(r'[=∑×÷≤≥≠]|公式|式中|计算')


def _direct_session() -> requests.Session:
    """Bypass system HTTP proxies (e.g. Clash 7897) when talking to local Ollama."""
    session = requests.Session()
    session.trust_env = False
    return session


def _vision_settings() -> dict:
    cfg = {}
    try:
        if CONFIG_PATH.is_file():
            cfg = json.loads(CONFIG_PATH.read_text(encoding='utf-8')).get('ollama', {})
    except (OSError, ValueError):
        pass
    return {
        'base_url': (os.getenv('OLLAMA_BASE_URL') or cfg.get('base_url') or 'http://127.0.0.1:11434').strip().rstrip('/'),
        'model': (os.getenv('OLLAMA_VISION_MODEL') or cfg.get('vision_model') or 'qwen2.5vl:7b').strip(),
        'timeout': int(os.getenv('OLLAMA_VISION_TIMEOUT') or cfg.get('vision_timeout') or 120),
    }


def choose_vision_model(preferred: str, available: list[str]) -> str:
    """Select an available Ollama vision model, preferring qwen2.5vl:7b."""
    if not available:
        return ''
    if preferred and preferred in available:
        return preferred
    for candidate in ('qwen2.5vl:7b', 'qwen2.5vl:3b', 'qwen2.5-vl:7b', 'qwen2.5-vl:3b', 'minicpm-v', 'llama3.2-vision'):
        for m in available:
            if m == candidate or m.startswith(candidate + ':'):
                return m
    for m in available:
        low = m.lower()
        if any(tag in low for tag in ('vl', 'vision', 'llava', 'minicpm-v', 'internvl')):
            return m
    return ''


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
    return hashlib.sha256(f'v1|{model}|{digest}'.encode('utf-8')).hexdigest()[:24]


def sanitize_vision_latex(raw: str) -> str:
    """Clean vision-LLM LaTeX into parser-friendly form preserving Chinese subscripts."""
    s = str(raw or '').strip()
    if not s:
        return ''
    # Strip markdown fences or math delimiters
    s = re.sub(r'^```(?:latex|tex)?\s*|\s*```$', '', s, flags=re.I).strip()
    for start, end in (('$$', '$$'), (r'\[', r'\]'), (r'\(', r'\)'), ('$', '$')):
        if len(s) > len(start) + len(end) and s.startswith(start) and s.endswith(end):
            s = s[len(start):-len(end)].strip()
    # Remove display/sizing wrappers and tags
    s = re.sub(r'\\(?:displaystyle|textstyle|scriptstyle|quad|qquad|,|;|!)\b', ' ', s)
    s = re.sub(r'\\(?:left|right)\s*', '', s)
    s = re.sub(r'\\tag\*?\{[^{}]*\}', '', s)
    # Unwrap \text{...}, \mathrm{...}, \mathbf{...}, \mathit{...}, \rm{...}
    for _ in range(3):
        next_s = re.sub(r'\\(?:text|mathrm|mathbf|mathit|operatorname|rm)\s*\{([^{}]*)\}', r'\1', s)
        if next_s == s:
            break
        s = next_s
    # Clean trailing leader dots and equation numbers like "……(2)"
    s = re.sub(r'(?:\s*\\(?:l|c|v|d)?dots\b\s*)+(?:\s*[（(]\s*[A-Za-z]?[\d.\-]+\s*[）)])?\s*$', '', s)
    s = re.sub(r'\s*[…\.·•]{3,}\s*(?:[（(]\s*[A-Za-z]?[\d.\-]+\s*[）)])?\s*$', '', s)
    s = re.sub(r'\s*[（(]\s*[A-Za-z]?\d+(?:[.-]\d+)?\s*[）)]\s*$', '', s)
    # Convert math grouping brackets [...] to (...) while keeping \sqrt[n]{...}
    if '[' in s and ']' in s and r'\sqrt[' not in s:
        s = s.replace('[', '(').replace(']', ')')
    # Normalize unicode minus & spaces
    s = s.replace('−', '-').replace('–', '-').replace('\u3000', ' ')
    s = re.sub(r'\s+', ' ', s).strip()
    return s


def parse_vision_response(content: str) -> tuple[list[str], list[dict]]:
    """Parse JSON or fallback LaTeX lines from Ollama vision response."""
    cleaned = re.sub(r'<think>[\s\S]*?</think>', '', content or '', flags=re.I).strip()
    fenced = re.search(r'```(?:json)?\s*([\s\S]*?)```', cleaned, re.I)
    if fenced:
        cleaned = fenced.group(1).strip()

    formulas: list[str] = []
    definitions: list[dict] = []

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

    if isinstance(parsed, dict):
        raw_formulas = parsed.get('formulas') or parsed.get('equations') or parsed.get('items') or []
        raw_defs = parsed.get('definitions') or parsed.get('variables') or []
        if isinstance(raw_formulas, list):
            for entry in raw_formulas:
                if isinstance(entry, str):
                    lat = sanitize_vision_latex(entry)
                elif isinstance(entry, dict):
                    lat = sanitize_vision_latex(entry.get('latex') or entry.get('formula') or entry.get('text') or '')
                else:
                    lat = ''
                if lat and lat not in formulas:
                    formulas.append(lat)
        if isinstance(raw_defs, list):
            for entry in raw_defs:
                if isinstance(entry, dict):
                    sym = sanitize_vision_latex(entry.get('symbol') or entry.get('var') or '')
                    meaning = str(entry.get('meaning') or entry.get('definition') or entry.get('name') or '').strip()
                    if sym and len(meaning) >= 2:
                        definitions.append({'symbol': sym, 'meaning': meaning})
    elif isinstance(parsed, list):
        for entry in parsed:
            lat = sanitize_vision_latex(entry.get('latex') if isinstance(entry, dict) else entry)
            if lat and lat not in formulas:
                formulas.append(lat)

    return formulas, definitions


def select_vision_fallback_pages(
    pages,
    parsed_count_by_page: dict[int, int],
    *,
    force: bool = False,
    is_image: bool = False,
    max_pages: int = 12,
) -> list[tuple[int, str]]:
    """Decide which PDF pages should invoke Qwen2.5-VL vision fallback."""
    selected: list[tuple[int, str]] = []
    for page in pages or []:
        text = (page.text or '').strip()
        num = int(page.number)
        existing = int(parsed_count_by_page.get(num, 0))
        reason = ''
        if is_image:
            reason = 'image_input'
        elif any(BROKEN_2D_LINE_RE.match(line.strip()) for line in text.splitlines() if '=' in line):
            reason = 'broken_2d_formula'
        elif any(DANGLING_FORMULA_RE.search(line.strip()) for line in text.splitlines() if '=' in line):
            reason = 'truncated_formula'
        elif len(text) < 60 and existing == 0:
            reason = 'image_or_scanned'
        else:
            numbered = len(NUMBERED_EQ_RE.findall(text))
            has_cue = bool(FORMULA_CUE_RE.search(text))
            if numbered > existing:
                reason = 'missing_numbered_formula'
            elif has_cue and existing == 0:
                reason = 'cue_missing_formula'
            elif force and (len(text) < 60 or MATH_HINT_RE.search(text)):
                reason = 'force_vision'
        if reason:
            selected.append((num, reason))
        if len(selected) >= max_pages:
            break
    return selected


def _render_pdf_page_png(pdf_bytes: bytes, page_number: int) -> bytes:
    import pypdfium2 as pdfium

    with pdfium.PdfDocument(pdf_bytes) as document:
        if not 1 <= page_number <= len(document):
            return b''
        with closing(document[page_number - 1]) as page:
            max_dim = max(page.get_size()) or 1
            scale = min(220 / 72, 1600 / max_dim)
            with closing(page.render(scale=scale, rev_byteorder=True)) as bitmap:
                image = bitmap.to_pil().convert('RGB')
        buf = io.BytesIO()
        image.save(buf, format='PNG', optimize=True)
        return buf.getvalue()


def _call_ollama_vision(png_bytes: bytes, settings: dict) -> tuple[list[str], list[dict]]:
    b64 = base64.b64encode(png_bytes).decode('ascii')
    system_prompt = (
        '你是高精度中文工程标准与电碳公式视觉识别专家。请仔细查看图片，提取页面中所有数学计算公式、等式和不等式约束，'
        '以及页面中紧邻公式的「式中/其中」变量释义。\n'
        '严格要求：\n'
        '1. 每条公式必须转成标准 LaTeX：分式用 \\frac{分子}{分母}，求和用 \\sum_{i}，乘号用 \\times，幂次用 10^{-6}。\n'
        '2. 必须完整保留中英文上下标并用花括号包裹，例如 E_{燃烧}、OF_{煤}、G_{渣}、C_{灰}、\\eta_{除尘}、AD_{i}、EF_{i}、CAL_{k,y}。\n'
        '3. 不要包含公式末尾的引导点线（……）或编号（(1)、(2)、\\tag{1}）。不要编造图片中不存在的公式。\n'
        '4. 如果图片中没有数学公式，返回 {"formulas": [], "definitions": []}。\n'
        '5. 严格返回 JSON 对象：\n'
        '{"formulas": [{"latex": "AD_{i} = FC_{i} \\\\times NCV_{i} \\\\times 10^{-6}"}], '
        '"definitions": [{"symbol": "AD_{i}", "meaning": "第i种化石燃料的活动水平"}]}'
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
                'content': '请识别这张页面中的所有数学公式（LaTeX）以及可见的变量释义，严格输出 JSON。',
                'images': [b64],
            },
        ],
    }
    session = _direct_session()
    resp = session.post(f"{settings['base_url']}/api/chat", json=payload, timeout=settings['timeout'])
    resp.raise_for_status()
    data = resp.json()
    content = (data.get('message') or {}).get('content') or ''
    return parse_vision_response(content)


def _formula_lhs_signature(latex: str, parser_fn, sources_fn) -> tuple[str, int] | None:
    """Return (distinct_formula_key, complexity) if latex parses into a valid formula tree."""
    try:
        from kg_document import PageContent
        from kg_extract import _variables
    except ImportError:
        from knowledge_graph.member.kg_document import PageContent
        from knowledge_graph.member.kg_extract import _variables

    for _, _, normalized, _, _ in sources_fn([PageContent(1, '', [], latex)]):
        tree = parser_fn(normalized)
        if not tree:
            continue
        if tree.assignment:
            root = tree.assignment[0].id.casefold()
            rhs_vars = ','.join(sorted(v.casefold() for v in _variables(tree.assignment[1])))
            return f'{root}={rhs_vars}', len(tree.expressions) + len(normalized)
        return f'cmp:{normalized[:40].casefold()}', len(normalized)
    return None


def iter_vision_fallback_formulas(
    pdf_bytes: bytes,
    pages,
    existing_visual: list[dict] | None = None,
    *,
    force: bool = False,
    is_image: bool = False,
    max_pages: int = 12,
    progress_callback=None,
):
    """Generator yielding ('progress', idx, total, page_num) per page and returning (recovered, extra_text, summary)."""
    try:
        from kg_extract import _formula_sources, _formula_tree, _variables
    except ImportError:
        from knowledge_graph.member.kg_extract import _formula_sources, _formula_tree, _variables

    # Count already-parseable formulas per page (text layer + existing visual OCR)
    parsed_count: dict[int, int] = {}
    existing_lhs_by_page: dict[int, set[str]] = {}
    for number, _, normalized, _, _ in _formula_sources(pages):
        tree = _formula_tree(normalized)
        if tree:
            parsed_count[number] = parsed_count.get(number, 0) + 1
            if tree.assignment:
                root = tree.assignment[0].id.casefold()
                rhs_vars = ','.join(sorted(v.casefold() for v in _variables(tree.assignment[1])))
                existing_lhs_by_page.setdefault(number, set()).add(f'{root}={rhs_vars}')

    for item in (existing_visual or []):
        num = item.get('page')
        lat = item.get('latex')
        if isinstance(num, int) and isinstance(lat, str):
            sig = _formula_lhs_signature(lat, _formula_tree, _formula_sources)
            if sig:
                parsed_count[num] = parsed_count.get(num, 0) + 1
                existing_lhs_by_page.setdefault(num, set()).add(sig[0])

    target_pages = select_vision_fallback_pages(
        pages, parsed_count, force=force, is_image=is_image, max_pages=max_pages
    )
    settings = _vision_settings()
    summary = {
        'enabled': False,
        'model': '',
        'configured_model': settings['model'],
        'candidate_pages': [p for p, _ in target_pages],
        'page_reasons': {str(p): r for p, r in target_pages},
        'processed_pages': 0,
        'recovered_count': 0,
        'recovered_definitions': 0,
        'cache_hits': 0,
        'fallback_reason': '',
    }
    if not target_pages or not pdf_bytes:
        return [], {}, summary

    # Probe Ollama for an available vision model
    chosen_model = ''
    try:
        probe = _direct_session().get(f"{settings['base_url']}/api/tags", timeout=2.0)
        if probe.ok:
            available = [m.get('name', '') for m in (probe.json().get('models') or []) if isinstance(m, dict)]
            chosen_model = choose_vision_model(settings['model'], available)
            if not chosen_model:
                summary['fallback_reason'] = f"Ollama 未安装视觉模型（推荐执行 ollama pull {settings['model']}）"
                return [], {}, summary
        else:
            summary['fallback_reason'] = f'Ollama HTTP {probe.status_code}'
            return [], {}, summary
    except Exception as exc:
        summary['fallback_reason'] = f'Ollama 服务不可用：{exc}'
        logging.info('Ollama vision fallback unavailable: %s', exc)
        return [], {}, summary

    summary['enabled'] = True
    summary['model'] = chosen_model
    call_settings = {**settings, 'model': chosen_model}

    with _CACHE_LOCK:
        cache = _load_cache()
    new_cache_entries = {}
    recovered: list[dict] = []
    extra_text: dict[int, str] = {}

    for idx, (page_num, reason) in enumerate(target_pages, 1):
        if progress_callback:
            progress_callback(idx, len(target_pages), page_num)
        yield ('progress', idx, len(target_pages), page_num)
        try:
            png_bytes = _render_pdf_page_png(pdf_bytes, page_num)
            if not png_bytes:
                continue
            ckey = _cache_key(chosen_model, png_bytes)
            cached = cache.get(ckey)
            if isinstance(cached, dict) and 'formulas' in cached:
                v_formulas = [sanitize_vision_latex(x) for x in (cached.get('formulas') or []) if sanitize_vision_latex(x)]
                v_defs = list(cached.get('definitions') or [])
                summary['cache_hits'] += 1
            else:
                v_formulas, v_defs = _call_ollama_vision(png_bytes, call_settings)
                new_cache_entries[ckey] = {'formulas': v_formulas, 'definitions': v_defs}
            summary['processed_pages'] += 1

            seen_lhs = existing_lhs_by_page.setdefault(page_num, set())
            for lat in v_formulas:
                sig = _formula_lhs_signature(lat, _formula_tree, _formula_sources)
                if not sig:
                    continue
                lhs_key = sig[0]
                # Keep vision formula if page had broken/image/truncated/missing cue, force mode, or distinct formula
                if force or reason in ('image_input', 'image_or_scanned', 'broken_2d_formula', 'truncated_formula', 'missing_numbered_formula') or lhs_key not in seen_lhs:
                    seen_lhs.add(lhs_key)
                    recovered.append({
                        'page': page_num,
                        'latex': lat,
                        'model': f'Ollama {chosen_model}',
                        'vision_reason': reason,
                    })
                    summary['recovered_count'] += 1

            if v_defs:
                lines = [f"{d['symbol']} 为 {d['meaning']}" for d in v_defs if d.get('symbol') and d.get('meaning')]
                if lines:
                    extra_text[page_num] = '\n'.join(lines)
                    summary['recovered_definitions'] += len(lines)
        except Exception as exc:
            logging.warning('Ollama vision fallback failed on page %s: %s', page_num, exc)

    if new_cache_entries:
        with _CACHE_LOCK:
            merged = _load_cache()
            merged.update(new_cache_entries)
            _save_cache(merged)

    return recovered, extra_text, summary


def extract_vision_fallback_formulas(
    pdf_bytes: bytes,
    pages,
    existing_visual: list[dict] | None = None,
    *,
    force: bool = False,
    is_image: bool = False,
    max_pages: int = 12,
    progress_callback=None,
) -> tuple[list[dict], dict[int, str], dict]:
    """Run local Ollama vision LLM (Qwen2.5-VL) on missing/scanned/broken formula pages."""
    gen = iter_vision_fallback_formulas(
        pdf_bytes, pages, existing_visual=existing_visual,
        force=force, is_image=is_image, max_pages=max_pages, progress_callback=progress_callback,
    )
    try:
        while True:
            next(gen)
    except StopIteration as done:
        return done.value
