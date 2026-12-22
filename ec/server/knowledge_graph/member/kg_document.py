"""Convert uploaded documents to PDF and recover page-level text and tables."""

import csv
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from collections import Counter
from contextlib import ExitStack
from statistics import median
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

import pdfplumber
from pypdfium2 import PdfDocument, PdfiumError
from docx import Document
from lxml import etree, html
from openpyxl import load_workbook
from PIL import Image, ImageOps, ImageSequence
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle


MAX_PAGES = 100
MAX_CELLS = 24_000
IMAGE_TYPES = {'.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp', '.gif', '.webp'}
OFFICE_TYPES = {'.doc', '.xls', '.ppt', '.pptx', '.odt', '.ods', '.odp', '.rtf', '.epub'}
WORD_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
MATH_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/math'
EQUATION_LABEL = re.compile(r'[（(]\s*[A-Za-z]?\d{1,4}(?:[.-]\d{1,4})?\s*[）)]$')
PROSE_END = re.compile(r'[。.!?！？;；:：]$')
SECTION_LABEL = re.compile(r'^(?:[一二三四五六七八九十]+、|[（(][一二三四五六七八九十]+[）)]|\d+[.)、]\s)')
FORMULA_CONTENT = re.compile(r'[=<>≤≥∑]')
CHEMICAL_SYMBOL = re.compile(r'(?<![A-Za-z0-9])(?:kg|g|t)?(?:CO|CH|SO|NO|N|O)(?![A-Za-z0-9])')
DEFINITION_HEAD = re.compile(r'^\s*(?P<stem>[A-Za-zΑ-Ωα-ω][A-Za-zΑ-Ωα-ω0-9]{0,19})(?=\s)')
DEFINITION_BODY = re.compile(r'\s*(?:[—–－]{1,3}|表示|代表|是指|是|为|指|第|[:：]|means\b|denotes\b|is\b)')
SUBSCRIPT_GLYPH = re.compile(r'[A-Za-zΑ-Ωα-ω0-9,_−\-\u4e00-\u9fff]')
CONTENTS_TITLE = re.compile(r'^(?:目\s*[录次]|(?:table of )?contents)$', re.I)
CONTENTS_ENTRY = re.compile(r'(?:^|\s|[.·…])\d{1,3}$')
SEQUENCE_HEADER = re.compile(r'^(?:序号|编号|no\.?|№)$', re.I)
pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
PDF_STYLE = ParagraphStyle('kg-document', fontName='STSong-Light', fontSize=10, leading=15, wordWrap='CJK')


def normalize_math_glyphs(text):
    # NFKC alone would turn x² into the identifier x2.
    text = re.sub(r'[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+',
                  lambda match: '^(' + unicodedata.normalize('NFKC', match[0]).replace('−', '-') + ')', text)
    return unicodedata.normalize('NFKC', text)


class DocumentError(ValueError):
    """An input error that can be shown to the uploader."""


@dataclass
class PageContent:
    number: int
    text: str
    tables: list
    formula_text: str = ''
    continuation_header_page: int | None = None


def decode_text(data):
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        try:
            return data.decode('utf-16')
        except UnicodeError as error:
            raise DocumentError('UTF-16 文本编码不完整。') from error
    if b'\x00' in data:
        raise DocumentError('无法识别此二进制格式。请先转换为 PDF 或受支持的文档格式。')
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    raise DocumentError('无法读取文本编码，请使用 UTF-8、UTF-16 或 GB18030。')


def _math_text(element):
    tag = etree.QName(element).localname
    if tag.endswith('Pr'):
        return ''
    if tag == 'f':
        # 只有 OMML 数学命名空间里的 m:f 才是分数；VML 等命名空间的 <v:f> 是图形元素，跳过
        children = {etree.QName(child).localname: child for child in element}
        if etree.QName(element).namespace != MATH_NS or 'num' not in children or 'den' not in children:
            return ''.join(_math_text(child) for child in element)
        return f"({_math_text(children['num'])})/({_math_text(children['den'])})"
    if tag in {'sSub', 'sSup', 'sSubSup'}:
        values = {etree.QName(child).localname: _math_text(child) for child in element}
        base = values.get('e', '')
        sub = '_{' + values['sub'] + '}' if 'sub' in values else ''
        sup = '^(' + values['sup'] + ')' if 'sup' in values else ''
        return base + sub + sup
    if tag == 't':
        return element.text or ''
    if tag in {'tab', 'br', 'cr'}:
        return '\n' if tag != 'tab' else ' '
    return ''.join(_math_text(child) for child in element)


def _word_blocks(data):
    document = Document(io.BytesIO(data))
    for child in document.element.body:
        tag = etree.QName(child).localname
        if tag == 'p':
            yield _math_text(child)
        elif tag == 'tbl':
            rows = []
            for row in child.findall('.//{*}tr'):
                cells = []
                for cell in row.findall('{*}tc'):
                    grid = cell.find('./{*}tcPr/{*}gridSpan')
                    span = min(40, int(grid.get(f'{{{WORD_NS}}}val', '1'))) if grid is not None else 1
                    cells.extend([' '.join(_math_text(p) for p in cell.findall('{*}p'))] + [''] * (span - 1))
                rows.append(cells)
            yield rows


def _html_blocks(source):
    document = html.document_fromstring(source)
    for element in document.xpath('//script|//style|//noscript|//head'):
        element.drop_tree()
    for element in document.xpath('//body//*[self::table or self::p or self::li or self::h1 or self::h2 or self::h3 or self::pre]'):
        if element.tag != 'table' and element.xpath('ancestor::table'):
            continue
        if element.tag == 'table':
            yield [[' '.join(cell.text_content().split()) for cell in row.xpath('./th|./td')]
                   for row in element.xpath('./tr|./thead/tr|./tbody/tr|./tfoot/tr')]
        else:
            yield element.text_content()


def _text_blocks(source, suffix):
    if suffix in {'.csv', '.tsv'}:
        delimiter = '\t' if suffix == '.tsv' else ','
        if suffix == '.csv':
            try:
                delimiter = csv.Sniffer().sniff(source[:8192], delimiters=',;\t|').delimiter
            except csv.Error:
                pass
        yield list(csv.reader(io.StringIO(source, newline=''), delimiter=delimiter))
        return
    if suffix == '.json':
        records = json.loads(source)
        if isinstance(records, dict):
            records = [records]
        if isinstance(records, list) and records and all(isinstance(item, dict) for item in records):
            keys = list(dict.fromkeys(key for record in records for key in record))
            yield [keys] + [[_cell_value(row.get(key)) for key in keys] for row in records]
            return
        source = json.dumps(records, ensure_ascii=False, indent=2)
    if suffix in {'.html', '.htm'}:
        blocks = list(_html_blocks(source))
        yield from blocks or [html.document_fromstring(source).text_content()]
        return
    lines = source.splitlines()
    aligned_cells = re.compile(r'\t+|[ \u3000]{2,}')
    cursor = 0
    while cursor < len(lines):
        line = lines[cursor]
        if cursor + 1 < len(lines) and '|' in line and re.fullmatch(r'[\s|:\-]+', lines[cursor + 1]) and '-' in lines[cursor + 1]:
            rows = [line.strip().strip('|').split('|')]
            cursor += 2
            while cursor < len(lines) and '|' in lines[cursor]:
                rows.append(lines[cursor].strip().strip('|').split('|'))
                cursor += 1
            yield rows
        elif '\t' in line and cursor + 1 < len(lines) and lines[cursor + 1].count('\t') == line.count('\t'):
            columns = line.count('\t')
            rows = []
            while cursor < len(lines) and lines[cursor].count('\t') == columns:
                rows.append(lines[cursor].split('\t'))
                cursor += 1
            yield rows
        else:
            header = aligned_cells.split(line.strip())
            if len(header) >= 2 and all(header) and not re.search(r'[=<>。！？]', line):
                end = cursor + 1
                rows = []
                while end < len(lines):
                    row = aligned_cells.split(lines[end].strip())
                    if len(row) != len(header) or not all(row) or not any(
                            re.match(r'^[+-]?\d', value) for value in row[1:]):
                        break
                    rows.append(row)
                    end += 1
                if len(rows) >= 2:
                    yield [header, *rows]
                    cursor = end
                    continue
            yield line
            cursor += 1


def _cell_value(value):
    if value is None:
        return ''
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _spreadsheet_blocks(data):
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        for sheet in workbook.worksheets:
            yield sheet.title
            if (sheet.max_row or 0) * (sheet.max_column or 0) > MAX_CELLS:
                raise DocumentError('工作表过大，请先拆分。')
            yield [[_cell_value(value) for value in row] for row in sheet.values]
    finally:
        workbook.close()


def _paragraph(value):
    text = str(value)
    if re.search(r'[=≤≥<>]', text):
        text = normalize_math_glyphs(text)
    else:
        text = unicodedata.normalize('NFKC', text)
    text = re.sub(r'[\x00-\x08\x0b-\x1f\ud800-\udfff]', '', text)
    return Paragraph(escape(text).replace('\n', '<br/>'), PDF_STYLE)


def _render_pdf(blocks):
    output = io.BytesIO()
    flow = []
    page_size = A4
    total_cells = 0
    for block in blocks:
        if isinstance(block, str):
            if block.strip():
                flow.append(_paragraph(block))
            elif flow and not isinstance(flow[-1], Spacer):
                flow.append(Spacer(1, 8))
            continue
        rows = [[_cell_value(value).strip() for value in row] for row in block]
        rows = [row for row in rows if any(row)]
        if not rows:
            continue
        width = max(map(len, rows))
        total_cells += width * len(rows)
        if width > 40 or total_cells > MAX_CELLS:
            raise DocumentError('表格过宽或单元格过多，请拆分后重新上传。')
        page_size = (max(page_size[0], min(1320, 35 * width + 64)), page_size[1])
        content = [[_paragraph(cell) for cell in row + [''] * (width - len(row))] for row in rows]
        table = LongTable(content, repeatRows=1 if len(content) > 1 else 0, splitInRow=1,
                          colWidths=[(page_size[0] - 64) / width] * width)
        table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.45, colors.HexColor('#778899')),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e8f0fc')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))
        flow.append(table)
    if not flow:
        raise DocumentError('文件没有可转换的正文或数据。')
    SimpleDocTemplate(output, pagesize=page_size, leftMargin=28, rightMargin=28,
                      topMargin=32, bottomMargin=32).build(flow)
    return output.getvalue()


def _office_pdf(data, suffix):
    executable = os.getenv('KG_SOFFICE') or shutil.which('soffice')
    if not executable:
        raise DocumentError('当前服务器需要 LibreOffice 才能转换此格式。也可将文件另存为 PDF 后上传。')
    with tempfile.TemporaryDirectory(prefix='kg-office-') as temporary:
        directory = Path(temporary)
        source = directory / ('source' + suffix)
        source.write_bytes(data)
        profile = (directory / 'profile').as_uri()
        subprocess.run([executable, f'-env:UserInstallation={profile}', '--headless',
                        '--convert-to', 'pdf', '--outdir', str(directory), str(source)],
                       capture_output=True, timeout=60, check=True)
        output = directory / 'source.pdf'
        if not output.exists():
            raise DocumentError('LibreOffice 未能生成 PDF，文件可能已加密或损坏。')
        return output.read_bytes()


def normalize_pdf(data, filename):
    suffix = Path(filename).suffix.lower()
    if b'%PDF-' in data[:1024] or suffix == '.pdf':
        if b'%PDF-' not in data[:1024]:
            raise DocumentError('文件内容与 PDF 格式不符。')
        return data
    if suffix in IMAGE_TYPES:
        output = io.BytesIO()
        pdf = Canvas(output)
        with Image.open(io.BytesIO(data)) as image:
            for index, frame in enumerate(ImageSequence.Iterator(image)):
                if index >= MAX_PAGES or frame.width * frame.height > 25_000_000:
                    raise DocumentError('图片像素或页数过多，请压缩或拆分后重新上传。')
                frame = ImageOps.exif_transpose(frame).convert('RGBA')
                frame.thumbnail((2400, 2400))
                opaque = Image.new('RGB', frame.size, 'white')
                opaque.paste(frame, mask=frame.getchannel('A'))
                width, height = (pixels * 72 / 150 for pixels in frame.size)
                pdf.setPageSize((width, height))
                pdf.drawImage(ImageReader(opaque), 0, 0, width=width, height=height)
                pdf.showPage()
        pdf.save()
        return output.getvalue()
    if suffix in OFFICE_TYPES:
        return _office_pdf(data, suffix)
    if suffix == '.docx':
        return _render_pdf(_word_blocks(data))
    if suffix in {'.xlsx', '.xlsm'}:
        return _render_pdf(_spreadsheet_blocks(data))
    return _render_pdf(_text_blocks(decode_text(data), suffix))


def _tesseract_executable():
    configured = os.getenv('KG_TESSERACT_BIN')
    recognizer = shutil.which(configured or 'tesseract')
    if recognizer or configured or os.name != 'nt':
        return recognizer
    locations = [
        Path(base) / subfolder / 'Tesseract-OCR' / 'tesseract.exe'
        for environment, subfolder in (('LOCALAPPDATA', 'Programs'), ('ProgramFiles', ''), ('ProgramFiles(x86)', ''))
        if (base := os.getenv(environment))
    ]
    return next((str(path) for path in locations if path.is_file()), None)


def _ocr_page(page, directory, recognizer):
    if not recognizer and os.name != 'nt':
        return '', [], '', '后端未找到 Tesseract OCR，无法识别图片中的正文或表格。'
    image = directory / 'ocr.png'
    recognized = directory / 'recognized'
    resolution = min(300, 2300 * 72 / max(page.width, page.height))
    if not recognizer and len(page.images) == 1:
        original = page.images[0]
        if original.get('srcsize') and original['width'] >= .9 * page.width and original['height'] >= .9 * page.height:
            # Stay just below the original dimensions to avoid PDFium adding a pixel
            # when it rounds a floating-point page dimension up.
            native_resolution = 72 * max(original['srcsize']) / max(page.width, page.height)
            resolution = min(resolution, native_resolution - .0001)
    try:
        with page.to_image(resolution=resolution, antialias=True).original as raster:
            raster.save(image, dpi=(resolution, resolution))
    except (OSError, ValueError, PdfiumError):
        return '', [], '', '无法生成 OCR 所需的页面图像。'
    language = os.getenv('KG_OCR_LANG', 'chi_sim+eng')
    if not recognizer:
        try:
            from .kg_windows_ocr import text_layer

            layer = text_layer(image, page.width, page.height, language.split('+')[0])
        except ImportError:
            return '', [], '', '后端缺少 Windows OCR 组件或 Tesseract OCR，无法识别图片中的文字。'
        except TimeoutError:
            return '', [], '', '图片文字识别超时。'
        except (OSError, ValueError):
            return '', [], '', 'Windows OCR 运行失败。'
        if layer is None:
            return '', [], '', f'Windows 未安装 {language.split("+")[0]} 对应的 OCR 语言包。'
        source, grid_tables, formulas = layer
        text, tables, note = _read_ocr_layer(source)
        return text, grid_tables or tables, formulas, '' if grid_tables or formulas else note

    args = [recognizer, str(image), str(recognized), '-l', language, '--psm', '3']
    data_directory = os.getenv('KG_TESSDATA_DIR')
    if data_directory:
        args.extend(['--tessdata-dir', data_directory])
    try:
        result = subprocess.run([*args, 'pdf'], capture_output=True, timeout=30,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired:
        return '', [], '', '图片文字识别超时。'
    except OSError:
        return '', [], '', '无法启动 Tesseract OCR，请检查后端安装。'
    if b'Failed loading language' in result.stderr or b'Error opening data file' in result.stderr:
        return '', [], '', f'OCR 语言包 {language} 未安装或无法读取。'
    if result.returncode:
        return '', [], '', 'Tesseract OCR 运行失败。'
    text, tables, note = _read_ocr_layer(recognized.with_suffix('.pdf'))
    return text, tables, '', note


def _read_ocr_layer(source):
    with pdfplumber.open(source) as pdf:
        text, tables = _page_content(pdf.pages[0])
    return text, tables, '' if text.strip() or tables else 'OCR 未识别到可读文字。'


def _unruled_tables(page):
    tables = page.find_tables({'vertical_strategy': 'text', 'horizontal_strategy': 'text',
                               'min_words_vertical': 3})
    for table in tables:
        rows = [row for row in table.extract() if sum(bool((cell or '').strip()) for cell in row) >= 2]
        if len(rows) < 3 or len(rows[0]) < 2:
            continue
        first = [re.sub(r'\s+', '', cell or '') for cell in rows[0]]
        if not any(re.search(r'[A-Za-z\u4e00-\u9fff]', cell) for cell in first):
            continue
        has_relation_header = any(cell in {'关系', '谓词', 'predicate', 'relation'} for cell in first)
        body = [row for row in rows[1:] if not any(
            len((cell or '').strip()) > 42 or '。' in (cell or '') for cell in row)]
        numeric_columns = Counter(index for row in body for index, cell in enumerate(row) if
                                  re.fullmatch(r'[-+]?(?:\d+,)*\d+(?:\.\d+)?\s*(?:[%‰]|[A-Za-z/]+)?',
                                               (cell or '').strip()))
        if len(body) >= 0.8 * (len(rows) - 1) and (
                has_relation_header or any(index > 0 and count >= max(2, len(body) * 0.7)
                                           for index, count in numeric_columns.items())):
            yield table, rows


def _three_rule_tables(page):
    # Many reports use three horizontal rules and no vertical grid.
    bands = {}
    for edge in page.horizontal_edges:
        if edge['x1'] - edge['x0'] < 100:
            continue
        key = next((span for span in bands if abs(span[0] - edge['x0']) < 2
                    and abs(span[1] - edge['x1']) < 2), (edge['x0'], edge['x1']))
        bands.setdefault(key, []).append(edge['top'])
    for (left, right), rules in bands.items():
        rule_groups = []
        for top in sorted(rules):
            if rule_groups and top - rule_groups[-1] <= 2:
                continue
            rule_groups.append(top)
        for top, divider, bottom in zip(rule_groups, rule_groups[1:], rule_groups[2:]):
            if not (9 <= divider - top <= 42 and 12 <= bottom - divider <= 430):
                continue
            bounds = (left, top, right, bottom)
            content = page.crop(bounds)
            header_words = content.crop((left, top, right, divider)).extract_words(x_tolerance=5)
            header_words = sorted((word for word in header_words if word['text'].strip()), key=lambda word: word['x0'])
            if len(header_words) < 2 or max(word['top'] for word in header_words) - min(
                    word['top'] for word in header_words) > 6:
                continue
            centers = [(word['x0'] + word['x1']) / 2 for word in header_words]
            separators = [(a + b) / 2 for a, b in zip(centers, centers[1:])]
            if min(b - a for a, b in zip(centers, centers[1:])) < 12:
                continue
            words = content.crop((left, divider, right, bottom)).extract_words(x_tolerance=5)
            words.sort(key=lambda word: (word['top'], word['x0']))
            lines = []
            for word in words:
                if not lines or word['top'] - lines[-1][0]['top'] > 4:
                    lines.append([])
                lines[-1].append(word)
            body = []
            for line in lines:
                columns = [[] for _ in centers]
                for word in sorted(line, key=lambda word: word['x0']):
                    midpoint = (word['x0'] + word['x1']) / 2
                    index = sum(midpoint > separator for separator in separators)
                    columns[index].append(word['text'])
                body.append([' '.join(parts) for parts in columns])
            if len(body) >= 2 and median(sum(bool(cell) for cell in row) for row in body) >= 2:
                yield bounds, [[word['text'] for word in header_words], *body]


def _attach_chemical_digits(text, glyphs, digits):
    insertions = {}
    used = 0
    for digit in digits:
        if not digit['text'].isdigit():
            continue
        for molecule in CHEMICAL_SYMBOL.finditer(text):
            last = sum(not char.isspace() for char in text[:molecule.end()]) - 1
            if last >= len(glyphs):
                continue
            base = glyphs[last]
            if (base['text'] == molecule[0][-1] and digit['size'] < .85 * base['size']
                    and 0 < digit['top'] - base['top'] < .8 * base['size']
                    and abs(digit['x0'] - base['x1']) <= .2 * base['size']):
                insertions[molecule.end()] = digit['text']
                used += 1
                break
    for offset, number in sorted(insertions.items(), reverse=True):
        text = text[:offset] + number + text[offset:]
    return text, used


def _definition_subscript(base, candidates):
    index = []
    for char in candidates:
        previous = index[-1] if index else base
        # Italic base glyphs (e.g. italic E, AD, EF) can overhang the first subscript by up to ~0.55em.
        max_gap = .60 * base['size'] if not index else .35 * base['size']
        if (not SUBSCRIPT_GLYPH.fullmatch(char['text']) or not .45 * base['size'] <= char['size'] < .86 * base['size']
                or not .12 * base['size'] <= char['top'] - base['top'] < .85 * base['size']
                or abs(char['x0'] - previous['x1']) > max_gap):
            break
        index.append(char)
    return index


def _restore_definition_subscripts(lines):
    pending = iter(enumerate(lines))
    for position, line in pending:
        match = DEFINITION_HEAD.match(line['text'])
        if not match:
            yield line
            continue
        stem = match['stem']
        glyphs = [char for char in line['chars'] if char['text'].strip()]
        if len(glyphs) <= len(stem):
            yield line
            continue
        base, tail = glyphs[len(stem) - 1], glyphs[len(stem):]
        index = _definition_subscript(base, tail)
        detached = []
        offset = match.end()
        if index:
            remaining = len(index)
            while remaining and offset < len(line['text']):
                remaining -= not line['text'][offset].isspace()
                offset += 1
        elif position + 1 < len(lines) and DEFINITION_BODY.match(line['text'], offset):
            following = [char for char in lines[position + 1]['chars'] if char['text'].strip()]
            index = _definition_subscript(base, following)
            detached = following[len(index):]
        suffix = ''.join(char['text'] for char in index)
        body = DEFINITION_BODY.match(line['text'], offset)
        if not (body and re.fullmatch(r'[\w]+(?:[,−-][\w]+)*', suffix) and len(suffix) <= 45):
            yield line
            continue
        inline = offset > match.end()
        meaning_glyphs = tail[len(index):] if inline else tail
        meaning, used = _attach_chemical_digits(line['text'][offset:], meaning_glyphs, detached)
        if used != len(detached):
            yield line
            continue
        if not inline:
            next(pending)
        first_meaning = next((g for g in meaning_glyphs if not re.fullmatch(r'[—–－\-:：\s]', g['text'])), meaning_glyphs[0])
        yield {**line, 'text': stem + '_{' + suffix + '} ' + meaning.lstrip(),
               'definition_left': first_meaning['x0']}


def _restore_formula_scripts(lines):
    """Recover PDF formula inline superscripts (e.g. 10^{-6}) and detached small-font subscript lines (e.g. AD_{i}, E_{燃烧})."""
    result = []
    idx = 0
    total = len(lines)
    while idx < total:
        line = lines[idx]
        text = line['text']
        chars = [c for c in line.get('chars') or [] if c.get('text') and c['text'].strip()]
        if not chars or not FORMULA_CONTENT.search(text):
            result.append(line)
            idx += 1
            continue

        # Identify typical main formula glyph size (exclude large ∑ and tiny scripts)
        math_sizes = sorted(c['size'] for c in chars if not re.fullmatch(r'[…\.·•]', c['text']))
        if not math_sizes:
            result.append(line)
            idx += 1
            continue
        main_size = median(math_sizes)
        if main_size < 7:
            result.append(line)
            idx += 1
            continue

        # Collect up to 2 immediately following detached subscript lines (and any small numeric fraction stacked at a trailing operator)
        sub_tokens = []  # list of (x0, x1, top, token_text)
        denom_tokens = []  # main-size numeric tokens on the line below (e.g. "12" under fraction bar)
        consumed = 0
        while idx + 1 + consumed < total and consumed < 2:
            nxt = lines[idx + 1 + consumed]
            nchars = [c for c in nxt.get('chars') or [] if c.get('text') and c['text'].strip()]
            if not nchars:
                break
            dy = nxt['top'] - line['top']
            if not (0.12 * main_size <= dy <= 1.85 * main_size):
                break
            small_chars = [c for c in nchars if c['size'] <= 0.76 * main_size and SUBSCRIPT_GLYPH.fullmatch(c['text'])]
            other_chars = [c for c in nchars if c not in small_chars]
            # Allow a mixed line ONLY if every non-small char is a pure digit (e.g. denominator "12" sharing baseline with "i i i")
            if small_chars and (not other_chars or all(c['text'].isdigit() for c in other_chars)):
                small_sorted = sorted(small_chars, key=lambda c: c['x0'])
                cur = [small_sorted[0]]
                for ch in small_sorted[1:]:
                    if ch['x0'] - cur[-1]['x1'] <= 0.38 * main_size:
                        cur.append(ch)
                    else:
                        sub_tokens.append((cur[0]['x0'], cur[-1]['x1'], cur[0]['top'], ''.join(x['text'] for x in cur)))
                        cur = [ch]
                sub_tokens.append((cur[0]['x0'], cur[-1]['x1'], cur[0]['top'], ''.join(x['text'] for x in cur)))
                if other_chars:
                    osorted = sorted(other_chars, key=lambda c: c['x0'])
                    denom_tokens.append((osorted[0]['x0'], osorted[-1]['x1'], ''.join(x['text'] for x in osorted)))
                consumed += 1
            else:
                break

        # Detect a short stacked numeric fraction (e.g. 44 above / 12 below) right after a trailing operator like "×"
        stacked_frac = None
        if denom_tokens and result:
            prev_line = result[-1]
            prev_txt = prev_line['text'].strip()
            if re.fullmatch(r'\d{1,4}', prev_txt) and 0 < line['top'] - prev_line['top'] <= 1.5 * main_size:
                pchars = [c for c in prev_line.get('chars') or [] if c.get('text') and c['text'].strip()]
                if pchars:
                    px_mid = (pchars[0]['x0'] + pchars[-1]['x1']) / 2
                    for dx0, dx1, dtxt in denom_tokens:
                        if abs(px_mid - (dx0 + dx1) / 2) <= 1.5 * main_size:
                            stacked_frac = (px_mid, f'({prev_txt}/{dtxt})')
                            break

        # Rebuild formula text from chars, attaching inline superscripts AND detached subscript tokens
        # First detect inline superscripts (small raised glyphs right after digit/letter/closing paren)
        rebuilt = []
        sup_buf = []
        base_positions = []  # (rebuilt_index_end, char) for attaching detached subscripts

        def flush_sup():
            nonlocal sup_buf
            if sup_buf:
                sup_txt = ''.join(sup_buf).replace('−', '-')
                rebuilt.append('^{' + sup_txt + '}')
                sup_buf = []

        last_main = None
        for ch in chars:
            t = ch['text']
            is_small = ch['size'] <= 0.76 * main_size
            is_raised = (
                is_small and last_main is not None
                and ch['bottom'] <= last_main['bottom'] - 0.20 * main_size
                and ch['x0'] - (last_main['x1'] if not sup_buf else prev_ch['x1']) <= 0.45 * main_size
                and re.fullmatch(r'[0-9A-Za-z+\-−]', t)
            )
            if is_raised:
                sup_buf.append(t)
                prev_ch = ch
                continue
            flush_sup()
            # Preserve spaces between separated tokens
            if last_main is not None and ch['x0'] - prev_ch['x1'] > 0.30 * main_size:
                rebuilt.append(' ')
            rebuilt.append(t)
            pos_idx = len(rebuilt) - 1
            if not is_small:
                last_main = ch
            if re.fullmatch(r'[A-Za-zΑ-Ωα-ω∑]', t) and not is_small:
                base_positions.append((pos_idx, ch))
            prev_ch = ch
        flush_sup()

        # Attach each detached subscript token to its nearest preceding base symbol (or ∑ above it)
        if sub_tokens and base_positions:
            insertions = {}
            used_tokens = 0
            for sx0, sx1, stop, stxt in sub_tokens:
                scenter = (sx0 + sx1) / 2
                best = None
                for pos_idx, bch in base_positions:
                    if bch['text'] == '∑':
                        # Summation index sits centered below ∑
                        if bch['x0'] - 0.5 * main_size <= scenter <= bch['x1'] + 0.5 * main_size and stop >= bch['top'] + 0.5 * main_size:
                            dist = abs(scenter - (bch['x0'] + bch['x1']) / 2)
                            if best is None or dist < best[0]:
                                best = (dist, pos_idx)
                    else:
                        # Regular variable subscript sits immediately to the right of its base glyph
                        dx = sx0 - bch['x1']
                        if -0.25 * main_size <= dx <= 0.55 * main_size:
                            dist = abs(dx)
                            if best is None or dist < best[0]:
                                best = (dist, pos_idx)
                if best is not None:
                    insertions[best[1]] = '_{' + stxt + '}'
                    used_tokens += 1
            if used_tokens == len(sub_tokens):
                final_parts = []
                for i_part, part in enumerate(rebuilt):
                    final_parts.append(part)
                    if i_part in insertions:
                        final_parts.append(insertions[i_part])
                joined_text = ''.join(final_parts)
                if stacked_frac:
                    # Insert stacked numeric fraction right after the dangling operator before leader dots
                    joined_text = re.sub(
                        r'([=×*÷/+−\-])\s*(?=[…\.·•]{3,}|$)',
                        lambda m: m.group(1) + ' ' + stacked_frac[1] + ' ',
                        joined_text,
                        count=1,
                    )
                    result.pop()
                result.append({**line, 'text': joined_text})
                idx += 1 + consumed
                continue
            # If not all tokens matched (e.g. 2D fraction line), keep inline superscript fix but don't swallow unrelated lines
            result.append({**line, 'text': ''.join(rebuilt)})
            idx += 1
            continue

        result.append({**line, 'text': ''.join(rebuilt)})
        idx += 1
    return result


def _restore_inline_subscripts(lines):
    restored = []
    for line in lines:
        number = line['text'].strip()
        if restored and re.fullmatch(r'\d{1,2}', number):
            previous = restored[-1]
            body = previous['text']
            glyphs = [char for char in previous['chars'] if char['text'].strip()]
            digit = next(char for char in line['chars'] if char['text'].strip())
            repaired, used = _attach_chemical_digits(body, glyphs, [{**digit, 'text': number}])
            if used:
                previous['text'] = repaired
            else:
                restored.append(line)
        else:
            restored.append(line)
    return restored


def _grid_rows(table):
    rows = table.extract()
    active_cells = {}
    # A missing cell inherits text only when a physical cell above it spans this row.
    for row, geometry in zip(rows, table.rows):
        for column, cell in enumerate(geometry.cells):
            if cell is not None:
                active_cells[column] = cell[3], row[column]
            elif column in active_cells:
                bottom, value = active_cells[column]
                if geometry.bbox[1] + .5 < bottom:
                    row[column] = value
    return rows


def _has_table_structure(rows):
    occupied = [[re.sub(r'\s+', '', cell or '') for cell in row] for row in rows]
    paired = [row for row in occupied if sum(bool(cell) for cell in row) >= 2]
    if len(paired) < 2:
        return False
    return any(len({cell for cell in row if cell}) > 1 for row in paired) and not all(
        sum(cell.count('。') for cell in row) >= 2 for row in paired
    )


def _nearby_right_margin(lines, index, fallback):
    anchor = lines[index]
    height = anchor['height']
    edges = [line['x1'] for line in lines[max(0, index - 3):index + 5]
             if line['prose'] and abs(line['height'] - height) <= .25 * height
             and abs(line['x0'] - anchor['x0']) <= 2.6 * height
             and abs(line['top'] - anchor['top']) <= 8 * height
             and line['x1'] - line['x0'] >= 9 * height]
    edges.sort()
    return edges[2 * (len(edges) - 1) // 3] if len(edges) >= 3 else fallback


def _page_content(page):
    chars = page.dedupe_chars()
    source_lines = [line['text'].strip() for line in chars.extract_text_lines(return_chars=False)]
    if (any(CONTENTS_TITLE.fullmatch(line) for line in source_lines[:6])
            and sum(bool(CONTENTS_ENTRY.search(line)) for line in source_lines[1:]) >= 2):
        return '目录', []
    pairs = [(table.bbox, rows) for table in chars.find_tables()
             if _has_table_structure(rows := _grid_rows(table))]
    for bounds, rows in _three_rule_tables(chars):
        left, top, right, bottom = bounds
        if not any(max(left, x0) < min(right, x1) and max(top, y0) < min(bottom, y1) for (x0, y0, x1, y1), _ in pairs):
            pairs.append((bounds, rows))
    if not pairs:
        pairs = [(table.bbox, rows) for table, rows in _unruled_tables(chars)]
    pairs.sort(key=lambda pair: (pair[0][1], pair[0][0]))
    boxes = [bounds for bounds, rows in pairs if rows]
    body = chars.filter(lambda obj: obj['object_type'] != 'char' or not any(
        x0 <= (obj['x0'] + obj['x1']) / 2 <= x1 and
        top <= (obj['top'] + obj['bottom']) / 2 <= bottom
        for x0, top, x1, bottom in boxes))
    lines = list(_restore_definition_subscripts(_restore_formula_scripts(_restore_inline_subscripts(body.extract_text_lines()))))
    last_index = 0
    for index, line in enumerate(lines):
        text = line['text'].strip()
        line['height'] = line['bottom'] - line['top']
        line['prose'] = not (SECTION_LABEL.match(text) or FORMULA_CONTENT.search(text)) and (
            len(re.findall(r'[\u4e00-\u9fff]', text)) >= 4 or len(re.findall(r'[A-Za-z]{2,}', text)) >= 4)
    # Estimate the printed body margins and line spacing from this page's own text geometry.
    long_edges = sorted(line['x1'] for line in lines if line['prose'] and line['x1'] - line['x0'] >= page.width * .38)
    right_margin = long_edges[4 * (len(long_edges) - 1) // 5] if len(long_edges) >= 2 else page.bbox[0] + page.width * .92
    leading = [
        following['top'] - before['top'] for before, following in zip(lines, lines[1:])
        if before['prose'] and following['prose']
        and abs(following['x0'] - before['x0']) <= 2.5 * before['height']
        and before['height'] <= following['top'] - before['top'] <= 2.2 * before['height']
    ]
    typical_leading = median(leading) if leading else None
    logical_lines = []
    previous = None
    for line in lines:
        text = line['text'].strip()
        if not text:
            continue
        label = EQUATION_LABEL.search(text)
        if label and re.search(r'[=<>≤≥]', text[:label.start()]):
            # PDF text extraction can collapse a large gap between the equation and its right-hand number.
            glyphs = [char for char in line['chars'] if char['text'].strip()]
            tail = len(re.sub(r'\s+', '', label[0]))
            if len(glyphs) > tail:
                gap = glyphs[-tail]['x0'] - glyphs[-tail - 1]['x1']
                if gap >= max(4 * glyphs[-tail]['size'], page.width * .07):
                    text = text[:label.start()].rstrip()
        if previous:
            # Keep the existing continuation for generated PDFs whose equations wrap.
            step = line['top'] - previous['top']
            offset = line['x0'] - previous['x0']
            size = previous['height']
            continued_markup = any(logical_lines[-1].count(opening) > logical_lines[-1].count(closing) and closing in text
                                   for opening, closing in (('《', '》'), ('（', '）'), ('(', ')')))
            local_margin = _nearby_right_margin(lines, last_index, right_margin)
            is_def_start = (
                line.get('definition_left') is not None
                or bool(re.match(r'^[A-Za-zΑ-Ωα-ω][A-Za-z0-9]*(?:_\{[^{}]+\})?\s*[—–－:：]', text))
            )
            continues_prose = (previous['prose'] and line['prose'] and not is_def_start
                and previous.get('definition_left') is None
                and abs(size - line['height']) <= .25 * size
                and (continued_markup or abs(previous['x1'] - local_margin) <= max(1.35 * size, page.width * .02))
                and -2.6 * size <= offset <= .8 * size
                and .8 * size <= step <= min(2.3 * size, 1.23 * (typical_leading or 1.9 * size)))
            continues_equation = (FORMULA_CONTENT.search(logical_lines[-1])
                and previous['x1'] >= page.bbox[0] + page.width * .92 and abs(offset) <= 12
                and 0 < step <= 1.65 * size and not FORMULA_CONTENT.search(text))
            definition_left = previous.get('definition_left')
            continues_definition = (definition_left is not None and abs(line['x0'] - definition_left) <= 1.1 * size
                                    and .7 * size <= step <= 2.5 * size and re.match(r'[\u4e00-\u9fff(（]', text)
                                    and not SECTION_LABEL.match(text))
        if previous and (continues_prose or continues_equation or continues_definition) and not PROSE_END.search(logical_lines[-1]):
            # CJK line wraps do not introduce spaces inside words or book titles.
            cjk_join = re.match(r'[\u4e00-\u9fff》、，。；）]', text) or logical_lines[-1].endswith(('《', '（'))
            joiner = '' if cjk_join else ' '
            logical_lines[-1] += joiner + text
            if continues_definition:
                line['definition_left'] = definition_left
        else:
            logical_lines.append(text)
        previous = line
        last_index = index
    return '\n'.join(logical_lines), [rows for _, rows in pairs if rows]


def _sideways_rotation(page):
    glyphs = [char for char in page.chars if char['text'].strip()]
    angles = Counter()
    for char in glyphs:
        a, b = char['matrix'][:2]
        if not char['upright'] and abs(b) > 2 * abs(a):
            angles[90 if b > 0 else 270] += 1
    return next((angle for angle, count in angles.items() if count >= max(12, .7 * len(glyphs))), 0)


def _rotated_page_content(reader, index, angle):
    buffer = io.BytesIO()
    with PdfDocument.new() as normalized:
        normalized.import_pages(reader, pages=[index])
        page = normalized[0]
        page.set_rotation((page.get_rotation() + angle) % 360)
        page.close()
        normalized.save(buffer)
    buffer.seek(0)
    with pdfplumber.open(buffer) as normalized:
        return _page_content(normalized.pages[0])


def _inherit_table_header(previous, tables):
    if not previous or not previous.tables or not tables:
        return None
    prior, current = previous.tables[-1], tables[0]
    if len(prior) < 2 or len(current) < 2:
        return None
    header = prior[0]
    if not SEQUENCE_HEADER.fullmatch((header[0] or '').strip()):
        return None
    candidates = [prior[-1], current[0], current[1]]
    if len(header) < 2 or any(len(row) != len(header) for row in candidates):
        return None
    sequence = [(row[0] or '').strip() for row in candidates]
    if not all(re.fullmatch(r'\d{1,8}', cell) for cell in sequence):
        return None
    last, first, second = map(int, sequence)
    if (first, second) != (last + 1, last + 2) or not all(
            re.search(r'[A-Za-z\u4e00-\u9fff]', row[1] or '') for row in current[:2]):
        return None
    tables[0] = [header, *current]
    return previous.continuation_header_page if len(previous.tables) == 1 and previous.continuation_header_page else previous.number


def iter_pdf_pages(data, warnings):
    """Yield the page count before processing, then yield each parsed page with that count."""
    with (pdfplumber.open(io.BytesIO(data)) as pdf,
          tempfile.TemporaryDirectory(prefix='kg-pdf-') as temporary, ExitStack() as resources):
        total = len(pdf.pages)
        if total > MAX_PAGES:
            raise DocumentError(f'PDF 超过 {MAX_PAGES} 页，请拆分后重新上传。')
        yield None, total
        directory = Path(temporary)
        recognizer = _tesseract_executable()
        formula_ocr_pages = 0
        reader = None
        previous = None
        for number, page in enumerate(pdf.pages, 1):
            try:
                rotation = _sideways_rotation(page)
                if rotation:
                    if reader is None:
                        reader = resources.enter_context(PdfDocument(data))
                    text, tables = _rotated_page_content(reader, number - 1, rotation)
                else:
                    text, tables = _page_content(page)
                formula_text = ''
                if not text.strip() and not tables and page.images:
                    text, tables, formula_text, note = _ocr_page(page, directory, recognizer)
                    if note:
                        warnings.append(f'第 {number} 页：{note}')
                elif sum(1 for char in page.chars if 'math' in char['fontname'].lower()
                         and (not char['text'] or '�' in char['text'])) >= 3:
                    if formula_ocr_pages < 12 and (recognizer or os.name == 'nt'):
                        ocr_text, _, formulas, note = _ocr_page(page, directory, recognizer)
                        formula_text = '\n'.join(filter(None, (ocr_text, formulas)))
                        formula_ocr_pages += 1
                        warnings.append(f'第 {number} 页：{note or "公式字形不完整，已尝试 OCR，结果需校对。"}')
                    else:
                        warnings.append(f'第 {number} 页：部分公式字形无法恢复，公式三元组可能不完整。')
                header_page = _inherit_table_header(previous, tables)
                previous = PageContent(number, text, tables, formula_text, header_page)
            finally:
                page.close()
            yield previous, total


def read_pdf(data):
    warnings = []
    pages = [page for page, _ in iter_pdf_pages(data, warnings) if page is not None]
    return pages, warnings
