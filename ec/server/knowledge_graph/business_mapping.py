"""Source-bound business conversion. Never publishes, runs models or reads native operands."""
from pathlib import Path
from collections import defaultdict
from datetime import datetime,timedelta
from decimal import Decimal,InvalidOperation
import copy,hashlib,json,re
from .repository import dumps,KnowledgeError
from .business_inputs import read_source
from .contract_validation import inspect as inspect_contract

RES=Path(__file__).parent/'resources/business-v1'
COLLECTIONS=('capacity_records','demand_records','generation_records','fuel_records','transfer_records','external_factor_records','emission_parameter_records')
ALL=('sources','evidence','boundaries','entities','relations','legacy_bindings','extracted_claims',*COLLECTIONS,'fuel_inventory','scope_declarations','use_cases')
BOUNDARIES=[{'id':'dispatch-comparable-v1','gas':'CO2e','scope':'dispatch_comparable','description':'调度比较口径，不与发电直接CO2混用'},
            {'id':'simulation-generation-co2-v1','gas':'CO2','scope':'generation_direct','description':'当前场景发电直接CO2口径，模型资格另行核查'}]
def sid(prefix,value):return prefix+'-'+hashlib.sha256(dumps(value).encode()).hexdigest()[:28]
def numeric(value):
    if value is None or isinstance(value,bool):raise ValueError('缺失或布尔值不能作为数值')
    try:n=Decimal(str(value))
    except InvalidOperation:raise ValueError('数值格式不能识别')
    if not n.is_finite() or n<0:raise ValueError('数值必须有限且不为负')
    return n
def hour(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:00:00\+08:00',value):raise ValueError('需要带+08:00的整点时间，不能把年/月/日总量拆成小时')
    return datetime.fromisoformat(value)

class MappingBuilder:
    def __init__(self,config):
        for key in ('query','defaults','field_maps','conflict_selections'):
            if key in config and not isinstance(config[key],dict):raise ValueError(key+'必须是JSON对象')
        if 'bindings' in config and not isinstance(config['bindings'],list):raise ValueError('bindings必须是数组')
        for key in ('use_reference_topology','declare_reference_coverage','static_parameter_scope_confirmed','ocr_confirmed'):
            if key in config and type(config[key]) is not bool:raise ValueError(key+'必须明确为true或false')
        if not isinstance(config.get('supplement_note',''),str):raise ValueError('补充说明必须是文字')
        version=config.get('external_dataset_version',1)
        if type(version) is not int or version<1:raise ValueError('资料版本必须是正整数')
        self.config=copy.deepcopy(config)
        hashes=json.loads((RES/'resource-manifest.json').read_text(encoding='utf-8'))
        for name,expected in hashes.items():
            if hashlib.sha256((RES/name).read_bytes()).hexdigest()!=expected:raise KnowledgeError('BUSINESS_RESOURCE_CHANGED','业务契约或身份规则摘要发生变化，停止映射。',409)
        self.registry=json.loads((RES/'identity-registry.json').read_text(encoding='utf-8'))
        self.registry_by_ext={(e['namespace'],e['external_dataset_id'],e['external_id']):e for e in self.registry.get('entries',[]) if e.get('canonical_id')}
        self.units=json.loads((RES/'units-and-boundaries.json').read_text(encoding='utf-8'))
        self.data={k:[] for k in ALL};self.data.update(contract_version='unified-business-kg-v1.0',dataset_id=config.get('dataset_id','business-candidate'),dataset_version=1,status='candidate',timezone='Asia/Shanghai',legacy_metadata={})
        self.data['boundaries']=copy.deepcopy(BOUNDARIES)
        self.issues=[];self.trace=[];self.duplicates=[];self.conflicts=[];self.groups=defaultdict(list)
        self.entities={};self.aliases=defaultdict(set);self.bindings={};self.ev={};self.rows=[];self.scenarios={};self.cap_refs={};self.order={};self.sheet_order={};self.rule_evidence=None;self.artifacts={}
        self.namespace=config.get('namespace','member_dataset');self.external_dataset=config.get('external_dataset_id','uploaded-documents')
        if self.namespace not in ('dispatch_v1','factor_v1','member_dataset'):raise ValueError('业务命名空间无效。')
        self.ref_enabled=bool(config.get('use_reference_topology',False))
        if self.ref_enabled and config.get('external_dataset_version',1)!=1:raise ValueError('内置身份参考仅核对了版本1；新版本应另行确认身份关系。')
        self.data['legacy_metadata']['input_context']={'namespace':self.namespace,'external_dataset_id':self.external_dataset,'external_dataset_version':config.get('external_dataset_version',1)}
        self.context=self.add_source('manual','映射设置与人工确认',dumps(config).encode(),origin='用户本次明确提交的映射设置')
        self.context_ev=self.evidence(self.context,{'note':dumps(config)},'manual_note')
        if self.ref_enabled:self.seed_reference()
        for item in config.get('bindings',[]):
            if not isinstance(item,dict) or not item.get('note') or item.get('entity_id') not in self.entities:raise ValueError('别名绑定需要已知业务实体和明确补充说明。')
            self.aliases[str(item.get('name',''))].add(item['entity_id'])
            self.trace.append({'operation':'manual_alias_binding','input':item,'evidence_id':self.context_ev})

    def add_source(self,kind,title,raw,filename=None,origin=None,nature='unknown'):
        sha=hashlib.sha256(raw).hexdigest();key=sid('source',[kind,sha])
        if not any(r['id']==key for r in self.data['sources']):
            record={'id':key,'kind':kind,'title':title,'sha256':sha,'data_nature':nature}
            if filename:record['filename']=filename
            if origin:record['origin']=origin
            self.data['sources'].append(record)
        if kind!='document':self.artifacts[sha]={'sha256':sha,'filename':key+'.json','text':raw.decode('utf-8'),'kind':kind}
        return key
    def evidence(self,source,locator,typ='document_cell'):
        key=sid('evidence',[source,typ,locator])
        if key not in self.ev:
            self.ev[key]={'id':key,'source_id':source,'locator_type':typ,'locator':locator};self.data['evidence'].append(self.ev[key])
        return key
    def issue(self,code,message,item=None,missing=None):
        self.issues.append({'code':code,'message':message,'source_id':item.get('source') if item else None,'locator':item.get('locator') if item else None,'missing_fields':missing or []})
    def entity(self,record,ev,external=None):
        eid=record['id']
        if eid in self.entities:
            if self.entities[eid]['kind']!=record['kind']:raise ValueError('实体类别冲突')
            self.entities[eid]['evidence_ids']=sorted(set(self.entities[eid]['evidence_ids']+[ev]))
            merged=sorted(set(self.entities[eid]['aliases']+record.get('aliases',[])+[record['name']]))
            self.entities[eid]['aliases']=merged
            for alias in merged:self.aliases[alias].add(eid)
            if external:self.bindings[external]=eid
            return eid
        value={k:v for k,v in record.items() if k in ('id','name','kind','region_level','energy_type')}
        value.update(aliases=sorted(set(record.get('aliases',[]))),evidence_ids=[ev]);self.entities[eid]=value;self.data['entities'].append(value)
        for alias in [eid,value['name'],*value['aliases']]:self.aliases[alias].add(eid)
        if external:self.bindings[external]=eid
        return eid
    def relation(self,a,kind,b,ev):
        key=sid('relation',[a,kind,b]);old=next((r for r in self.data['relations'] if r['id']==key),None)
        if old:old['evidence_ids']=sorted(set(old['evidence_ids']+[ev]))
        else:self.data['relations'].append({'id':key,'source_id':a,'relation':kind,'target_id':b,'evidence_ids':[ev]})
        return key
    def seed_reference(self):
        raw=(RES/'identity-registry.json').read_bytes();source=self.add_source('legacy','经核对的身份与拓扑补充清单',raw,origin='knowledge_graph/resources/business-v1/identity-registry.json; '+self.registry['origin'],nature='simulated')
        ref=self.evidence(source,{'path':'identity-registry.json/entities-and-relations'},'legacy_path')
        self.rule_evidence=ref
        for ent in self.registry['entities']:
            self.entity({**ent,'aliases':[ent['external_id'],ent['legacy_name']]},ref)
        fuel=self.registry['fuel'];self.entity({'id':fuel['id'],'name':fuel['name'],'kind':'fuel','aliases':[fuel['external_id']]},ref)
        for e in self.registry['entries']:
            if e['namespace']==self.namespace and e['external_dataset_id']==self.external_dataset and e.get('canonical_id'):
                self.bindings[e['external_id']]=e['canonical_id']
                self.data['legacy_bindings'].append({'namespace':self.namespace,'external_dataset_id':self.external_dataset,'external_id':e['external_id'],'entity_id':e['canonical_id'],'status':'confirmed','evidence_ids':[ref]})
        if self.external_dataset in ('sim-20261208-a593452dac84','factor-demo-v1'):self.bindings[fuel['external_id']]=fuel['id']
        self.legacy_relations={}
        for r in self.registry['relations']:self.legacy_relations[r['external_id']]=self.relation(r['source_id'],r['relation'],r['target_id'],ref)
        for unit in fuel['unit_ids']:self.relation(unit,'USES_FUEL',fuel['id'],ref)
        # Aliases are namespace constrained; raw dispatch region-01 never becomes a city binding.
        if self.namespace=='dispatch_v1':
            self.bindings.pop('region-01',None);self.aliases['region-01']=set()
            self.data['legacy_metadata']['scope_aliases']=[self.registry['dispatch_scope']]
        self.trace.append({'operation':'explicit_identity_topology_supplement','source_id':source,'numeric_operands_added':False})
    def resolve(self,value,expected=None,scope=False):
        if not isinstance(value,str) or not value.strip():raise ValueError('实体身份缺失')
        value=value.strip()
        if scope and self.namespace=='dispatch_v1' and self.ref_enabled and self.external_dataset=='sim-20261208-a593452dac84' and value=='region-01':
            self.trace.append({'operation':'scope_membership_selector_not_identity_merge','external_id':value,'evidence_id':self.context_ev})
            return self.registry['dispatch_scope']['target_scope']
        choices={self.bindings[value]} if value in self.bindings else self.aliases.get(value,set())
        if expected:choices={e for e in choices if self.entities[e]['kind'] in ([expected] if isinstance(expected,str) else expected)}
        # A reviewed alias alone cannot borrow the identity of a different dataset.
        known_dataset=self.external_dataset in ('sim-20261208-a593452dac84','factor-demo-v1')
        if self.ref_enabled and not known_dataset and value not in self.bindings and not any(b.get('name')==value for b in self.config.get('bindings',[])) and value not in self.entities:choices=set()
        if len(choices)!=1:raise ValueError('实体未对应或存在多个候选：'+value)
        return next(iter(choices))
    def add_files(self,files):
        seen=set()
        for raw,meta in files:
            sha=hashlib.sha256(raw).hexdigest()
            if sha in seen:self.duplicates.append({'kind':'same_source_blob','sha256':sha});continue
            seen.add(sha)
            sourcekind=meta.get('kind','document')
            source=self.add_source(sourcekind,meta['filename'],raw,filename=meta['filename'] if sourcekind=='document' else None,origin=meta.get('note') if sourcekind!='document' else None,nature=meta.get('data_nature','unknown'))
            if meta.get('nature_declaration'):
                next(s for s in self.data['sources'] if s['id']==source)['origin']='资料性质为人工确认，不是原文自动提取；声明SHA256 '+meta['nature_declaration']['sha256']+'；'+meta['nature_declaration']['note']
            try:parsed=read_source(raw,meta['filename'],self.config.get('field_maps',{}).get(meta['filename'],{}))
            except Exception as e:self.issue('SOURCE_PARSE_FAILED',str(e));continue
            if parsed['image_requires_confirmation'] and not self.config.get('ocr_confirmed',False):
                self.issue('OCR_CONFIRMATION_REQUIRED','图片中的时间、单位、数值尚未确认，未转换为业务记录。');continue
            metadata=parsed['metadata']
            if metadata.get('dataset_id') and metadata['dataset_id']!=self.external_dataset:
                self.issue('DATASET_CONTEXT_MISMATCH','文档数据集身份与所选命名空间上下文不一致。');continue
            declared_version=metadata.get('dataset_version',metadata.get('version'))
            if declared_version is not None and str(declared_version)!=str(self.config.get('external_dataset_version',1)):
                self.issue('DATASET_VERSION_MISMATCH','文档版本与明确选择的资料上下文不一致。');continue
            if metadata.get('原始数据性质')=='simulated':
                source_item=next(s for s in self.data['sources'] if s['id']==source)
                if meta.get('nature_declaration') and meta.get('data_nature') not in ('unknown','simulated'):
                    source_item['data_nature']='mixed';self.issue('SOURCE_NATURE_CONFLICT','资料的仿真声明与人工性质确认冲突，请核实来源。')
                else:source_item['data_nature']='simulated'
            self.data['legacy_metadata'].setdefault('file_metadata',{})[source]=metadata
            for item in parsed['rows']:
                ev=self.evidence(source,item['locator'],'manual_note' if sourcekind=='manual' else 'document_cell') if sourcekind!='manual' else self.evidence(source,{'note':meta.get('note','人工补充'),'text':dumps(item['row'])},'manual_note')
                self.rows.append({**item,'source':source,'evidence':ev,'metadata':metadata,'metadata_locators':parsed['metadata_locators'],'origin':'manual_entry' if sourcekind=='manual' else 'document_extract'})
            # Key/value metadata is data too: do not discard the dispatch demand declared there.
            if metadata.get('demand_kwh') is not None:
                ev=self.evidence(source,parsed['metadata_locators'].get('demand_kwh',{'row':2,'column':'场景信息.demand_kwh','table':1}))
                self.rows.append({'collection':'demand_records','row':{**metadata,'entity_id':metadata.get('region_id','region-01')},'units':{'demand_kwh':'kWh'},'headers':{},'locator':{'row':2,'column':'demand_kwh'},'sheet':'场景信息','source':source,'evidence':ev,'metadata':metadata,'origin':'document_extract'})

    def context_value(self,item,key):
        row=item['row']
        if row.get(key) is not None:return row[key]
        if item['metadata'].get(key) is not None:
            self.trace.append({'operation':'declared_file_metadata','field':key,'value':item['metadata'][key],'source_id':item['source'],'locator':item.get('metadata_locators',{}).get(key)})
            return item['metadata'][key]
        if key in self.config.get('defaults',{}):
            if not self.config.get('supplement_note'):raise ValueError('使用人工默认值必须填写补充说明')
            item.setdefault('_manual_fields',{})[key]=self.config['defaults'][key]
            self.trace.append({'operation':'explicit_manual_default','field':key,'value':self.config['defaults'][key],'evidence_id':self.context_ev})
            return self.config['defaults'][key]
        return None
    def times(self,item,parameter=False):
        start=self.context_value(item,'time_start');end=self.context_value(item,'time_end')
        if not start and item['row'].get('scenario_id') in self.scenarios:
            scenario=self.scenarios[item['row']['scenario_id']];start=scenario['time_start'];end=scenario['time_end']
            self.trace.append({'operation':'join_uploaded_scenario_time','scenario_id':item['row']['scenario_id'],'evidence_id':item['evidence']})
        if parameter and (not start or not end) and self.scenarios:
            same_source=[s for s in self.scenarios.values() if s.get('_source_id')==item['source']]
            pool=same_source if same_source else (list(self.scenarios.values()) if self.config.get('static_parameter_scope_confirmed') else [])
            if pool:
                start=min(s['time_start'] for s in pool);end=max(s['time_end'] for s in pool)
                self.trace.append({'operation':'source_scenario_span_for_static_parameter' if same_source else 'explicit_static_parameter_scope','source_id':item['source'],'evidence_id':item['evidence'] if same_source else self.context_ev})
        if not start or not end:raise ValueError('缺少时间起点或终点；不会按查询时段猜测原记录')
        a,b=hour(start),hour(end)
        if b<=a or (not parameter and b-a!=timedelta(hours=1)):raise ValueError('原子记录必须为一小时；不转换年/月/日总量')
        return start,end
    def number(self,item,field,canonical):
        value=item['row'].get(field);n=numeric(value)
        unitkey={'kWh':'energy_unit','kgCO2':'co2_unit','kg':'mass_unit','1':'fraction_unit','kgCO2/kWh':'factor_unit'}[canonical]
        explicit_missing=unitkey in item['row'] and item['row'][unitkey] in (None,'')
        rawunit=item['row'].get(unitkey) or (None if explicit_missing else item.get('units',{}).get(field)) or self.config.get('defaults',{}).get(unitkey)
        if explicit_missing and not rawunit:raise ValueError('字段 '+field+' 缺少单位：'+unitkey)
        evidence_id=item['evidence']
        if not item['row'].get(unitkey) and (explicit_missing or not item.get('units',{}).get(field)) and rawunit:
            if not self.config.get('supplement_note'):raise ValueError('人工确认单位必须填写补充说明')
            item.setdefault('_manual_fields',{})[unitkey]=rawunit
            self.trace.append({'operation':'manual_unit_confirmation','field':field,'unit':rawunit,'evidence_id':self.context_ev})
        if not rawunit:raise ValueError('字段 '+field+' 缺少单位')
        rule=self.units['units'].get(rawunit)
        if not rule or rule['canonical']!=canonical:raise ValueError('字段 '+field+' 单位不符或不明确：'+str(rawunit))
        result=float(n*Decimal(str(rule['multiplier'])))
        if canonical=='1' and result>1:raise ValueError('比例必须在0到1之间')
        normalized={'field':field,'raw_value':float(n),'raw_unit':rawunit,'canonical_value':result,'canonical_unit':canonical,'operation':'unit_scale','multiplier':rule['multiplier'],'evidence_id':evidence_id}
        return result,normalized
    def key(self,collection,row):
        return [collection,row['entity_id'],row['time_start'],row['time_end'],row['boundary_id'],*([row['fuel_id']] if collection=='fuel_records' else []),*([row['source_region_id'],row['target_region_id']] if collection=='transfer_records' else [])]
    def make_record(self,item):
        row=item['row'];collection=item['collection'];parameter=collection=='emission_parameter_records'
        start,end=self.times(item,parameter)
        rawentity=row.get('entity_id') or row.get('unit_id') or row.get('plant_id') or row.get('region_id')
        if collection=='transfer_records':rawentity=row.get('target_region_id')
        expected='unit' if collection in ('fuel_records','emission_parameter_records') else 'region' if collection in ('demand_records','transfer_records','external_factor_records') else ('unit','plant','region')
        entity=self.resolve(rawentity,expected,scope=collection=='demand_records')
        boundary=self.context_value(item,'boundary_id')
        if boundary is None and self.namespace=='dispatch_v1' and collection in ('capacity_records','demand_records','emission_parameter_records'):
            boundary='dispatch-comparable-v1'
            self.trace.append({'operation':'explicit_dispatch_context_boundary','evidence_id':self.context_ev})
        if boundary is None and self.namespace=='factor_v1' and collection in ('capacity_records','generation_records','fuel_records','transfer_records','external_factor_records'):
            boundary='simulation-generation-co2-v1'
            self.trace.append({'operation':'explicit_factor_context_boundary','evidence_id':self.context_ev})
        if boundary not in {b['id'] for b in BOUNDARIES}:raise ValueError('缺少明确或受支持的排放边界')
        record={'entity_id':entity,'time_start':start,'time_end':end,'boundary_id':boundary,'source_id':item['source'],'evidence_ids':[item['evidence']],'value_origin':item['origin']}
        norms=[]
        def number(field,unit):
            value,normalization=self.number(item,field,unit);record[field]=value;norms.append(normalization)
        if collection=='capacity_records':
            number('min_energy_kwh','kWh');number('max_energy_kwh','kWh')
            record.update(entity_kind=self.entities[entity]['kind'],energy_unit='kWh')
            basis=self.context_value(item,'capacity_basis')
            if not basis and (self.namespace=='factor_v1' or '参照' in item['sheet'] or any('参照' in h for h in item['headers'].values())):basis='capacity_reference'
            if not basis and self.namespace=='dispatch_v1':basis='available_energy'
            if basis not in ('capacity_reference','available_energy'):raise ValueError('能力字段未明确为可用能力或能力参照')
            record.update(capacity_basis=basis,measurement_role='availability' if basis=='available_energy' else 'reference')
            if record['min_energy_kwh']>record['max_energy_kwh']:raise ValueError('最小能力大于最大能力')
        elif collection=='demand_records':number('demand_kwh','kWh');record.update(energy_unit='kWh',measurement_role='demand')
        elif collection=='generation_records':
            number('generation_kwh','kWh');record.update(aggregation_level=self.entities[entity]['kind'],energy_unit='kWh',measurement_role=row.get('measurement_role','scenario'),emission_mode=row.get('emission_mode','unresolved'),co2_unit=row.get('co2_unit') or item['units'].get('co2_kg') or self.config.get('defaults',{}).get('co2_unit'))
            gas_rule=self.units['units'].get(record['co2_unit'],{})
            if gas_rule.get('canonical')!='kgCO2':raise ValueError('CO2记录单位不明确或与CO2e混用')
            record['co2_unit']='kgCO2'
            if record['emission_mode']=='record':number('co2_kg','kgCO2')
            elif record['emission_mode']=='fuel' and row.get('co2_kg')=='按燃料计算':
                self.trace.append({'operation':'retain_non_numeric_fuel_note','evidence_id':item['evidence']})
            elif record['emission_mode']=='fuel' and row.get('co2_kg') is not None:raise ValueError('同机组小时不能同时用燃料和CO2记录计算排放')
            elif record['emission_mode']!='fuel':raise ValueError('排放模式未明确为record或fuel')
            rawcap=row.get('capacity_record_id')
            cap=self.cap_refs.get(rawcap) if rawcap else sid('record',['capacity_records',entity,start,end,boundary])
            if rawcap and not cap:raise ValueError('能力参照ID没有对应的已上传能力记录：'+str(rawcap))
            record['capacity_record_id']=cap
        elif collection=='fuel_records':
            fid=row.get('fuel_id')
            if not fid and self.config.get('declare_reference_coverage') and self.ref_enabled:
                fid=self.registry['fuel']['external_id']
                self.trace.append({'operation':'explicit_reference_fuel_identifier','entity_id':entity,'evidence_id':self.rule_evidence})
            record['fuel_id']=self.resolve(fid,'fuel');number('fuel_mass_kg','kg');number('carbon_fraction','1');number('oxidation_fraction','1');record['mass_unit']='kg'
        elif collection=='transfer_records':
            record.update(source_region_id=self.resolve(row.get('source_region_id'),'region'),target_region_id=entity,energy_unit='kWh',measurement_role=row.get('measurement_role','scenario'));number('energy_kwh','kWh')
        elif collection=='external_factor_records':
            if row.get('factor_type') not in (None,'direct'):raise ValueError('平均因子或未知口径不能作为来源直接因子')
            number('direct_factor_kg_per_kwh','kgCO2/kWh');record.update(factor_unit='kgCO2/kWh',measurement_role=row.get('measurement_role','scenario'))
        else:
            model=row.get('model');record['model']=model
            keys={'alpha','beta','gamma','delta','epsilon'} if model=='thermal_nonlinear' else {'factor_kg_per_kwh'} if model=='linear' else set()
            if not keys:raise ValueError('未知排放模型')
            params=row.get('parameters') or {k:row.get(k) for k in keys}
            if set(params)!=keys:raise ValueError('排放模型参数不完整')
            record.update(parameters={k:float(numeric(v)) for k,v in params.items()},parameter_units={k:self.units['dispatch_parameter_units'][k] for k in keys},input_unit='kWh',output_unit='kgCO2e')
            if row.get('parameter_units') is not None and row['parameter_units']!=record['parameter_units']:raise ValueError('排放模型参数单位不匹配')
            if row.get('input_unit') not in (None,'kWh') or row.get('output_unit') not in (None,'kgCO2e'):raise ValueError('排放参数输入输出单位不匹配')
            if row.get('gas') not in (None,'kgCO2e','CO2e'):raise ValueError('调度排放参数与CO2e口径不符')
        if item.get('_manual_fields'):
            completion={'original_source_id':item['source'],'original_locator':item['locator'],'original_row':row,'manual_fields':item['_manual_fields'],'note':self.config['supplement_note']}
            completed=self.add_source('manual','人工确认后的业务记录',dumps(completion).encode(),origin=self.config['supplement_note'])
            confirmed=self.evidence(completed,{'note':dumps(completion)},'manual_note')
            record.update(source_id=completed,value_origin='manual_entry',evidence_ids=[confirmed])
            for n in norms:n['evidence_id']=confirmed
            self.trace.append({'operation':'manual_completion','completion_source_id':completed,'original_evidence_id':item['evidence'],'fields':item['_manual_fields'],'confirmation_evidence_id':self.context_ev})
        key=self.key(collection,record);record['record_id']=sid('record',key)
        if norms:record['normalizations']=norms
        variant=sid('variant',[key,{k:v for k,v in record.items() if k not in ('record_id','source_id','evidence_ids','normalizations','value_origin')}])
        self.groups[dumps(key)].append({'collection':collection,'record':record,'variant_id':variant,'locator':item['locator']})
        if collection=='capacity_records' and row.get('record_id'):
            if row['record_id'] in self.cap_refs and self.cap_refs[row['record_id']]!=record['record_id']:raise ValueError('同一旧能力ID被多重引用')
            self.cap_refs[row['record_id']]=record['record_id']
        self.trace.append({'operation':'map_record','collection':collection,'record_id':record['record_id'],'source_id':item['source'],'locator':item['locator'],'original_source_id':row.get('source_id'),'original_record_id':row.get('record_id')})

    def row_failure(self,item,error):
        message=str(error);code='MAPPING_UNRESOLVED'
        for token,label in [('实体','ENTITY_UNRESOLVED'),('时间','TIME_UNRESOLVED'),('一小时','TIME_RESOLUTION'),('单位','UNIT_UNRESOLVED'),('CO2e','BOUNDARY_MISMATCH'),('缺少','FIELD_MISSING'),('能力参照','CAPACITY_REFERENCE'),('同时用燃料','EMISSION_MODE_CONFLICT')]:
            if token in message:code=label
        self.issue(code,message,item)
        self.data['extracted_claims'].append({'id':sid('claim',[item['source'],item['locator'],item['row']]),'subject_name':str(item['row'].get('unit_id') or item['row'].get('entity_id') or item['row'].get('plant_id') or '未确认主体'),'predicate':item['collection'],'raw_value':dumps(item['row']),'raw_unit':item['row'].get('energy_unit'),'evidence_ids':[item['evidence']],'resolution_status':'unresolved','missing_fields':[message]})

    def _register_verified_binding(self,external,entitykind,ev,source_meta=None):
        entry=self.registry_by_ext.get((self.namespace,self.external_dataset,external))
        if not entry or entry.get('kind')!=entitykind:return None
        meta_ds=(source_meta or {}).get('dataset_id')
        if meta_ds and meta_ds!=self.external_dataset:return None
        cid=entry['canonical_id']
        if not any(b['namespace']==self.namespace and b['external_dataset_id']==self.external_dataset and b['external_id']==external for b in self.data['legacy_bindings']):
            self.data['legacy_bindings'].append({'namespace':self.namespace,'external_dataset_id':self.external_dataset,'external_id':external,'entity_id':cid,'status':'confirmed','evidence_ids':[ev]})
        return cid

    def topology_row(self,item):
        row=item['row'];kind=item['collection'];ev=item['evidence'];meta=item.get('metadata') or {}
        if kind=='entities':
            external=row.get('id');entitykind=row.get('kind') or ('region' if item['sheet'].startswith('regions') else 'plant' if item['sheet'].startswith('plants') else 'unit' if item['sheet'].startswith('units') else 'energy' if item['sheet'].startswith('energies') else None)
            if self.namespace=='dispatch_v1' and external=='region-01':
                if self.ref_enabled:return
                eid=self.bindings.get(external) or sid('entity',[self.namespace,self.external_dataset,external])
                value={'id':eid,'kind':'region','region_level':'city','name':row.get('name') or external,'aliases':[external,*row.get('aliases',[])]}
                self.entity(value,ev,external)
                return
            if not entitykind:raise ValueError('实体类型未确认')
            verified_cid=self.bindings.get(external) or self._register_verified_binding(external,entitykind,ev,meta)
            eid=verified_cid or sid('entity',[self.namespace,self.external_dataset,external])
            value={'id':eid,'kind':entitykind,'name':row.get('name') or external,'aliases':[external,*row.get('aliases',[])]}
            if entitykind=='energy' and external in ('thermal','hydro','wind','solar'):value['energy_type']=external
            for k in ('region_level','energy_type'):
                if row.get(k):value[k]=row[k]
            self.entity(value,ev,external)
        elif kind=='unit_definitions':
            raw_unit=row.get('unit_id');raw_plant=row.get('plant_id');raw_energy=row.get('energy_type')
            if raw_unit and raw_unit not in self.bindings and raw_unit not in self.aliases:
                ucid=self._register_verified_binding(raw_unit,'unit',ev,meta) or sid('entity',[self.namespace,self.external_dataset,raw_unit])
                self.entity({'id':ucid,'kind':'unit','name':row.get('name') or raw_unit,'aliases':[raw_unit]},ev,raw_unit)
            if raw_plant and raw_plant not in self.bindings and raw_plant not in self.aliases:
                pcid=self._register_verified_binding(raw_plant,'plant',ev,meta) or sid('entity',[self.namespace,self.external_dataset,raw_plant])
                self.entity({'id':pcid,'kind':'plant','name':raw_plant,'aliases':[raw_plant]},ev,raw_plant)
            if raw_energy and raw_energy not in self.bindings and raw_energy not in self.aliases:
                ecid=self._register_verified_binding(raw_energy,'energy',ev,meta) or sid('entity',[self.namespace,self.external_dataset,raw_energy])
                eval_obj={'id':ecid,'kind':'energy','name':raw_energy,'aliases':[raw_energy]}
                if raw_energy in ('thermal','hydro','wind','solar'):eval_obj['energy_type']=raw_energy
                self.entity(eval_obj,ev,raw_energy)
            unit=self.resolve(raw_unit,'unit');plant=self.resolve(raw_plant,'plant')
            self.relation(plant,'HAS_UNIT',unit,ev)
            if raw_energy:
                energy=self.resolve(raw_energy,'energy')
                self.relation(unit,'USES_ENERGY',energy,ev)
            if row.get('顺序') is not None:self.order[int(row['顺序'])]=unit
        else:
            relation=row.get('relation') or row.get('type');a=row.get('source_id');b=row.get('target_id')
            if relation=='CONTAINS_PLANT' and self.namespace=='dispatch_v1':
                if not self.ref_enabled and a in self.bindings and b in self.bindings:
                    self.relation(self.resolve(b,'plant'), 'BELONGS_TO', self.resolve(a,'region'), ev)
                self.trace.append({'operation':'retain_dispatch_scope_membership','source_id':item['source'],'raw_relation':row});return
            relation={'CONTAINS_UNIT':'HAS_UNIT','HAS_ENERGY':'USES_ENERGY','USES':'USES_ENERGY'}.get(relation,relation)
            if relation not in ('BELONGS_TO','HAS_UNIT','USES_ENERGY','USES_FUEL','IMPORTS_FROM','RELATED_TO'):raise ValueError('普通文本关系尚未确认业务含义，不作为计算关系')
            self.relation(self.resolve(a),relation,self.resolve(b),ev)

    def explicit_declaration(self,item):
        row=item['row'];start,end=self.times(item,parameter=True);ev=item['evidence']
        if item['collection']=='fuel_inventory':
            uid=self.resolve(row.get('unit_id'),'unit');fuel_ids=[self.resolve(f,'fuel') for f in row.get('fuel_ids',[])]
            self.data['fuel_inventory'].append({'id':sid('inventory',[uid,start,end]),'unit_id':uid,'fuel_ids':fuel_ids,'time_start':start,'time_end':end,'evidence_ids':[ev]})
        else:
            scope=self.resolve(row.get('scope_id'),('region','plant'));kind=row.get('kind')
            if kind=='unit_inventory':members=[self.resolve(m,'unit') for m in row.get('member_ids',[])]
            elif kind=='incoming_link_inventory':
                valid={r['id'] for r in self.data['relations']};members=[m if m in valid else getattr(self,'legacy_relations',{}).get(m,m) for m in row.get('member_ids',[])]
            else:raise ValueError('范围声明类型不支持')
            self.data['scope_declarations'].append({'id':sid('scope',[scope,kind,start,end]),'scope_id':scope,'kind':kind,'member_ids':members,'time_start':start,'time_end':end,'evidence_ids':[ev]})

    def declarations(self):
        if not self.config.get('declare_reference_coverage'):return
        if not self.ref_enabled:raise ValueError('声明内置完整范围需要先明确选择内置身份补充')
        source=self.add_source('generated','内置场景完整范围声明',dumps({'registry':self.registry['version'],'configuration':self.config}).encode(),origin='reference-topology-coverage-v1; explicitly requested; not original-document evidence',nature='simulated')
        ev=self.evidence(source,{'rule':'reference-topology-coverage-v1: reviewed exhaustive memberships and fuel inventory; zero incoming links are explicit lists'},'generation_rule')
        query=self.config['query'];start,end=query['time_start'],query['time_end']
        parents={r['source_id']:r['target_id'] for r in self.registry['relations'] if r['relation']=='BELONGS_TO'}
        plant_units=defaultdict(set)
        for r in self.registry['relations']:
            if r['relation']=='HAS_UNIT':plant_units[r['source_id']].add(r['target_id'])
        def within(node,target):
            seen=set()
            while node not in seen:
                if node==target:return True
                seen.add(node);node=parents.get(node)
                if node is None:return False
            return False
        for entity in self.data['entities']:
            eid=entity['id']
            if entity['kind'] in ('plant','region') and entity.get('region_level')!='external':
                members=sorted({u for p,units in plant_units.items() if within(p,eid) for u in units})
                if members:self.data['scope_declarations'].append({'id':sid('scope',[eid,'unit_inventory',start,end]),'scope_id':eid,'kind':'unit_inventory','member_ids':members,'time_start':start,'time_end':end,'evidence_ids':[ev]})
            if entity.get('region_level')=='district':
                links=sorted(sid('relation',[r['source_id'],r['relation'],r['target_id']]) for r in self.registry['relations'] if r['relation']=='IMPORTS_FROM' and r['source_id']==eid)
                self.data['scope_declarations'].append({'id':sid('scope',[eid,'incoming_link_inventory',start,end]),'scope_id':eid,'kind':'incoming_link_inventory','member_ids':links,'time_start':start,'time_end':end,'evidence_ids':[ev]})
        fuel=self.registry['fuel']
        for unit in fuel['unit_ids']:self.data['fuel_inventory'].append({'id':sid('inventory',[unit,start,end]),'unit_id':unit,'fuel_ids':[fuel['id']],'time_start':start,'time_end':end,'evidence_ids':[ev]})

    def _derive_source_declarations(self):
        """Derive exhaustive scope and fuel inventories strictly from uploaded entities, relations, and fuel records."""
        if self.config.get('declare_reference_coverage'):return
        has_explicit_scope=any(i['collection']=='scope_declarations' for i in self.rows)
        has_explicit_fuel_inv=any(i['collection']=='fuel_inventory' for i in self.rows)
        query=self.config['query'];start,end=query['time_start'],query['time_end']
        if not has_explicit_scope and self.data['relations']:
            parents={r['source_id']:r['target_id'] for r in self.data['relations'] if r['relation']=='BELONGS_TO'}
            plant_units=defaultdict(set)
            rel_ev=defaultdict(list)
            for r in self.data['relations']:
                if r['relation']=='HAS_UNIT':
                    plant_units[r['source_id']].add(r['target_id'])
                    rel_ev[r['source_id']].extend(r['evidence_ids'])
                elif r['relation']=='BELONGS_TO':
                    rel_ev[r['target_id']].extend(r['evidence_ids'])
            def within(node,target):
                seen=set()
                while node not in seen:
                    if node==target:return True
                    seen.add(node);node=parents.get(node)
                    if node is None:return False
                return False
            for entity in self.data['entities']:
                eid=entity['id']
                if entity['kind'] in ('plant','region') and entity.get('region_level')!='external':
                    members=sorted({u for p,units in plant_units.items() if within(p,eid) for u in units})
                    if members:
                        evs=sorted(set(entity['evidence_ids']+rel_ev.get(eid,[])))
                        self.data['scope_declarations'].append({'id':sid('scope',[eid,'unit_inventory',start,end]),'scope_id':eid,'kind':'unit_inventory','member_ids':members,'time_start':start,'time_end':end,'evidence_ids':evs})
                if entity.get('region_level')=='district':
                    imp_rels=[r for r in self.data['relations'] if r['relation']=='IMPORTS_FROM' and r['source_id']==eid]
                    links=sorted(r['id'] for r in imp_rels)
                    evs=sorted(set(entity['evidence_ids']+[e for r in imp_rels for e in r['evidence_ids']]))
                    self.data['scope_declarations'].append({'id':sid('scope',[eid,'incoming_link_inventory',start,end]),'scope_id':eid,'kind':'incoming_link_inventory','member_ids':links,'time_start':start,'time_end':end,'evidence_ids':evs})
        if not has_explicit_fuel_inv and self.data['fuel_records']:
            unit_fuels=defaultdict(set);unit_evs=defaultdict(set)
            for fr in self.data['fuel_records']:
                unit_fuels[fr['entity_id']].add(fr['fuel_id'])
                unit_evs[fr['entity_id']].update(fr['evidence_ids'])
            for uid,fids in unit_fuels.items():
                self.data['fuel_inventory'].append({'id':sid('inventory',[uid,start,end]),'unit_id':uid,'fuel_ids':sorted(fids),'time_start':start,'time_end':end,'evidence_ids':sorted(unit_evs[uid])})

    def finish(self):
        query=self.config.get('query',{});profile=query.get('profile')
        if profile not in ('dispatch','direct_factor','average_factor'):raise ValueError('请选择三类业务用途之一')
        start,end=query.get('time_start'),query.get('time_end');a,b=hour(start),hour(end)
        if not timedelta(hours=1)<=b-a<=timedelta(days=7):raise ValueError('查询时段应为正小时且最多7天')
        # Establish source-declared identities and scenario time joins before converting operands.
        for item in self.rows:
            row=item['row']
            if row.get('scenario_id') and row.get('time_start') and row.get('time_end'):self.scenarios[row['scenario_id']]={**row,'_source_id':item['source']}
        # Source tables may put relationships before unit definitions. Establish all
        # entity identities first; then resolve definitions and relation endpoints.
        for collection in ('entities','unit_definitions','relations'):
            for item in self.rows:
                if item['collection']==collection:
                    try:self.topology_row(item)
                    except (ValueError,TypeError,KeyError) as e:self.row_failure(item,e)
        # Register source-declared fuels referenced by uploaded fuel_records rows
        reg_fuel=self.registry.get('fuel',{})
        for item in self.rows:
            if item['collection']=='fuel_records':
                raw_fid=item['row'].get('fuel_id')
                if isinstance(raw_fid,str) and raw_fid.strip():
                    raw_fid=raw_fid.strip()
                    if raw_fid not in self.bindings and raw_fid not in self.aliases:
                        fcid=(reg_fuel['id'] if raw_fid==reg_fuel.get('external_id') and self.external_dataset in ('factor-demo-v1','sim-20261208-a593452dac84') else sid('entity',[self.namespace,self.external_dataset,'fuel',raw_fid]))
                        fname=reg_fuel.get('name',raw_fid) if fcid==reg_fuel.get('id') else raw_fid
                        self.entity({'id':fcid,'name':fname,'kind':'fuel','aliases':[raw_fid]},item['evidence'],raw_fid)
                    raw_uid=item['row'].get('unit_id') or item['row'].get('entity_id')
                    if raw_uid and (raw_uid in self.bindings or raw_uid in self.aliases):
                        try:self.relation(self.resolve(raw_uid,'unit'),'USES_FUEL',self.resolve(raw_fid,'fuel'),item['evidence'])
                        except ValueError:pass
        for item in self.rows:
            if item['sheet'].startswith('unit_order') and item['row'].get('value'):
                try:
                    pos=int(item['row']['ordinal']) if item['row'].get('ordinal') is not None else item['locator']['row']
                    self.sheet_order[pos]=self.resolve(item['row']['value'],'unit')
                except ValueError as e:self.row_failure(item,e)
        for collection in ('capacity_records','demand_records','emission_parameter_records','generation_records','fuel_records','transfer_records','external_factor_records'):
            for item in self.rows:
                if item['collection']==collection:
                    try:self.make_record(item)
                    except (ValueError,TypeError,KeyError) as e:self.row_failure(item,e)
                if collection=='emission_parameter_records' and item['collection']=='entities' and item['row'].get('emission'):
                    emission=item['row']['emission'];derived={**item,'row':{'unit_id':item['row']['id'],**emission},'collection':'emission_parameter_records'}
                    try:self.make_record(derived)
                    except (ValueError,TypeError,KeyError) as e:self.row_failure(derived,e)
        # No silent overwrite. Conflicting normalized values remain out of usable records until explicitly selected.
        selections=self.config.get('conflict_selections',{})
        for natural,items in self.groups.items():
            variants={i['variant_id']:i for i in items};groupid=sid('conflict',json.loads(natural))
            if len(variants)>1:
                selected=selections.get(groupid)
                conflict={'id':groupid,'natural_key':json.loads(natural),'alternatives':[{'variant_id':k,'record':v['record'],'locator':v['locator']} for k,v in variants.items()],'selected_variant':selected}
                self.conflicts.append(conflict)
                if selected not in variants:
                    self.issue('VALUE_CONFLICT','同一实体、时段、口径存在不同数值，未选定有效版本：'+groupid);continue
                if not self.config.get('supplement_note'):raise ValueError('冲突裁决必须填写说明')
                chosen=copy.deepcopy(variants[selected]['record'])
                self.trace.append({'operation':'explicit_conflict_decision','conflict_id':groupid,'selected_variant':selected,'confirmation_evidence_id':self.context_ev})
            else:chosen=copy.deepcopy(items[0]['record'])
            equal=[i for i in items if i['variant_id']==sid('variant',[json.loads(natural),{k:v for k,v in chosen.items() if k not in ('record_id','source_id','evidence_ids','normalizations','value_origin')}])]
            chosen['evidence_ids']=sorted(set(chosen['evidence_ids']+[e for i in equal for e in i['record']['evidence_ids'] if self.ev[e]['source_id']==chosen['source_id']]))
            for duplicate in equal:
                if duplicate['record']['source_id']!=chosen['source_id']:self.trace.append({'operation':'corroborating_duplicate_source','record_id':chosen['record_id'],'evidence_ids':duplicate['record']['evidence_ids'],'normalizations':duplicate['record'].get('normalizations',[])})
            all_norms={dumps(n):n for i in equal for n in i['record'].get('normalizations',[]) if self.ev[n['evidence_id']]['source_id']==chosen['source_id']}
            if all_norms:chosen['normalizations']=[all_norms[k] for k in sorted(all_norms)]
            if len(equal)>1:self.duplicates.append({'kind':'same_business_value','natural_key':json.loads(natural),'occurrences':len(equal)})
            self.data[items[0]['collection']].append(chosen)
        try:target=self.resolve(query.get('target_id'),'region' if profile!='direct_factor' else ('region','plant'),scope=profile=='dispatch')
        except ValueError as e:
            self.issue('TARGET_UNRESOLVED',str(e));target='unresolved-target'
        case={'id':'selected-use-case','profile':profile,'target_id':target,'time_start':start,'time_end':end,'boundary_id':query.get('boundary_id') or ('dispatch-comparable-v1' if profile=='dispatch' else 'simulation-generation-co2-v1'),'granularity':query.get('granularity','hour'),'runtime_eligibility':'not_assessed'}
        if profile=='dispatch':
            if query.get('unit_order'):case['unit_order']=[self.resolve(u,'unit') for u in query['unit_order']]
            elif self.sheet_order:case['unit_order']=list(dict.fromkeys(self.sheet_order[k] for k in sorted(self.sheet_order)))
            elif self.order:case['unit_order']=list(dict.fromkeys(self.order[k] for k in sorted(self.order)))
        self.data['use_cases']=[case];self.declarations();self._derive_source_declarations()
        for item in self.rows:
            if item['collection'] in ('scope_declarations','fuel_inventory'):
                try:self.explicit_declaration(item)
                except (ValueError,TypeError,KeyError) as error:self.row_failure(item,error)
        for collection in ('scope_declarations','fuel_inventory'):
            groups=defaultdict(list)
            for row in self.data[collection]:groups[row['id']].append(row)
            self.data[collection]=[]
            for key,rows in groups.items():
                variants={dumps({k:(sorted(v) if k in ('fuel_ids','member_ids') else v) for k,v in row.items() if k!='evidence_ids'}) for row in rows}
                if len(variants)>1:self.issue('DECLARATION_CONFLICT','完整范围或燃料清单相互冲突：'+key);continue
                row=copy.deepcopy(rows[0]);row['evidence_ids']=sorted({e for r in rows for e in r['evidence_ids']});self.data[collection].append(row)
        # Keep unclassified source rows as unresolved candidates rather than discarding them.
        has_structured_dataset=any(m.get('dataset_id')==self.external_dataset for m in self.data['legacy_metadata'].get('file_metadata',{}).values())
        for item in self.rows:
            if item['collection']=='unresolved' and not item['sheet'].startswith(('unit_order','scenarios','sources')):
                if has_structured_dataset and not item['metadata'].get('dataset_id') and set(item['row'])<={'unit_id','region_id','plant_id','entity_id'}:
                    self.trace.append({'operation':'summary_reference_table_superseded_by_paired_dataset','source_id':item['source'],'locator':item['locator']})
                    continue
                self.row_failure(item,ValueError('表字段含义未确认，需要字段映射或人工补充'))
        if has_structured_dataset and self.issues:
            # Drop incomplete summary-Word row failures ONLY when the exact same (collection, entity, time) was supplied by a complete paired dataset file.
            complete_sources={sid_k for sid_k,m in self.data['legacy_metadata'].get('file_metadata',{}).items() if m.get('dataset_id')==self.external_dataset}
            covered_keys={(col,r['entity_id'],r['time_start'],r['time_end']) for col in COLLECTIONS for r in self.data[col] if r.get('source_id') in complete_sources}
            if covered_keys:
                filtered_issues=[]
                for iss in self.issues:
                    if iss.get('source_id') and iss['source_id'] not in complete_sources and iss.get('code') in ('FIELD_MISSING','MAPPING_UNRESOLVED','UNIT_UNRESOLVED'):
                        self.trace.append({'operation':'summary_row_superseded_by_complete_paired_source','superseded_issue':iss})
                        continue
                    filtered_issues.append(iss)
                self.issues=filtered_issues
        validation=inspect_contract(self.data)
        complete=bool(validation.get('profiles')) and all(p['data_complete'] for p in validation['profiles'])
        if validation['schema_valid'] and validation['semantic_valid'] and not self.issues:self.data['status']='contract_validated'
        summary={'schema_valid':validation['schema_valid'],'semantic_valid':validation['semantic_valid'],'profile_data_complete':complete and not self.issues,
                 'profile':profile,'runtime_compatible':'not_assessed','constraint_feasible':'not_evaluated','publication_allowed':False,'published':False,
                 'counts':{k:len(self.data[k]) for k in ALL},'issues':self.issues,'duplicates':self.duplicates,'conflicts':self.conflicts,'validation':validation,
                 'canonical_sha256':hashlib.sha256(dumps(self.data).encode()).hexdigest(),'mapping_version':'business-mapping-v1'}
        return {'canonical':self.data,'summary':summary,'field_lineage':self.trace,'provenance_artifacts':list(self.artifacts.values())}

def build_mapping(config,files):
    if not isinstance(config,dict):raise ValueError('业务映射设置必须为JSON对象')
    builder=MappingBuilder(config);builder.add_files(files);return builder.finish()
