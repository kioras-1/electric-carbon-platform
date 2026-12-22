"""Extract evidence-linked relations from PDF text, tables and equations."""

import ast
import hashlib
import math
import re
import statistics
import unicodedata
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, replace
from .kg_document import EQUATION_LABEL, SEQUENCE_HEADER, PageContent, normalize_math_glyphs


@dataclass(frozen=True)
class ExtractionProgress:
    activity: str
    completed: int | None = None
    total: int | None = None
    unit: str | None = None


ALIASES = {
    '二氧化碳排放量': '碳排放量', 'CO2排放量': '碳排放量', 'CO₂排放量': '碳排放量',
    '电力碳排放量': '碳排放量', 'carbon emissions': '碳排放量', 'co2 emissions': '碳排放量',
    'carbon emission factor': '碳排放因子', 'emission factor': '碳排放因子',
    '二氧化碳排放因子': '碳排放因子', 'CO2排放因子': '碳排放因子',
    '发电电量': '发电量', 'electricity generation': '发电量', 'electricity consumption': '用电量',
}
ALIASES = {unicodedata.normalize('NFKC', key).casefold(): value for key, value in ALIASES.items()}
RELATIONS = {
    '排放': '产生', '引起': '产生', '导致': '产生', '产生': '产生', '消耗': '消耗', '使用': '使用',
    '采用': '采用', '包括': '包括', '包含': '包括', '分为': '包括', '划分为': '包括', '属于': '属于', '适用于': '适用于',
    '依赖于': '依赖', '取决于': '依赖', '定义为': '定义', '是指': '定义', '指的是': '定义',
    '又称': '别名', '来自': '来源于', '来源于': '来源于', '供给': '供给', '供应': '供给',
    '用于': '用于', '影响': '影响', '决定': '决定', '驱动': '驱动', '负责': '负责',
    'emits': '产生', 'produces': '产生', 'consumes': '消耗', 'uses': '使用',
    'includes': '包括', 'depends on': '依赖', 'is defined as': '定义', 'comes from': '来源于',
}
VERBS = '|'.join(map(re.escape, sorted(RELATIONS, key=len, reverse=True)))
VERBS = VERBS.replace('排放|', r'排放(?=\s*(?:二氧化碳|CO2|温室气体|污染物|废气|废水))|')
PROSE_VERB = re.compile(VERBS, re.I)
PROSE_MARKUP = {'《': '》', '〈': '〉', '(': ')', '（': '）', '[': ']', '【': '】', '“': '”', '‘': '’', '「': '」', '『': '』'}
SENTENCE_BREAK = re.compile(r'[。！？；;!?]|\.(?=\s+[A-Z])')
ADVERB = r'(?:进一步|同时|进而|从而|由此|随后|继续|仍然|同样|分别|主要|直接|均|都|也|仍|一并)'
CLAUSE_BREAK = re.compile(
    rf'，|(?<!\d),|,(?!\d)|(?=并(?:且)?\s*(?:{ADVERB}\s*)*'
    rf'(?:(?:向|给|为)[^,，。；的]{{1,25}})?(?:{VERBS}))',
    re.I,
)
LEADING_ADVERB = re.compile(rf'^(?:(?:并(?:且)?|{ADVERB})\s*)+(?=$|[向给为]|(?:本|该|上述)(?:指南|标准|报告))')
TRAILING_ADVERB = re.compile(rf'(?:\s*(?:{ADVERB}|可以|能够|持续|逐步|显著|积极|尝试|应当|应|必须|须|可|需要|需|宜))+$')
CARRY_OBJECT = re.compile(r'^(?:进一步|进而|从而|由此)')
CAUSAL_VERBS = {'影响', '决定', '驱动', '导致', '引起'}
REPORT_INTRO = re.compile(r'^(?:明确指出|明确|指出|说明|规定|强调)(?:了|称|是[:：])?\s*')
DOCUMENT_REFERENT = re.compile(r'^(?:本|该|上述)(?:指南|标准|文件|报告|办法|规范|规程)(?:中)?(?:所指|所称)(?:的)?')
RECIPIENT = re.compile(r'(?:向|给|为)(?P<receiver>[^,，。；的向给为]{1,25})$')
RECIPIENT_ACTOR = re.compile(r'(?:公司|企业|电网|机组|集团|厂|站|园区|系统|设备|供应商|单位|机构|中心|平台|其|它)$')
NEGATION = re.compile(r'(?:没有|并未|不会|不能|不|未|无)$')
ACTOR_BEFORE_ACTION = re.compile(
    r'(?P<actor>[\u4e00-\u9fffA-Za-z0-9]{1,38}?(?:电厂|电站|机组|供热站|设备|系统|企业|公司|厂))'
    r'(?:已|正在|开始)?(?:投入运行|试运行|发电|投运|并网运行|停运|检修)(?:后|时|期间)?'
)
SOURCE_TITLE = re.compile(r'(?:\d{4}(?:\s*[-至–—]\s*\d{4})?\s*年\s*)?《[^《》]+》')
CITATION_INTRO = re.compile(r'^(?:\d{1,3}\s+)?(?:根据|依据|参照)\s*[^，。；《]{0,30}《[^《》]+》\s*(?:\([^()]{1,22}\)\s*)?')
ENTITY_LIST = re.compile(r'、|以及|[及和与](?=[\u4e00-\u9fff]{2,12}$)')
LIST_TAIL = re.compile(r'(?:等等|等(?:事项|内容)?)$')
DATA_PURPOSE = re.compile(r'^计算[^，。；]{1,45}?(?:所用到|所用|所需)的')
NOMINAL_VERBS = {'消耗', '使用', '排放', '产生', '供给', '供应'}
NOUN_SUFFIX = re.compile(r'^(?:量|率|值|强度|水平|成本|限额|系数|指标|情况|数据|过程|的|中(?:具有|发挥|存在|包括|占))')
VARIABLE_DEFINITION = re.compile(r'^[A-Za-zΑ-Ωα-ω][\w ,\-]{0,34}?\s*(?:是|为|表示|代表)\s*第')
SUBSECTION_HEADING = re.compile(r'^(?:\([一二三四五六七八九十百]+\)|[一二三四五六七八九十百]+、|0[1-9]\s+|(?:图|表|专栏)\s*[0-9一二三四五六七八九十]+)')
CLAUSE_FRAGMENT = re.compile(
    r'^(?:作为|按照|通过|防止|避免|聚焦|深入研究|有助于|助力|确保|删除|面向|是)'
    r'|^(?:对|与|同|在|将|把)$|^(?:同时|并)(?:对|与|同|在|将|把)'
    r'|(?:[的与及和或、]|可以|应当|负责|用于|在于|分别组织)$'
)
NON_ENTITY_SUBJECT = re.compile(r'^(?:可以|能够|应该|鼓励|共有|现有|逐步|主要|显著|加快|加强|继续|深入)$')
SUBJECTLESS_ADVERB = rf'(?:{ADVERB}|还|另|亦|此外)'
DISPOSAL = re.compile(r'(?:将|把)(?P<entity>[\u4e00-\u9fff][^,，。；;]{1,36})$')
QUANTIFIED_LIST = re.compile(r'^[一二三四五六七八九十百\d]+(?:类|种|项|部分)[：:]\s*')
BARE_GROUP_COUNT = re.compile(r'^[一二三四五六七八九十百\d]+(?:类|种|项|部分)$')
PURPOSE_CUE = re.compile(r'(?<=[\u4e00-\u9fffA-Za-z0-9])(?:抵销|抵消|传输|实现)(?=[\u4e00-\u9fff])')
LEXICAL_TAILS = {
    '决定': re.compile(r'^性(?:作用|因素|意义|影响)'),
    '影响': re.compile(rf'^(?:力(?:$|的|持续|不断|日益|{ADVERB})|之下|下$)'),
    '负责': re.compile(r'^任(?:$|大国|主体|单位|人|履行|落实|意识|分工)'),
    '是指': re.compile(r'^导'), '使用': re.compile(r'^(?:管理(?:办法|制度|规定)|全过程)'),
    '供给': re.compile(r'^(?:逐步|逐渐|明显|显著|持续)?(?:增加|减少|增长|下降|扩大|收紧|充足)'),
    '供应': re.compile(r'^(?:逐步|逐渐|明显|显著|持续)?(?:增加|减少|增长|下降|扩大|收紧|充足)'),
}
CHINESE_UNIT = r'千瓦时|兆瓦时|亿吨|万吨|千克|公斤|亿元|万元|吨|元|度|个|家|户|项|套|台|座|次'
NUMERIC = re.compile(rf'^([+-]?(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?(?:[Ee][+-]?\d+)?)(?:\s*(%|‰|[A-Za-z][A-Za-z0-9·./^()\-]*(?: [A-Za-z][A-Za-z0-9·./^()\-]*){{0,3}}|{CHINESE_UNIT}))?$')
UNIT = re.compile(rf'\s*[(（]\s*((?:[%‰]|{CHINESE_UNIT}|(?:kg|g|t)(?:co2e?)?|kwh|mwh|gj|mj|kw|mw|co2e?|nm3|m3)[^()（）]{{0,35}})\s*[)）]\s*$', re.I)
CONTEXT = re.compile(r'^(年份?|年度|时间|月份?|日期|季度|(?:统计|报告|核算)期间|范围|口径|批次|year|month|date|period|scope)$', re.I)
UNIT_HEADER = re.compile(r'^(?:计量)?单\s*位$|^units?$', re.I)
CIRCLED_FOOTNOTE = re.compile(r'[①②③④⑤⑥⑦⑧⑨⑩]')
EMPTY_CELL = re.compile(r'^(?:[-—–]+|\.{2,}|…+|N/?A)$', re.I)
IDENTITY = re.compile(r'(名称|企业|公司|电厂|机组|机构|地区|省份|资源|能源品种|燃料类型|项目|对象|主体|地区|plant|company|region|entity|name|equipment)', re.I)
MATRIX_AXIS = re.compile(r'^(?:行业(?:类型|类别)?|(?:试点)?地区|企业名称|省份|能源品种|燃料类型|项目名称|industry|region)$', re.I)
METRIC_LABEL = re.compile(r'(?:量|额|数|数量|容量|率|比例|占比|价格|规模|因子|强度)(?:\s*\([^()]*\))?$')
DATE_CELL = re.compile(r'^(?:19|20)\d{2}(?:(?:\s*年(?:\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*[日号])?|度|[年岁]?(?:初|底|末))?)|[-/]\d{1,2}(?:[-/]\d{1,2})?)$')
VARIABLE = r'(?:[A-Za-zΑ-Ωα-ω][\w]*|[\u4e00-\u9fff]{2,20})'
LATEX_FRAC = re.compile(r'\\(?:d?frac)\{([^{}]+)\}\{([^{}]+)\}')
LATEX_ARRAY = re.compile(r'\\begin\{array\}\{[clr]\}\s*(.*?)\s*\\end\{array\}', re.S)
SUBSCRIPT = re.compile(r'(?<!\\sum)(?<!∑)_\{([\w, \t−-]+)\}')
NAMED_SUPERSCRIPT = r'\^\{\s*\\?(?P<superscript>[A-Za-z][A-Za-z0-9]{1,11})\s*\}'
SYMBOLIC_SUPERSCRIPT = re.compile(r'(?P<base>[A-Za-zΑ-Ωα-ω]\w*(?:_\{[\w, \t−-]+\})?)\s*' + NAMED_SUPERSCRIPT)
LATEX_SQRT = re.compile(r'\\sqrt\{([^{}]+)\}')
MONOTONIC_FUNCS = {'ln': ('ln', r'\ln'), 'log': ('log', r'\log'), 'exp': ('exp', r'\exp'), 'sqrt': ('√', r'\sqrt')}
SUM_INDEX = r'[A-Za-zΑ-Ωα-ω]\w*'
SUM_TOKEN = rf'(?:\\sum|∑)_\{{({SUM_INDEX})\}}\s*'
SUM_NAME = re.compile(rf'Σ_{SUM_INDEX}')
SUM_BOUND = re.compile(rf'(?:\\sum|∑)_\{{\s*(?P<index>{SUM_INDEX})\s*(?P<op>=|∈|\\in\b)\s*'
                       r'(?P<lower>(?:[^{}]|\{[^{}]*\})+)\}(?:\s*\^\{(?P<upper>(?:[^{}]|\{[^{}]*\})+)\})?')
OCR_LETTERS = re.compile(r'\b[A-Z](?:[ \t]+[A-Z])+(?=_\{)')
GREEK_COMMANDS = {'alpha': 'α', 'beta': 'β', 'eta': 'η', 'gamma': 'γ', 'delta': 'δ',
                  'rho': 'ρ', 'sigma': 'σ', 'lambda': 'λ', 'mu': 'μ', 'theta': 'θ', 'Omega': 'Ω', 'omega': 'ω', 'tau': 'τ'}
LATEX_GREEK = str.maketrans({symbol: '\\' + name + ' ' for name, symbol in GREEK_COMMANDS.items()})
LATEX_RELATIONS = {'<=': r'\le', '>=': r'\ge', '!=': r'\ne', '∈': r'\in'}
OPERATOR = re.compile(r'(<=|>=|!=|=|<|>|∈)')
FORMULA_OPERATORS = {ast.Add: '+', ast.Sub: '−', ast.Mult: '×', ast.Div: '÷', ast.Pow: '^'}
QUANTIFIED_DOMAIN = r'(?P<quantifier>[∀∃])\s*(?P<index>[^\W\d_]\w*)\s*∈\s*(?P<domain>[^\W\d_]\w*)'
QUANTIFIED_PREFIX = re.compile(rf'^{QUANTIFIED_DOMAIN}\s*[:,：，]\s*(?P<body>.+)$')
QUANTIFIED_SUFFIX = re.compile(rf'^(?P<body>.+?)(?:[,，]\s*|\s+){QUANTIFIED_DOMAIN}$')
ORGANIZATION = re.compile(r'名称|企业|公司|集团|电厂|发电厂区|电网|机组|机构|部门|地区|省份|\b(?:plant|company|region|entity|name|equipment)\b', re.I)
POWER_FIELD = re.compile(r'用电|发电量|发电电量|供电|输电|耗电|电量|电功率|装机容量|负荷|电力交易|\b(?:generation|electricity|power)\b', re.I)
CARBON_FIELD = re.compile(r'碳排放|碳氧化率|二氧化碳|CO2|温室气体|(?:OM|BM)排放因子', re.I)
ENERGY_FIELD = re.compile(r'燃料|燃煤|煤耗|能耗|能源消耗|热值|供热|\bfuel\b', re.I)
ORGANIZATION_VALUE = re.compile(r'(?:电网|电厂|发电厂|发电公司|公司|集团|部门|管理局)$')
TABLE_REFERENCE = re.compile(r'^(?:(?:该|上述|本)(?P<kind>企业|公司|厂|电厂|电网|部门|机构)|其)$')
INCOMPLETE_ENTITY = re.compile(r'^(?:的|了|等|及|和|与|或|该|此|上文|下文)$')
INDEXED_SYMBOL = r'[A-Za-zΑ-Ωα-ω]\w*_\{[\w, \t−-]+\}'
SYMBOL = rf'(?:{INDEXED_SYMBOL}|[A-Za-zΑ-Ωα-ω]\w*)(?:\^\{{\s*\\?[A-Za-z][A-Za-z0-9]{{1,11}}\s*\}})?'
DEFINITION_VERB = r'(?:表示|代表|是指|是|为|means\b|denotes\b|is\b|[:：]|[—–－]{1,3})'
DEFINITION_START = r'(?:^|[，,；;。\n]|其中[：:]?|式中[：:，,]?|\bwhere\s+)'
INDEXED_DEFINITION = re.compile(
    rf'{DEFINITION_START}[ \t]*(?P<symbol>{INDEXED_SYMBOL})[ \t]*(?:{DEFINITION_VERB}|(?=第))[ \t]*'
    rf'(?P<name>[^；;。\n]+?)(?=[，,][ \t]*{SYMBOL}[ \t]*{DEFINITION_VERB}|[；;。\n]|$)', re.I)
DEFINITION_TEMPLATES = (
    re.compile(rf'{DEFINITION_START}\s*(?P<symbol>{SYMBOL})\s*{DEFINITION_VERB}\s*(?P<name>[^，,；;。\n]+)', re.I),
    re.compile(rf'(?:^|[，,；;。\n]|其中[：:]?|式中[：:]?)\s*(?!把|将)(?P<name>[\u4e00-\u9fff][^=，,；;。\n]{{1,84}}?)\s*(?:用|(?<!简)记作|(?<!简)记为)\s*(?P<symbol>{SYMBOL})(?:\s*表示)?(?=[，,；;。\n]|$)'),
)
FORMULA_BLOCK = re.compile(r'\\begin\{(cases|aligned|gathered)\}(.*?)\\end\{\1\}', re.S)
BRACED_FORMULA_BLOCK = re.compile(r'\\left\s*\\\{\s*\\begin\{(aligned|array|gathered)\}'
                                  r'(?:\{[clr]+\})?(.*?)\\end\{\1\}\s*\\right\s*(?:\.|\\\})', re.S)
REVERSE_ORDER = {'>': '<', '<': '>', '>=': '<=', '<=': '>=', '!=': '!=', '=': '=', '∈': '∋'}
COLUMN_ENTITY_TYPES = {'企业/部门', '电力指标', '碳排放指标', '能源使用情况'}
MODEL_RELATIONS = {'属性', '使用', '消耗', '产生', '无关系'}
DEFINITION_CUE = re.compile(r'表示|代表|指|意为|定义为|记|对应|含义|全称|是|为|[—–]|\b(?:means|denotes)\b', re.I)
HEADER_PERIOD = re.compile(r'\s+((?:19|20)\d{2}年|\d+年加权平均值\*?)$')
HEADER_PERIOD_PREFIX = re.compile(r'^截至\s*((?:19|20)\d{2}\s*年\s*(?:底|末|\d{1,2}\s*月))\s*')
HEADER_GROUP = {'覆盖范围', '交易情况', '基本情况', '统计情况'}
MISPLACED_CO2 = re.compile(r'((?:kg|g|t)CO)\s*(/[^()]+\))\s+2$', re.I)


@dataclass(frozen=True)
class TableColumn:
    name: str
    unit: str
    entity_type: str
    period: str = ''


@dataclass(frozen=True)
class ProseRelation:
    subject: str
    verb: str
    target: str
    recipient: str = ''
    inferred: bool = False


@dataclass(frozen=True)
class FormulaTree:
    parts: tuple[str, ...]
    expressions: tuple[ast.AST, ...]
    operators: tuple[str, ...]
    quantified_domain: tuple[str, str, str] | None = None

    @property
    def assignment(self):
        if self.operators != ('=',):
            return None
        left, right = self.expressions
        if isinstance(left, ast.Name) and left.id not in _variables(right):
            return left, right, self.parts[1]
        if isinstance(right, ast.Name) and right.id not in _variables(left):
            return right, left, self.parts[0]
        return None

    @property
    def structure(self):
        if self.assignment:
            return '计算等式'
        if len(self.operators) > 1:
            return '链式约束'
        if self.patent_type == 2:
            return '单变量边界约束'
        return '双表达式约束'

    @property
    def patent_type(self):
        if len(self.operators) > 1:
            return 4
        if all(isinstance(node, (ast.BinOp, ast.Call)) or isinstance(node, ast.UnaryOp) and
               not isinstance(node.operand, ast.Constant) for node in self.expressions):
            return 3
        return 1 if self.operators[0] == '=' else 2

    @property
    def virtual_root(self):
        return self.patent_type in {3, 4}


def clean(value):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', value or '')).strip(' \t\r\n：:；;。')


def canonical(value):
    value = clean(value)
    # Normalize spaces inserted between Han characters by PDF glyph layout.
    value = re.sub(r'(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])', '', value)
    return ALIASES.get(value.casefold(), value)


def triple(subject, predicate, object_, kind, page, evidence, **metadata):
    subject = canonical(subject)
    object_ = clean(object_) if metadata.get('value') else canonical(object_)
    if not subject or not predicate or not object_ or subject == object_:
        return None
    return {
        'subject': subject, 'predicate': clean(predicate), 'object': object_, 'kind': kind,
        'evidence': {'page': page, 'text': evidence[:600], **metadata},
    }


def _table_text_context(pages, table_triples):
    entities = {}
    for item in table_triples:
        evidence = item['evidence']
        if evidence.get('subject_type') != '企业/部门' or not evidence.get('row'):
            continue
        refs = entities.setdefault(item['subject'], {})
        refs.setdefault(evidence['page'], {'page': evidence['page'], 'table': evidence['table'], 'row': evidence['row']})
    aliases = {}
    if entities:
        names = '|'.join(map(re.escape, sorted(entities, key=len, reverse=True)))
        pattern = re.compile(rf'(?P<name>{names})\s*[，,（(]?\s*(?:以下简称|简称|又称)\s*(?P<aliases>[^。；;\n，,）)]+)')
        for page in pages:
            for match in pattern.finditer(page.text):
                for candidate in re.split(r'、|或者|或', match['aliases']):
                    alias = clean(candidate.strip('“”"「」 '))
                    if 2 <= len(alias) <= 24 and alias not in entities:
                        aliases.setdefault(alias, set()).add(match['name'])
    return entities, {alias: next(iter(names)) for alias, names in aliases.items() if len(names) == 1}


SHARED_ENTITY_SUFFIXES = ('区域电网', '电网', '热电厂', '发电厂', '电厂', '电站', '发电公司', '供电公司', '机组')
SHARED_LIST_SEPARATOR = r'(?:、|以及|和|及|与)'
SHARED_LIST_START = r'(?:^|[，,。；;：:（(]|划分为|分别为|包括|涵盖|涉及|其中|例如|针对|覆盖|上述|目前|对|为|由)'


def _table_mention_patterns(names):
    direct = [rf'(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])' if name.isascii() else re.escape(name)
              for name in sorted(names, key=lambda name: (-len(name), name))]
    shared = []
    for suffix in SHARED_ENTITY_SUFFIXES:
        short = {name[:-len(suffix)]: name for name in set(names.values())
                 if name.endswith(suffix) and len(name) >= len(suffix) + 2}
        if len(short) < 2:
            continue
        alternatives = sorted(short, key=lambda name: (-len(name), name))
        compact = '|'.join(map(re.escape, alternatives))
        full = '|'.join(re.escape(short[name]) for name in alternatives)
        item = rf'(?:{full}|{compact})'
        pattern = re.compile(rf'{SHARED_LIST_START}\s*(?P<list>(?:{item}\s*{SHARED_LIST_SEPARATOR}\s*)+(?:{full}))')
        parts = re.compile(item)
        shared.append((pattern, parts, short))
    return re.compile('|'.join(direct)) if direct else None, shared


def _table_mentions(text, names, patterns):
    direct, shared = patterns
    found = {}
    for pattern, parts, short in shared:
        for group in pattern.finditer(text):
            start, end = group.span('list')
            for part in parts.finditer(group['list']):
                entity = short.get(part[0], part[0])
                found.setdefault((start + part.start(), start + part.end(), entity),
                                 (part[0], start, end, part[0] != entity))
    if direct:
        for match in direct.finditer(text):
            found.setdefault((match.start(), match.end(), names[match[0]]),
                             (match[0], match.start(), match.end(), False))
    for (_, _, entity), (surface, start, end, shared_suffix) in sorted(found.items()):
        yield entity, surface, start, end, shared_suffix


def link_table_prose(pages, triples, analysis):
    """Attach same-document mentions of table entities, without inferring new relations."""
    _, aliases = _table_text_context(pages, triples)
    entity_tables = {}
    for item in triples:
        source = item['evidence']
        key = f"{source['page']}:{source['table']}"
        if len(item['subject']) >= 2 and source.get('row') and key in analysis:
            entity_tables.setdefault(item['subject'], set()).add(key)
    if not entity_tables:
        return
    mentions = {name: name for name in entity_tables}
    mentions.update({alias: name for alias, name in aliases.items() if name in entity_tables and alias not in mentions})
    patterns = _table_mention_patterns(mentions)
    seen = set()
    for page in pages:
        for sentence in re.split(r'\n|(?<=[。！？!?])', page.text):
            sentence = clean(sentence)
            for entity, mention, start, end, suffix in _table_mentions(sentence, mentions, patterns):
                for key in entity_tables[entity]:
                    identity = key, entity, page.number
                    if identity in seen:
                        continue
                    seen.add(identity)
                    excerpt = sentence if len(sentence) <= 420 else sentence[max(0, start - 60):end + 100]
                    analysis[key].setdefault('text_links', []).append(
                        {'entity': entity, 'mention': mention, 'page': page.number, 'text': excerpt,
                         **({'shared_suffix': True} if suffix else {})})


def _outside_markup(text):
    """Mask book titles, parentheses and quotations while preserving character offsets."""
    visible = list(text)
    closers = []
    for offset, char in enumerate(text):
        if closers and char == closers[-1]:
            closers.pop()
            visible[offset] = ' '
        elif char in PROSE_MARKUP:
            closers.append(PROSE_MARKUP[char])
            visible[offset] = ' '
        elif closers:
            visible[offset] = ' '
    return ''.join(visible)


def _split_prose(text, delimiter):
    start = 0
    for match in delimiter.finditer(_outside_markup(text)):
        yield text[start:match.start()]
        start = match.end()
    yield text[start:]


def _prose_relation(clause, previous):
    visible = _outside_markup(clause)
    if re.search(r'[》〉)\]]', visible) or VARIABLE_DEFINITION.match(clause.strip()):
        return None
    for match in PROSE_VERB.finditer(visible):
        start, end = match.span()
        prefix, verb, target = clause[:start].strip(), match[0], clause[end:].strip()
        if not target:
            continue
        if verb.isascii() and re.search(r'[A-Za-z0-9_]', clause[start - 1:start] + clause[end:end + 1]):
            continue
        lexical_tail = LEXICAL_TAILS.get(verb)
        if (target.startswith(('的', '、', '或')) or (verb in NOMINAL_VERBS and NOUN_SUFFIX.match(target))
                or (lexical_tail and lexical_tail.match(target))
                or (verb == '产生' and prefix.endswith('生') and target.startswith('活'))):
            continue
        subject = CITATION_INTRO.sub('', prefix)
        subject = re.sub(r'^(?:由于|鉴于)\s*', '', subject)
        subject = REPORT_INTRO.sub('', LEADING_ADVERB.sub('', subject))
        subject = DOCUMENT_REFERENT.sub('', subject)
        if verb in {'分为', '划分为'}:
            if BARE_GROUP_COUNT.fullmatch(target):
                continue
            target = QUANTIFIED_LIST.sub('', target)
        if verb in {'分为', '划分为', '用于'} and (disposal := DISPOSAL.search(_outside_markup(subject))):
            subject = subject[disposal.start('entity'):]
        if verb == '用于' and subject.endswith('除') and target.endswith('外'):
            subject, target = subject[:-1], target[:-1]
        recipient = ''
        if RELATIONS[verb.casefold()] == '供给' and (address := RECIPIENT.search(subject)):
            actor = TRAILING_ADVERB.sub('', subject[:address.start()].strip())
            if NEGATION.search(actor):
                return None
            if not actor or RECIPIENT_ACTOR.search(actor):
                recipient = address['receiver']
                subject = actor
        subject = TRAILING_ADVERB.sub('', subject).strip()
        if NEGATION.search(subject):
            return None
        inferred = False
        if not subject or re.fullmatch(rf'(?:{SUBJECTLESS_ADVERB})+', subject):
            if previous is None:
                return None
            if CARRY_OBJECT.match(prefix) and previous.verb in CAUSAL_VERBS and verb in CAUSAL_VERBS:
                subject = previous.target
                inferred = True
            else:
                subject = previous.subject
        if RELATIONS[verb.casefold()] == '来源于':
            subject = DATA_PURPOSE.sub('', subject)
            if _cell_number(target) is not None:
                continue
        if verb in {'采用', '使用'} and (purpose := PURPOSE_CUE.search(_outside_markup(target))):
            target = target[:purpose.start()]
        subject = canonical(re.sub(r'(?:在|于)[^在于]{2,24}(?:中|时|期间)$', '', subject))
        if (subject and not INCOMPLETE_ENTITY.fullmatch(subject)
                and not NON_ENTITY_SUBJECT.fullmatch(subject) and not CLAUSE_FRAGMENT.search(_outside_markup(subject).strip())
                and not re.match(r'^(?:和|以及|或者|及其)', target)
                and len(subject) <= 80 and len(target) <= 220):
            return ProseRelation(subject, verb, target, recipient, inferred)
    return None


def text_relations(pages, table_triples=(), *, progress=False):
    if progress and pages:
        yield ExtractionProgress('抽取正文关系', 0, len(pages), '页')
    table_entities, alias_targets = _table_text_context(pages, table_triples)
    mentioned_names = {**{name: name for name in table_entities}, **alias_targets}
    mention_pattern = re.compile('|'.join(map(re.escape, sorted(mentioned_names, key=len, reverse=True)))) if mentioned_names else None
    for completed, page in enumerate(pages, 1):
        previous_mentions = set()
        sentences = (sentence for line in page.text.splitlines()
                     if not (SUBSECTION_HEADING.match(line) and not SENTENCE_BREAK.search(line))
                     for sentence in _split_prose(line, SENTENCE_BREAK))
        for raw in sentences:
            sentence = canonical(raw)
            if not sentence:
                continue
            current_mentions = {mentioned_names[match[0]] for match in mention_pattern.finditer(sentence)} if mention_pattern else set()
            nearby = current_mentions or previous_mentions
            previous_mentions = current_mentions
            if not 4 <= len(sentence) <= 600 or re.search(r'[=≤≥<>]|^(其中|式中|式内|where\b)', sentence, re.I):
                continue
            sentence = re.sub(r'^\s*(?:[（(]?\d+[）).、]|[-•])\s*', '', sentence)
            pair = re.fullmatch(r'(.{2,40})与(.{2,40})(?:呈|成|具有)(正|负)相关(?:关系)?', sentence)
            if pair:
                left, right, sign = pair.groups()
                yield triple(left, sign + '相关', right, 'text', page.number, raw)
                continue
            previous_relation = None
            for clause in _split_prose(sentence, CLAUSE_BREAK):
                if not clause.strip():
                    continue
                relation = _prose_relation(clause, previous_relation)
                previous_relation = relation
                if not relation:
                    if context_actor := ACTOR_BEFORE_ACTION.fullmatch(clause.strip()):
                        previous_relation = ProseRelation(context_actor['actor'], '', '')
                    continue
                source_name = alias_targets.get(relation.subject, relation.subject)
                reference = TABLE_REFERENCE.fullmatch(relation.subject)
                if reference and len(nearby) == 1:
                    candidate = next(iter(nearby))
                    kind = reference['kind']
                    if kind not in {'厂', '电厂', '电网'} or kind in candidate:
                        source_name = candidate
                predicate = RELATIONS[relation.verb.casefold()]
                if predicate == '来源于' and SOURCE_TITLE.match(relation.target):
                    # Enumeration of citations does not establish pairwise mappings.
                    targets = SOURCE_TITLE.findall(relation.target)
                elif predicate in {'包括', '供给'}:
                    targets = _split_prose(LIST_TAIL.sub('', relation.target), ENTITY_LIST)
                else:
                    targets = [relation.target]
                for item in targets:
                    name = canonical(item.strip(' .'))
                    if INCOMPLETE_ENTITY.fullmatch(name) or INCOMPLETE_ENTITY.fullmatch(source_name):
                        continue
                    target_name = alias_targets.get(name, name) if predicate != '别名' else name
                    metadata = {}
                    if relation.recipient:
                        metadata['recipient'] = relation.recipient
                    if relation.inferred:
                        metadata['inferred'] = True
                    context = []
                    for role, entity in (('subject', source_name), ('object', target_name)):
                        if entity in table_entities:
                            refs = table_entities[entity]
                            nearest = min(refs, key=lambda number: (abs(number - page.number), number))
                            context.append({'role': role, 'entity': entity, **refs[nearest]})
                    if context:
                        metadata['table_context'] = context
                    yield triple(source_name, predicate, target_name, 'text', page.number, raw, **metadata)
        if progress:
            yield ExtractionProgress('抽取正文关系', completed, len(pages), '页')


def _cell_number(value):
    match = NUMERIC.fullmatch(value)
    if not match:
        return None
    number = float(match[1].replace(',', ''))
    return number if math.isfinite(number) else None


def _column_type(name, unit, values):
    if CONTEXT.fullmatch(name):
        return '限定条件'
    if re.fullmatch(r'(?:覆盖|涉及|所属)(?:省市|省份|行政区划)|行政区划', name):
        return '行政区划'
    if CARBON_FIELD.search(name):
        return '碳排放指标'
    if ENERGY_FIELD.search(name):
        return '能源使用情况'
    if POWER_FIELD.search(name):
        return '电力指标'
    typical_names = [value for value in values if value and not EMPTY_CELL.fullmatch(value)]
    if (ORGANIZATION.fullmatch(name) and name != '名称') or (
            typical_names and 2 * sum(bool(ORGANIZATION_VALUE.search(value)) for value in typical_names) > len(typical_names)):
        return '企业/部门'
    units = [clean(unit)] if unit else [match[2] for value in values if (match := NUMERIC.fullmatch(value)) and match[2]]
    observed_units = {value.lower().replace(' ', '') for value in units}
    if observed_units and all('co2' in value for value in observed_units):
        return '碳排放指标'
    if observed_units and observed_units <= {'kwh', 'mwh', 'gwh', 'kw', 'mw', 'gw', '千瓦时', '兆瓦时', '度'}:
        return '电力指标'
    return ''


def _header(row, values):
    columns = []
    for index, value in enumerate(row):
        value = MISPLACED_CO2.sub(r'\g<1>2\2', value)
        prefix_period = HEADER_PERIOD_PREFIX.match(value)
        period_match = HEADER_PERIOD.search(value)
        period = period_match[1].rstrip('*') if period_match else ''
        if period_match:
            value = value[:period_match.start()]
        if prefix_period:
            period = re.sub(r'\s+', '', prefix_period[1])
            value = value[prefix_period.end():]
        unit_match = UNIT.search(value)
        label = clean(value[:unit_match.start()]) if unit_match else value
        name = canonical(label)
        unit = clean(unit_match[1]).replace(' /', '/') if unit_match else ''
        column_values = [sample[index] for sample in values if index < len(sample)]
        columns.append(TableColumn(name, unit, _column_type(name, unit, column_values), period))
    return columns


def _table_entity(value):
    return (bool(re.search(r'[A-Za-z\u4e00-\u9fff]', value))
            and _cell_number(value) is None and not DATE_CELL.fullmatch(value)
            and not EMPTY_CELL.fullmatch(value))


def _transpose_metric_rows(rows):
    axis, *entities = rows[0]
    if not MATRIX_AXIS.fullmatch(axis) or len(rows) < 3 or len(entities) < 2:
        return None
    if not all(_table_entity(cell) for cell in entities) or len(set(entities)) != len(entities):
        return None
    for row in rows[1:]:
        if len(row) != len(entities) + 1 or not (UNIT.search(row[0]) or METRIC_LABEL.search(row[0])):
            return None
        values = [cell for cell in row[1:] if cell and not EMPTY_CELL.fullmatch(cell)]
        if not values or not all(_cell_number(cell) is not None for cell in values):
            return None
    return [list(column) for column in zip(*rows)]


def _table_subject(columns, rows):
    scores = {}
    for index, column in enumerate(columns):
        name = column.name
        values = [row[index] for row in rows if row[index] and not EMPTY_CELL.fullmatch(row[index])]
        entity_fraction = sum(_table_entity(value) for value in values) / max(1, len(values))
        if (entity_fraction >= .5 and _table_entity(name) and not SEQUENCE_HEADER.fullmatch(name)
                and column.entity_type != '限定条件' and not column.unit and not column.period):
            scores[index] = (4 * bool(IDENTITY.search(name) or MATRIX_AXIS.fullmatch(name))
                             + 2 * (column.entity_type == '企业/部门') + entity_fraction - index / 100)
    return max(scores, key=scores.__getitem__, default=None)


def _column_correlations(columns, rows, page, table_index):
    for i, column in enumerate(columns):
        if column.entity_type not in {'电力指标', '能源使用情况'}:
            continue
        for j, peer in enumerate(columns):
            if peer.entity_type != '碳排放指标':
                continue
            def measured(cell, declared_unit):
                match = NUMERIC.fullmatch(cell)
                if match and match[2] and clean(match[2]).casefold() != declared_unit.casefold():
                    return None
                return _cell_number(cell)
            pairs = [(measured(row[i], column.unit), measured(row[j], peer.unit))
                     for row in rows if len(row) > max(i, j)]
            pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
            if len(pairs) < 6:
                continue
            x, y = zip(*pairs)
            if len(set(x)) < 3 or len(set(y)) < 3:
                continue
            r = statistics.correlation(x, y)
            if abs(r) >= 0.85:
                yield triple(column.name, '观测正相关' if r > 0 else '观测负相关', peer.name, 'table', page,
                             f'第 {table_index} 张表，同一行配对的样本数 {len(pairs)}，Pearson r={r:.3f}',
                             table=table_index, samples=len(pairs), correlation=round(r, 4),
                             subject_type=column.entity_type, object_type=peer.entity_type)


def _apply_table_model(model, columns, rows):
    if model is None or len(columns) > 40:
        return columns, {}, {}
    profiles = []
    for index, column in enumerate(columns):
        cells = [row[index] for row in rows if row[index] and not EMPTY_CELL.fullmatch(row[index])]
        measurements = [match for value in cells if (match := NUMERIC.fullmatch(value))]
        units = {clean(match[2]) for match in measurements if match[2]}
        numeric = len(measurements) > len(cells) / 2
        aligned = []
        if numeric:
            declared = clean(column.unit).casefold() or (next(iter(units)).casefold() if len(units) == 1 else '')
            for row in rows:
                match = NUMERIC.fullmatch(row[index])
                compatible = bool(match and (not match[2] or clean(match[2]).casefold() == declared))
                aligned.append(_cell_number(row[index]) if compatible else None)
        profiles.append({'name': column.name, 'unit': column.unit, 'rule_type': column.entity_type,
                         'values': cells,
                         'numeric': numeric, 'aligned_values': aligned,
                         'observed_unit': next(iter(units)) if len(units) == 1 else ''})
    prediction = model.table(profiles)
    types = prediction.get('types', [])
    applied = {}
    for index, candidate in enumerate(types[:len(columns)]):
        column = columns[index]
        entity_type, score = candidate.get('type'), candidate.get('score', 0)
        if (entity_type in COLUMN_ENTITY_TYPES and score >= 0.55 and candidate.get('margin', 0) >= 0.035
                and column.entity_type not in {'限定条件', '行政区划'}
                and (prediction.get('all_pairs') or column.entity_type in {'', entity_type})):
            columns[index] = replace(column, entity_type=entity_type)
            applied[index] = {'type': entity_type, 'score': score}
            if 'cluster' in candidate:
                applied[index]['cluster'] = candidate['cluster']
    if prediction.get('type_model') and types:
        model.record(prediction['type_model'], len(types))
    elif applied:
        model.record(prediction.get('encoder', '列编码器'), len(applied))
    return columns, applied, prediction


def _table_analysis(page, table, headings, columns, rows, header_rows, transposed, roles, model_types, prediction=None):
    analysis = {'page': page, 'table': table, 'rows': len(rows), 'header_rows': header_rows,
            'transposed': bool(transposed), 'columns': [
                {'heading': heading, 'name': column.name, 'type': column.entity_type, 'unit': column.unit,
                 'role': roles.get(index, '限定条件' if column.entity_type == '限定条件' else '属性'),
                 'method': '模型增强' if index in model_types else '表头与列值' if column.entity_type else '表头'}
                for index, (heading, column) in enumerate(zip(headings, columns))]}
    if prediction and prediction.get('method'):
        analysis['column_model'] = {key: prediction[key] for key in ('method', 'clusters', 'initial_clusters')}
        for detail, result in zip(analysis['columns'], prediction['types']):
            detail.update(column_kind=result['column_kind'], cluster=result['cluster'], cluster_type=result['type'])
    return analysis


def _additional_table_pairs(columns, values, prediction, subject, page, table, start, physical_rows,
                            transposed, continued):
    if not prediction.get('all_pairs'):
        return
    schema = {
        '属性': {('企业/部门', '电力指标'), ('企业/部门', '碳排放指标')},
        '使用': {('企业/部门', '能源使用情况')},
        '消耗': {('企业/部门', '能源使用情况'), ('电力指标', '能源使用情况')},
        '产生': {('能源使用情况', '碳排放指标'), ('电力指标', '碳排放指标')},
    }
    measures = {'电力指标', '碳排放指标', '能源使用情况'}
    for address, pair in prediction.get('relations', {}).items():
        left, right = map(int, address.split(':'))
        label = pair['label']
        first, second = columns[left], columns[right]
        kinds = first.entity_type, second.entity_type
        metadata = {**pair, 'model': prediction.get('relation_model')}
        statistic = pair.get('numeric_evidence')
        if label in {'观测正相关', '观测负相关'} and pair['score'] >= .70 and statistic and set(kinds) <= measures:
            yield triple(first.name, label, second.name, 'table', page,
                         f"同一行有效配对 {statistic['samples']} 组，Pearson r={statistic['pearson']:.3f}，"
                         f"Spearman ρ={statistic['spearman']:.3f}，一阶差分 r={statistic['changes']:.3f}",
                         table=table, samples=statistic['samples'], correlation=statistic['pearson'],
                         subject_type=kinds[0], object_type=kinds[1], pair_model=metadata)
            continue
        correlated = label in {'正相关', '负相关'}
        if (pair['score'] < .65 or left == subject and not correlated
                or not (set(kinds) <= measures if correlated else kinds in schema.get(label, ()))):
            continue
        for line, row in enumerate(values, start + 1):
            head, tail = row[left], row[right]
            if any(not cell or EMPTY_CELL.fullmatch(cell) for cell in (head, tail)):
                continue
            head_measure = NUMERIC.fullmatch(head)
            tail_measure = NUMERIC.fullmatch(tail)
            head_unit = (clean(head_measure[2]) if head_measure and head_measure[2] else first.unit)
            tail_unit = (clean(tail_measure[2]) if tail_measure and tail_measure[2] else second.unit)
            head = ' '.join(filter(None, (first.name, head_measure[1], head_unit))) if head_measure else head
            tail = ' '.join(filter(None, (second.name, tail_measure[1], tail_unit))) if tail_measure else tail
            scope = {column.name: row[i] for i, column in enumerate(columns)
                     if column.entity_type == '限定条件' and row[i]}
            row_number = physical_rows[right] if transposed else physical_rows[line - 1] - continued
            yield triple(head, label, tail, 'table', page, ' | '.join(row), table=table, row=row_number,
                         column=second.name, scope=scope, subject_type=kinds[0], object_type=kinds[1],
                         pair_model=metadata)


def table_relations(pages, model=None, *, analysis=None, progress=False):
    total = sum(len(page.tables) for page in pages) if progress else 0
    if progress and total:
        yield ExtractionProgress('抽取表格关系', 0, total, '张')
    completed = 0
    for page in pages:
        for table_index, table in enumerate(page.tables, 1):
            yield from _table_triples(page, table_index, table, model, analysis)
            if progress:
                completed += 1
                yield ExtractionProgress('抽取表格关系', completed, total, '张')


def _table_triples(page, table_index, table, model, analysis):
    rows = [[clean(CIRCLED_FOOTNOTE.sub('', cell or '')) for cell in row] for row in table]
    physical_rows = [number for number, row in enumerate(rows, 1) if any(row)]
    rows = [rows[number - 1] for number in physical_rows]
    if len(rows) < 2 or len(rows[0]) < 2 or not _table_entity(rows[0][0]):
        return
    transposed = _transpose_metric_rows(rows)
    if transposed:
        rows = transposed
    headings = rows[0]
    start = 1
    if len(headings) == len(rows[1]) and len(rows) > 2 and any(not cell for cell in headings):
        second = rows[1]
        if sum(bool(cell) and _cell_number(cell) is None for cell in second) >= 2 and any(
                _cell_number(cell) is not None for cell in rows[2]):
            parent = ''
            assembled = []
            for top, detail in zip(headings, second):
                parent = top or parent
                if not detail or top == detail:
                    assembled.append(top)
                elif parent in HEADER_GROUP:
                    assembled.append(detail)
                else:
                    assembled.append((parent + ' ' + detail).strip())
            headings, start = assembled, 2
    columns = _header(headings, rows[start:])
    width = len(columns)
    values = [row[:width] + [''] * max(0, width - len(row)) for row in rows[start:]]
    keys = [column.name.casefold() for column in columns]
    spo = []
    for variants in ({'主体', '头实体', '主语', 'subject'}, {'关系', '关系类型', '谓词', 'predicate', 'relation'},
                     {'客体', '尾实体', '宾语', 'object'}):
        spo.append(next((i for i, key in enumerate(keys) if key in variants), None))
    if all(index is not None for index in spo):
        if analysis is not None:
            roles = dict(zip(spo, ('主体', '关系', '客体')))
            analysis[f'{page.number}:{table_index}'] = _table_analysis(
                page.number, table_index, headings, columns, values, start, transposed, roles, {})
        for number, row in enumerate(values, start + 1):
            left, relation, right = (row[index] for index in spo)
            if any(EMPTY_CELL.fullmatch(cell) for cell in (left, relation, right)):
                continue
            yield triple(left, RELATIONS.get(relation.casefold(), relation), right, 'table', page.number, ' | '.join(row),
                         table=table_index, row=physical_rows[number - 1])
        return
    subject_column = _table_subject(columns, values)
    columns, model_types, prediction = _apply_table_model(model, columns, values)
    yield from _additional_table_pairs(columns, values, prediction, subject_column, page.number,
                                       table_index, start, physical_rows, transposed,
                                       bool(table_index == 1 and page.continuation_header_page))
    model_relations = prediction.get('relations', {})
    if analysis is not None:
        analysis[f'{page.number}:{table_index}'] = _table_analysis(
            page.number, table_index, headings, columns, values, start, transposed,
            {subject_column: '主体'} if subject_column is not None else {}, model_types, prediction)
    if subject_column is None:
        return
    relation_models, rejected_columns = {}, set()
    if subject_column is not None and columns[subject_column].entity_type == '企业/部门':
        for index, column in enumerate(columns):
            candidate = model_relations.get(f'{subject_column}:{index}', {})
            label = candidate.get('label')
            if (prediction.get('method') and label == '无关系' and candidate.get('score', 0) >= .85
                    and not column.entity_type and re.search(r'备注|编号|联系电话|联系方式|序号', column.name)):
                rejected_columns.add(index)
            if (index != subject_column and (column.entity_type in COLUMN_ENTITY_TYPES or label == '产生')
                    and label in MODEL_RELATIONS - {'无关系'} and candidate.get('score', 0) >= 0.65):
                relation_models[index] = {**candidate, **({'model': prediction['relation_model']}
                                          if prediction.get('relation_model') else {})}
        if relation_models:
            model.record(prediction.get('relation_model', '电碳列对分类器'), len(relation_models))
    unit_column = next((idx for idx, col in enumerate(columns) if UNIT_HEADER.fullmatch(col.name)), None)
    for number, row in enumerate(values, start + 1):
        scope = {column.name: row[i] for i, column in enumerate(columns)
                 if column.entity_type == '限定条件' and row[i]}
        row_unit = clean(row[unit_column]) if unit_column is not None and row[unit_column] else ''
        subject = row[subject_column]
        if not _table_entity(subject):
            continue
        subject_type = columns[subject_column].entity_type
        for i, column in enumerate(columns):
            name = column.name
            cell = row[i]
            if (i == subject_column or i == unit_column or i in rejected_columns or not cell or EMPTY_CELL.fullmatch(cell) or not _table_entity(name)
                    or CONTEXT.fullmatch(name) or SEQUENCE_HEADER.fullmatch(name)):
                continue
            measurement = NUMERIC.fullmatch(cell)
            value_unit = clean(measurement[2]) if measurement and measurement[2] else (column.unit or row_unit)
            value = measurement[1] if measurement else cell
            relation = {'主要燃料': '使用', '燃料': '使用', '产品': '产生', '主要产品': '产生'}.get(name, name)
            column_model = {role: model_types[index] for role, index in (('subject', subject_column), ('object', i))
                            if index in model_types}
            pair_model = relation_models.get(i) if subject_type else None
            if relation == name and pair_model and pair_model['label'] in {'使用', '消耗', '产生'}:
                if column.entity_type == '能源使用情况' or (pair_model['label'] == '产生' and not measurement):
                    relation = pair_model['label']
            metadata = {}
            if column_model:
                metadata['column_model'] = column_model
            if pair_model:
                metadata['pair_model'] = pair_model
            if table_index == 1 and page.continuation_header_page:
                metadata['header_page'] = page.continuation_header_page
            if transposed:
                metadata['source_column'] = number
            row_number = physical_rows[i] if transposed else physical_rows[number - 1] - bool(
                table_index == 1 and page.continuation_header_page)
            measurement_scope = {**scope, '统计期间': column.period} if column.period else scope
            yield triple(subject, relation, value, 'table', page.number,
                         ' | '.join(headings) + '\n' + ' | '.join(row),
                         table=table_index, row=row_number, column=name, unit=value_unit,
                         scope=measurement_scope, value=bool(measurement),
                         subject_type=subject_type, object_type=column.entity_type, **metadata)
    if not prediction.get('numeric_pairs'):
        yield from _column_correlations(columns, values, page.number, table_index)


def _rewrite_bounded_sums(line):
    """Keep summation limits outside the arithmetic operand in the normalized expression."""
    for match in reversed(list(SUM_BOUND.finditer(line))):
        start = match.end()
        while start < len(line) and line[start].isspace():
            start += 1
        if start == len(line):
            continue
        nested_sum = re.match(rf'(?:Σ_{SUM_INDEX}|{SUM_TOKEN})\(', line[start:])
        if line[start] == '(' or nested_sum:
            depth = 1
            end = start + nested_sum.end() if nested_sum else start + 1
            while end < len(line) and depth:
                depth += (line[end] == '(') - (line[end] == ')')
                end += 1
            if depth:
                continue
            operand = line[start:end] if nested_sum else line[start + 1:end - 1]
        else:
            factor = r'[A-Za-zΑ-Ωα-ω][A-Za-z0-9]*(?:_(?:\{[^{}]+\}|[A-Za-z0-9]+))*(?:\^\{[^{}]+\})?'
            atom = re.match(rf'{factor}(?:\s*(?:\\times|\\cdot|[×·*])?\s*{factor})*', line[start:])
            if not atom:
                continue
            end = start + atom.end()
            if line[end:].lstrip() and line[end:].lstrip()[0] not in ')}<>=≤≥+-−':
                continue
            operand = atom[0]
        if match['op'] == '=':
            bounds = [f"lower={match['lower']}"]
            if match['upper']:
                bounds.append(f"upper={match['upper']}")
        else:
            if match['upper']:
                continue
            bounds = [f"domain={match['lower']}"]
        call = f"Σ_{match['index']}({operand}, {', '.join(bounds)})"
        line = line[:match.start()] + call + line[end:]
    return line


def _math(line):
    line = normalize_math_glyphs(line).strip()
    line = line.replace('~', ' ')
    array = LATEX_ARRAY.fullmatch(line)
    if array and r'\\' not in array[1]:
        line = array[1].strip()
        if line.startswith('{') and line.endswith('}'):
            line = line[1:-1]
    line = re.sub(r'\\tag\*?\{\d{1,4}\}\s*$', '', line)
    line = re.sub(r'(?:\s*\\(?:l|c|v|d)?dots\b\s*)+', ' ', line)
    line = re.sub(r'\s*(?:[…\.·•]{3,})\s*(?:[（(]\s*[A-Za-z]?[\d.\-]+\s*[）)])?\s*$', '', line)
    line = re.sub(r'(?:\\[,;:! ]\s*)+[.。]\s*$', '', line)
    line = re.sub(r'\\(?:mathrm|mathbf|mathit|text)\{((?:[^{}]|\{[^{}]*\})*)\}', r'\1', line)
    line = re.sub(r'\\[,;:! ]', ' ', line)
    line = re.sub(r'(?<=_\{)\\(min|max)\b', r'\1', line)
    line = re.sub(r'\\(?:left|right)(?=\s*[()[\]{}|])', '', line)
    line = re.sub(r'\\in(?![A-Za-z])', '∈', line)
    line = re.sub(r'\\Sigma(?=_\{)', r'\\sum', line)
    for name, symbol in GREEK_COMMANDS.items():
        line = re.sub(r'\\' + name + r'(?![A-Za-z])', symbol, line)
    line = re.sub(r'(\\sum|∑)_([A-Za-zΑ-Ωα-ω0-9])(?!\{)', r'\1_{\2}', line)
    line = _rewrite_bounded_sums(line)
    line = SYMBOLIC_SUPERSCRIPT.sub(lambda match: match['base'] + '__sup__' + match['superscript'], line)
    line = re.sub(r'(?<!\\sum)(?<!∑)(_\{[\w, \t−-]+\})(?=[A-Za-zΑ-Ωα-ω])', r'\1 * ', line)
    line = SUBSCRIPT.sub(lambda match: '_' + re.sub(r'[,−-]+', '_', ''.join(match[1].split())), line)
    while LATEX_SQRT.search(line):
        line = LATEX_SQRT.sub(r'sqrt(\1)', line)
    line = re.sub(r'\\(ln|log|exp|sqrt)\b', r'\1', line)
    line = re.sub(r'\b(ln|log|exp|sqrt)\s+([A-Za-zΑ-Ωα-ω][\w]*)', r'\1(\2)', line)
    line = re.sub(SUM_TOKEN + r'\(', r'Σ_\1(', line)
    line = re.sub(SUM_TOKEN + r'([A-Za-zΑ-Ωα-ω]\w*(?:\s*(?:\\times|\\cdot|[×·*])\s*[A-Za-zΑ-Ωα-ω]\w*)*)(?=\s*(?:[})+−\-/×·*]|\\times|\\cdot|$))', r'Σ_\1(\2)', line)
    # Bare summation without subscript (e.g. "∑(AD × EF)" or "∑CAL × EF" from PDF text layer)
    line = re.sub(r'(?:\\sum|∑)(?!_)\s*\(', 'Σ_i(', line)
    line = re.sub(r'(?:\\sum|∑)(?!_)\s*([A-Za-zΑ-Ωα-ω][\w]*(?:\s*(?:\\times|\\cdot|[×·*])\s*[A-Za-zΑ-Ωα-ω][\w]*)*)', r'Σ_i(\1)', line)
    line = re.sub(r'\\(?:qquad|quad)\b', ' ', line)
    line = re.sub(r'^\s*(?:公式\s*\d+[:：]\s*|\$\$?|\\\[)', '', line)
    line = re.sub(r'^[^=<>:]{0,35}(?:公式|方程|表达式)\s*[:：]\s*', '', line)
    line = re.sub(r'(?:\$\$?|\\\]|(?<=[\w)])\s+[（(](?:[A-Za-z]?[\d.\-]+)[）)])\s*$', '', line)
    line = re.sub(r'_\{(\w+)\}', r'_\1', line)
    line = re.sub(r'\^\{([^{}]+)\}', r'^(\1)', line)
    while LATEX_FRAC.search(line):
        line = LATEX_FRAC.sub(r'(\1)/(\2)', line)
    line = line.replace('{', '(').replace('}', ')')
    for raw, replacement in {
        r'\times': '*', r'\div': '/', r'\leq': '<=', r'\geq': '>=',
        r'\in': '∈', r'\forall': '∀', r'\exists': '∃',
        '×': '*', '·': '*', '÷': '/', '−': '-', '≤': '<=', '≥': '>=', '≠': '!=',
        '^': '**',
    }.items():
        line = line.replace(raw, replacement)
    line = re.sub(r'\\cdot(?![A-Za-z])', '*', line)
    for operator, replacement in {'le': '<=', 'ge': '>=', 'neq': '!='}.items():
        line = re.sub(r'\\' + operator + r'\b', replacement, line)
    line = re.sub(r'(?<=\d)\s*%', '/100', line)
    return line.strip(' ,，。；;')


def _parse_expression(text):
    text = re.sub(r'(?<![\w.])((?!Σ_)[A-Za-zΑ-Ωα-ω](?:_\w+)?)\s*(?=\()', r'\1*', text)
    try:
        tree = ast.parse(text, mode='eval').body
    except SyntaxError:
        spaced = re.sub(r'(?<![\w.])(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*(?=[A-Za-zΑ-Ωα-ω\u4e00-\u9fff(])',
                        r'\1*', text)
        spaced = re.sub(r'(\w|\))\s+(?=\w|\()', r'\1*', spaced)
        spaced = re.sub(r'(?<=\))(?=\w|\()', '*', spaced)
        tree = ast.parse(spaced, mode='eval').body
    allowed = (ast.Name, ast.Load, ast.Constant, ast.UnaryOp, ast.BinOp, ast.Add,
               ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.UAdd, ast.USub, ast.Call, ast.keyword)
    nodes = list(ast.walk(tree))
    if len(nodes) > 100 or any(not isinstance(node, allowed) or
                              isinstance(node, ast.Constant) and type(node.value) not in {int, float} or
                              isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name) or
                                  not ((SUM_NAME.fullmatch(node.func.id) and len(node.args) == 1 and
                                        tuple(item.arg for item in node.keywords) in {(), ('domain',), ('lower',), ('lower', 'upper')} and
                                        not any(isinstance(child, ast.Call) for keyword in node.keywords for child in ast.walk(keyword.value)))
                                       or (node.func.id in MONOTONIC_FUNCS and len(node.args) == 1 and not node.keywords)))
                              for node in nodes):
        raise ValueError('unsupported expression')
    return tree


def _variables(tree):
    variables = {}
    pending = deque([(tree, frozenset())])
    while pending:
        node, bound = pending.popleft()
        if isinstance(node, ast.Call):
            if node.func.id in MONOTONIC_FUNCS:
                pending.append((node.args[0], bound))
            else:
                pending.append((node.args[0], bound | {node.func.id.split('_', 1)[1]}))
        elif isinstance(node, ast.Name) and node.id not in bound:
            variables[node.id] = None
        else:
            pending.extend((child, bound) for child in ast.iter_child_nodes(node))
    return list(variables)


def _combine(a, b):
    if a is None or b is None:
        return None
    if not a or not b or a == b:
        return a or b
    return None


def _product(a, b):
    return 0 if a == 0 or b == 0 else (a * b if a is not None and b is not None else None)


def _reverse(sign):
    return None if sign is None else -sign


def _signs(node, variable):
    """Return the sign and derivative direction on positive inputs and fixed nonempty sums."""
    if isinstance(node, ast.Call):
        if node.func.id in MONOTONIC_FUNCS:
            arg_val, arg_change = _signs(node.args[0], variable)
            if node.func.id == 'exp':
                return 1, arg_change
            if arg_val == 1:
                return (1 if node.func.id == 'sqrt' else None), arg_change
            return None, None if arg_change else 0
        if node.func.id.split('_', 1)[1] == variable:
            return _signs(node.args[0], '')[0], 0
        return _signs(node.args[0], variable)
    if isinstance(node, ast.Name):
        return 1, int(node.id == variable)
    if isinstance(node, ast.Constant):
        return (int(node.value > 0) - int(node.value < 0)), 0
    if isinstance(node, ast.UnaryOp):
        value, change = _signs(node.operand, variable)
        return (_reverse(value), _reverse(change)) if isinstance(node.op, ast.USub) else (value, change)
    left, dl = _signs(node.left, variable)
    right, dr = _signs(node.right, variable)
    if isinstance(node.op, ast.Add):
        return _combine(left, right), _combine(dl, dr)
    if isinstance(node.op, ast.Sub):
        return _combine(left, _reverse(right)), _combine(dl, _reverse(dr))
    if isinstance(node.op, ast.Mult):
        return _product(left, right), _combine(_product(dl, right), _product(left, dr))
    if isinstance(node.op, ast.Div):
        return _product(left, right) if right else None, (
            _combine(_product(dl, right), _reverse(_product(left, dr))) if right else None)
    exponent = node.right
    sign, _ = _signs(exponent, variable)
    constant_power = isinstance(exponent, ast.Constant) or (
        isinstance(exponent, ast.UnaryOp) and isinstance(exponent.operand, ast.Constant))
    if left == 1 and constant_power:
        return 1, _product(sign, dl)
    return None, None if dl or dr else 0


def _definitions(page, symbols):
    found = {}
    text = unicodedata.normalize('NFKC', page.text)
    for template in (*DEFINITION_TEMPLATES, INDEXED_DEFINITION):
        maximum = 150 if template is INDEXED_DEFINITION else 85
        for match in template.finditer(text):
            symbol = _math(match['symbol'])
            if symbol not in symbols or '=' in match['name'] or len(match['name']) > maximum:
                continue
            name = UNIT.sub('', clean(match['name'])).strip(' .')
            if name:
                found[symbol] = {'name': name, 'page': page.number, 'text': clean(match[0])}
    for table in page.tables:
        for row in table:
            if len(row) < 2 or not re.fullmatch(SYMBOL, row[0] or ''):
                continue
            symbol, meaning = _math(row[0]), clean(row[1])
            if symbol in symbols and meaning and _cell_number(meaning) is None and not OPERATOR.search(_math(meaning)):
                found.setdefault(symbol, {'name': UNIT.sub('', meaning), 'page': page.number, 'text': ' | '.join(map(clean, row))})
    return found


def _augment_definitions(pages, definitions, symbols, model, review=None, rewritten=None, recognised_text=None):
    identifiers = {symbol for symbol in symbols if re.fullmatch(SYMBOL, symbol)}
    if not identifiers:
        return
    letters = r'A-Za-zΑ-Ωα-ω'
    base = rf'[{letters}][{letters}0-9_]*'
    # A Chinese word directly following a symbol is prose, including in PDFs without inter-word spaces.
    pattern = re.compile(rf'(?<![{letters}0-9_])(?:{base}_\{{[\w, \t−-]+\}}|{base})'
                         rf'(?:\^\{{\s*\\?[A-Za-z][A-Za-z0-9]{{1,11}}\s*\}})?(?![{letters}0-9_])')
    candidates = []
    inputs = [(page, page.text, False) for page in pages]
    inputs += [(page, recognised_text[page.number], False) for page in pages
               if recognised_text and page.number in recognised_text and recognised_text[page.number] != page.text]
    inputs += [(page, rewritten[page.number], True) for page in pages if rewritten and page.number in rewritten]
    seen = set()
    for page, text, restored in inputs:
        for fragment in re.split(r'[。；;\n]+', text):
            sentence = clean(fragment)
            identity = page.number, sentence
            if identity in seen or not 3 <= len(sentence) <= 220 or not DEFINITION_CUE.search(sentence):
                continue
            seen.add(identity)
            mentions = []
            for match in pattern.finditer(sentence):
                symbol = _math(match[0])
                if symbol in identifiers and (not restored or match[0] in page.text):
                    mentions.append({'symbol': symbol, 'start': match.start(), 'end': match.end()})
            if mentions:
                candidates.append({'page': page.number, 'text': sentence, 'mentions': mentions, 'rewritten': restored,
                                   'symbols': sorted({mention['symbol'] for mention in mentions})})
    candidates = candidates[:240]
    ranked = defaultdict(list)
    for result in model.definitions(candidates):
        index = result.get('sentence')
        if not isinstance(index, int) or not 0 <= index < len(candidates):
            continue
        entry = candidates[index]
        symbol, name = result.get('symbol'), clean(result.get('name'))
        if symbol not in entry['symbols'] or not 2 <= len(name) <= 85 or name not in entry['text'] or name == symbol:
            continue
        model_name = result.get('model') or 'BGE（变量释义）'
        if model_name not in ('BGE（变量释义）', '种子句匹配（规则）', 'HanLP CTB9（种子句释义）', 'spaCy（种子句释义）'):
            continue
        score = result.get('score')
        if entry['rewritten']:
            # A sentence restored from contextual text can introduce a new association.
            if review is not None and symbol not in definitions[entry['page']]:
                review.append({**result, 'page': entry['page'], 'text': entry['text'], 'decision': 'pending',
                               'reason': 'RUN 补全后候选'})
            continue
        evidence = {'name': name, 'page': entry['page'], 'text': entry['text'],
                    'model': model_name, 'score': score}
        for key in ('seed', 'dependency', 'definition_roles'):
            if result.get(key):
                evidence[key] = result[key]
        priority = 2 if evidence.get('dependency') else 1 if evidence.get('seed') else 0
        ranked[entry['page'], symbol].append((priority, score if isinstance(score, (int, float)) else 0, evidence))
    pending = getattr(model, 'definition_review', ())
    if review is not None and isinstance(pending, list):
        review.extend({**item, 'page': candidates[item['sentence']]['page']} for item in pending
                      if type(item.get('sentence')) is int and 0 <= item['sentence'] < len(candidates))
    for (page, symbol), options in ranked.items():
        best = max(options, key=lambda option: option[:2])
        if any(option[0] == best[0] and abs(option[1] - best[1]) <= .03
               and option[2]['name'] != best[2]['name'] for option in options):
            continue
        existing = definitions[page].get(symbol)
        if existing and (best[0] != 2 or existing['name'] != best[2]['name']):
            continue
        definitions[page][symbol] = best[2]
        model.record(best[2]['model'])


def _formula_sources(pages):
    for page in pages:
        text = BRACED_FORMULA_BLOCK.sub(lambda match: r'\begin{cases}' + match[2] + r'\end{cases}',
                                       page.text + '\n' + page.formula_text)
        for block in FORMULA_BLOCK.finditer(text):
            identifier = hashlib.sha256(block[0].encode()).hexdigest()[:16]
            for index, branch in enumerate(re.split(r'\\\\', block[2]), 1):
                normalized = _math(re.sub(r'\s+', ' ', branch.strip().lstrip('&')).strip())
                normalized = re.sub(r'&\s*(?=[=<>!∈])', '', normalized)
                if '&' not in normalized and OPERATOR.search(normalized) and len(normalized) <= 360:
                    group = {'id': f'{page.number}:{identifier}', 'index': index} if block[1] == 'cases' else None
                    yield page.number, branch.strip().lstrip('&').replace('&', ''), normalized, block[1], group
        text = FORMULA_BLOCK.sub('\n', text)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        pending = ''
        for line in lines:
            if pending:
                joined = pending + ' ' + line
                if not (EQUATION_LABEL.fullmatch(line) or re.search(r'[；;。]', line) or OPERATOR.search(_math(line))):
                    yield page.number, joined, _math(joined), '', None
                pending = ''
            if re.search(r'(?:=|×|÷|\+|−)\s*$', line):
                pending = line
        spreadsheet_formulas = []
        for table in page.tables:
            for row in table[1:]:
                for index, cell in enumerate(row):
                    if not cell or not OPERATOR.search(_math(cell)):
                        continue
                    if cell.strip().startswith('=') and index < len(table[0]):
                        header = UNIT.sub('', clean(table[0][index]))
                        if re.fullmatch(VARIABLE, header):
                            spreadsheet_formulas.append((cell, header + cell))
                    else:
                        lines.append(cell)
        for raw, expression in spreadsheet_formulas:
            yield page.number, raw, _math(expression), '', None
        for line in lines:
            fragments = re.findall(r'\$\$?([^$]+?)\$\$?|\\\[([^\n]+?)\\\]', line)
            candidates = [left or right for left, right in fragments] or [line]
            for raw in candidates:
                normalized = _math(raw)
                if OPERATOR.search(normalized) and len(normalized) <= 360:
                    yield page.number, raw, normalized, '', None


def formula_candidates(pages):
    for candidate in _formula_sources(pages):
        yield candidate[:4]


def _formula_tree(normalized):
    quantified_domain = None
    scope = QUANTIFIED_PREFIX.fullmatch(normalized) or QUANTIFIED_SUFFIX.fullmatch(normalized)
    if scope:
        normalized = scope['body'].strip()
        quantified_domain = scope['quantifier'], scope['index'], scope['domain']
    parts, operators = [], []
    depth, offset = 0, 0
    for token in re.finditer(r'[()]|<=|>=|!=|=|<|>|∈', normalized):
        if token[0] in ('(', ')'):
            depth += 1 if token[0] == '(' else -1
        elif depth == 0:
            parts.append(normalized[offset:token.start()].strip())
            operators.append(token[0])
            offset = token.end()
    parts.append(normalized[offset:].strip())
    if depth or not operators or not all(parts):
        return None
    try:
        expressions = tuple(_parse_expression(part) if part not in {'R', 'N', 'Z', 'ℝ', 'ℕ', 'ℤ'}
                            else ast.Name(id=part) for part in parts)
    except (ValueError, SyntaxError, RecursionError):
        return None
    return FormulaTree(tuple(parts), expressions, tuple(operators), quantified_domain)


def _latex_expression(node, minimum_precedence=0):
    if isinstance(node, ast.Name):
        if node.id in {'ℝ', 'ℕ', 'ℤ'}:
            return r'\mathbb{' + {'ℝ': 'R', 'ℕ': 'N', 'ℤ': 'Z'}[node.id] + '}'
        symbol, _, superscript = node.id.partition('__sup__')
        name, _, indices = symbol.partition('_')
        tex = name.translate(LATEX_GREEK).rstrip()
        if re.search(r'[\u4e00-\u9fff]', name):
            tex = r'\text{' + tex + '}'
        sub_tex = ''
        if indices:
            idx_text = indices.replace('_', ',').translate(LATEX_GREEK).rstrip()
            if re.search(r'[\u4e00-\u9fff]', idx_text):
                idx_text = re.sub(r'[\u4e00-\u9fff]+', lambda m: r'\text{' + m.group(0) + '}', idx_text)
            sub_tex = '_{' + idx_text + '}'
        return tex + sub_tex + (r'^{\mathrm{' + superscript + '}}' if superscript else '')
    if isinstance(node, ast.Constant):
        return str(node.value)
    if isinstance(node, ast.Call):
        if node.func.id in MONOTONIC_FUNCS:
            _, cmd = MONOTONIC_FUNCS[node.func.id]
            inner = _latex_expression(node.args[0])
            tex = (cmd + '{' + inner + '}') if node.func.id == 'sqrt' else (cmd + r'\left(' + inner + r'\right)')
            precedence = 4
        else:
            index = node.func.id.split('_', 1)[1].translate(LATEX_GREEK).rstrip()
            bounds = {keyword.arg: _latex_expression(keyword.value) for keyword in node.keywords}
            if 'domain' in bounds:
                index += r' \in ' + bounds['domain']
            if 'lower' in bounds:
                index += ' = ' + bounds['lower']
            upper = '^{' + bounds['upper'] + '}' if 'upper' in bounds else ''
            tex, precedence = r'\sum_{' + index + '}' + upper + r'\left(' + _latex_expression(node.args[0]) + r'\right)', 2
    elif isinstance(node, ast.UnaryOp):
        sign = '-' if isinstance(node.op, ast.USub) else '+'
        tex, precedence = sign + _latex_expression(node.operand, 3), 3
    elif isinstance(node.op, ast.Div):
        tex, precedence = r'\frac{' + _latex_expression(node.left) + '}{' + _latex_expression(node.right) + '}', 2
    elif isinstance(node.op, ast.Pow):
        tex, precedence = _latex_expression(node.left, 5) + '^{' + _latex_expression(node.right) + '}', 4
    else:
        operator, precedence = {ast.Add: ('+', 1), ast.Sub: ('-', 1), ast.Mult: (r'\times', 2)}[type(node.op)]
        tex = ' '.join((_latex_expression(node.left, precedence), operator,
                        _latex_expression(node.right, precedence + 1)))
    return r'\left(' + tex + r'\right)' if precedence < minimum_precedence else tex


def _latex_formula(tree):
    parts = [_latex_expression(tree.expressions[0])]
    for operator, expression in zip(tree.operators, tree.expressions[1:]):
        parts.extend((LATEX_RELATIONS.get(operator, operator), _latex_expression(expression)))
    if tree.quantified_domain:
        quantifier, index, domain = tree.quantified_domain
        parts.extend((r',\quad', r'\forall' if quantifier == '∀' else r'\exists',
                      _latex_expression(ast.Name(id=index)), r'\in', _latex_expression(ast.Name(id=domain))))
    return ' '.join(parts)


def _constraint_branches(operators):
    for start, operator in enumerate(operators):
        yield start, start + 1, operator
        combined = operator
        for end in range(start + 1, min(len(operators), start + 8)):
            current = operators[end]
            if combined == '=' and current in {'=', '<', '<=', '>', '>='}:
                combined = current
            elif combined in {'<', '<='} and current in {'=', '<', '<='}:
                combined = '<' if '<' in (combined, current) else '<='
            elif combined in {'>', '>='} and current in {'=', '>', '>='}:
                combined = '>' if '>' in (combined, current) else '>='
            else:
                break
            yield start, end + 1, combined


def _formula_node(node):
    if isinstance(node, ast.Name):
        return {'label': node.id, 'variable': True}
    if isinstance(node, ast.Constant):
        return {'label': str(node.value)}
    if isinstance(node, ast.Call):
        if node.func.id in MONOTONIC_FUNCS:
            label, _ = MONOTONIC_FUNCS[node.func.id]
            return {'label': label, 'children': [{**_formula_node(node.args[0]), 'role': '自变量'}]}
        index = node.func.id.split('_', 1)[1]
        bounds = {item.arg: ast.unparse(item.value) for item in node.keywords}
        suffix = index
        if 'domain' in bounds:
            suffix += ' ∈ ' + bounds['domain']
        elif 'lower' in bounds:
            suffix += ' = ' + bounds['lower']
        children = [{'label': suffix, 'role': '下标', 'pruned': True}]
        if 'upper' in bounds:
            children.append({'label': bounds['upper'], 'role': '上标', 'pruned': True})
        children.append({**_formula_node(node.args[0]), 'role': '被加项'})
        return {'label': '∑', 'children': children}
    if isinstance(node, ast.UnaryOp):
        return {'label': '−' if isinstance(node.op, ast.USub) else '+', 'children': [_formula_node(node.operand)]}
    right_role = '指数' if isinstance(node.op, ast.Pow) else '右操作数'
    return {'label': FORMULA_OPERATORS[type(node.op)], 'children': [{**_formula_node(node.left), 'role': '左操作数'},
                                                        {**_formula_node(node.right), 'role': right_role}]}


def _formula_symbols(tree):
    for expression in tree.expressions:
        yield from _variables(expression)
        for operation in ast.walk(expression):
            if isinstance(operation, ast.Call):
                for option in operation.keywords:
                    yield from _variables(option.value)
    if tree.quantified_domain:
        yield tree.quantified_domain[2]


def _patent_annotations(node):
    children = [_patent_annotations(child) for child in node.get('children', [])]
    if not node.get('variable'):
        return {**node, 'children': children} if children else node
    symbol = node['label']
    base, _, upper = symbol.partition('__sup__')
    stem, _, lower = base.partition('_')
    if lower:
        children.insert(0, {'label': lower.replace('_', ','), 'role': '下标'})
    if upper:
        children.insert(0, {'label': upper, 'role': '上标'})
    return {**node, 'label': stem, 'symbol': symbol, 'children': children}


def _patent_tree(tree, expressions):
    if tree.virtual_root:
        branches = []
        for index, operator in enumerate(tree.operators):
            children = [{**expressions[index], 'role': '左分片'}]
            if index == len(tree.operators) - 1:
                children.append({**expressions[-1], 'role': '最后右分片'})
            branches.append({'label': operator, 'children': children})
        return {'label': '虚拟根', 'children': branches}
    if tree.assignment:
        anchor = 0 if tree.assignment[0] is tree.expressions[0] else 1
    elif (isinstance(tree.expressions[0], ast.Name) or not isinstance(tree.expressions[1], ast.Name)
          and not isinstance(tree.expressions[0], (ast.BinOp, ast.Call))):
        anchor = 0
    else:
        anchor = 1
    operator = tree.operators[0]
    relation = REVERSE_ORDER[operator] if anchor else operator
    return {**expressions[anchor], 'result_root': True,
            'children': [*expressions[anchor].get('children', []), {'label': relation, 'children': [expressions[1 - anchor]]}]}


def _formula_analysis(tree, page, latex, definitions, group_info=None):
    expressions = [_formula_node(expression) for expression in tree.expressions]
    branches = [{'label': operator, 'children': expressions[index:index + 2]}
                for index, operator in enumerate(tree.operators)]
    root = branches[0] if len(branches) == 1 else {'label': '链式约束', 'children': branches}
    symbols = dict.fromkeys(_formula_symbols(tree))
    analysis = {'page': page, 'latex': latex, 'structure': tree.structure, 'tree': root,
                'patent_category': 5 if group_info else tree.patent_type, 'subformula_category': tree.patent_type,
                'virtual_root': tree.virtual_root, 'patent_tree': _patent_annotations(_patent_tree(tree, expressions)),
                'variables': {symbol: definitions.get(symbol) for symbol in symbols}}
    if group_info:
        analysis['group'] = group_info
    assignment = tree.assignment
    if assignment:
        analysis['result_side'] = 0 if assignment[0] is tree.expressions[0] else 1
    return analysis


def _dependency_paths(expression):
    """Record branch directions on the pruned root-to-variable paths."""
    paths = {}
    pending = deque([(expression, ('=',), frozenset(), 1)])
    while pending:
        node, path, bound, direction = pending.popleft()
        if isinstance(node, ast.Name):
            if node.id not in bound:
                paths.setdefault(node.id, []).append((list(path), direction))
        elif isinstance(node, ast.Call):
            if node.func.id in MONOTONIC_FUNCS:
                label, _ = MONOTONIC_FUNCS[node.func.id]
                pending.append((node.args[0], (*path, f'{label} 自变量'), bound, direction))
            else:
                index = node.func.id.split('_', 1)[1]
                pending.append((node.args[0], (*path, '∑ 被加项'), bound | {index}, direction))
        elif isinstance(node, ast.UnaryOp):
            negative = isinstance(node.op, ast.USub)
            pending.append((node.operand, (*path, '负号' if negative else '正号'), bound,
                            _reverse(direction) if negative else direction))
        elif isinstance(node, ast.BinOp):
            operator = FORMULA_OPERATORS[type(node.op)]
            if isinstance(node.op, ast.Pow):
                exponent = node.right
                power = _signs(exponent, '')[0] if isinstance(exponent, (ast.Constant, ast.UnaryOp)) else None
                left, right = _product(direction, power), None
            else:
                left, right = direction, _reverse(direction) if isinstance(node.op, (ast.Sub, ast.Div)) else direction
            pending.append((node.left, (*path, f'{operator} 左支'), bound, left))
            pending.append((node.right, (*path, f'{operator} 右支'), bound, right))
    return paths


def _patent_constraint_branches(tree):
    # The level below the virtual root and comparison operators holds one
    # expression subtree per formula fragment, in document order.
    ordered = dict(((left, right), operator) for left, right, operator in _constraint_branches(tree.operators))
    for left in range(len(tree.expressions)):
        for right in range(left + 1, len(tree.expressions)):
            if (left, right) in ordered:
                yield left, right, ordered[left, right]
            elif _variables(tree.expressions[left]) and _variables(tree.expressions[right]):
                # Different subtrees are related; mixed operators do not establish an inequality.
                yield left, right, None


def _sum_constraints(expression):
    for node in ast.walk(expression):
        if not isinstance(node, ast.Call) or not node.keywords:
            continue
        index = node.func.id.split('_', 1)[1]
        bounds = {item.arg: ast.unparse(item.value) for item in node.keywords}
        tex = {item.arg: _latex_expression(item.value) for item in node.keywords}
        index_tex = index.translate(LATEX_GREEK).rstrip()
        if 'domain' in bounds:
            constraint = f"{index} ∈ {bounds['domain']}"
            constraint_latex = f"{index_tex} \\in {tex['domain']}"
        else:
            constraint = f"{bounds['lower']} ≤ {index}"
            constraint_latex = f"{tex['lower']} \\le {index_tex}"
            if 'upper' in bounds:
                constraint += f" ≤ {bounds['upper']}"
                constraint_latex += f" \\le {tex['upper']}"
        targets = dict.fromkeys(symbol for item in node.keywords for symbol in _variables(item.value) if symbol != index)
        yield index, constraint, constraint_latex, targets


def formula_relations(pages, model=None, visual_formulas=(), *, analysis=None, relation_method='patent',
                      definition_review=None, rewritten=None, recognised_text=None, progress=False):
    if progress:
        yield ExtractionProgress('查找候选公式')
    candidates = []
    symbols = set()
    for number, raw, normalized, group, group_info in _formula_sources(pages):
        tree = _formula_tree(normalized)
        if tree:
            candidates.append((number, raw, normalized, group, tree, {}, group_info))
            symbols.update(_formula_symbols(tree))
    visual_candidates = []
    if model:
        page_numbers = {page.number for page in pages}
        document_text = normalize_math_glyphs('\n'.join(page.text for page in pages))
        symbol_stems = set(re.findall(r'\b[A-Z]{2,}(?=\b|_\{)', document_text))
        for item in visual_formulas:
            raw, number = item.get('latex'), item.get('page')
            if number not in page_numbers or not isinstance(raw, str) or len(raw) > 800:
                continue
            raw = re.sub(r'(?:\s*\\(?:l|c|v|d)?dots\b\s*)+(?:\s*(?:\\tag\*?\{\d{1,4}\}|[（(]\s*[A-Za-z]?[\d.\-]+\s*[）)]))?\s*$', '', raw).strip()
            raw = re.sub(r'\s*(?:[…\.·•]{3,})\s*(?:[（(]\s*[A-Za-z]?[\d.\-]+\s*[）)])?\s*$', '', raw).strip()
            # If layout crop clipped off the LHS before a tall fraction (e.g. "OF_{煤} = 1 - \frac{...}{...}"),
            # recover the matching LHS prefix from the same page's broken text-layer line.
            if not OPERATOR.search(_math(raw)) and re.match(r'^\\d?frac\b', raw):
                page_obj = next((p for p in pages if p.number == number), None)
                if page_obj:
                    next_page = next((p for p in pages if p.number == number + 1), None)
                    def_blob = page_obj.text + '\n' + (next_page.text if next_page else '')
                    for pline in page_obj.text.splitlines():
                        m = re.match(r'^\s*([A-Za-zΑ-Ωα-ω][A-Za-z0-9]*(?:_\{[^{}]+\})?)\s*=\s*(1\s*[−-]\s*)?', pline)
                        if not m:
                            continue
                        lhs = m.group(1)
                        # Skip if this LHS stem already appears inside the fraction (e.g. CC_煤 is in the denominator of OF_煤)
                        lhs_stem = lhs.split('_', 1)[0]
                        if re.search(rf'(?<![A-Za-z]){" ".join(lhs_stem)}(?![A-Za-z])|(?<![A-Za-z]){re.escape(lhs_stem)}(?![A-Za-z])', raw):
                            continue
                        # If the text-layer LHS lost its subscript (e.g. "OF" while next page defines "OF_{煤}"), restore it
                        if '_{' not in lhs:
                            sub_m = re.search(rf'(?<![A-Za-z0-9_])({re.escape(lhs)}_\{{[^{{}}]+\}})', def_blob)
                            if sub_m:
                                lhs = sub_m.group(1)
                        # Confirm this line is a broken 2D fraction (e.g. "OF = 1 - 渣 渣 ..." or "CC = 煤 ...")
                        rhs_rest = pline[m.end():].strip()
                        if re.match(r'^[\u4e00-\u9fff\s…\.·•（(0-9）)]+$', rhs_rest) and not re.search(r'[A-Za-z]{2,}', rhs_rest):
                            prefix = f'{lhs} = ' + ('1 - ' if m.group(2) else '')
                            raw = prefix + raw
                            break
            # Join OCR-split letters when the PDF text corroborates the identifier.
            corrected_latex = OCR_LETTERS.sub(
                lambda match: stem if (stem := ''.join(match[0].split())) in symbol_stems else match[0], raw)
            # Repair single-token OCR subscript misreads (e.g. tiny 7.5pt "渣" misread as "液")
            # when nearby PDF text defines a unique unused symbol with the same stem and subscript length.
            near_text = '\n'.join(p.text for p in pages if abs(p.number - number) <= 1)
            near_syms = {}
            for m in re.finditer(r'(?<![A-Za-z0-9_])([A-Za-zΑ-Ωα-ω][A-Za-z0-9]*)_\{([^{}]+)\}', near_text):
                near_syms.setdefault(m.group(1), set()).add(m.group(2).strip())
            if near_syms:
                ocr_subs_by_stem = {}
                for m in re.finditer(r'(?<![A-Za-z0-9_])([A-Za-zΑ-Ωα-ω][A-Za-z0-9]*)_\{([^{}]+)\}', corrected_latex):
                    ocr_subs_by_stem.setdefault(m.group(1), set()).add(m.group(2).strip())

                sub_fixes = {}

                def _fix_ocr_sub(match):
                    st, sub = match.group(1), match.group(2).strip()
                    known = near_syms.get(st)
                    if not known or sub in known:
                        return match.group(0)
                    used = ocr_subs_by_stem.get(st, set())
                    unused = [k for k in known if k not in used and len(k) == len(sub)]
                    if len(unused) == 1:
                        sub_fixes[sub] = unused[0]
                        return f'{st}_{{{unused[0]}}}'
                    if sub in sub_fixes and sub_fixes[sub] in unused:
                        return f'{st}_{{{sub_fixes[sub]}}}'
                    return match.group(0)

                sub_pat = re.compile(r'(?<![A-Za-z0-9_])([A-Za-zΑ-Ωα-ω][A-Za-z0-9]*)_\{([^{}]+)\}')
                corrected_latex = sub_pat.sub(_fix_ocr_sub, corrected_latex)
                if sub_fixes:
                    corrected_latex = sub_pat.sub(_fix_ocr_sub, corrected_latex)
            raw = corrected_latex
            for _, branch, normalized, group, group_info in _formula_sources([PageContent(number, '', [], corrected_latex)]):
                tree = _formula_tree(normalized)
                if tree and any(_variables(expression) for expression in tree.expressions):
                    source = {'formula_model': item.get('model', 'PP-FormulaNet_plus-M'),
                              'formula_box': item.get('bbox')}
                    visual_candidates.append((number, branch if group else raw, normalized, group, tree, source, group_info))
                    symbols.update(_formula_symbols(tree))
                    model.record(source['formula_model'])
    # Deduplicate visual_candidates preserving distinct formulas on the same page
    # (e.g. E_{输出电}, E_{输出热}, E, or two distinct E_{GHG} formulas), preferring Ollama VL on overlap.
    if visual_candidates:
        dedup_visual = []
        for cand in visual_candidates:
            number, _, normalized, _, tree, source, _ = cand
            cand_root = tree.assignment[0].id.casefold() if tree.assignment else ''
            cand_vars = set(_variables(tree.assignment[1])) if tree.assignment else set()
            matched_idx = None
            for idx, prev in enumerate(dedup_visual):
                p_num, _, p_norm, _, p_tree, p_src, _ = prev
                if p_num != number:
                    continue
                if tree.assignment and p_tree.assignment:
                    p_root = p_tree.assignment[0].id.casefold()
                    p_vars = set(_variables(p_tree.assignment[1]))
                    c_norm_vars = {v.replace('_', '').casefold() for v in cand_vars}
                    p_norm_vars = {v.replace('_', '').casefold() for v in p_vars}
                    overlap = len(c_norm_vars & p_norm_vars) / max(1, min(len(c_norm_vars), len(p_norm_vars))) if c_norm_vars and p_norm_vars else 0.0
                    same_root = (cand_root.replace('_', '') == p_root.replace('_', ''))
                    same_stem_similar_rhs = (cand_root.split('_', 1)[0] == p_root.split('_', 1)[0] and overlap >= 0.65)
                    if (same_root and (overlap >= 0.5 or not c_norm_vars or not p_norm_vars)) or same_stem_similar_rhs:
                        matched_idx = idx
                        break
                elif p_norm == normalized:
                    matched_idx = idx
                    break
            if matched_idx is None:
                dedup_visual.append(cand)
            else:
                prev_src = dedup_visual[matched_idx][5]
                if 'Ollama' in str(source.get('formula_model', '')) and 'Ollama' not in str(prev_src.get('formula_model', '')):
                    dedup_visual[matched_idx] = cand
        visual_candidates = dedup_visual
        visual_roots = set()
        for number, _, _, _, tree, _, _ in visual_candidates:
            if tree.assignment:
                visual_roots.add((number, tree.assignment[0].id.casefold()))
                visual_roots.add((number, tree.assignment[0].id.split('_', 1)[0].casefold()))
        filtered_text = []
        for cand in candidates:
            number, _, _, _, tree, _, _ = cand
            if tree.assignment:
                root_full = tree.assignment[0].id.casefold()
                root_stem = root_full.split('_', 1)[0]
                if (number, root_full) in visual_roots or (number, root_stem) in visual_roots:
                    continue
            filtered_text.append(cand)
        candidates = filtered_text + visual_candidates
    # Also drop broken text-layer 2D fraction remnants (Latin LHS = Chinese-only dangling subscript words)
    clean_candidates = []
    for cand in candidates:
        number, raw, normalized, group, tree, source, group_info = cand
        if not source and tree.assignment:
            root, expr, _ = tree.assignment
            rhs_vars = _variables(expr)
            if (re.match(r'^[A-Za-zΑ-Ωα-ω]', root.id) and rhs_vars
                    and all(re.fullmatch(r'[\u4e00-\u9fff]+', v) for v in rhs_vars)):
                continue
        clean_candidates.append(cand)
    candidates = clean_candidates
    if progress and candidates:
        yield ExtractionProgress('匹配变量释义')
    page_definitions = {page.number: _definitions(page, symbols) for page in pages}
    for page in pages:
        text = (recognised_text or {}).get(page.number)
        if text and text != page.text:
            for symbol, definition in _definitions(PageContent(page.number, text, []), symbols).items():
                page_definitions[page.number].setdefault(symbol, definition)
    if model:
        _augment_definitions(pages, page_definitions, symbols, model, definition_review, rewritten, recognised_text)
    all_definitions = {}
    definition_counts = {}
    for mapping in page_definitions.values():
        for symbol, meaning in mapping.items():
            definition_counts.setdefault(symbol, set()).add(meaning['name'])
            all_definitions.setdefault(symbol, meaning)
    for symbol, meanings in definition_counts.items():
        if len(meanings) > 1:
            all_definitions.pop(symbol, None)
    if progress and candidates:
        yield ExtractionProgress('抽取公式关系', 0, len(candidates), '个候选式')
    for completed, candidate in enumerate(candidates, 1):
        yield from _formula_triples(candidate, page_definitions, all_definitions, analysis, relation_method)
        if progress:
            yield ExtractionProgress('抽取公式关系', completed, len(candidates), '个候选式')


def _formula_triples(candidate, page_definitions, all_definitions, analysis, relation_method):
    number, raw, normalized, group, tree, source, group_info = candidate
    before = page_definitions.get(number - 1, {})
    after = page_definitions.get(number + 1, {})
    nearby = {symbol: definition for symbol, definition in {**after, **before}.items()
              if symbol not in before or symbol not in after or before[symbol]['name'] == after[symbol]['name']}
    definitions = {**all_definitions, **nearby, **page_definitions[number]}
    names = {symbol: info['name'] for symbol, info in definitions.items()}
    metadata = {'formula': normalized, 'formula_latex': raw if source else _latex_formula(tree),
                'formula_structure': tree.structure, 'formula_category': 5 if group_info else tree.patent_type,
                'formula_subcategory': tree.patent_type, 'formula_virtual_root': tree.virtual_root, **source}
    if group:
        metadata['formula_group'] = group
    if tree.quantified_domain:
        quantifier, index, domain = tree.quantified_domain
        metadata['logical_condition'] = f'{quantifier} {index} ∈ {domain}'
    def references(used_symbols):
        return {'symbols': list(used_symbols), 'variable_definitions': {symbol: definitions[symbol]
                for symbol in used_symbols if symbol in definitions}}

    assignment = tree.assignment
    if assignment:
        root, expression, expression_text = assignment
        if not re.fullmatch(VARIABLE, root.id):
            return
        dependencies = {dep: paths for dep, paths in _dependency_paths(expression).items()
                        if dep != root.id and re.fullmatch(VARIABLE, dep)}
        sum_constraints = list(_sum_constraints(expression))
        if not dependencies and not sum_constraints and not isinstance(expression, (ast.Constant, ast.UnaryOp)):
            return
        if analysis is not None:
            identity = normalized if not group_info else f"{group_info['id']}:{group_info['index']}:{normalized}"
            key = f'{number}:' + hashlib.sha256(identity.encode('utf-8')).hexdigest()[:20]
            if key not in analysis:
                analysis[key] = _formula_analysis(tree, number, metadata['formula_latex'], definitions, group_info)
            metadata['formula_tree_id'] = key
        condition = '其他变量固定，且输入变量取正值，表达式有定义'
        if any(isinstance(node, ast.Call) for node in ast.walk(expression)):
            condition += '，求和范围固定且非空'
        for dependency, paths in dependencies.items():
            result, factor = names.get(root.id, root.id), names.get(dependency, dependency)
            signs = {direction for _, direction in paths}
            path_direction = next(iter(signs)) if len(signs) == 1 else None
            monotonic = _signs(expression, dependency)[1]
            # Preserve the positive-input safety check for repeated variables and
            # expressions such as a*(1-b), whose sign depends on another factor.
            direction = path_direction if path_direction == monotonic else None
            if relation_method == 'monotonic':
                direction = monotonic
            directions = sorted(signs & {-1, 1}) if relation_method == 'patent_path' else [direction]
            evidence = {**metadata, **references((root.id, dependency)), 'derivation': '剪枝后根到叶路径',
                        'formula_paths': [path for path, _ in paths[:8]],
                        'path_directions': [sign for _, sign in paths[:8]],
                        'relation_method': relation_method}
            yield triple(result, '计算依赖', factor, 'formula', number, raw, **evidence)
            for direction in directions:
                if direction:
                    yield triple(result, '正相关' if direction > 0 else '负相关', factor, 'formula', number, raw,
                                 **evidence, condition=condition if relation_method != 'patent_path'
                                 else '按公式树路径符号判定', conflicting_paths=len(directions) > 1)
        result_indices = root.id.split('__sup__', 1)[0].split('_')[1:]
        for index, constraint, constraint_latex, targets in sum_constraints:
            result = names.get(root.id, root.id)
            for target in targets or (constraint,):
                if target == root.id or (relation_method != 'monotonic' and target in result_indices):
                    continue
                yield triple(result, '约束', names.get(target, target), 'formula', number, raw,
                             **metadata, **references((root.id, target) if targets else (root.id,)),
                             derivation='求和范围子树', constraint=constraint, constraint_latex=constraint_latex,
                             bound_index=index, value=not targets)
        if not dependencies and isinstance(expression, (ast.Constant, ast.UnaryOp)):
            yield triple(names.get(root.id, root.id), '约束', f'= {expression_text}', 'formula', number, raw,
                         **metadata, **references((root.id,)), value=True)
        return

    if tree.virtual_root:
        comparisons = (_patent_constraint_branches(tree) if relation_method != 'monotonic'
                       else _constraint_branches(tree.operators))
    else:
        comparisons = ((0, 1, tree.operators[0]),)
    emitted_tree = False
    for start, end, operation in comparisons:
        left, right = tree.expressions[start], tree.expressions[end]
        left_vars, right_vars = _variables(left), _variables(right)
        if not left_vars and not right_vars:
            continue
        subjects = left_vars or right_vars
        value, sign = tree.parts[end], operation
        if not left_vars:
            value, sign = tree.parts[start], REVERSE_ORDER.get(operation, operation)
        targets = right_vars if left_vars and right_vars and operation != '∈' else ['']
        if not any(subject != other for subject in subjects for other in targets):
            continue
        if analysis is not None and not emitted_tree:
            identity = normalized if not group_info else f"{group_info['id']}:{group_info['index']}:{normalized}"
            key = f'{number}:' + hashlib.sha256(identity.encode('utf-8')).hexdigest()[:20]
            if key not in analysis:
                analysis[key] = _formula_analysis(tree, number, metadata['formula_latex'], definitions, group_info)
            metadata['formula_tree_id'] = key
            emitted_tree = True
        derivation = '虚拟根第三层子树' if tree.virtual_root else '单关系公式树'
        expression_scope = ('该约束作用于整体表达式'
                            if any(isinstance(side, (ast.BinOp, ast.Call)) for side in (left, right)) else '')
        constraint = f'{tree.parts[start]} {operation} {tree.parts[end]}' if operation else normalized
        constraint_latex = (' '.join((_latex_expression(left), LATEX_RELATIONS.get(operation, operation),
                                      _latex_expression(right))) if operation else _latex_formula(tree))
        for subject in subjects:
            for other in targets:
                if subject == other:
                    continue
                yield triple(names.get(subject, subject), '约束',
                             names.get(other, other) if other else f'{sign} {value}',
                             'formula', number, raw, **metadata, **references((subject, other) if other else (subject,)),
                             operator=sign, value=not other, constraint=constraint,
                             derivation=derivation, constraint_latex=constraint_latex, constraint_scope=expression_scope,
                             inferred=end > start + 1 and operation is not None,
                             relation_method=relation_method)


def merge_graph(triples):
    nodes, edges = {}, {}
    for item in triples:
        evidence = item['evidence']
        # Literal occurrences keep their unit and row scope even when the displayed number matches.
        source = ('entity', item['subject'])
        if evidence.get('value'):
            target = ('value', item['object'], evidence.get('unit', ''),
                      tuple(sorted(evidence.get('scope', {}).items())))
        else:
            target = ('entity', item['object'])
        for key in (source, target):
            if key not in nodes:
                digest = hashlib.sha256(repr(key).encode('utf-8')).hexdigest()[:24]
                nodes[key] = {'id': digest, 'label': key[1], 'type': key[0]}
                if len(key) > 2:
                    nodes[key].update(unit=key[2], scope=dict(key[3]))
        edge_key = (source, item['predicate'], target)
        if edge_key not in edges:
            edges[edge_key] = {
                'subject': item['subject'], 'predicate': item['predicate'], 'object': item['object'],
                'from': nodes[source]['id'], 'to': nodes[target]['id'], 'kinds': [], 'evidence': [],
            }
        edge = edges[edge_key]
        if item['kind'] not in edge['kinds']:
            edge['kinds'].append(item['kind'])
        tagged = {'kind': item['kind'], **evidence}
        if tagged not in edge['evidence']:
            edge['evidence'].append(tagged)
    return {'nodes': list(nodes.values()), 'edges': list(edges.values()),
            'counts': dict(Counter(kind for edge in edges.values() for kind in edge['kinds']))}
