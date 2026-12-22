"""Typed arithmetic trees + a deterministic DAG executor. No Python expression execution."""
import ast
from dataclasses import dataclass
import heapq
import json
import math
from pathlib import Path
from factor.knowledge.generator import digest

class FormulaError(ValueError):
    def __init__(self,code,message,**details):super().__init__(message);self.code=code;self.details=details

def need(test,code,message,**details):
    if not test:raise FormulaError(code,message,**details)

UNITS={'1':(0,0,0),'kg':(1,0,0),'kgCO2':(0,1,0),'kWh':(0,0,1),'kgCO2/kWh':(0,1,-1),'kgCO2/kg':(-1,1,0)}
def unit(name):
    need(name in UNITS,'UNIT_MISMATCH','未支持或错误的单位',unit=name)
    return UNITS[name]
def finite(value,where):
    need(type(value) in (int,float) and math.isfinite(value) and value>=0,'INVALID_VALUE','值必须为非负有限数',where=where,value=value)
    return float(value)

def ref(node):return {'op':'ref','node':node}
def constant(value,units='1'):return {'op':'const','value':value,'unit':units}

def references(tree,depth=0):
    need(depth<=32 and isinstance(tree,dict),'INVALID_EXPRESSION','表达式深度或结构无效')
    op=tree.get('op')
    if op=='ref':
        need(set(tree)=={'op','node'} and isinstance(tree['node'],str),'INVALID_EXPRESSION','引用结构错误')
        return {tree['node']}
    if op=='const':
        need(set(tree)=={'op','value','unit'},'INVALID_EXPRESSION','常量结构错误');unit(tree['unit']);finite(tree['value'],'constant');return set()
    if op in ('add','mul','div','sum'):
        allowed={'op','args','empty_unit','empty_reason'} if op=='sum' else {'op','args'}
        need(set(tree)<=allowed and {'op','args'}<=set(tree) and isinstance(tree['args'],list),'INVALID_EXPRESSION','算术结构错误')
        args=tree['args'];need(len(args)<=10000 and (op=='sum' or len(args)==2),'INVALID_EXPRESSION','算术参数数量错误')
        if not args:
            need(op=='sum' and tree.get('empty_reason')=='NO_IMPORT_CONFIRMED' and 'empty_unit' in tree,'MISSING_VARIABLE','空求和没有完整零调入证明')
            unit(tree['empty_unit'])
        result=set()
        for child in args:result.update(references(child,depth+1))
        return result
    raise FormulaError('INVALID_EXPRESSION','不允许的表达式操作',operation=op)

class Graph:
    def __init__(self):self.nodes={}
    def add(self,node_id,unit_name,*,value=None,expression=None,formula_id=None,metadata=None,zero_code=None):
        unit(unit_name)
        need(isinstance(node_id,str) and node_id,'INVALID_EXPRESSION','节点ID无效')
        node=dict(id=node_id,unit=unit_name,formula_id=formula_id,metadata=metadata or {},zero_code=zero_code)
        if expression is None:node.update(kind='input',value=finite(value,node_id))
        else:references(expression);node.update(kind='formula',expression=expression)
        if node_id in self.nodes:need(self.nodes[node_id]==node,'FORMULA_BINDING_CONFLICT','同一公式实例ID对应不同内容',node_id=node_id)
        else:self.nodes[node_id]=node
        return node_id

    def order(self):
        need(0<len(self.nodes)<=100000,'INVALID_EXPRESSION','DAG节点数无效')
        deps={key:references(n['expression']) if n['kind']=='formula' else set() for key,n in self.nodes.items()}
        missing=sorted({r for values in deps.values() for r in values if r not in self.nodes})
        need(not missing,'MISSING_VARIABLE','公式依赖缺失',missing_nodes=missing)
        counts={key:len(values) for key,values in deps.items()};children={key:[] for key in deps}
        for key,values in deps.items():
            for parent in values:children[parent].append(key)
        ready=[key for key,n in counts.items() if n==0];heapq.heapify(ready);order=[]
        while ready:
            key=heapq.heappop(ready);order.append(key)
            for child in sorted(children[key]):
                counts[child]-=1
                if not counts[child]:heapq.heappush(ready,child)
        need(len(order)==len(self.nodes),'FORMULA_CYCLE','公式依赖图存在循环',cyclic_nodes=sorted(k for k,n in counts.items() if n))
        return order,deps

    def infer(self,tree):
        op=tree['op']
        if op=='ref':return unit(self.nodes[tree['node']]['unit'])
        if op=='const':return unit(tree['unit'])
        values=[self.infer(t) for t in tree['args']]
        if not values:return unit(tree['empty_unit'])
        if op in ('add','sum'):
            need(all(v==values[0] for v in values),'UNIT_MISMATCH','加法/求和输入量纲不同')
            return values[0]
        a,b=values
        return tuple(x+y if op=='mul' else x-y for x,y in zip(a,b))

    def execute(self):
        order,deps=self.order()
        for key in order:
            node=self.nodes[key]
            if node['kind']=='formula':need(self.infer(node['expression'])==unit(node['unit']),'UNIT_MISMATCH','公式输出量纲与声明不符',node_id=key,declared=node['unit'])
        values={};trace=[];flags={}
        def evaluate(tree,node):
            op=tree['op']
            if op=='const':return float(tree['value'])
            if op=='ref':
                value=values[tree['node']]
                need(value is not None,'UPSTREAM_UNDEFINED','依赖公式无有效数值，不能按零计算',node_id=node['id'],dependency=tree['node'],reason=flags.get(tree['node']))
                return value
            args=[evaluate(t,node) for t in tree['args']]
            try:
                if op=='sum':value=math.fsum(args)
                elif op=='add':value=math.fsum(args)
                elif op=='mul':value=args[0]*args[1]
                elif args[1]==0:
                    need(node['zero_code'] in ('ZERO_LOCAL_GENERATION','ZERO_SOURCE_GENERATION','ZERO_TOTAL_SUPPLY'),'DIVISION_BY_ZERO','公式分母为零',node_id=node['id'])
                    flags[node['id']]=node['zero_code'];return None
                else:value=args[0]/args[1]
            except OverflowError:raise FormulaError('NONFINITE_RESULT','运算溢出',node_id=node['id'])
            need(math.isfinite(value),'NONFINITE_RESULT','公式结果不是有限数',node_id=node['id'])
            return value
        for key in order:
            node=self.nodes[key];value=node['value'] if node['kind']=='input' else evaluate(node['expression'],node);values[key]=value
            trace.append(dict(node_id=key,formula_id=node['formula_id'],unit=node['unit'],value=value,
                status='undefined' if value is None else 'computed' if node['kind']=='formula' else 'input',
                input_refs=sorted(deps[key]),reason=flags.get(key),metadata=node['metadata']))
        return values,trace,order,flags

    def as_dict(self):
        order,deps=self.order()
        return dict(nodes=[self.nodes[k] for k in sorted(self.nodes)],edges=[dict(source=p,target=k) for k in sorted(deps) for p in sorted(deps[k])],topological_order=order)

    def tree_view(self,root,visited=None):
        visited=set() if visited is None else visited
        if root in visited:return dict(ref=root,shared=True)
        visited.add(root);node=self.nodes[root]
        def expand(tree):
            if tree['op']=='ref':return self.tree_view(tree['node'],visited)
            return {**tree,'args':[expand(child) for child in tree['args']]} if 'args' in tree else dict(tree)
        result=dict(node_id=root,formula_id=node['formula_id'],unit=node['unit'],metadata=node['metadata'])
        result['expression']=expand(node['expression']) if node['kind']=='formula' else constant(node['value'],node['unit'])
        return result

class Catalog:
    def __init__(self,path_or_dict):
        self.document=json.loads(Path(path_or_dict).read_text(encoding='utf-8')) if not isinstance(path_or_dict,dict) else path_or_dict
        self.sha256=digest(self.document);self.version=self.document['formula_version'];self.variables=self.document['variables']
        self.entries={e['id']:e for e in self.document['entries']}
        need(set(self.entries)=={f'F{i:02}' for i in range(1,10)} and len(self.document['entries'])==9,'MISSING_FORMULA','公式库需要唯一F01-F09')
        need(self.document['boundary_id']=='simulation-generation-co2-v1' and self.document['execution_ready'] is True,'BOUNDARY_MISMATCH','公式库口径或执行状态不符')
        pending=set(self.entries);done=set()
        while pending:
            ready={k for k in pending if set(self.entries[k]['depends_on'])<=done}
            need(ready,'FORMULA_CYCLE','公式库逻辑依赖缺失或循环',pending=sorted(pending));pending-=ready;done|=ready
        for entry in self.entries.values():
            unit(entry['output_unit']);need(entry['output_unit']==self.variables[entry['output']],'UNIT_MISMATCH','公式库输出单位不一致')
            self.expression(entry['id'],{name:[] if entry['expression'].strip().startswith('sum(') else 'validation-ref' for name in entry['inputs']},allow_empty=True)

    def expression(self,formula_id,bindings,*,allow_empty=False):
        entry=self.entries[formula_id]
        need(set(bindings)==set(entry['inputs']),'MISSING_VARIABLE','公式变量绑定缺失或多余',formula_id=formula_id)
        try:parsed=ast.parse(entry['expression'],mode='eval')
        except (SyntaxError,ValueError):raise FormulaError('INVALID_EXPRESSION','公式语法错误',formula_id=formula_id)
        def convert(node,depth=0):
            need(depth<=32,'INVALID_EXPRESSION','表达式嵌套过深')
            if isinstance(node,ast.Name):
                need(node.id in bindings and isinstance(bindings[node.id],str),'INVALID_EXPRESSION','仅允许已绑定标量变量',variable=node.id)
                return ref(bindings[node.id])
            if isinstance(node,ast.Constant):
                finite(node.value,'formula-literal');return constant(node.value,entry.get('literal_units',{}).get(str(node.value),'1'))
            if isinstance(node,ast.BinOp) and type(node.op) in (ast.Add,ast.Mult,ast.Div):
                return dict(op={ast.Add:'add',ast.Mult:'mul',ast.Div:'div'}[type(node.op)],args=[convert(node.left,depth+1),convert(node.right,depth+1)])
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=='sum' and len(node.args)==1 and not node.keywords and isinstance(node.args[0],ast.Name):
                name=node.args[0].id;values=bindings.get(name)
                need(isinstance(values,list) and all(isinstance(v,str) for v in values),'MISSING_VARIABLE','求和输入必须是显式引用集合',variable=name)
                result=dict(op='sum',args=[ref(v) for v in values])
                if not values:
                    need(allow_empty,'MISSING_VARIABLE','求和输入为空',formula_id=formula_id)
                    result.update(empty_unit=entry['output_unit'],empty_reason='NO_IMPORT_CONFIRMED')
                return result
            raise FormulaError('INVALID_EXPRESSION','公式含不允许的语法，不执行任意代码',formula_id=formula_id,syntax=type(node).__name__)
        result=convert(parsed.body);references(result);return result
