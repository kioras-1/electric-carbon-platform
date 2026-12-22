/* Existing-page node textures and pinned result bindings; no simulated animation. */
(() => {
 'use strict';
 const NS='http://www.w3.org/2000/svg',palette={thermal:'#df2727',hydro:'#145bdb',wind:'#008c45',solar:'#ef8a00',region:'#902bb1',plant:'#824d28',unit:'#344b60',transmission:'#d21c83'},slots={region:0,thermal:1,hydro:2,wind:3,solar:4,transmission:5,plant:6,unit:7};
 const typeNames={thermal:'火电',hydro:'水电',wind:'风电',solar:'光伏',region:'区域',plant:'电厂',unit:'机组',transmission:'调入来源'};
 const bindings=new Map();
 let nodeDialog;
 function openDialog(title){
  if(!nodeDialog){nodeDialog=document.createElement('dialog');nodeDialog.id='kgNodeDialog';nodeDialog.setAttribute('aria-labelledby','kgNodeTitle');nodeDialog.innerHTML='<div class="kg-dialog-heading"><h2 id="kgNodeTitle"></h2><button type="button" class="secondary" aria-label="关闭节点详情">关闭</button></div><div id="kgNodeBody"></div>';document.body.append(nodeDialog);nodeDialog.querySelector('button').addEventListener('click',()=>nodeDialog.close());}
  nodeDialog.querySelector('#kgNodeTitle').textContent=title;const body=nodeDialog.querySelector('#kgNodeBody');body.replaceChildren();if(!nodeDialog.open)nodeDialog.showModal();return body;
 }
 function showInfo(title,info){const body=openDialog(title),p=document.createElement('p');p.className='kg-node-description';p.textContent=info;body.append(p);return body;}

 function texture(index,x,y,size){const box=document.createElementNS(NS,'foreignObject');box.classList.add('kg-texture');for(const [key,value]of Object.entries({x,y,width:size,height:size}))box.setAttribute(key,value);box.style.pointerEvents='auto';const tile=document.createElementNS('http://www.w3.org/1999/xhtml','div');tile.style.cssText=`width:100%;height:100%;background-image:url('/graph-assets/power-nodes.png');background-repeat:no-repeat;background-size:400% 200%;background-position:${index%4*100/3}% ${Math.floor(index/4)*100}%;pointer-events:auto`;box.append(tile);return box;}

 function describe(metrics){const labels={energy_kwh:'分配',emission_kg_co2e:'排放',generation_kwh:'发电',co2_kg:'排放',local_generation_kwh:'本地发电',local_co2_kg:'本地排放',total_import_kwh:'调入',import_co2_kg:'调入排放',direct_factor:'直接因子',average_factor:'修正因子',source_import_energy_kwh:'向本次核算范围供电',source_import_co2_kg:'对应调入排放',source_direct_factor:'来源直接因子'};return Object.entries(metrics||{}).map(([key,value])=>`${labels[key]||key} ${value==null?'未定义':Number(value).toFixed(key.includes('factor')?6:2)} ${key.includes('factor')?'kgCO₂/kWh':key.includes('kwh')?'kWh':key.includes('co2e')?'kgCO₂e':'kgCO₂'}`).join('；');}
 function svg(tag,attrs,text){const el=document.createElementNS(NS,tag);for(const[k,v]of Object.entries(attrs))el.setAttribute(k,v);if(text!==undefined)el.textContent=text;return el;}
 function category(id,kind,energy,index){return energy&&palette[energy]?energy:index===5?'transmission':palette[kind]?kind:'unit';}
 function valueLabel(metrics){if(metrics?.direct_factor!==undefined||metrics?.average_factor!==undefined){return [['direct_factor','直接'],['average_factor','修正']].filter(([k])=>metrics[k]!==undefined).map(([k,n])=>n+' '+(metrics[k]===null?'未定义':Number(metrics[k]).toFixed(4))).join(' / ');}const value=metrics?.energy_kwh??metrics?.generation_kwh??metrics?.source_import_energy_kwh;return value===undefined?'':(metrics?.energy_kwh!==undefined?'E：':'')+Number(value).toFixed(1)+' kWh';}
 function paint(group,{name,kind,energy,index,metrics,role},x=0,y=0){group.classList.add('picture-node');
  group.querySelectorAll(':scope > rect,:scope > circle,:scope > text,:scope > .kg-texture,:scope > .kg-result-title').forEach(e=>e.remove());
  const cat=category(group.dataset.entityId,kind,energy,index);group.dataset.category=cat;
  group.append(texture(index,x-32,y-42,64));
  const caption=svg('text',{x,y:y+41,'text-anchor':'middle',class:'kg-caption'});
  caption.append(svg('tspan',{fill:palette[cat],'font-weight':'700'},'● '+typeNames[cat]+' '),svg('tspan',{fill:'#183c4c'},name));group.append(caption);
  const value=valueLabel(metrics);group.dataset.resultAvailable=String(Boolean(value));
  if(value)group.append(svg('text',{x,y:y+59,'text-anchor':'middle',class:'kg-value'},value));
  else if(group.dataset.pendingHint)group.append(svg('text',{x,y:y+59,'text-anchor':'middle',class:'kg-value'},group.dataset.pendingHint));
  if(role==='missing')group.append(svg('text',{x,y:y+76,'text-anchor':'middle',class:'kg-role'},'× 覆盖缺失，未选中'));
  else if(role==='target')group.append(svg('text',{x,y:y+76,'text-anchor':'middle',class:'kg-role'},'核算目标'));
  const title=svg('title',{class:'kg-result-title'},name+(describe(metrics)?'：'+describe(metrics):'')+(metrics&&group.dataset.partial==='true'?'（仅参与本次计算机组汇总）':''));group.append(title);
 }
 function decorate(root){if(!root)return;const state=bindings.get(root.id);root.querySelectorAll('[data-entity-id]').forEach(g=>{
   const id=g.dataset.entityId,base=state?.view?.nodes.find(n=>n.entity_id===id),result=state?.bucket?.nodes.find(n=>n.entity_id===id)||base;
   g.dataset.nodeName ||= g.querySelector('text')?.textContent||g.getAttribute('aria-label')||id;
   if(!g.dataset.pendingHint)g.dataset.pendingHint=g.querySelector('.node-extra')?.textContent||'';
   const kind=g.dataset.kind||base?.kind||'unit',energy=base?.energy_type||g.dataset.energyType||Object.keys(palette).find(e=>id===e||id.endsWith('-'+e)),index=base?.asset_index??slots[energy]??slots[kind]??7;
   g.dataset.partial=String(result?.scope==='participating_units_only');
   paint(g,{name:g.dataset.nodeName,kind,energy,index,metrics:result?.metrics,role:g.dataset.role});
   if(!g.dataset.boundResult){g.addEventListener('click',()=>{const current=bindings.get(root.id);const row=current?.bucket?.nodes.find(n=>n.entity_id===id)||current?.view?.nodes.find(n=>n.entity_id===id);const host=document.getElementById(root.id==='dispatchGraph'?'entitySummary':'entityInfo');let description=host?.textContent||'';const parameters=description.match(/排放参数 (\{.*\})。/);if(parameters)description=description.replace(parameters[0],'排放参数见下方明细。');const body=showInfo(g.dataset.nodeName,description);if(parameters){const details=document.createElement('details'),summary=document.createElement('summary'),pre=document.createElement('pre');summary.textContent='排放参数与来源';try{pre.textContent=JSON.stringify(JSON.parse(parameters[1]),null,2);}catch{pre.textContent=parameters[1];}details.append(summary,pre);body.append(details);}const info=document.createElement('p');info.className='kg-node-context';info.textContent='节点 ID：'+id+(current?.view?.run_id?' · 任务：'+current.view.run_id:'');body.prepend(info);const metrics=document.createElement('p');metrics.className='kg-node-metrics';metrics.textContent=describe(row?.metrics)||'该节点暂无已完成的计算结果。';body.append(metrics);if(root.id==='dispatchGraph'){const note=document.createElement('p');note.className='kg-node-context';note.textContent=kind==='unit'?'E 为本次时段模型分配给该机组的发电量。':'E 为对应机组的发电量汇总；不应与下级节点重复相加。';body.append(note);}if(row?.scope==='imports_to_query_only'){const note=document.createElement('p');note.textContent='仅表示本次核算范围和时段的调入贡献，不代表来源地区总发电量。';body.append(note);}if(row?.scope==='participating_units_only'){const note=document.createElement('p');note.textContent='仅汇总参与本次计算的机组，不代表整个地区的完整统计值。';body.append(note);}});g.dataset.boundResult='true';}
 });}

 function bind(rootId,view,index=0){bindings.set(rootId,{view,bucket:view?.buckets?.[index]});decorate(document.getElementById(rootId));}
 function state(rootId,phase,runId,error=null){const root=document.getElementById(rootId);if(root){root.dataset.taskPhase=phase;root.dataset.runId=runId||'';}document.dispatchEvent(new CustomEvent('kg:task-state',{detail:{module:rootId,phase,runId:runId||null,error,semantics:'real_task_stage_only'}}));}
 function legacy(root,nodes){const groups=[...root.querySelectorAll('g.kg-node')];for(const [i,n]of nodes.entries()){
   const group=root.querySelector('#'+CSS.escape('node-'+n.id))||groups[i];if(!group)continue;
   const circle=group.querySelector('circle'),x=circle?Number(circle.getAttribute('cx')||0):n.x,y=circle?Number(circle.getAttribute('cy')||0):n.y;
   const energy=n.energy_type||(slots[n.id]!==undefined?n.id:null),index=slots[energy]??slots[n.kind]??7;
   group.dataset.entityId=n.id;group.dataset.nodeName=n.name||n.label;paint(group,{name:n.name||n.label,kind:n.kind,energy,index},x,y);
 }}

 window.KGVisual={bind,decorate,state,legacy,openDialog,showInfo,getBinding:rootId=>structuredClone(bindings.get(rootId)||null)};
})();
