"""Local document extraction and explicit dispatch-field preview; never invent missing fields."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata
import zipfile

MAX_BYTES=16*1024*1024
NUMBER=r'([0-9]+(?:\.[0-9]+)?)'

def ocr_image(content):
    from PIL import Image,ImageOps
    with Image.open(io.BytesIO(content)) as image:
        if image.width*image.height>25_000_000:raise ValueError('图片像素过大，请缩小至 2500 万像素以内')
        image=ImageOps.exif_transpose(image).convert('RGB')
        if max(image.size)>3000:image.thumbnail((3000,3000))
        with tempfile.TemporaryDirectory(prefix='dispatch-ocr-') as folder:
            path=Path(folder)/'page.png';image.save(path)
            if os.name!='nt':raise ValueError('当前图片识别使用 Windows 本地 OCR；此运行环境尚未配置 OCR')
            script=Path(__file__).with_name('windows_ocr.ps1')
            command='$ImagePath=$env:DISPATCH_OCR_IMAGE;\n'+script.read_text(encoding='utf-8').split('\n',1)[1]
            result=subprocess.run([str(Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'),
                '-NoProfile','-NonInteractive','-Command',command],env=dict(os.environ,DISPATCH_OCR_IMAGE=str(path)),
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=50,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if result.returncode:raise ValueError('本地 OCR 未能识别图片，请使用清晰图片或可复制文字的 PDF / Word')
            return json.loads(result.stdout.decode('utf-8-sig'))['text']

def extract(content,filename):
    suffix=Path(filename).suffix.lower()
    if not content or len(content)>MAX_BYTES:raise ValueError('文件不能为空，且不能超过 16 MB')
    if suffix=='.pdf':
        import fitz
        try:document=fitz.open(stream=content,filetype='pdf')
        except Exception as error:raise ValueError('PDF 无法读取或已损坏') from error
        with document:
            if document.needs_pass:raise ValueError('请上传未加密的 PDF')
            if len(document)>10:raise ValueError('单次最多读取 10 页 PDF，请先拆分文件')
            pages=[];used_ocr=False
            for page in document:
                text=page.get_text(sort=True)
                if len(text.strip())<15:
                    text=ocr_image(page.get_pixmap(matrix=fitz.Matrix(1.5,1.5)).tobytes('png'));used_ocr=True
                pages.append(text)
            return '\n'.join(pages),'PDF 文字与 OCR' if used_ocr else 'PDF 文字提取'
    if suffix=='.docx':
        from docx import Document
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if sum(info.file_size for info in archive.infolist())>64*1024*1024:raise ValueError('Word 解压后过大')
            doc=Document(io.BytesIO(content))
        except (zipfile.BadZipFile,KeyError) as error:raise ValueError('Word 文件无效，请使用 .docx 格式') from error
        # XML order preserves paragraphs and tables and avoids losing table fields.
        from docx.oxml.ns import qn
        lines=[]
        for block in doc.element.body:
            if block.tag==qn('w:p'):
                lines.append(''.join(node.text or '' for node in block.iter(qn('w:t'))))
            elif block.tag==qn('w:tbl'):
                for row in block.iter(qn('w:tr')):
                    lines.append(' '.join(''.join(node.text or '' for node in cell.iter(qn('w:t'))) for cell in row.findall(qn('w:tc'))))
        return '\n'.join(lines),'Word 段落与表格提取'
    if suffix in ('.png','.jpg','.jpeg','.bmp','.webp'):
        return ocr_image(content),'图片文字识别（Windows OCR）'
    if suffix in ('.txt','.csv','.json'):
        try:return content.decode('utf-8-sig'),'文本读取'
        except UnicodeDecodeError:raise ValueError('文本文件请使用 UTF-8 编码')
    raise ValueError('支持 PDF、Word（.docx）、PNG/JPG/BMP/WebP 图片及 UTF-8 文本；旧版 .doc 请另存为 .docx')

def parse_text(text,snapshot):
    text=unicodedata.normalize('NFKC',text)
    text=text.replace('\r\n','\n').replace('\r','\n')
    # OCR may split decimal punctuation and identifiers into separate words.
    text=re.sub(r'(?<=\d)\s*[.·]\s*(?=\d)', '.',text)
    text=re.sub(r'(?i)\b(?:plant|pIant)\s*[-一]\s*(\d{2})',r'plant-\1',text)
    text=re.sub(r'(?i)\bunit\s*[-一]\s*(\d{2})\s*-\s*(thermal|hydro|wind|solar)',r'unit-\1-\2',text)
    if len(text)>200000:raise ValueError('文字过多，请精简至 20 万字以内')
    result={};recognized=[];warnings=[]
    demand=re.findall(r'(?:demand[_\s]*kwh|需求电量|调度需求|用电需求)\s*[:=：]?\s*'+NUMBER,text,re.I)
    if demand:
        if len(set(demand))>1:warnings.append('检测到多个不同需求值，请明确本次需求后再确认')
        else:result['demand_kwh']=float(demand[0]);recognized.append('需求电量')
    for key,collection,id_key in [('unit_limits','unit_periods','unit_id'),('plant_limits','plant_periods','plant_id')]:
        for row in snapshot[collection]:
            eid=row[id_key]
            pattern=re.escape(eid)+r'[ \t]*[:=,| \t][ \t]*'+NUMBER+r'[ \t,|;]+?'+NUMBER+r'[ \t]*(?:kwh)?[ \t]*(?=\n|$)'
            matches=re.findall(pattern,text,re.I)
            values=set(matches)
            if len(values)>1:warnings.append(eid+' 出现多个不同范围，未自动采用')
            elif values:
                lower,upper=map(float,next(iter(values)))
                if lower>upper:warnings.append(eid+' 下限大于上限，未自动采用')
                else:
                    result.setdefault(key,{})[eid]=dict(min_energy_kwh=lower,max_energy_kwh=upper)
                    recognized.append(eid)
    if 'demand_kwh' not in result:warnings.append('未识别唯一需求电量，请在左侧填写并核对')
    n=len(result.get('unit_limits',{}));p=len(result.get('plant_limits',{}))
    if n<12 or p<3:warnings.append(f'识别机组范围 {n}/12、电厂范围 {p}/3；未提供的范围沿用当前图谱，确认前请核对')
    return dict(overrides=result,recognized_fields=recognized,warnings=warnings,text=text[:40000],
                inherited_fields='实体关系和排放参数沿用当前仿真图谱；文件只覆盖已识别且经确认的需求与能力')

def preview(content,filename,snapshot):
    try:text,method=extract(content,filename)
    except (OSError,subprocess.TimeoutExpired) as error:raise ValueError('文件读取失败或识别超时，请检查文件格式和清晰度') from error
    result=parse_text(text,snapshot)
    if Path(filename).suffix.lower()=='.json':
        try:
            raw=json.loads(text)
            # Full graph JSON uses the existing administrator dataset-import endpoint.
            if isinstance(raw,dict):
                raw=raw.get('overrides',raw)
                if isinstance(raw,dict) and set(raw)&{'demand_kwh','unit_limits','plant_limits'}:
                    result['overrides']={key:raw[key] for key in ('demand_kwh','unit_limits','plant_limits') if key in raw}
                    result['recognized_fields']=(['需求电量'] if 'demand_kwh' in raw else [])+list(raw.get('unit_limits',{}))+list(raw.get('plant_limits',{}))
                    result['warnings']=['JSON 字段仍需核对；未提供的字段沿用当前图谱']
        except json.JSONDecodeError:raise ValueError('JSON 语法无效')
    result.update(filename=Path(filename.replace('\\','/')).name[:180],method=method,sha256=hashlib.sha256(content).hexdigest())
    return result
