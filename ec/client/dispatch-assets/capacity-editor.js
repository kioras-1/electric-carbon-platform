'use strict';
let capacityFields=[];
const capacityEditor=document.createElement('details'),capacityTitle=document.createElement('summary');capacityTitle.textContent='可选：临时调整机组及电厂能力（不修改图谱）';capacityEditor.append(capacityTitle);$('jobStatus').before(capacityEditor);
function buildCapacityEditor(){
 if(!$('snapshot').textContent)return;const s=JSON.parse($('snapshot').textContent);capacityFields=[];capacityEditor.replaceChildren(capacityTitle);
 for(const [key,records,entities] of [['unit_limits',s.unit_periods,s.units],['plant_limits',s.plant_periods,s.plants]]){
  const names=new Map(entities.map(e=>[e.id,e.name])),table=document.createElement('table'),wrap=document.createElement('div');wrap.className='scroll';
  const head=document.createElement('tr');['对象','最小 kWh','最大 kWh'].forEach(name=>{const th=document.createElement('th');th.textContent=name;head.append(th);});table.append(head);
  for(const row of records){const id=row.unit_id||row.plant_id,tr=document.createElement('tr'),label=document.createElement('td');label.textContent=names.get(id);tr.append(label);for(const field of ['min_energy_kwh','max_energy_kwh']){const input=document.createElement('input'),td=document.createElement('td');input.type='number';input.min='0';input.step='any';input.value=row[field];input.setAttribute('aria-label',names.get(id)+' '+field);capacityFields.push({key,id,field,original:row[field],input});td.append(input);tr.append(td);}table.append(tr);}wrap.append(table);capacityEditor.append(wrap);
 }
}
function readCapacityChanges(){const result={};for(const x of capacityFields){if(x.input.value==='')throw new Error('能力参数不能为空');const value=Number(x.input.value);if(!Number.isFinite(value)||value<0)throw new Error('能力参数必须为非负有限数');if(value!==x.original){result[x.key]??={};result[x.key][x.id]??={};result[x.key][x.id][x.field]=value;}}return result;}
new MutationObserver(buildCapacityEditor).observe($('snapshot'),{childList:true,characterData:true,subtree:true});buildCapacityEditor();
