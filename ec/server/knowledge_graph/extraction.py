"""Member text/table/formula extraction with local inference, Qwen2.5-VL vision fallback, and spaCy NER denoising."""

from pathlib import Path
from functools import lru_cache
import base64
import hashlib
import json
import logging
import os
import re
import time

from .member import pair_features as features
from .member.entity_rules import _extract_with_rules, _dedupe_entities
from .member.kg_document import normalize_pdf, read_pdf
from .member.kg_extract import (
    ExtractionProgress,
    text_relations,
    table_relations,
    formula_relations,
    merge_graph,
    link_table_prose,
)
from .member.kg_document_joint import extract_joint_relations, document_candidates, _graph_preview

RESOURCE = Path(__file__).parent / 'resources'
BGE_ENCODER = os.getenv('KG_BGE_MODEL', 'BAAI/bge-small-zh-v1.5')
UNIT_MEANINGS = {
    'mwh': '兆瓦时，电能',
    'kwh': '千瓦时，电能',
    'mw': '兆瓦，功率或容量',
    'tco2': '吨二氧化碳，排放质量',
    'tco2/mwh': '每兆瓦时吨二氧化碳，电碳排放因子',
    'mj/kg': '每千克兆焦，燃料热值',
    'tce': '吨标准煤，能源消耗量',
}
IMAGE_TYPES = {'.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp', '.webp'}

SPACY_LABEL_DESC = {
    'ORG': '机构/企业实体（spaCy NER）',
    'GPE': '行政区域实体（spaCy NER）',
    'LOC': '地理区域实体（spaCy NER）',
    'FAC': '设施实体（spaCy NER）',
    'WORK_OF_ART': '标准/文献实体（spaCy NER）',
    'LAW': '法规/规范实体（spaCy NER）',
    'PRODUCT': '产品/设备实体（spaCy NER）',
}

_NER_NOISE_EXACT = {
    '印发', '纲要', '办法', '指南', '规程', '通知', '公告', '报告', '规定', '要求',
    '科技有限公司', '股份有限公司', '有限责任公司', '有限公司', '集团公司', '研究院',
    '兆瓦时', '千瓦时', '千焦', '千克', '太焦', '标准立方米', '吨二氧化碳', '吨碳',
    '煤中碳', '十二五', '十三五', '十四五', '十五五',
}
_NER_REGION_NAMES = {'东北', '华北', '华东', '华中', '华南', '西北', '西南'}
_NER_STANDARD_PREFIX = re.compile(
    r'^(?:GB|DL|HJ|NB|DB|QB|SH|SY|ISO|IEC)(?:/[A-Z])?\s*[A-Za-z0-9.\-]+$',
    re.I,
)


def _bge_onnx_dir() -> Path | None:
    env_dir = os.getenv('KG_BGE_ONNX')
    candidates = [Path(env_dir)] if env_dir else []
    candidates.append(RESOURCE / 'bge-small-zh-onnx')
    for directory in candidates:
        if directory.is_dir() and (directory / 'tokenizer.json').is_file() and (
            (directory / 'model_quantized.onnx').is_file() or (directory / 'model.onnx').is_file()
        ):
            return directory
    return None


@lru_cache(maxsize=1)
def _bge_onnx_encoder(directory_str: str):
    import onnxruntime
    from tokenizers import Tokenizer

    directory = Path(directory_str)
    tokenizer = Tokenizer.from_file(str(directory / 'tokenizer.json'))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding()
    checkpoint = directory / 'model_quantized.onnx'
    if not checkpoint.is_file():
        checkpoint = directory / 'model.onnx'
    session = onnxruntime.InferenceSession(str(checkpoint), providers=['CPUExecutionProvider'])
    return tokenizer, session


def _bge_encode(texts):
    import numpy as np

    directory = _bge_onnx_dir()
    if directory is None:
        raise FileNotFoundError('本地 BGE ONNX 模型目录未找到')
    tokenizer, session = _bge_onnx_encoder(str(directory))
    if not texts:
        return np.zeros((0, 512), dtype=np.float32)
    batches = []
    for start in range(0, len(texts), 16):
        batch = tokenizer.encode_batch(texts[start:start + 16])
        feed_map = {
            'input_ids': np.asarray([item.ids for item in batch], dtype=np.int64),
            'attention_mask': np.asarray([item.attention_mask for item in batch], dtype=np.int64),
            'token_type_ids': np.asarray([item.type_ids for item in batch], dtype=np.int64),
        }
        output = session.run(None, {item.name: feed_map[item.name] for item in session.get_inputs()})[0]
        vectors = output[:, 0, :]
        norms = np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-8)
        batches.append((vectors / norms).astype(np.float32))
    return np.concatenate(batches, axis=0)


def _bge_character_vectors(contexts, projection):
    import numpy as np

    directory = _bge_onnx_dir()
    if directory is None:
        raise FileNotFoundError('本地 BGE ONNX 模型目录未找到')
    tokenizer, session = _bge_onnx_encoder(str(directory))
    results = [[] for _ in contexts]
    chunks = [
        (index, text[start:start + 200])
        for index, text in enumerate(contexts)
        for start in range(0, len(text), 200)
    ]
    fields = {'input_ids': 'ids', 'attention_mask': 'attention_mask', 'token_type_ids': 'type_ids'}
    for start in range(0, len(chunks), 16):
        batch = chunks[start:start + 16]
        texts = [text for _, text in batch]
        items = tokenizer.encode_batch(texts)
        vectors = session.run(
            None,
            {
                item.name: np.asarray([getattr(row, fields[item.name]) for row in items], dtype=np.int64)
                for item in session.get_inputs()
            },
        )[0]
        offsets = [row.offsets for row in items]
        mapped = vectors @ projection
        mapped /= np.maximum(np.linalg.norm(mapped, axis=-1, keepdims=True), 1e-8)
        for (index, _), states, positions in zip(batch, mapped, offsets):
            for vector, (left, right) in zip(states, positions):
                if right > left:
                    results[index].extend([vector] * (right - left))
    return [
        np.asarray(row, dtype=np.float32) if row else np.zeros((1, projection.shape[1]), dtype=np.float32)
        for row in results
    ]


@lru_cache(maxsize=1)
def pair_weights():
    import numpy as np
    path = RESOURCE / 'column-relations.npz'
    manifest = json.loads((RESOURCE / 'model-manifest.json').read_text(encoding='utf-8'))
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest['column-relations.npz']['sha256']:
        raise ValueError('列对模型哈希不符')
    with np.load(path, allow_pickle=False) as weights:
        if str(weights['features']) != features.PAIR_FEATURE_VERSION or tuple(weights['labels']) != features.LABELS:
            raise ValueError('列对模型版本不符')
        return tuple(weights[k] for k in ('w1', 'b1', 'w2', 'b2'))


class LocalAssistance:
    def __init__(self):
        self.usage = {}
        self.inferred_pairs = 0
        self.inferred_joint_pairs = 0
        self.encoder_ready = _bge_onnx_dir() is not None
        self.patent_table_used = False
        self.failures = []

    def record(self, name, count=1):
        self.usage[name] = self.usage.get(name, 0) + count

    def table(self, columns):
        # Prefer patent RPCL-K-means + BGE ONNX column model when local weights are available.
        patent_path = RESOURCE / 'patent-table.npz'
        if self.encoder_ready and patent_path.is_file():
            try:
                from .member import kg_table_model

                params = kg_table_model.load(str(patent_path), BGE_ENCODER)
                result = kg_table_model.predict(columns, params, _bge_encode, UNIT_MEANINGS, features._column_features)
                self.patent_table_used = True
                self.inferred_pairs += len(result.get('relations') or {})
                self.record(result.get('method') or 'RPCL–K-means 列类型与语义解码', len(columns))
                return {**result, 'encoder': BGE_ENCODER}
            except (ImportError, KeyError, OSError, ValueError, RuntimeError) as exc:
                logging.info('RPCL/K-means column model fallback to pair MLP: %s', exc)

        result = {
            'types': [{} for _ in columns],
            'relations': {},
            'encoder_ready': False,
            'classifier_ready': False,
            'relation_model': '本地列对MLP（成员权重，规则列类型）',
        }
        try:
            import numpy as np
            w1, b1, w2, b2 = pair_weights()
            types = [c.get('rule_type', '') for c in columns]
            pairs = [
                (i, j)
                for i, kind in enumerate(types)
                if kind == '企业/部门'
                for j, target in enumerate(types)
                if i != j and target != '限定条件'
            ]
            if pairs:
                vectors = [features._column_features(c) for c in columns]
                x = np.stack([features._pair_features(vectors[i], vectors[j], types[i], types[j]) for i, j in pairs])
                logits = np.maximum(0, x @ w1 + b1) @ w2 + b2
                probs = np.exp(logits - logits.max(axis=1, keepdims=True))
                probs /= probs.sum(axis=1, keepdims=True)
                if not np.isfinite(probs).all():
                    raise ValueError('模型返回非有限数')
                for (i, j), row in zip(pairs, probs):
                    k = int(row.argmax())
                    result['relations'][f'{i}:{j}'] = {'label': features.LABELS[k], 'score': round(float(row[k]), 4)}
                self.inferred_pairs += len(pairs)
            result['classifier_ready'] = True
        except (ImportError, OSError, ValueError, KeyError, RuntimeError) as exc:
            self.failures.append(str(exc))
        return result

    def _run_document_graph(self, document, pairs, *, open_pairs=False):
        if not pairs:
            return []
        weight_name = 'document-graph-open.npz' if open_pairs else 'document-graph-char.npz'
        weight_path = RESOURCE / weight_name
        if not self.encoder_ready or not weight_path.is_file():
            return []
        try:
            from .member import kg_document_graph_model

            weights = kg_document_graph_model.load(str(weight_path), BGE_ENCODER)
            predictions = kg_document_graph_model.predict(
                document, pairs, weights, _bge_encode, _bge_character_vectors
            )
            self.inferred_joint_pairs += len(predictions)
            return predictions
        except (ImportError, KeyError, OSError, ValueError, RuntimeError) as exc:
            logging.info('Document graph R-GCN inference skipped (%s): %s', weight_name, exc)
            self.failures.append(f'异构文档图推理降级：{exc}')
            return []

    def joint_document(self, document, pairs):
        return self._run_document_graph(document, pairs, open_pairs=False)

    def joint_open_document(self, document, pairs):
        return self._run_document_graph(document, pairs, open_pairs=True)

    def joint(self, graphs):
        if not graphs:
            return []
        weight_path = RESOURCE / 'document-joint.npz'
        if not self.encoder_ready or not weight_path.is_file():
            return []
        try:
            from .member import kg_joint_model

            params = kg_joint_model.load(str(weight_path), BGE_ENCODER)
            predictions = kg_joint_model.predict(graphs, params, _bge_encode)
            self.inferred_joint_pairs += len(predictions)
            return predictions
        except (ImportError, KeyError, OSError, ValueError, RuntimeError) as exc:
            logging.info('Sentence-level joint R-GCN skipped: %s', exc)
            return []

    def definitions(self, candidates):
        """Return empty list to fall back cleanly to built-in definition syntax + Ollama LLM definition refinement."""
        return []

    def report(self):
        used = bool(self.inferred_pairs or self.inferred_joint_pairs or self.usage)
        warn_list = list(dict.fromkeys(self.failures))
        if not self.encoder_ready:
            warn_list.insert(0, 'BGE 本地编码模型未找到，列类型和表文联合抽取已降级为规则。')
        return {
            'mode': 'hybrid',
            'status': 'used' if (used and not warn_list) else ('partial' if used else 'rules_fallback'),
            'models': self.usage,
            'actual_inference': {
                'column_pair_mlp_pairs': self.inferred_pairs,
                'joint_document_pairs': self.inferred_joint_pairs,
            },
            'encoder_ready': self.encoder_ready,
            'warnings': warn_list,
        }


@lru_cache(maxsize=1)
def local_ner():
    import spacy

    return spacy.load('zh_core_web_sm')


def _extract_clean_spacy_ner(text: str, rule_entities: list[dict]) -> list[dict]:
    """Run spaCy zh_core_web_sm with deterministic truncation/noise cleanup."""
    nlp = local_ner()
    chunk_text = text[:16000]
    quoted_titles = [m.group(1).strip() for m in re.finditer(r'《([^《》]{2,45})》', chunk_text)]
    full_std_codes = [
        re.sub(r'\s+', ' ', m.group(0).replace('－', '-').strip())
        for m in re.finditer(r'\b(?:GB|DL|HJ|NB|DB|QB|SH|SY)(?:/[TZ])?\s*\d+(?:\.\d+)?[-－]\d{2,4}\b', chunk_text, re.I)
    ]
    rule_names = {e['name'] for e in (rule_entities or [])}

    found = []
    seen = set()
    for start in range(0, len(chunk_text), 1500):
        doc = nlp(chunk_text[start:start + 1500])
        for ent in doc.ents:
            desc = SPACY_LABEL_DESC.get(ent.label_)
            name = ent.text.strip().strip('“”"\'《》')
            if not desc or not 2 <= len(name) <= 32 or name.isdigit():
                continue
            if any(ch in name for ch in '{}[]\\∑=×÷^_') or (len(name) <= 2 and name.isascii() and name.isalpha()):
                continue
            if re.fullmatch(r'[\d.,+\-~～/%‰]+', name) or name in _NER_NOISE_EXACT:
                continue
            if name.endswith(('-', '－', '—')):
                continue
            if _NER_STANDARD_PREFIX.fullmatch(name):
                norm_n = re.sub(r'\s+', ' ', name).casefold()
                if any(full.casefold().startswith(norm_n) and len(full) > len(norm_n) for full in full_std_codes):
                    continue
                desc = '标准编号实体（spaCy NER）'
            if name in _NER_REGION_NAMES:
                desc = '地理区域实体（spaCy NER）'
            elif name not in {'中国', '北京', '上海', '欧盟'}:
                in_quoted = any(name in title and len(name) < len(title) for title in quoted_titles)
                in_rule = any(name in rn and len(name) < len(rn) for rn in rule_names)
                if (in_quoted or in_rule) and not re.search(r'(?:委员会|联合会|公司|电网|集团|大学|政府)$', name):
                    continue
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)
            found.append({
                'name': name,
                'category': 'factor',
                'description': desc,
                'unit': '',
                'source': f'spaCy:{ent.label_}',
            })
    return found[:60]


def _denoise_ner_with_ollama(ner_entities: list[dict]) -> tuple[list[dict], str]:
    """Optionally use local Ollama (qwen2.5:7b) to drop remaining generic NER noise."""
    if not ner_entities:
        return ner_entities, ''
    try:
        from formula_llm_refine import _direct_session, _ollama_settings, choose_ollama_model, strip_think_tags

        settings = _ollama_settings()
        session = _direct_session()
        probe = session.get(f"{settings['base_url']}/api/tags", timeout=1.5)
        if not probe.ok:
            return ner_entities, ''
        available = [m.get('name', '') for m in (probe.json().get('models') or []) if isinstance(m, dict)]
        model = choose_ollama_model(settings['model'], available)
        candidates = ner_entities[:45]
        lines = '\n'.join(f"{idx}. {e['name']} ({e.get('description', '')})" for idx, e in enumerate(candidates))
        prompt = (
            '下面是中文通用 NER 从电力碳排放文档中抽出的候选实体。请严格找出其中所有**噪声、截断残片或分类明显错误**的编号：\n'
            '必须删除（列入 drop）的情况：\n'
            '1. 行政区域/地理区域错标：非地名的词语被标成“行政区域实体”（如“煤中碳”“印发”等化学名词、动词或通用词）；\n'
            '2. 残缺标准号或半截书名：如末尾带横杠或缺少年代号的标准编号（“DL/T 5142-”“DL/T 567”），或明显被截断的文献名；\n'
            '3. 通用碎片与计量单位：如没有前缀的公司后缀（“科技有限公司”）、孤立数字/百分比（“45%”）、单位词（“兆瓦时”）、公式碎片。\n'
            '保留：完整机构全称、真实地域（“中国”“北京”“华北”“东北”“华东”“华中”“西北”等）、完整文献/标准。\n'
            '严格返回 JSON 对象：{"drop": [需要删除的整数编号列表]}（若都合理则返回 {"drop": []}）。\n\n'
            f'{lines}'
        )
        resp = session.post(
            f"{settings['base_url']}/api/chat",
            json={
                'model': model,
                'stream': False,
                'format': 'json',
                'options': {'temperature': 0.05},
                'messages': [{'role': 'user', 'content': prompt}],
            },
            timeout=18,
        )
        if not resp.ok:
            return ner_entities, ''
        content = strip_think_tags((resp.json().get('message') or {}).get('content') or '')
        parsed = json.loads(content[content.find('{'):content.rfind('}') + 1])
        drop_set = {int(i) for i in (parsed.get('drop') or []) if isinstance(i, int) or str(i).isdigit()}
        if len(drop_set) > max(3, int(len(candidates) * 0.75)):
            return ner_entities, ''
        cleaned = [e for idx, e in enumerate(candidates) if idx not in drop_set] + ner_entities[45:]
        return cleaned, model
    except Exception as exc:
        logging.info('Ollama NER denoising skipped: %s', exc)
        return ner_entities, ''


def entities(text, mode='auto'):
    if not isinstance(text, str) or not text.strip():
        raise ValueError('请输入待抽取的源文本。')
    if mode not in {'auto', 'rules', 'hybrid'}:
        raise ValueError('请选择有效的抽取模式。')
    if len(text) > 500000:
        raise ValueError('待抽取文本最多500000字符，请拆分文档。')

    def table_marker(match):
        page, table, row = match.groups()
        return f'[表{table}-行{row}-页{page}]' if int(row) > 1 else match[0]

    rule_text = re.sub(r'\[页(\d+)-表(\d+)-行(\d+)\]', table_marker, text)
    items = _extract_with_rules(rule_text)
    used = 'rules'
    fallback = ''
    model = '电碳领域规则引擎'

    # Preserve C2 canonical business candidate mentions
    mentions = re.findall(r'\b(?:unit-\d{2}-(?:thermal|hydro|wind|solar)|plant-\d{2}|area-[a-z]|region-\d{2}|external-[a-z])\b', text)
    mentions += re.findall(r'[\u4e00-\u9fff]{2,16}(?:电厂|发电站|片区|市)(?=[，。；\s（]|$)', text)
    items = _dedupe_entities(items + [
        {
            'name': name,
            'category': 'factor',
            'description': '文档中的业务实体候选；尚未统一身份',
            'source': 'document_mention',
        }
        for name in dict.fromkeys(mentions)
    ])

    if mode != 'rules':
        try:
            ner_items = _extract_clean_spacy_ner(text, items)
            ner_items, denoised_model = _denoise_ner_with_ollama(ner_items)
            items = _dedupe_entities(items + ner_items)
            used = 'local_ner'
            model = (
                f'spaCy zh_core_web_sm + {denoised_model} 去噪'
                if denoised_model
                else 'spaCy zh_core_web_sm（本地推理+规则去噪）'
            )
            if len(text) > 16000:
                fallback = 'NER仅处理前16000字符，其余文本仍执行规则抽取。'
        except (ImportError, OSError, ValueError, RuntimeError):
            fallback = '本地spaCy中文权重未就绪，已执行电碳规则抽取；未调用远程模型。'

    counts = {'total': len(items), **{k: sum(i['category'] == k for i in items) for k in ('factor', 'variable', 'table')}}
    return {
        'entities': items,
        'counts': counts,
        'mode_used': used,
        'model': model,
        'fallback_reason': fallback,
        'actual_model_inference': used == 'local_ner',
    }


def parse(raw, name, enable_vision_for_entities=False):
    try:
        pdf = normalize_pdf(raw, name)
        pages, warnings = read_pdf(pdf)
    except Exception as error:
        raise ValueError('无法读取文档，请检查格式、加密状态或文件完整性。') from error

    suffix = Path(name).suffix.lower()
    is_image = suffix in IMAGE_TYPES
    extra_text_lines = []

    if enable_vision_for_entities:
        # Vision table fallback for raster images or scanned/low-text PDFs
        if (is_image and not any(p.tables for p in pages)) or (
            suffix == '.pdf'
            and not any(p.tables for p in pages)
            and sum(len((p.text or '').strip()) for p in pages) < 120
        ):
            try:
                from table_vision_fallback import extract_vision_fallback_tables

                pages, t_summary = extract_vision_fallback_tables(
                    pdf, pages, is_image=is_image, max_pages=(2 if is_image else 4)
                )
                if t_summary.get('recovered_tables'):
                    warnings.append(f"已通过视觉模型 {t_summary.get('model', 'qwen2.5vl')} 补抽 {t_summary['recovered_tables']} 个表格。")
            except Exception as exc:
                logging.info('Entity import table vision fallback skipped: %s', exc)

        # Vision formula fallback for raster images with low text or dropped equations
        joined_text = '\n'.join(p.text or '' for p in pages)
        if is_image and (len(joined_text.strip()) < 120 or ('公式' in joined_text and '=' not in joined_text)):
            try:
                from formula_vision_fallback import extract_vision_fallback_formulas

                v_forms, v_defs, f_summary = extract_vision_fallback_formulas(pdf, pages, is_image=True, max_pages=2)
                extra_text_lines = [f['latex'] for f in v_forms if f.get('latex')] + list(v_defs.values())
                if extra_text_lines:
                    warnings.append(f"已通过视觉模型 {f_summary.get('model', 'qwen2.5vl')} 补抽 {len(v_forms)} 条公式文本。")
            except Exception as exc:
                logging.info('Entity import formula vision fallback skipped: %s', exc)

    if not any(p.text.strip() or p.tables for p in pages) and not extra_text_lines:
        raise ValueError('未识别到可用文字或表格。')
    if extra_text_lines and pages:
        from dataclasses import replace

        pages[0] = replace(pages[0], text=(pages[0].text.rstrip() + '\n\n' + '\n'.join(extra_text_lines)).strip())
    return pdf, pages, warnings


def page_text(pages):
    chunks = []
    for p in pages:
        if p.text.strip():
            chunks.append(f'[页{p.number}] ' + p.text)
        for ti, table in enumerate(p.tables, 1):
            for ri, row in enumerate(table, 1):
                chunks.append(f'[页{p.number}-表{ti}-行{ri}] ' + ' | '.join(str(c or '') for c in row))
    return '\n'.join(chunks)


def build_events(raw, name, mode, kind, source, save_graph, table_vision='auto', formula_vision='auto'):
    """Save a complete draft before emitting final success; supports text, table, formula, and Qwen2.5-VL fallback."""
    start = time.time()
    stage = 'pdf'
    suffix = Path(name).suffix.lower()
    is_image = suffix in IMAGE_TYPES
    try:
        yield {'event': 'started', 'stage': 'pdf'}
        pdf, pages, warnings = parse(raw, name, enable_vision_for_entities=False)
        if is_image:
            warnings.append('图片OCR字段需要核对；当前草稿尚未通过业务完整性检查，不可用于专利计算。')
        yield {
            'event': 'completed',
            'stage': 'pdf',
            'pages': len(pages),
            'tables': sum(len(p.tables) for p in pages),
            'preview': page_text(pages)[:8000],
            'pdf': base64.b64encode(pdf).decode() if len(pdf) <= 4 * 1024 * 1024 else None,
            'warnings': warnings,
            'filename': name,
        }

        use_model = mode in {'hybrid', 'hybrid-vision', 'hybrid-pix2text'}
        if mode == 'hybrid-vision':
            table_vision = 'force'
            formula_vision = 'force'
        model = LocalAssistance() if use_model else None

        analysis = {}
        triples = []
        joint_summary = None
        table_vision_summary = None
        formula_vision_summary = None
        formula_llm_summary = None

        selected = ['text', 'table', 'formula'] if kind == 'all' else [kind]
        extractors = {
            'text': text_relations,
            'table': table_relations,
            'formula': formula_relations,
        }

        for stage in selected:
            yield {'event': 'started', 'stage': stage}
            options = {'progress': True}
            if stage == 'table':
                if use_model and table_vision != 'off' and pdf:
                    try:
                        from table_vision_fallback import iter_vision_fallback_tables

                        yield {'event': 'activity', 'stage': stage, 'activity': '视觉大模型 Qwen2.5-VL 表格兜底检查'}
                        gen = iter_vision_fallback_tables(
                            pdf, pages, force=(table_vision == 'force'), is_image=is_image
                        )
                        try:
                            while True:
                                _, idx, total_v, pnum = next(gen)
                                yield {
                                    'event': 'progress',
                                    'stage': stage,
                                    'activity': f'Qwen2.5-VL 表格视觉识别（第 {pnum} 页）',
                                    'completed': idx,
                                    'total': total_v,
                                    'unit': '页',
                                }
                        except StopIteration as done:
                            pages, table_vision_summary = done.value
                        if table_vision_summary and table_vision_summary.get('recovered_tables'):
                            model.record(
                                f"Ollama {table_vision_summary.get('model', 'qwen2.5vl')}",
                                table_vision_summary['recovered_tables'],
                            )
                    except Exception as exc:
                        logging.info('Table vision fallback skipped: %s', exc)
                options.update(model=model, analysis=analysis)

            elif stage == 'formula':
                visual_formulas = []
                recognised_text = {}
                if use_model and formula_vision != 'off' and pdf:
                    try:
                        from formula_vision_fallback import iter_vision_fallback_formulas

                        yield {'event': 'activity', 'stage': stage, 'activity': '视觉大模型 Qwen2.5-VL 公式兜底检查'}
                        gen = iter_vision_fallback_formulas(
                            pdf,
                            pages,
                            existing_visual=visual_formulas,
                            force=(formula_vision == 'force'),
                            is_image=is_image,
                        )
                        try:
                            while True:
                                _, idx, total_v, pnum = next(gen)
                                yield {
                                    'event': 'progress',
                                    'stage': stage,
                                    'activity': f'Qwen2.5-VL 公式视觉识别（第 {pnum} 页）',
                                    'completed': idx,
                                    'total': total_v,
                                    'unit': '页',
                                }
                        except StopIteration as done:
                            v_forms, v_text, formula_vision_summary = done.value
                        if v_forms:
                            visual_formulas.extend(v_forms)
                        if v_text:
                            for pnum, txt in v_text.items():
                                recognised_text[pnum] = f"{recognised_text.get(pnum, '')}\n{txt}".strip()
                        if formula_vision_summary and formula_vision_summary.get('recovered_formulas'):
                            model.record(
                                f"Ollama {formula_vision_summary.get('model', 'qwen2.5vl')}",
                                formula_vision_summary['recovered_formulas'],
                            )
                    except Exception as exc:
                        logging.info('Formula vision fallback skipped: %s', exc)
                options.update(
                    model=model,
                    analysis=analysis,
                    visual_formulas=visual_formulas,
                    recognised_text=recognised_text,
                )

            found = []
            extractor = extractors[stage]
            for item in extractor(pages, **options):
                if isinstance(item, ExtractionProgress):
                    if item.total is None:
                        yield {'event': 'activity', 'stage': stage, 'activity': item.activity}
                    else:
                        yield {
                            'event': 'progress',
                            'stage': stage,
                            'activity': item.activity,
                            'completed': item.completed or 0,
                            'total': item.total,
                            'unit': item.unit,
                        }
                elif item:
                    item['evidence'].update(
                        source_file_id=source['source_file_id'],
                        source_sha256=source['sha256'],
                        source_kind='document_extracted',
                    )
                    found.append(item)

            if stage == 'table':
                yield {'event': 'activity', 'stage': stage, 'activity': '联结表格与正文'}
                link_table_prose(pages, found, analysis)
                if model:
                    yield {'event': 'activity', 'stage': stage, 'activity': '构建异构文档图并执行表文联合抽取'}
                    joint_items, joint_summary = extract_joint_relations(pages, found, model, analysis)
                    found.extend(joint_items)
                else:
                    doc_graph, _ = document_candidates(pages, found)
                    preview = _graph_preview(doc_graph)
                    if preview:
                        joint_summary = {
                            'candidates': 0,
                            'open_candidates': 0,
                            'count': 0,
                            'model': '异构文档图构建（规则预览）',
                            'status': 'no_candidates',
                            'document_graph': preview,
                        }
            for item in found:
                item['evidence'].update(
                    source_file_id=source['source_file_id'],
                    source_sha256=source['sha256'],
                    source_kind='document_extracted',
                )
            triples.extend(found)
            yield {'event': 'completed', 'stage': stage, 'count': len(found), 'triples': found[:100]}

        stage = 'graph'
        yield {'event': 'started', 'stage': stage}
        graph = merge_graph(triples)
        graph['kind'] = kind
        graph['method_evidence'] = analysis
        if joint_summary is not None:
            graph['joint_extraction'] = joint_summary

        # Optional Ollama LLM semantic refinement for formula definitions & relation wording
        if ('formula' in selected) and graph.get('edges') and use_model:
            try:
                from formula_llm_refine import fill_missing_formula_definitions, refine_formula_relations

                if analysis:
                    yield {'event': 'activity', 'stage': 'formula', 'activity': '语义补全缺失变量释义'}
                    fill_missing_formula_definitions(pages, analysis, graph)
                yield {'event': 'activity', 'stage': 'formula', 'activity': '本地大模型精修公式关系语义'}
                formula_llm_summary = refine_formula_relations(graph['edges'], analysis)
                if formula_llm_summary and formula_llm_summary.get('refined_count'):
                    model.record(
                        f"Ollama {formula_llm_summary.get('model', 'qwen2.5')}",
                        formula_llm_summary['refined_count'],
                    )
            except Exception as exc:
                logging.info('Formula LLM refinement skipped: %s', exc)

        if table_vision_summary and (table_vision_summary.get('enabled') or table_vision_summary.get('candidate_pages')):
            graph['table_vision'] = table_vision_summary
        if formula_vision_summary and (formula_vision_summary.get('enabled') or formula_vision_summary.get('candidate_pages')):
            graph['formula_vision'] = formula_vision_summary
        if formula_llm_summary:
            graph['formula_llm'] = formula_llm_summary

        report = model.report() if model else {'mode': 'rules', 'status': 'rules', 'models': {}, 'actual_inference': {}, 'warnings': []}
        graph['extraction'] = {
            **report,
            'seconds': round(time.time() - start, 3),
            'warnings': warnings + report.get('warnings', []),
        }
        saved = save_graph(graph)
        graph.update(
            dataset=saved,
            draft_write={
                'dataset_id': saved['id'],
                'revision': saved['revision'],
                'relation_count': len(graph['edges']),
                'backend': 'local_authority',
                'saved_to_neo4j': bool(saved.get('saved_to_neo4j')),
            },
            published=False,
        )
        yield {'event': 'completed', 'stage': 'graph', 'graph': graph}
    except Exception as error:
        yield {
            'event': 'failed',
            'stage': stage,
            'code': getattr(error, 'code', 'EXTRACTION_FAILED'),
            'message': str(error) or '抽取失败，未保存完成图。',
        }


def _probe_ollama_status() -> dict:
    try:
        from formula_llm_refine import _direct_session, _ollama_settings

        settings = _ollama_settings()
        session = _direct_session()
        resp = session.get(f"{settings['base_url']}/api/tags", timeout=1.5)
        if not resp.ok:
            return {'ready': False, 'base_url': settings['base_url'], 'vision_model': settings.get('vision_model', 'qwen2.5vl:7b')}
        names = [m.get('name', '') for m in (resp.json().get('models') or []) if isinstance(m, dict)]
        vision_model = settings.get('vision_model') or 'qwen2.5vl:7b'
        return {
            'ready': True,
            'base_url': settings['base_url'],
            'chat_model': settings.get('model', 'qwen2.5:7b'),
            'vision_model': vision_model,
            'vision_ready': any(vision_model.split(':')[0] in n for n in names),
            'available_models': names,
        }
    except Exception:
        return {'ready': False, 'vision_ready': False}


def model_status():
    pair = LocalAssistance()
    result = pair.table([
        {'name': '发电企业', 'rule_type': '企业/部门', 'values': ['清源电厂']},
        {'name': '发电量', 'rule_type': '电力指标', 'unit': 'kWh', 'values': ['100']},
    ])
    try:
        local_ner()
        ner = True
    except (ImportError, OSError, ValueError, RuntimeError):
        ner = False
    ollama = _probe_ollama_status()
    bge_ready = _bge_onnx_dir() is not None
    doc_graph_ready = bge_ready and (RESOURCE / 'document-graph-char.npz').is_file()
    patent_table_ready = bge_ready and (RESOURCE / 'patent-table.npz').is_file()
    return {
        'column_pair_mlp': {
            'ready': result['classifier_ready'] and pair.inferred_pairs > 0,
            'probe_pairs': pair.inferred_pairs,
            'patent_rpcl_kmeans': patent_table_ready,
            'errors': pair.failures,
        },
        'spacy_ner': {'ready': ner, 'denoising': 'rules+ollama' if ollama.get('ready') else 'rules'},
        'ollama': ollama,
        'bge_encoder': {'ready': bge_ready, 'model': BGE_ENCODER if bge_ready else '', 'fallback': 'rule_column_types'},
        'document_graph': {'ready': doc_graph_ready, 'model': 'R-GCN（字符级异构文档图）' if doc_graph_ready else '', 'fallback': 'rule_text_link'},
        'formula_extraction': {
            'enabled': True,
            'vision_fallback': bool(ollama.get('vision_ready')),
            'llm_refine': bool(ollama.get('ready')),
        },
    }
