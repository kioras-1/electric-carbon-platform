"""Read source cells without losing CSV/XLSX values; retain locators and ambiguous claims."""
from pathlib import Path
import csv,io,json,re
from .extraction import parse

ALIASES={
 '机组ID':'unit_id','电厂ID':'plant_id','地区ID':'region_id','机组':'unit_id','电厂':'plant_id',
 '所属电厂ID':'plant_id','所属电厂':'plant_id','能源类型':'energy_type','展示名称':'name','机组名称':'name','序号':'顺序',
 '发电量':'generation_kwh','发电量(kWh)':'generation_kwh','发电量(MWh)':'generation_kwh',
 'CO2(kg)':'co2_kg','CO2(kgCO2)':'co2_kg','CO2(tCO2)':'co2_kg','排放模式':'emission_mode',
 '最小参照(kWh)':'min_energy_kwh','最大参照(kWh)':'max_energy_kwh','最小能力(kWh)':'min_energy_kwh','最大能力(kWh)':'max_energy_kwh',
 '燃料量(kg)':'fuel_mass_kg','燃料量(t)':'fuel_mass_kg','含碳率':'carbon_fraction','含碳率(%)':'carbon_fraction','氧化率':'oxidation_fraction','氧化率(%)':'oxidation_fraction',
 '来源区域':'source_region_id','接收区域':'target_region_id','调入电量(kWh)':'energy_kwh',
 '外部来源':'region_id','直接因子(kgCO2/kWh)':'direct_factor_kg_per_kwh',
 '主体':'source_id','客体':'target_id','关系':'relation','名称':'name','类型':'kind','别名':'aliases',
}
ENERGY_ALIASES={'火电':'thermal','燃煤':'thermal','水电':'hydro','风电':'wind','光伏':'solar','太阳能':'solar'}

def decode(value):
    if value is None or value=='':return None
    if not isinstance(value,str):return value
    if value.startswith(('{','[')) or value in ('null','true','false'):
        try:return json.loads(value)
        except ValueError:pass
    return value

def unit_header(header,field):
    match=re.search(r'[（(]([^()（）]+)[）)]',header)
    if match:
        unit=match[1]
        if field=='co2_kg' and unit=='kg':return 'kgCO2'
        return unit
    if header in ('含碳率','氧化率') and field in ('carbon_fraction','oxidation_fraction'):return '1'
    if header==field:
        if field.endswith('_kwh'):return 'kgCO2/kWh' if field=='direct_factor_kg_per_kwh' else 'kWh'
        if field=='co2_kg':return 'kgCO2'
        if field=='fuel_mass_kg':return 'kg'
        if field in ('carbon_fraction','oxidation_fraction'):return '1'
    return None

def classify(row,label=''):
    keys=set(row)
    if {'scope_id','member_ids'}<=keys:return 'scope_declarations'
    if {'unit_id','fuel_ids'}<=keys:return 'fuel_inventory'
    if 'generation_kwh' in keys:return 'generation_records'
    if 'fuel_mass_kg' in keys:return 'fuel_records'
    if 'direct_factor_kg_per_kwh' in keys:return 'external_factor_records'
    if {'source_region_id','target_region_id','energy_kwh'}<=keys:return 'transfer_records'
    if 'min_energy_kwh' in keys or 'max_energy_kwh' in keys:return 'capacity_records'
    if 'model' in keys and ('alpha' in keys or 'factor_kg_per_kwh' in keys or 'parameters' in keys):return 'emission_parameter_records'
    if 'demand_kwh' in keys:return 'demand_records'
    if {'source_id','target_id'}<=keys and ('relation' in keys or 'type' in keys):return 'relations'
    if 'unit_id' in keys and 'plant_id' in keys and ('energy_type' in keys or 'name' in keys or '顺序' in keys):return 'unit_definitions'
    if 'id' in keys and ('kind' in keys or label.lower().startswith(('entities','regions','plants','units','energies'))):return 'entities'
    return 'unresolved'

def read_source(raw,filename,field_map=None):
    """Return source rows and exact field locators, never filling a missing business value."""
    suffix=Path(filename).suffix.lower();tables=[];paragraphs=[]
    if suffix=='.csv':
        text=raw.decode('utf-8-sig');tables=[{'label':Path(filename).stem,'rows':list(csv.reader(io.StringIO(text))),'page':None}]
    elif suffix in ('.xlsx','.xlsm'):
        from openpyxl import load_workbook
        book=load_workbook(io.BytesIO(raw),read_only=True,data_only=False)
        try:
            for sheet in book:
                rows=[]
                for values in sheet.values:
                    if any(isinstance(v,str) and v.startswith('=') for v in values):raise ValueError('业务映射不执行Excel公式，请提供原始数值。')
                    rows.append(list(values))
                tables.append({'label':sheet.title,'rows':rows,'page':None})
        finally:book.close()
    elif suffix=='.docx':
        from docx import Document
        doc=Document(io.BytesIO(raw));paragraphs=[p.text for p in doc.paragraphs if p.text.strip()]
        tables=[{'label':f'表{i}','rows':[[c.text for c in row.cells] for row in table.rows],'page':None} for i,table in enumerate(doc.tables,1)]
    elif suffix=='.json':
        obj=json.loads(raw)
        if not isinstance(obj,dict):raise ValueError('补充JSON必须是带集合名称的对象。')
        for key,value in obj.items():
            if isinstance(value,list) and all(isinstance(r,dict) for r in value):
                headers=list(dict.fromkeys(k for r in value for k in r))
                tables.append({'label':key,'rows':[headers]+[[r.get(k) for k in headers] for r in value],'page':None})
            elif not isinstance(value,(dict,list)):paragraphs.append(f'{key}: {value}')
    else:
        _,pages,warnings=parse(raw,filename)
        for page in pages:
            paragraphs.append(page.text)
            for index,table in enumerate(page.tables,1):tables.append({'label':f'页{page.number}表{index}','rows':table,'page':page.number})
    if sum(len(t['rows']) for t in tables)>25000:raise ValueError('单文件业务记录最多25000行，请拆分。')
    metadata={};metadata_locators={};result=[];field_map=field_map or {}
    for text in paragraphs:
        match=re.search(r'(20\d{2}-\d\d-\d\dT\d\d:\d\d:\d\d\+08:00)\s*(?:至|到|—)\s*(20\d{2}-\d\d-\d\dT\d\d:\d\d:\d\d\+08:00)',text)
        if match:metadata.update(time_start=match[1],time_end=match[2])
        match=re.search(r'边界\s*ID\s*[：:]?\s*([A-Za-z][A-Za-z0-9_-]+)',text)
        if match:metadata['boundary_id']=match[1].rstrip('。；;')
        match=re.search(r'(?:核算目标|目标|调度区域)\s*ID\s*[：:]\s*([A-Za-z][A-Za-z0-9_-]+)',text)
        if match:metadata['target_id']=match[1].rstrip('。；;')
        if '原始数据性质' not in metadata and re.search(r'资料性质\s*[：:]\s*[^\n]*(?:开发合成|仿真)',text):
            metadata['原始数据性质']='simulated'
        if 'profile_hint' not in metadata:
            if '调入修正' in text or '平均因子' in text:metadata['profile_hint']='average_factor'
            elif '直接碳排放因子' in text or '直接因子' in text:metadata['profile_hint']='direct_factor'
            elif '联合调度' in text or '低碳调度' in text:metadata['profile_hint']='dispatch'
    for ti,table in enumerate(tables,1):
        rows=table['rows']
        if not rows:continue
        headers=[str(v or '').strip().replace('（','(').replace('）',')') for v in rows[0]]
        if headers[:2]==['字段','值']:
            metadata.update({str(r[0]):decode(r[1]) for r in rows[1:] if len(r)>1 and r[0]})
            metadata_locators.update({str(r[0]):{'table':ti,'row':ri,'column':'值'} for ri,r in enumerate(rows[1:],2) if len(r)>1 and r[0]})
            continue
        if not headers or any(not h for h in headers) or len(headers)!=len(set(headers)):raise ValueError('业务表头存在空列或重复列，请先修正。')
        for ri,values in enumerate(rows[1:],2):
            if not any(v is not None and str(v).strip() for v in values):continue
            if len(values)>len(headers):raise ValueError('数据列超过表头列数，请检查CSV分隔符。')
            row={};units={};original={}
            for index,header in enumerate(headers):
                key=field_map.get(header,ALIASES.get(header,header));value=decode(values[index] if index<len(values) else None)
                if key=='energy_type' and isinstance(value,str):value=ENERGY_ALIASES.get(value.strip(),value.strip())
                if key=='direct_factor_kg_per_kwh' and re.search(r'平均|average',header,re.I):raise ValueError('来源平均因子不能改名为来源直接因子。')
                known=ALIASES.get(header,header)
                role_fields={'generation_kwh','demand_kwh','min_energy_kwh','max_energy_kwh'}
                if known in role_fields and key in role_fields and ((known=='generation_kwh')!=(key=='generation_kwh') or (known=='demand_kwh')!=(key=='demand_kwh')):raise ValueError('不能将实际发电量改作能力或需求，也不能将需求改作发电量。')
                if key in row:raise ValueError('多个原始字段被映射到同一个业务字段。')
                row[key]=value;original[key]=header
                unit=unit_header(header,key)
                if unit:units[key]=unit
            label=table['label'];collection=classify(row,label)
            if collection=='unresolved' and label in ('scope_declarations','fuel_inventory'):collection=label
            result.append({'collection':collection,'row':row,'units':units,'headers':original,'locator':{'row':ri,'column':','.join(headers),'table':ti,**({'page':table['page']} if table['page'] else {})},'sheet':label})
    return {'metadata':metadata,'metadata_locators':metadata_locators,'rows':result,'paragraphs':paragraphs,'image_requires_confirmation':suffix in {'.png','.jpg','.jpeg','.bmp','.webp','.tif','.tiff'}}
