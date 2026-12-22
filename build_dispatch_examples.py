"""Build fixed simulation documents ahead of use, never from the product UI."""
import json
from pathlib import Path
from docx import Document
from docx.shared import Pt,Inches
from docx.oxml.ns import qn
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from PIL import Image,ImageDraw,ImageFont

ROOT=Path(__file__).resolve().parent
RES=ROOT/'ec/server/dispatch_resources'
OUT=RES/'examples';OUT.mkdir(exist_ok=True)
data=json.loads((RES/'default-simulation.json').read_text(encoding='utf-8'))
pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
entries=[]
for sid,title,kind in [('scene-00011','正常供电','pdf'),('scene-00012','高需求供电','docx'),('scene-00013','低风光出力','pdf'),('scene-00014','机组降额','png'),('scene-00015','供电不足','txt')]:
    s=next(s for s in data['scenarios'] if s['scenario_id']==sid)
    rows=[r for r in data['unit_periods'] if r['scenario_id']==sid]
    plants=[r for r in data['plant_periods'] if r['scenario_id']==sid]
    lines=['低碳发电调度输入 / '+title,'仿真示例，非真实电网数据。电量单位：kWh。',
           '机组关系、能源类型与排放参数沿用系统内标准仿真图谱。',
           'scene_id = '+sid,'time_start = '+s['time_start'],'demand_kwh = '+str(s['demand_kwh']),
           '机组能力 / Unit ID     Min kWh     Max kWh']
    lines += [f"{r['unit_id']}  {r['min_energy_kwh']:.3f}  {r['max_energy_kwh']:.3f}" for r in rows]
    lines += ['电厂能力 / Plant ID     Min kWh     Max kWh']
    lines += [f"{r['plant_id']}  {r['min_energy_kwh']:.3f}  {r['max_energy_kwh']:.3f}" for r in plants]
    lines += ['要求：满足需求、机组能力与电厂能力约束，以低排放为目标。','导入后请核对识别结果，确认后再计算。']
    stem=s['scenario_type'];file=stem+'.'+kind
    if kind=='pdf':
        c=canvas.Canvas(str(OUT/file),pagesize=(595,842));c.setTitle(title+' - 仿真调度输入')
        for i,line in enumerate(lines):
            c.setFont('STSong-Light',17 if i==0 else 11);c.drawString(42,800-i*27,line)
        c.save()
    elif kind=='docx':
        doc=Document();section=doc.sections[0];section.top_margin=section.bottom_margin=Inches(.7)
        normal=doc.styles['Normal'];normal.font.name='Times New Roman';normal.font.size=Pt(11)
        normal.element.rPr.rFonts.set(qn('w:eastAsia'),'宋体');normal.paragraph_format.space_after=Pt(5)
        doc.add_heading(lines[0],0)
        for line in lines[1:7]:doc.add_paragraph(line)
        table=doc.add_table(rows=1,cols=3);table.style='Table Grid'
        for cell,value in zip(table.rows[0].cells,['Unit ID','Min kWh','Max kWh']):cell.text=value
        for r in rows:
            for cell,value in zip(table.add_row().cells,[r['unit_id'],f"{r['min_energy_kwh']:.3f}",f"{r['max_energy_kwh']:.3f}"]):cell.text=value
        doc.add_paragraph(lines[19])
        for r in plants:doc.add_paragraph(f"{r['plant_id']}  {r['min_energy_kwh']:.3f}  {r['max_energy_kwh']:.3f}")
        for line in lines[-2:]:doc.add_paragraph(line)
        doc.save(OUT/file)
    elif kind=='png':
        image=Image.new('RGB',(1800,1920),'white');draw=ImageDraw.Draw(image)
        font=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',32)
        for i,line in enumerate(lines):draw.text((70,45+i*65),line,font=font,fill='#123346')
        image.save(OUT/file)
    else:(OUT/file).write_text('\n'.join(lines),encoding='utf-8')
    entries.append(dict(id=stem,title=title,file=file,format=kind.upper(),dataset_id=data['dataset_id'],version=1,scenario_id=sid,demand_kwh=s['demand_kwh'],description={'normal':'常规需求与多能源协同','peak':'接近供电上限的高需求','low_renewable':'风电、光伏可用能力下降','unit_derating':'单台机组能力下降','infeasible':'需求超出能力，演示约束告警'}[stem]))
(OUT/'index.json').write_text(json.dumps(entries,ensure_ascii=False,indent=2),encoding='utf-8')
print('Prepared '+str(len(entries))+' example documents: '+str(OUT))
