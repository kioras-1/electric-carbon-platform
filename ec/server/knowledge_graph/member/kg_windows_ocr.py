"""Use the Windows OCR engine to recover positioned text from a raster page."""

import asyncio
import io
import re
import unicodedata
from math import ceil, floor
from statistics import median

from PIL import Image, ImageOps
from reportlab.pdfgen.canvas import Canvas
from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import Buffer

from .kg_document import normalize_math_glyphs


_LANGUAGES = {'chi_sim': 'zh-hans', 'chi_tra': 'zh-hant', 'eng': 'en'}
_NUMERIC = re.compile(r'[+-]?\d+(?:\.\d+)?(?:\s*(?:[%‰]|[A-Za-z][A-Za-z0-9./^ -]*))?')
_CJK = r'\u4e00-\u9fff'
_COMPARISON = re.compile(r'[=<>≤≥≠]')


def _engine(language):
    tag = _LANGUAGES.get(language, language.lower())
    preferred = next((item for item in OcrEngine.available_recognizer_languages
                      if item.language_tag.lower() == tag or item.language_tag.lower().startswith(tag + '-')), None)
    return OcrEngine.try_create_from_language(preferred) if preferred else None


async def _ocr_pixels(engine, image):
    raw = image.convert('RGBA').tobytes('raw', 'BGRA')
    buffer = Buffer(len(raw))
    buffer.length = len(raw)
    memoryview(buffer)[:] = raw
    with SoftwareBitmap.create_copy_from_buffer(buffer, BitmapPixelFormat.BGRA8,
            image.width, image.height, BitmapAlphaMode.PREMULTIPLIED) as bitmap:
        return await engine.recognize_async(bitmap)


def _grids(gray):
    """Find upright tables whose row rules are joined by visible column borders."""
    pixels = gray.point(lambda value: int(value < 225)).tobytes()
    dark = [pixels[offset:offset + gray.width] for offset in range(0, len(pixels), gray.width)]
    minimum = max(90, int(gray.width * .18))
    horizontal_rule = re.compile(rb'\x01{' + str(minimum).encode('ascii') + rb',}')
    bands = {}
    for y, row in enumerate(dark):
        for run in horizontal_rule.finditer(row):
            left, right = run.span()
            span = next((span for span in bands if abs(span[0] - left) <= 3 and abs(span[1] - right) <= 3),
                        (left, right))
            rows = bands.setdefault(span, [])
            if not rows or y - rows[-1] > 3:
                rows.append(y)
    grids = []
    for (left, right), rows in bands.items():
        start = 0
        for end in range(1, len(rows) + 1):
            if end < len(rows):
                strip = dark[rows[end - 1]:rows[end]]
                sides = (bytes(b'\x01' in line[a:b] for line in strip)
                         for a, b in ((left, left + 4), (right - 4, right)))
                if all(sum(side) >= .68 * len(side) and
                       max((len(gap.group()) for gap in re.finditer(rb'\x00+', side)), default=0)
                       <= max(7, len(side) * .13)
                       for side in sides):
                    continue
            levels = rows[start:end]
            start = end
            if len(levels) < 3:
                continue
            strip = dark[levels[0]:levels[-1] + 1]
            vertical = bytes(sum(line[x] for line in strip) >= .68 * len(strip) for x in range(left, right))
            columns = [left + (run.start() + run.end() - 1) // 2 for run in re.finditer(rb'\x01+', vertical)]
            if len(columns) >= 3 and (len(columns) - 1) * (len(levels) - 1) <= 300:
                grids.append((columns, levels))
    return sorted(grids, key=lambda grid: (grid[1][0], grid[0][0]))


def _clean_cell(text):
    text = unicodedata.normalize('NFKC', text).strip()
    text = re.sub(r'(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])', '', text)
    text = re.sub(r'(?<=\d)\s*\.\s*(?=\d)', '.', text)
    text = re.sub(r'(?<=\d)\s+(?=[%‰])', '', text)
    text = re.sub(r'\b(kg|g|t)\s*C[O0]2\b', r'\1 CO2', text, flags=re.I)
    for opening, closing in [('《', '》'), ('[', ']')]:
        if closing not in text and text.startswith(opening):
            text = text[1:].strip()
    return text.strip('|，,。、 ')


def _scaled_sample(image, scale):
    sample = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    return ImageOps.expand(sample, border=8, fill=255)


async def _ocr_cell(gray, box, engine, english):
    left, top, right, bottom = box
    if right - left < 9 or bottom - top < 9:
        return ''
    margin = min(6, (right - left) // 4)
    cell = gray.crop((left + margin, top + 3, right - margin, bottom - 3))
    content = cell.point(lambda value: 255 if value < 175 else 0).getbbox()
    if not content:
        return ''
    crop = ImageOps.expand(cell.crop(content), border=(12, 8, 45, 8), fill=255)
    if english:
        short = cell.crop((0, 0, min(cell.width, 102), cell.height))
        if content[2] <= short.width:
            numeric = _clean_cell((await _ocr_pixels(english, _scaled_sample(short, 1))).text)
            if _NUMERIC.fullmatch(numeric) and numeric.endswith(('%', '‰')):
                return numeric
        # A larger image can preserve a decimal point or disambiguate a unit.
        for scale in (2, 4):
            if max(cell.size) * scale + 16 > OcrEngine.max_image_dimension:
                continue
            sample = _scaled_sample(cell, scale)
            numeric = _clean_cell((await _ocr_pixels(english, sample)).text)
            if _NUMERIC.fullmatch(numeric):
                return numeric
        if max(crop.size) * 2 <= OcrEngine.max_image_dimension:
            sample = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.LANCZOS)
            numeric = _clean_cell((await _ocr_pixels(english, sample)).text)
            if _NUMERIC.fullmatch(numeric):
                return numeric
    for scale in (1, 2, 4):
        if max(cell.size) * scale + 16 > OcrEngine.max_image_dimension:
            continue
        text = _clean_cell((await _ocr_pixels(engine, _scaled_sample(cell, scale))).text)
        if text:
            return text
    if max(crop.size) * 2 <= OcrEngine.max_image_dimension:
        text = _clean_cell((await _ocr_pixels(engine, _scaled_sample(crop, 2))).text)
        if text:
            return text
    crop.thumbnail((OcrEngine.max_image_dimension, OcrEngine.max_image_dimension))
    return _clean_cell((await _ocr_pixels(engine, crop)).text)


def _formula_string(text):
    text = normalize_math_glyphs(text)
    text = re.sub(rf'(?<=[{_CJK}])\s+(?=[{_CJK}])', '', text)
    text = re.sub(r'(?<=\d)\s*\.\s*(?=\d)', '.', text)
    text = re.sub(r'(?<![A-Za-z0-9])C[O0]2\s*(?=排放)', 'CO2', text)
    text = re.sub(rf'(?<=[{_CJK}])\s+(?=CO2排放)', '', text)
    return re.sub(r'^([^=<>:]{1,35}(?:公式|方程|表达式))\s*,\s*', r'\1: ', text).strip()


def _restore_division_tokens(full_page, enlarged):
    # Only recover an operator when both readings agree on the operand and the
    # visible digits. A slash and the next digit can look like one character.
    for match in re.finditer(rf'([{_CJK}]{{2,}})\s*/\s*(\d+)\s*\)', full_page):
        operand, number = match.groups()
        pattern = rf'{operand}\s*[刀刁乃]\s*(\d+)\s*\)'
        enlarged = re.sub(pattern, lambda token: f'{operand}/{number})'
                          if number.endswith(token[1]) else token[0], enlarged, count=1)
    return enlarged


async def _recover_formulas(gray, engine, lines):
    from .kg_extract import _formula_tree, _math

    rows = []
    for words in lines:
        boxes = [box for _, box in words]
        text = _formula_string(' '.join(word for word, _ in words))
        rows.append((text, min(b.x for b in boxes), min(b.y for b in boxes),
                     max(b.x + b.width for b in boxes), max(b.y + b.height for b in boxes)))
    kept, formulas = [], []
    index = 0
    while index < len(rows):
        original, left, top, right, bottom = rows[index]
        if not (_COMPARISON.search(original) and re.search(rf'[{_CJK}]', original)) or len(formulas) >= 48:
            kept.append(lines[index])
            index += 1
            continue
        tail = ''
        last = index
        while last + 1 < len(rows) and last - index < 3:
            _, x, y, end, base = rows[last]
            continuation, next_x, next_y, _, _ = rows[last + 1]
            if (end < .9 * gray.width or abs(next_x - x) > base - y or not 0 < next_y - y <= 1.8 * (base - y)
                    or re.search(r'[=<>≤≥≠。；;:：，,]', continuation)):
                break
            if not re.search(r'[×*/÷+\-]', continuation) and not re.fullmatch(rf'[{_CJK}]{{1,5}}', continuation):
                break
            tail += continuation
            last += 1
        selected = original + tail
        if not _formula_tree(_math(selected)):
            crop = gray.crop((max(0, floor(left) - 4), max(0, floor(top) - 4),
                              min(gray.width, ceil(right) + 4), min(gray.height, ceil(bottom) + 4)))
            scale = min(2, (OcrEngine.max_image_dimension - 16) / max(crop.size))
            enlarged = _formula_string((await _ocr_pixels(engine, _scaled_sample(crop, scale))).text)
            selected = _restore_division_tokens(original, enlarged) + tail if enlarged else ''
        if not _formula_tree(_math(selected)):
            kept.append(lines[index])
            index += 1
        else:
            formulas.append(selected)
            index = last + 1
    return kept, '\n'.join(formulas)


async def _recognize(image, language):
    engine = _engine(language)
    if engine is None:
        return None
    gray = image.convert('L')
    grids = _grids(gray)
    english = _engine('eng') if grids and language != 'eng' else None
    tables, regions = [], []
    async with asyncio.timeout(30):
        result = await _ocr_pixels(engine, gray)
        for columns, levels in grids:
            table = []
            for row, (top, bottom) in enumerate(zip(levels, levels[1:])):
                table.append([await _ocr_cell(gray, (left, top, right, bottom), engine,
                    english if row and column else None)
                    for column, (left, right) in enumerate(zip(columns, columns[1:]))])
            if sum(bool(cell) for cell in table[0]) >= 2 and any(sum(bool(cell) for cell in row) >= 2 for row in table[1:]):
                tables.append(table)
                regions.append((columns[0], levels[0], columns[-1], levels[-1]))
        lines = []
        for line in result.lines:
            words = []
            for word in line.words:
                box = word.bounding_rect
                x, y = box.x + box.width / 2, box.y + box.height / 2
                if not any(left <= x <= right and top <= y <= bottom for left, top, right, bottom in regions):
                    words.append((word.text, box))
            if words:
                lines.append(words)
        lines, formulas = await _recover_formulas(gray, engine, lines)
        return lines, tables, formulas


def text_layer(image, page_width, page_height, language):
    with Image.open(image) as raster:
        result = asyncio.run(_recognize(raster, language))
        width, height = raster.size
    if result is None:
        return None
    lines, tables, formulas = result
    scale_x, scale_y = page_width / width, page_height / height
    output = io.BytesIO()
    pdf = Canvas(output, pagesize=(page_width, page_height))
    positioned = pdf.beginText()
    positioned.setTextRenderMode(3)
    for line in lines:
        size = max(median(box.height for _, box in line) * scale_y, 1)
        baseline = page_height - median(box.y + box.height for _, box in line) * scale_y
        positioned.setFont('STSong-Light', size)
        for word, box in line:
            natural_width = pdf.stringWidth(word, 'STSong-Light', size)
            if natural_width and box.width > 0:
                positioned.setHorizScale(100 * box.width * scale_x / natural_width)
                positioned.setTextOrigin(box.x * scale_x, baseline)
                positioned.textOut(word)
    pdf.drawText(positioned)
    pdf.save()
    output.seek(0)
    return output, tables, formulas
