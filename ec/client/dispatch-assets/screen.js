'use strict';
(() => {
 const $=id=>document.getElementById(id), names={normal:'正常供电',peak:'高需求',low_renewable:'低风光',unit_derating:'机组降额',infeasible:'供电不足'},energyNames={thermal:'火电',hydro:'水电',wind:'风电',solar:'光伏'},states={queued:'排队中',running:'运行中',succeeded:'已完成',failed:'计算失败',cancelled:'已取消',interrupted:'已中断'};
 let datasets=[],selected=null,sid=null,graph=null,snapshot=null,activeJob=null,resultJob=null,pollTimer=null,revision=0,datasetRevision=0,busy=false,loading=false,booting=true;
 const make=(tag,text,cls)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;return el;};
 const svg=(tag,attrs,text)=>{const el=document.createElementNS('http://www.w3.org/2000/svg',tag);Object.entries(attrs).forEach(([k,v])=>el.setAttribute(k,v));if(text!==undefined)el.textContent=text;return el;};
 async function api(path,options={}){const base=location.pathname.replace(/[^/]*$/,'');const route=selected?.source_kind==='unified' && (path.startsWith('/scenarios?')||path.startsWith('/graph?')||path==='/validate'||path==='/runs'&&options.method==='POST')?'/unified'+path:path;const response=await fetch(base+'api/dispatch'+route,options),body=await response.json();if(!response.ok||!body.success)throw new Error(body.error?.message||'请求失败');return body.data;}
 const post=(path,body)=>api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 function message(text,error=false,id='inputStatus'){const el=$(id);if(!el)return;el.textContent=text;el.classList.toggle('error',error);}
 function bind(id,callback){const el=$(id);if(!el)return;el.onclick=()=>Promise.resolve().then(callback).catch(e=>message(e.message,true));}
 function datasetKey(item){return item.source_kind==='unified'?'unified:'+item.release_id:item.dataset_id+'@'+item.version;}
 function context(){return {dataset_id:selected.dataset_id,version:selected.version,scenario_id:sid,...(selected.source_kind==='unified'?{release_id:selected.release_id}:{})};}
 function requestBody(){if(selected?.source_kind!=='unified')throw new Error('请选择统一知识图谱发布版');const value=$('demand').value.trim(),demand=Number(value);if(!value||!Number.isFinite(demand)||demand<0)throw new Error('需求电量须为非负有限数值（kWh）');return {...context(),overrides:{demand_kwh:demand}};}
 function closeDialog(){$('detailDialog').close();}
 function dialog(title){closeDialog();$('dialogTitle').textContent=title;$('dialogBody').replaceChildren();$('detailDialog').showModal();return $('dialogBody');}
 $('closeDialog').onclick=closeDialog;
 function button(label,fn,cls='secondary'){const el=make('button',label,cls);el.onclick=()=>Promise.resolve().then(fn).catch(e=>{const p=make('p',e.message,'error');$('dialogBody').prepend(p);});return el;}
 function link(text,path){const a=make('a',text);a.href=location.pathname.replace(/[^/]*$/,'')+'api/dispatch'+path;return a;}
 function lockInputs(){for(const id of ['dataset','scenario','demand','runModel','unifiedRefresh']){if($(id))$(id).disabled=booting||busy||loading;}$('startRun').disabled=booting||busy||loading||!snapshot||!$('runModel').value;$('cancelRun').hidden=!busy;}
 function releaseDisplayName(item){return item?.display_name || item?.canonical_dataset_id || item?.dataset_id || '';}
 function updateDatasetInfo(item,sceneCount){const info=$('datasetInfo');if(!info)return;if(!item){info.textContent='尚无可用的统一调度图谱版本，请先在文档实体抽取与表格抽取后自动生成业务快照。';return;}const countPart=typeof sceneCount==='number'?` · ${sceneCount} 个可用调度时段`:'';info.textContent=`统一图谱：${releaseDisplayName(item)}（v${item.canonical_version}）${countPart}\n原生视图 ${item.dataset_id} / v${item.version} · 取数来自已发布资料图谱`;}
 function clearResult(){window.KGWorkflow?.clearTask();if(!busy)KGVisual.state('dispatchGraph','idle');KGVisual.bind('dispatchGraph',null);if(graph)drawGraph(graph);resultJob=null;$('resultDetails').disabled=true;$('resultState').textContent='等待运行';for(const id of ['emissionValue','reductionValue','energyValue'])$(id).textContent='—';$('comparisonBars').replaceChildren(make('p','完成后展示基准、参考与模型对比','muted'));$('energyMix').replaceChildren();for(const [id,text] of [['demandCheck','待校验'],['unitCheck','24 项'],['plantCheck','6 项']])$(id).textContent=text;}
 function drawGraph(view,plan){
  const root=$('dispatchGraph');root.replaceChildren();root.setAttribute('viewBox','0 0 1200 880');root.style.setProperty('--kg-height','790px');const points=new Map(),columns=[['region',75,'区域'],['plant',300,'电厂'],['unit',670,'机组'],['energy',1100,'能源']];
  const plantOrder=view.nodes.filter(n=>n.kind==='plant').map(n=>n.id),energyOrder=['thermal','hydro','wind','solar'];
  for(const [kind,x,label]of columns){root.append(svg('text',{x,y:25,class:'graph-label','text-anchor':'middle'},label));const nodes=view.nodes.filter(n=>n.kind===kind);nodes.forEach((n,i)=>{const plantIndex=plantOrder.indexOf(n.plant_id),ei=energyOrder.indexOf(n.energy_type);points.set(n.id,{n,x:kind==='unit'?565+(ei%2)*220:x,y:kind==='unit'?100+Math.max(0,plantIndex)*255+Math.floor(ei/2)*135:nodes.length===1?420:130+i*580/Math.max(1,nodes.length-1)});});}
  for(const relation of view.relations){const a=points.get(relation.source_id),b=points.get(relation.target_id);if(!a||!b)continue;root.append(svg('path',{d:`M${a.x+32},${a.y} C${a.x+65},${a.y} ${b.x-65},${b.y} ${b.x-32},${b.y}`,class:'graph-edge'}));}
  for(const {n,x,y}of points.values()){
   const node=svg('g',{class:'graph-node','data-kind':n.kind,'data-entity-id':n.id,'data-energy-type':n.energy_type||'','data-node-name':n.name,transform:`translate(${x},${y})`,tabindex:0,role:'button','aria-label':n.name});
   if(n.kind==='unit'){const row=snapshot?.unit_periods.find(r=>r.unit_id===n.id);if(row)node.dataset.pendingHint=`能力 ${row.min_energy_kwh.toFixed(0)}–${row.max_energy_kwh.toFixed(0)} kWh`;}
   const choose=()=>{root.querySelectorAll('.selected').forEach(e=>e.classList.remove('selected'));node.classList.add('selected');const row=snapshot?.unit_periods.find(r=>r.unit_id===n.id)||snapshot?.plant_periods.find(r=>r.plant_id===n.id);const unit=snapshot?.units.find(u=>u.id===n.id);let text=n.name+'（'+n.id+'）';if(row)text+=`：本次能力 ${row.min_energy_kwh}–${row.max_energy_kwh} kWh。`;if(unit)text+=` 所属 ${unit.plant_id}；能源 ${energyNames[unit.energy_type]}；排放参数 ${JSON.stringify(unit.emission)}。`;if(plan&&n.kind==='unit')text+=` 本次模型分配 ${plan.energy_kwh[n.id].toFixed(3)} kWh。`;$('entitySummary').textContent=text;};node.onclick=choose;node.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();choose();}};root.append(node);
  }KGVisual.decorate(root);
 }

 function renderCapacity(data){snapshot=data.input_snapshot;$('capacityValue').textContent=data.capacity_summary.effective_max_energy_kwh.toFixed(1)+' kWh';message(data.issues.length?data.issues.join('；'):'输入容量检查通过，计算后继续检查全部 31 项约束。',data.feasibility!=='feasible','capacityMessage');drawGraph(graph);}
 async function validateInput(){const token=++revision;const data=await post('/validate',requestBody());if(token!==revision)return;renderCapacity(data);}
 async function loadScene(){loading=true;lockInputs();const token=++revision;clearResult();sid=$('scenario').value;$('inputOrigin').textContent=`统一图谱 ${selected.canonical_dataset_id} / v${selected.canonical_version}`;
  try{const q=new URLSearchParams(context());const data=await api('/graph?'+q);if(token!==revision)return;graph=data;snapshot=data.period_records;$('demand').value=snapshot.scenario.demand_kwh;renderCapacity({input_snapshot:snapshot,capacity_summary:data.capacity_summary,issues:data.capacity_summary.issues,feasibility:data.capacity_summary.feasibility});$('contextLabel').textContent=`${snapshot.scenario.time_start.slice(0,16).replace('T',' ')} / ${names[snapshot.scenario.scenario_type]} / 统一图谱 v${selected.canonical_version}`;$('graphBadge').textContent=`${data.nodes.length} 实体 · ${data.relations.length} 关系`;message('已读取图谱场景，可直接开始计算。');setProgress(null);
  }finally{loading=false;lockInputs();}
 }
 async function loadDataset(item,wantedSid){
  if(!item)throw new Error('数据集不存在，请刷新后选择');const stamp=++datasetRevision;selected=item;void window.KGSourceGraph?.showRelease(item.release_id);snapshot=null;graph=null;clearResult();$('dispatchGraph').replaceChildren();loading=true;lockInputs();$('dataset').value=datasetKey(item);updateDatasetInfo(item);
  try{const data=await api('/scenarios?'+new URLSearchParams({dataset_id:item.dataset_id,version:item.version,release_id:item.release_id}));if(stamp!==datasetRevision)return;if(!data.scenarios.length)throw new Error('此版本没有声明可选择的调度时段，请补充范围后发布。');updateDatasetInfo(item,data.scenarios.length);$('scenario').replaceChildren();data.scenarios.forEach(s=>{const o=make('option',s.time_start.slice(0,16).replace('T',' ')+' / '+names[s.scenario_type]);o.value=s.scenario_id;$('scenario').append(o);});if(wantedSid&&!data.scenarios.some(s=>s.scenario_id===wantedSid))throw new Error('链接中的调度时段不属于此版本，未换用其他时段，请重新选择。');if(wantedSid)$('scenario').value=wantedSid;await loadScene();}
  finally{if(stamp===datasetRevision){loading=false;lockInputs();}}
 }
 function setProgress(job){if(job?.id)void window.KGWorkflow?.showTask('dispatch',job.id);else window.KGWorkflow?.clearTask();KGVisual.state('dispatchGraph',job?.visualization?.phase||job?.state||'idle',job?.id);const running=job&&['queued','running'].includes(job.state);busy=!!running;document.body.classList.toggle('is-running',busy);$('graphStage').classList.toggle('computing',busy);lockInputs();const percent=job?.state==='succeeded'?100:(job?.progress?.percent||0);$('runProgress').value=percent;$('runPercent').textContent=percent+'%';$('runStage').textContent=job?(job.error||job.progress?.message||states[job.state]):'待计算';$('runMeta').textContent=job?`任务 ${job.id.slice(0,12)} · ${states[job.state]}；动画表示任务阶段，不是注意力权重。`:'动画展示任务阶段，不代表真实注意力权重。LSTM 参与离线训练。';$('runStage').classList.toggle('error',!!job&&['failed','interrupted'].includes(job.state));const stage=percent>=100?4:percent>=55?2:percent>=5?1:0;$('processSteps').querySelectorAll('li').forEach((e,i)=>{e.classList.toggle('complete',i<stage);e.classList.toggle('active',busy&&i===stage);});}
 function renderResult(job){KGVisual.bind('dispatchGraph',job.visualization);resultJob=job;$('resultState').textContent=states[job.state]+(job.result?' / 已保存':'');if(!job.result)return;const r=job.result,plan=r.plans.model_raw;if(r.kg_ticket){$('inputOrigin').textContent='统一图谱固定版本 '+r.kg_ticket.release_id.slice(-10);$('runMeta').textContent+=' 图谱版本 '+r.kg_ticket.release_id.slice(-10)+'，输入 '+r.kg_ticket.task_snapshot_sha256.slice(0,12)+'…';}$('emissionValue').textContent=plan.total_emission_kg_co2e.toFixed(2);$('reductionValue').textContent=r.reduction_percent===null?'不适用':r.reduction_percent.toFixed(2)+'%';$('energyValue').textContent=plan.total_energy_kwh.toFixed(3);$('comparisonBars').replaceChildren();const max=Math.max(...Object.values(r.plans).map(p=>p.total_emission_kg_co2e));for(const [key,label] of [['baseline','基准'],['reference','参考'],['model_raw','模型']]){const p=r.plans[key],row=make('div',undefined,'comparison-row'),track=make('div',undefined,'bar-track'),bar=make('div',undefined,'bar-fill');bar.style.width=(max?100*p.total_emission_kg_co2e/max:0)+'%';track.append(bar);row.append(make('span',label),track,make('span',p.total_emission_kg_co2e.toFixed(2)));$('comparisonBars').append(row);}
  for(const [group,id] of [['demand','demandCheck'],['unit','unitCheck'],['plant','plantCheck']]){const checks=plan.constraint_checks.filter(c=>c.group===group);$(id).textContent=checks.filter(c=>c.satisfied).length+'/'+checks.length+' 通过';$(id).className=checks.every(c=>c.satisfied)?'success':'error';}
  const mix={};r.input_snapshot.units.forEach(u=>mix[u.energy_type]=(mix[u.energy_type]||0)+plan.energy_kwh[u.id]);$('energyMix').replaceChildren();for(const [key,value] of Object.entries(mix))$('energyMix').append(make('span',energyNames[key]+' '+(plan.total_energy_kwh?100*value/plan.total_energy_kwh:0).toFixed(1)+'%','mix-tag'));$('resultDetails').disabled=false;
 }
 async function observeJob(){if(!activeJob)return;try{const job=await api('/runs/'+activeJob);setProgress(job);if(!busy){clearInterval(pollTimer);pollTimer=null;renderResult(job);if(job.result){snapshot=job.result.input_snapshot;drawGraph(graph,job.result.plans.model_raw);}message(job.error||'调度完成，结果已保存。',job.state!=='succeeded');}}catch(e){clearInterval(pollTimer);pollTimer=null;KGVisual.state('dispatchGraph','polling_unavailable',activeJob);message('状态读取失败：'+e.message+'。可从调度记录重新查看。',true);}}
 bind('startRun',async()=>{KGVisual.state('dispatchGraph','submitting');busy=true;lockInputs();clearResult();try{const body=requestBody();const valid=await post('/validate',body);renderCapacity(valid);if(valid.feasibility!=='feasible')message('当前输入未通过检查，统一图谱任务不会进入队列。');const job=await post('/runs',{...body,model_id:$('runModel').value});activeJob=job.id;setProgress(job);clearInterval(pollTimer);await observeJob();if(busy)pollTimer=setInterval(observeJob,700);}catch(e){KGVisual.state('dispatchGraph','submission_failed');busy=false;lockInputs();throw e;}});
 bind('cancelRun',async()=>{if(activeJob){await post('/runs/'+activeJob+'/cancel',{});await observeJob();}});
 $('demand').onchange=()=>{clearResult();validateInput().catch(e=>message(e.message,true));};
 $('dataset').onchange=()=>{const item=datasets.find(d=>datasetKey(d)===$('dataset').value);if(item)loadDataset(item).catch(e=>message(e.message,true));};
 $('scenario').onchange=()=>{loadScene().catch(e=>message(e.message,true));};
 bind('resultDetails',()=>{if(!resultJob?.result)return;const r=resultJob.result,root=dialog('分机组结果与导出'),actions=make('div',undefined,'dialog-actions');actions.append(link('导出 CSV','/runs/'+resultJob.id+'/export'),link('导出完整 JSON','/runs/'+resultJob.id+'/export?format=json'));root.append(make('p','任务 '+resultJob.id+'；以下为任务保存时的输入与结果。'),actions);const wrap=make('div',undefined,'scroll-table'),table=make('table'),head=make('tr');['机组','基准 kWh','参考 kWh','模型 kWh','模型排放 kgCO₂e'].forEach(t=>head.append(make('th',t)));table.append(head);for(const u of r.input_snapshot.units){const tr=make('tr'),td=make('td');td.append(button(u.name,()=>{$('entitySummary').textContent=JSON.stringify(u)+'；模型电量 '+r.plans.model_raw.energy_kwh[u.id].toFixed(3)+' kWh';closeDialog();}));tr.append(td);for(const value of [r.plans.baseline.energy_kwh[u.id],r.plans.reference.energy_kwh[u.id],r.plans.model_raw.energy_kwh[u.id],r.plans.model_raw.emissions_kg_co2e[u.id]])tr.append(make('td',value.toFixed(3)));table.append(tr);}wrap.append(table);root.append(wrap);const details=make('details');details.append(make('summary','任务输入快照、文件来源与逐条约束'),make('pre',JSON.stringify(r,null,2)));root.append(details);});
 async function openHistory(){const root=dialog('调度记录'),jobs=await api('/runs');if(!jobs.length){root.append(make('p','暂无调度记录'));return;}const wrap=make('div',undefined,'scroll-table'),table=make('table'),head=make('tr');['任务','时间','状态','操作'].forEach(t=>head.append(make('th',t)));table.append(head);for(const j of jobs){const row=make('tr');row.append(make('td',j.id.slice(0,10)),make('td',new Date(j.created).toLocaleString('zh-CN')),make('td',states[j.state]));const td=make('td');td.append(button('查看',async()=>{if(busy&&activeJob!==j.id)throw new Error('请先等待或取消当前运行任务');const job=await api('/runs/'+j.id);clearResult();activeJob=j.id;const frozenInput=await api('/unified/runs/'+j.id+'/input');if(frozenInput.provider==='unified_knowledge_graph'){const f=frozenInput,s=f.snapshot;selected=datasets.find(d=>d.release_id===f.kg_ticket.release_id)||{dataset_id:s.dataset_id,version:s.dataset_version,release_id:f.kg_ticket.release_id,canonical_dataset_id:f.kg_ticket.canonical_dataset_id||s.dataset_id,canonical_version:f.kg_ticket.canonical_dataset_version||s.dataset_version,source_kind:'unified'};sid=s.scenario.scenario_id;snapshot=s;graph=f.graph_snapshot;$('contextLabel').textContent='统一图谱历史快照 / '+s.scenario.time_start.slice(0,16).replace('T',' ');$('inputOrigin').textContent='固定发布版 '+f.kg_ticket.release_id.slice(-10);$('demand').value=s.scenario.demand_kwh;$('capacityValue').textContent=graph.capacity_summary.effective_max_energy_kwh.toFixed(1)+' kWh';if(datasets.some(d=>datasetKey(d)===datasetKey(selected)))$('dataset').value=datasetKey(selected);$('scenario').replaceChildren(new Option(s.scenario.time_start,sid));renderResult(job);drawGraph(graph,job.result?.plans.model_raw);setProgress(job);if(busy){clearInterval(pollTimer);pollTimer=setInterval(observeJob,700);}closeDialog();message('已读取保存的统一图谱输入及历史结果，不重新查询当前默认图谱。');return;}if(job.result){const s=job.result.input_snapshot;selected=datasets.find(d=>d.dataset_id===s.dataset_id&&d.version===s.dataset_version)||{dataset_id:s.dataset_id,version:s.dataset_version};sid=s.scenario.scenario_id;graph=await api('/graph?'+new URLSearchParams(context()));snapshot=s;$('contextLabel').textContent='历史快照 / '+s.scenario.time_start.slice(0,16).replace('T',' ');$('demand').value=s.scenario.demand_kwh;$('inputOrigin').textContent='历史图谱快照';renderResult(job);drawGraph(graph,job.result.plans.model_raw);}setProgress(job);if(busy){clearInterval(pollTimer);pollTimer=setInterval(observeJob,700);}closeDialog();message(job.error||'已载入保存的任务快照。',job.state==='failed');}));if(j.state==='interrupted')td.append(button('恢复原任务',async()=>{await post('/runs/'+j.id+'/resume',{});await openHistory();message('已按保存输入恢复原任务；请在历史记录中点击查看。');}));if(j.state==='succeeded')td.append(link('CSV','/runs/'+j.id+'/export'));if(['queued','running'].includes(j.state))td.append(button('取消',async()=>{await post('/runs/'+j.id+'/cancel',{});await openHistory();}));row.append(td);table.append(row);}wrap.append(table);root.append(wrap);}
 bind('historyButton',openHistory);

 async function fetchReleaseNames(){try{const r=await fetch(location.pathname.replace(/[^/]*$/,'')+'api/knowledge-graph/automatic/release-names',{headers:{Authorization:'Bearer '+(localStorage.getItem('token')||'')}});const b=await r.json();return (r.ok&&b.success&&b.data?.names)||{};}catch{return {};}}
 function dedupeLatestByDraft(list,nameMap,pinnedReleaseId){
  const byDraft=new Map(),order=[];
  for(const d of list){
   const info=nameMap[d.release_id];
   if(info?.deleted&&d.release_id!==pinnedReleaseId)continue;
   const groupKey=info?.draft_id||d.canonical_dataset_id||d.release_id;
   const prev=byDraft.get(groupKey);
   if(!prev||(d.canonical_version||0)>(prev.canonical_version||0)){
    if(!prev)order.push(groupKey);
    byDraft.set(groupKey,d);
   }
  }
  const out=order.map(k=>byDraft.get(k));
  if(pinnedReleaseId&&!out.some(d=>d.release_id===pinnedReleaseId)){
   const pin=list.find(d=>d.release_id===pinnedReleaseId);
   if(pin)out.unshift(pin);
  }
  return out;
 }
 async function refreshUnified(){
  const key=selected?datasetKey(selected):'';
  const pinnedRid=new URLSearchParams(location.search).get('release_id')||selected?.release_id||'';
  const [allReleases,nameMap]=await Promise.all([api('/unified/releases'),fetchReleaseNames()]);
  for(const d of allReleases){const info=nameMap[d.release_id];if(info?.name)d.display_name=info.name;}
  const dispatchReady=allReleases.filter(d=>d.source_kind==='unified'&&d.view_registered&&d.state==='valid');
  const pool=dispatchReady.length?dispatchReady:allReleases.filter(d=>d.source_kind==='unified');
  const deduped=dedupeLatestByDraft(pool,nameMap,pinnedRid);
  datasets=deduped.length?deduped:pool;
  $('dataset').replaceChildren();
  for(const d of datasets){
   const label=releaseDisplayName(d);
   const option=make('option',`${label} · v${d.canonical_version}${d.state!=='valid'?'（已隔离）':d.view_registered?'':'（待核准）'}`);
   option.value=datasetKey(d);
   $('dataset').append(option);
  }
  if(key&&datasets.some(d=>datasetKey(d)===key))$('dataset').value=key;
  lockInputs();
 }

 bind('unifiedRefresh',async()=>{
  loading=true;lockInputs();
  try{
   await refreshUnified();
   const current=datasets.find(d=>datasetKey(d)===$('dataset').value)||datasets[0];
   if(current){await loadDataset(current);message('已刷新统一图谱版本，可直接切换选择。');}
   else{updateDatasetInfo(null);message('尚无可用的统一调度图谱版本。',true);}
  }finally{loading=false;lockInputs();}
 });

 (async()=>{
  const session=await window.dispatchSessionReady;
  const automatic=await window.KGAutomatic.forModule('dispatch');
  if(automatic.blocked){updateDatasetInfo(null);message(automatic.message,true);return;}
  $('sessionLabel').textContent=session.username+' / '+(session.is_admin?'管理员':'普通用户');
  $('demand').readOnly=false;$('demand').min='0';$('demand').step='any';$('demand').title='本次调度需求，可手动调整；不修改原图谱，计算仍需通过容量与机组约束检查';
  const models=await api('/models');
  for(const m of models.filter(m=>m.quality_accepted)){const o=make('option',m.name);o.value=m.model_id;$('runModel').append(o);}
  await refreshUnified();
  if(!datasets.length){snapshot=null;graph=null;selected=null;updateDatasetInfo(null);$('inputOrigin').textContent='等待统一知识图谱发布数据';message('尚无统一发布版本。请从文档实体抽取开始，完成业务完善和发布；不会载入旧仿真数据。');return;}
  const q=new URLSearchParams(location.search);
  if(automatic.release_id&&!q.has('release_id'))q.set('release_id',automatic.release_id);
  if(q.has('release_id')){
   const item=datasets.find(d=>d.release_id===q.get('release_id'));
   if(!item){snapshot=null;graph=null;clearResult();$('dispatchGraph').replaceChildren();updateDatasetInfo(null);lockInputs();throw new Error('链接中的统一发布版本不可读取，未换用原图谱，请刷新并明确选择版本。');}
   await loadDataset(item,q.get('scenario_id'));
  }else{
   const unifiedDefault=datasets.find(d=>d.source_kind==='unified'&&d.is_default)||datasets.find(d=>d.state==='valid'&&d.view_registered)||datasets[0];
   if(unifiedDefault)await loadDataset(unifiedDefault);
  }
  if(q.has('entity')&&graph){const node=$('dispatchGraph').querySelector('[aria-label="'+CSS.escape(graph.nodes.find(n=>n.id===q.get('entity'))?.name||'')+'"]');node?.dispatchEvent(new MouseEvent('click'));}
  lockInputs();
 })().catch(e=>message(e.message,true)).finally(()=>{booting=false;lockInputs();});
})();
