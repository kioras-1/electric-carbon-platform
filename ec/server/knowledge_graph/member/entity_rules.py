"""Member entity rules; persistence and network APIs intentionally excluded."""

import re,uuid

CATEGORY_NEO4J_LABEL = {
    'factor': 'FactorEntity',
    'variable': 'VariableEntity',
    'table': 'TableNode',
}

VALID_ENTITY_CATEGORIES = {
    'factor': '电碳因子实体',
    'variable': '电碳变量实体',
    'table': '电碳表格节点',
}

VALID_DATASET_CATEGORIES = {
    'mixed': '混合数据集（包含三类实体）',
    'factor': '电碳因子实体集',
    'variable': '电碳变量实体集',
    'table': '电碳表格节点集',
}

def _normalize_entity(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    name = str(item.get('name') or '').strip()
    if not name or len(name) > 120:
        return None
    raw_cat = str(item.get('category') or item.get('type') or 'factor').strip().lower()
    if raw_cat in {'factor', '电碳因子实体', '普通实体', 'entity', 'concept'}:
        category = 'factor'
    elif raw_cat in {'variable', '电碳变量实体', '公式型实体', 'formula', 'symbol'}:
        category = 'variable'
    elif raw_cat in {'table', '电碳表格节点', '表格节点', '表格实体', 'parameter'}:
        category = 'table'
    else:
        category = 'factor'
    if category == 'factor':
        # Filter out broken LaTeX/formula fragments mistakenly tagged by generic NER (e.g. "{k", "EF", "EG")
        if re.search(r'[{}[\]\\∑=×÷^_]', name):
            return None
        if re.fullmatch(r'[A-Za-z]{1,2}', name):
            return None
    description = str(item.get('description') or item.get('meaning') or '').strip()[:240]
    unit = str(item.get('unit') or '').strip()[:40]
    source = str(item.get('source') or '').strip()[:120]
    return {
        'id': str(item.get('id') or uuid.uuid4().hex[:12]),
        'name': name,
        'category': category,
        'description': description,
        'unit': unit,
        'source': source,
    }

def _dedupe_entities(items: list[dict]) -> list[dict]:
    seen = set()
    result = []
    for raw in items:
        entity = _normalize_entity(raw)
        if not entity:
            continue
        key = (entity['category'], entity['name'].casefold())
        if key in seen:
            continue
        seen.add(key)
        result.append(entity)
    return result

def _extract_with_rules(text: str) -> list[dict]:
    entities: list[dict] = []

    # 1. Table nodes: [表1-行2] ... (from PDF/DOCX import or manual input)
    for match in re.finditer(r'[\[【](表[^\]】]{1,22})[\]】]\s*([^；;。\n]{2,140})', text):
        ref, body = match.group(1).strip(), match.group(2).strip().rstrip('；;。')
        unit_match = re.search(r'[（(]([^()（）]{1,30})[）)]', body)
        clean_body = re.sub(r'\s*\|\s*', ' · ', body)
        entities.append({
            'name': clean_body[:72],
            'category': 'table',
            'description': f'附表参数节点（{ref}）',
            'unit': unit_match.group(1).strip() if unit_match else '',
            'source': ref,
        })

    # Also capture explicit table titles when raw text was pasted without [表X-行Y] markers
    if not any(e['category'] == 'table' for e in entities):
        for match in re.finditer(r'(?:^|\n)\s*(表\s*\d+[^\n]{2,55})', text):
            title = re.sub(r'\s+', ' ', match.group(1)).strip()
            entities.append({
                'name': title,
                'category': 'table',
                'description': '文档附表节点',
                'unit': '',
                'source': '表格标题',
            })

    # 2. Formula variables and inline definitions:
    #    Supports LaTeX/underscored (E_total, EF_{grid,OMsimple,y}), compact PDF subscripts (ADi, CALk,y, Bk,m),
    #    Chinese-subscript variables (E燃烧, CC煤, η除尘, AD电), and single/uppercase symbols in "式中" dash/colon defs (E — ..., TR — ...).
    var_defs: dict[str, tuple[str, str]] = {}
    pdf_var = (
        r'(?:'
        r'[A-Za-zΑ-Ωα-ω][A-Za-z0-9]*_\{[A-Za-z0-9_,−\-\u4e00-\u9fff]+\}'
        r'|[A-Za-zΑ-Ωα-ω][A-Za-z0-9]*(?:[,_−-][A-Za-z0-9]+)+'
        r'|[A-Za-zΑ-Ωα-ω]{1,4}[\u4e00-\u9fff]{1,4}'
        r'|[A-Z]{1,4}[a-z0-9]{1,6}(?:,[a-z0-9]{1,4})*'
        r'|[Α-Ωα-ω][a-z0-9]{1,4}(?:,[a-z0-9]{1,4})*'
        r'|[A-Z]{1,3}|[Α-Ωα-ω]'
        r')'
    )
    excluded_syms = {'GB', 'DL', 'HJ', 'ISO', 'IPCC', 'EU', 'ETS', 'CO2', 'CH4', 'N2O', 'SF6', 'NO', 'SO2', 'PM', 'GDP', 'PDF', 'CSV'}
    for line in re.split(r'[\n；;]+', text):
        cleaned_line = line.strip()
        if not cleaned_line or len(cleaned_line) > 220:
            continue
        def_match = re.match(
            rf'^(?:其中\s*|式中[：:，,]?\s*)?({pdf_var})\s*(?:[—–－\-]{{1,3}}|[：:]|是|为|表示|代表|是指|定义为|(?=(?:第\s*[a-zA-Z0-9]+\s*年)))\s*([^。；;\n]{{2,110}})',
            cleaned_line,
        )
        if def_match:
            sym = def_match.group(1).strip()
            if sym.upper() in excluded_syms:
                continue
            desc = def_match.group(2).strip().rstrip('；;。，,')
            # Skip pure numeric/date/standard-code lines like "GB - 2008"
            if not re.search(r'[\u4e00-\u9fff]{2,}', desc):
                continue
            unit_m = re.search(r'[（(]([^()（）]{1,36})[）)]\s*$', desc)
            unit = unit_m.group(1).strip() if unit_m else ''
            if unit_m:
                desc = desc[:unit_m.start()].strip()
            var_defs[sym] = (desc, unit)

    # Also support inline "其中 E_total 为总碳排放量，EF_grid 为..."
    for match in re.finditer(
        r'(?<![A-Za-z0-9_])([A-Za-zΑ-Ωα-ω][A-Za-z0-9]*(?:_\{[A-Za-z0-9_,−-]+\}|(?:_[A-Za-z0-9]+)+))\s*(?:为|表示|代表|是指|定义为)\s*([^，,。；;\n]{2,40})',
        text,
    ):
        sym = match.group(1).strip()
        if sym not in var_defs:
            var_defs[sym] = (match.group(2).strip(), '')

    for sym, (desc, unit) in var_defs.items():
        entities.append({
            'name': sym,
            'category': 'variable',
            'description': desc or '公式计算变量',
            'unit': unit,
            'source': '公式变量释义',
        })

    for match in re.finditer(r'(?<![A-Za-z0-9_])([A-Za-zΑ-Ωα-ω][A-Za-z0-9]*(?:_\{[A-Za-z0-9_,−-]+\}|(?:_[A-Za-z0-9]+)+))(?![A-Za-z0-9_])', text):
        sym = match.group(1)
        if sym not in var_defs:
            entities.append({
                'name': sym,
                'category': 'variable',
                'description': '公式计算变量',
                'unit': '',
                'source': '公式识别',
            })

    # 2b. Chinese-phrase equations (e.g. "CO2排放量 = 3.668 × 燃煤量 × (1 - 未完全燃烧热损失率/100) ...")
    seen_cn_vars = {e['name'].casefold() for e in entities if e['category'] == 'variable'}
    for raw_line in re.split(r'[\n。；;]+', text):
        line = raw_line.strip()
        if not line or line.startswith('[表') or '=' not in line:
            continue
        # Isolate the equation clause after optional prose/label colon (e.g. "燃烧排放公式:" or "核心公式为：")
        if '：' in line or ':' in line:
            line = re.split(r'[:：]\s*', line, maxsplit=1)[-1].strip()
        # Trim trailing explanatory clause after a comma
        line = re.split(r'[，,]', line, maxsplit=1)[0].strip()
        line = re.sub(r'[（(]\s*\d+(?:\.\d+)?\s*[）)]\s*$', '', line).strip()
        lhs, sep, rhs = line.partition('=')
        lhs_clean, rhs_clean = lhs.strip(), rhs.strip()
        if not sep or not lhs_clean or not rhs_clean or len(lhs_clean) > 26:
            continue
        if re.search(r'依据|其中|如下|所示|例如|包括|适用', lhs_clean):
            continue
        if not re.search(r'[+\-−×÷*/]|\\times|\\div|\\frac', rhs_clean):
            continue
        eq_clean = line.replace(r'\times', '×').replace(r'\div', '÷').replace(r'\frac{', '(').replace('}{', ')/(').replace('}', ')')
        for part in re.split(r'[=+\-−×÷*/()（）\[\]\s]+', eq_clean):
            tok = part.strip(' ,，。；;、')
            if not 2 <= len(tok) <= 22:
                continue
            if re.fullmatch(r'[\d.,%‰]+', tok) or not re.search(r'[\u4e00-\u9fff]', tok):
                continue
            key = tok.casefold()
            if key not in seen_cn_vars:
                seen_cn_vars.add(key)
                entities.append({
                    'name': tok,
                    'category': 'variable',
                    'description': '中文计算公式变量',
                    'unit': '',
                    'source': '公式识别',
                })

    # 3. Domain factor entities (orgs, grids, mechanisms, units, standards)
    for match in re.finditer(r'((?:GB|DL|HJ|NB|DB|QB|SH|SY)(?:/[TZ])?\s*\d+(?:\.\d+)?[-－]\d{2,4})\s*《([^《》]{2,42})》', text, re.I):
        code = re.sub(r'\s+', ' ', match.group(1).replace('－', '-').strip())
        title = re.sub(r'\s*\n\s*', '', match.group(2).strip())
        entities.append({
            'name': f'{code}《{title}》',
            'category': 'factor',
            'description': '核算标准与规范依据',
            'unit': '',
            'source': '标准条款',
        })
    for match in re.finditer(r'《([^《》]{3,42})》', text):
        title = re.sub(r'\s*\n\s*', '', match.group(1).strip())
        if any(f'《{title}》' in e['name'] for e in entities):
            continue
        entities.append({
            'name': title,
            'category': 'factor',
            'description': '核算规范与标准依据',
            'unit': '',
            'source': '规范条款',
        })

    prefix = r'[^\s，,。；;：:（）()《》的了为将对在于和与及、年省市目0-9乘以采用遵循按照根据报告要求规定其该等并或各]'
    domain_patterns = (
        (rf'{prefix}{{2,8}}(?:区域电网|省级电网|电网公司|水电站|火电厂|发电厂|工业园区|新能源场站)', '电碳核算主体'),
        (rf'{prefix}{{2,10}}(?:调峰机组|燃煤机组|火电机组|风电机组|光伏电站|储能系统|发电机组|样本机组)', '发电/调节设施'),
        (rf'{prefix}{{2,10}}(?:自愿减排量(?:\(CCER\))?|绿电直连交易|绿证交易|碳排放权交易|基准线排放因子|边际排放因子|排放因子)', '电碳机制/指标'),
    )
    for pattern, desc in domain_patterns:
        for match in re.finditer(pattern, text):
            name = match.group(0).strip()
            if 3 <= len(name) <= 18 and not re.match(r'^(?:其他|相应|有关|上述|本|该|某|第[a-zA-Z0-9]+种)', name):
                entities.append({
                    'name': name,
                    'category': 'factor',
                    'description': desc,
                    'unit': '',
                    'source': '正文抽取',
                })

    return _dedupe_entities(entities)
