/* Truthful task feedback and in-page result layout; no synthetic model output. */
(() => {
 'use strict';
 const dispatch=!!document.getElementById('dispatchGraph'),root=document.getElementById(dispatch?'dispatchGraph':'knowledgeGraph'),banner=document.getElementById('ingestBanner'),stage=document.getElementById('graphStage');
 if(!root||!banner)return;let submittedHere=false;
 const packets=document.createElement('span');packets.className='ingest-packets';packets.setAttribute('aria-hidden','true');packets.innerHTML='<i></i><i></i><i></i><b>→</b>';banner.querySelector('.ingest-stream').replaceWith(packets);
 document.getElementById('ingestDestination').textContent=dispatch?'调度模型':'检索与因子核算';
 const messages={submitting:'正在提交图谱取数请求',queued:'任务已入队，等待执行',running:'后台正在执行计算',computation:'正在进行模型计算与约束校验',retrieval:'模型正在检索知识图谱',attributes:'正在读取时序数据并检查覆盖',calculation:'正在执行真实公式依赖计算',result:'计算完成，真实结果已映射到图谱节点',failed:'任务失败，未发布成功结果',cancelled:'任务已取消，未发布成功结果',interrupted:'任务中断，等待恢复或重新提交',submission_failed:'提交失败，请检查输入或服务',polling_unavailable:'暂时无法读取状态，未判定任务失败',snapshot_unavailable:'暂时无法读取快照，保留最后确认状态'};
 document.addEventListener('kg:task-state',event=>{
  const {module,phase,runId,error}=event.detail;if(module!==root.id)return;
  const busy=['submitting','queued','running','computation','retrieval','attributes','calculation'].includes(phase),bad=['failed','submission_failed','polling_unavailable','snapshot_unavailable','interrupted'].includes(phase);
  if(['failed','cancelled','submission_failed','interrupted'].includes(phase))submittedHere=false;
  if(phase==='idle'){banner.hidden=true;stage.dataset.ingesting='false';return;}
  if(!busy)stage.classList.remove('computing','is-calculating');
  banner.hidden=false;banner.dataset.terminal=String(!busy);banner.dataset.error=String(bad);stage.dataset.ingesting=String(busy);stage.dataset.taskActive=String(busy);
  document.getElementById('ingestStatus').textContent=(phase==='failed'&&error?.message?'任务失败：'+error.message:messages[phase]||phase)+(runId?' · '+runId.slice(0,10):'');
  if(phase==='result'&&submittedHere){submittedHere=false;setTimeout(()=>document.getElementById('resultDock')?.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'start'}),120);}
  if(phase==='submitting'){submittedHere=true;
   for(const id of dispatch?['emissionValue','reductionValue','energyValue']:['directValue','averageValue']){const el=document.getElementById(id);if(el)el.textContent='—';}
   const result=document.getElementById('resultState');if(result)result.textContent='正在提交新任务，等待真实结果';
  }
 });
 const back=document.createElement('button');back.type='button';back.className='secondary';back.textContent='回到图谱查看节点结果';back.addEventListener('click',()=>stage.scrollIntoView({behavior:'smooth',block:'center'}));document.getElementById('resultDock')?.append(back);
 // Add a clear/whole-graph switch without moving to another page.
 const toolbar=document.createElement('div');toolbar.className='graph-view-switch';toolbar.style.cssText='display:flex;gap:8px;margin:8px 0;font-size:12px';
 for(const [text,height]of [['完整视图','680px'],['清晰视图',null]]){const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent=text;button.addEventListener('click',()=>{root.dataset.sizeMode=height?'fit':'clear';root.style.setProperty('--kg-display-height',height||'var(--kg-height,1050px)');stage.scrollTop=0;});toolbar.append(button);}
 stage.before(toolbar);
})();
