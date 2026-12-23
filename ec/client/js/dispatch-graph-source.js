/* Use the same versioned knowledge store as dispatch; no hardcoded-data fallback. */
(() => {
 const base=location.pathname.replace(/[^/]*$/,'');
 const api=async path=>{const r=await fetch(base+'api/dispatch'+path),b=await r.json();if(!r.ok)throw new Error(b.error?.message||'图谱加载失败');return b.data;};
 const relations={CONTAINS_PLANT:'包含电厂',HAS_UNIT:'拥有机组',USES_ENERGY:'使用能源'};
 function preferred(){try{return JSON.parse(sessionStorage.getItem('a2-dispatch-graph-selection')||'{}');}catch{return {};}}
 async function source(graph,stamp){
  const legacy=[];const library=await window.KGCatalog.list();const all=library;if(!all.length)throw new Error('尚未上传图谱资料。请先在文档实体抽取中上传资料，再完成表格关系抽取、综合图谱及业务完善。');
  if(!graph.dispatchToolbar){
   const bar=document.createElement('div');bar.className='dispatch-graph-toolbar';
   const dataset=document.createElement('select'),scenario=document.createElement('select'),status=document.createElement('span');
   dataset.setAttribute('aria-label','图谱数据集版本');scenario.setAttribute('aria-label','图谱时段');
   bar.append(dataset,scenario,status);graph.svg.before(bar);graph.dispatchToolbar={bar,dataset,scenario,status};
   dataset.onchange=()=>{graph.dispatchContext=null;graph.renderInitialGraph();};
   scenario.onchange=()=>graph.renderInitialGraph();
  }
  const ui=graph.dispatchToolbar;ui.status.textContent='加载中…';
  const old=graph.dispatchContext||preferred();const chosen=ui.dataset.value?all.find(d=>(d.key||d.dataset_id+'@'+d.version)===ui.dataset.value):null;
  const item=chosen||all.find(d=>d.key&&d.key===old.dataset_key)||library[0]||legacy.find(d=>d.dataset_id===old.dataset_id&&d.version===old.version)||legacy[0];
  ui.dataset.replaceChildren();all.forEach(d=>{const o=document.createElement('option');o.value=d.key||d.dataset_id+'@'+d.version;o.textContent=d.title||('原图谱：'+d.dataset_id+' · v'+d.version);ui.dataset.append(o);});ui.dataset.value=item.key||item.dataset_id+'@'+item.version;
  if(item.library)return window.KGCatalog.load(item,graph,stamp);graph.libraryRecord=null;graph.libraryActions?.replaceChildren();ui.scenario.disabled=false;
  const q=new URLSearchParams({dataset_id:item.dataset_id,version:item.version});const list=await api('/scenarios?'+q);
  const sid=(list.scenarios.some(s=>s.scenario_id===ui.scenario.value)?ui.scenario.value:null)||
   (list.scenarios.some(s=>s.scenario_id===old.scenario_id)?old.scenario_id:list.scenarios[0].scenario_id);
  ui.scenario.replaceChildren();list.scenarios.forEach(s=>{const o=document.createElement('option');o.value=s.scenario_id;o.textContent=s.time_start.slice(0,16);ui.scenario.append(o);});ui.scenario.value=sid;q.set('scenario_id',sid);
  const data=await api('/graph?'+q);graph.dispatchContext={dataset_id:item.dataset_id,version:item.version,scenario_id:sid};
  sessionStorage.setItem('a2-dispatch-graph-selection',JSON.stringify(graph.dispatchContext));window.DispatchGraphSelection=graph.dispatchContext;
  ui.status.textContent=`仿真图谱：${data.nodes.length}实体 / ${data.relations.length}关系，与调度同源`;
  const columns={region:80,plant:330,unit:650,energy:1130},counts={};data.nodes.forEach(n=>counts[n.kind]=(counts[n.kind]||0)+1);const indices={};
  const nodes=data.nodes.map(n=>{const i=indices[n.kind]||0;indices[n.kind]=i+1;return {...n,label:n.name,type:({region:'region',plant:'facility',unit:'equipment',energy:'resource'})[n.kind],
     x:n.kind==='unit'?650+(['thermal','hydro','wind','solar'].indexOf(n.energy_type)%2)*210:columns[n.kind],y:n.kind==='unit'?100+Math.max(0,data.period_records.plants.findIndex(p=>p.id===n.plant_id))*260+Math.floor(['thermal','hydro','wind','solar'].indexOf(n.energy_type)/2)*130:counts[n.kind]===1?420:120+i*580/(counts[n.kind]-1),description:'仿真调度实体；属性来自统一知识图谱'};});
  return {nodes,links:data.relations.map(r=>({source:r.source_id,target:r.target_id,label:relations[r.type],type:r.type})),data};
 }
 function details(graph,node){
  if(graph.libraryRecord)return window.KGCatalog.details(graph,node);
  const panel=KGVisual.openDialog(node.name||node.label);
  panel.replaceChildren();
  const pre=document.createElement('pre');pre.style.whiteSpace='pre-wrap';pre.textContent='加载实体属性…';panel.append(pre);
  const select=document.createElement('select');select.id='neighbor-depth';[1,2,3,4].forEach(n=>{const o=document.createElement('option');o.value=n;o.textContent=n+'跳邻域';select.append(o);});panel.append(select);
  const near=document.createElement('button');near.textContent='查看邻域';near.onclick=()=>graph.filterNeighborhood(node.id);panel.append(near);
  const full=document.createElement('button');full.textContent='恢复全图';full.onclick=()=>graph.restoreFullGraph();panel.append(full);
  const link=document.createElement('a');link.textContent='用此图谱场景进行调度';link.style.display='block';link.style.marginTop='12px';link.href='low-carbon-dispatch.html?'+new URLSearchParams({...graph.dispatchContext,entity:node.id});panel.append(link);
  const factor=document.createElement('a'),target=node.kind==='unit'?node.plant_id:['region','plant'].includes(node.kind)?node.id:null;
  if(target){const period=graph.dispatchSnapshot?.scenario;factor.textContent=node.kind==='unit'?'用所属电厂核算碳因子（非单机组因子）':'用此对象和时段核算碳因子';factor.style.display='block';factor.style.marginTop='8px';factor.href='spatiotemporal-carbon-factor.html?'+new URLSearchParams({target_id:target,focus_entity:node.id,...(period?{time_start:period.time_start,time_end:period.time_end}:{})});panel.append(factor);}

  // Details are hosted by the accessible node dialog, not the graph sidebar.
  const q=new URLSearchParams(graph.dispatchContext);api('/graph/entities/'+encodeURIComponent(node.id)+'?'+q).then(data=>{pre.textContent=JSON.stringify(data,null,2);}).catch(e=>{pre.textContent=e.message;});
 }
 function install(Type,detailed){
  const render=Type.prototype.renderGraph;Type.prototype.renderGraph=function(...args){const result=render.apply(this,args);window.KGVisual?.legacy(this.svg,args[0]||this.nodes);return result;};
  const oldName=Type.prototype.getNodeTypeName;
  Type.prototype.getNodeTypeName=function(kind){return kind==='region'?'地区':oldName.call(this,kind);};
  Type.prototype.showNodeInfo=function(node){this.svg.querySelectorAll('.selected').forEach(g=>g.classList.remove('selected'));this.svg.querySelector('[data-entity-id="'+CSS.escape(node.id)+'"]')?.classList.add('selected');details(this,node);};
  if(detailed){Type.prototype.clearHighlight=function(){this.svg.querySelectorAll('.selected').forEach(g=>g.classList.remove('selected'));this.selectedNode=null;};Type.prototype.highlightNode=function(id){this.clearHighlight();this.svg.querySelector('#'+CSS.escape('node-'+id))?.classList.add('selected');this.selectedNode=id;};}
  Type.prototype.renderInitialGraph=async function(){
   const stamp=(this.sourceRevision||0)+1;this.sourceRevision=stamp;
   try{const loaded=await source(this,stamp);if(stamp!==this.sourceRevision||loaded.stale)return;this.dispatchSnapshot=loaded.data.period_records;this.nodes=loaded.nodes;this.links=loaded.links;this.allNodes=this.nodes.map(n=>({...n}));this.allLinks=this.links.map(l=>({...l}));
    if(this.libraryRecord&&!this.showLegacy){this.svg.replaceChildren();this.svg.style.display='none';if(!this.legacyToggle){const button=document.createElement('button');button.textContent='切换原图视图';button.type='button';button.onclick=()=>{this.showLegacy=!this.showLegacy;this.svg.style.display=this.showLegacy?'':'none';document.getElementById('kg-source-graph').hidden=this.showLegacy;button.textContent=this.showLegacy?'返回综合图':'切换原图视图';this.renderInitialGraph();};this.dispatchToolbar.bar.append(button);this.legacyToggle=button;}return;}this.svg.style.display='';

    if(detailed){this.svg.replaceChildren();const g=document.createElementNS('http://www.w3.org/2000/svg','g');g.id='main-group';this.svg.append(g);this.renderGraph();this.autoFitGraph();}
    else{this.renderGraph(this.nodes,this.links);this.svg.setAttribute('viewBox','0 0 1260 '+(this.libraryRecord?Math.max(900,Math.ceil(this.nodes.length/7)*145+150):900));}window.KGVisual?.legacy(this.svg,this.nodes);
   }catch(e){if(stamp!==this.sourceRevision)return;this.svg.replaceChildren();const notice=document.createElementNS('http://www.w3.org/2000/svg','text');notice.setAttribute('x','30');notice.setAttribute('y','60');notice.textContent=e.message;this.svg.append(notice);if(this.dispatchToolbar)this.dispatchToolbar.status.textContent=e.message;console.error(e.message);}
  };
 }
 if(typeof KnowledgeGraph!=='undefined')install(KnowledgeGraph,false);
 if(typeof DetailedKnowledgeGraph!=='undefined')install(DetailedKnowledgeGraph,true);
 if(typeof openDetailedGraph!=='undefined')openDetailedGraph=()=>{window.location.href='detailed-knowledge-graph.html?'+new URLSearchParams(window.DispatchGraphSelection||{});};
 const query=new URLSearchParams(location.search);if(query.has('dataset_id'))sessionStorage.setItem('a2-dispatch-graph-selection',JSON.stringify({dataset_id:query.get('dataset_id'),version:Number(query.get('version')),scenario_id:query.get('scenario_id')}));
})();
