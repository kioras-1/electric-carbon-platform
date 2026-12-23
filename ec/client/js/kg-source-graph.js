/* Read-only comprehensive extraction graphs; same renderer as the member builder. */
(() => {
 if(new URLSearchParams(location.search).get('mode')==='accounting')return;
 let generation=0,renderGeneration=0,canvas=null,key='',records=[];
 const make=(tag,text,cls)=>{const e=document.createElement(tag);if(text)e.textContent=text;if(cls)e.className=cls;return e;};
 const panel=make('section',undefined,'panel');panel.id='kg-source-graph';
 const head=make('div',undefined,'ksg-head');
 const heading=make('h2','输入资料综合图');
 const status=make('p','选择发布版本后显示其综合图快照。','ksg-status');
 head.append(heading,status);

 const toolbar=make('div',undefined,'ksg-toolbar');
 const select=make('select');select.setAttribute('aria-label','综合图来源资料');
 const search=make('input');search.type='search';search.placeholder='搜索实体或关系…';search.setAttribute('aria-label','搜索综合图');
 const previous=make('button','上一组'),next=make('button','下一组'),fit=make('button','适应画布'),neighbors=make('button','查看邻域'),reset=make('button','恢复浏览'),labels=make('button','显示边文字');
 for(const b of [previous,next,fit,neighbors,reset,labels])b.type='button';
 neighbors.disabled=true;
 const counts=make('span','','ksg-counts');
 toolbar.append(select,search,previous,next,fit,neighbors,reset,labels,counts);

 const host=make('div',undefined,'ksg-canvas');
 const evidence=make('pre',undefined,'ksg-evidence');
 const note=make('p','本视图沿用综合图样式展示抽取关系；下方计算使用同一发布版中已通过检查的规范业务数据，原类真实节点图与动态计算动画完整保留。','ksg-note');
 let page=0,focus=null,picked=null,edgeLabels=false;
 panel.append(head,toolbar,host,evidence,note);
 const main=document.querySelector('main')||document.body;main.prepend(panel);

 async function get(path){const r=await fetch(location.pathname.replace(/[^/]*$/,'')+'api/'+path,{headers:{Authorization:'Bearer '+localStorage.getItem('token')}}),b=await r.json();if(!r.ok||b.success===false)throw Error(b.error?.message||b.message||'综合图读取失败');return b.data??b;}
 async function draw(stamp){
  const renderStamp=++renderGeneration;
  delete host.dataset.rendered;
  canvas?.destroy();canvas=null;host.replaceChildren();evidence.textContent='';
  const record=records[Number(select.value)||0],graph=record?.graph;
  if(!graph?.edges?.length){status.textContent+='；该资料尚无综合关系，请先在综合图页面构建。';return;}
  if(!window.KgG6Canvas)throw Error('综合图渲染器未加载');
  const query=search.value.trim().toLowerCase(),byId=new Map(graph.nodes.map(n=>[n.id,n]));
  const matching=graph.edges.filter(e=>(!focus||e.from===focus||e.to===focus)&&(!query||[e.label,e.relation,byId.get(e.from)?.label,byId.get(e.to)?.label,e.from,e.to].some(v=>String(v||'').toLowerCase().includes(query))));
  const limit=100;page=Math.max(0,Math.min(page,Math.max(0,Math.ceil(matching.length/limit)-1)));const edges=matching.slice(page*limit,(page+1)*limit),ids=new Set(edges.flatMap(e=>[e.from,e.to]));const shown={...graph,nodes:graph.nodes.filter(n=>ids.has(n.id)),edges};
  counts.textContent=`当前 ${shown.nodes.length} 节点 / ${edges.length} 关系 · 共 ${matching.length} / ${graph.edges.length} 条`;previous.disabled=page===0;next.disabled=(page+1)*limit>=matching.length;
  if(!edges.length){host.textContent='未找到匹配关系，请调整搜索。';return;}
  const view=new window.KgG6Canvas(host,shown,item=>{evidence.textContent=JSON.stringify(item,null,2);},{showEdgeLabels:edgeLabels});canvas=view;
  view.setNodePickHandler(id=>{picked=id;neighbors.disabled=false;evidence.textContent=JSON.stringify(byId.get(id),null,2);return false;});
  await view.show(shown.edges.map((item,i)=>({id:'edge-'+i,item})));
  if(stamp!==generation||renderStamp!==renderGeneration){view.destroy();return;}
  host.dataset.rendered='true';host.dataset.selection=select.value;host.dataset.nodes=shown.nodes.length;host.dataset.edges=shown.edges.length;
 }
 async function load(kind,id,label){
  const next=kind+':'+id;if(next===key)return;key=next;page=0;focus=picked=null;search.value='';neighbors.disabled=true;const stamp=++generation;
  canvas?.destroy();canvas=null;host.replaceChildren();delete host.dataset.rendered;panel.dataset.releaseId=kind==='release'?id||'':'';panel.dataset.draftId=kind==='draft'?id||'':'';select.replaceChildren();evidence.textContent='';
  if(!id){status.textContent='尚无统一发布图谱，请先完成抽取、业务完善和发布。';return;}
  status.textContent='正在读取综合图…';
  try{
   const data=await get(kind==='release'?'knowledge-graph/workflow/releases/'+encodeURIComponent(id)+'/extraction-graphs':'entity-extract/complete-graphs/'+encodeURIComponent(id));
   if(stamp!==generation)return;
   records=kind==='release'?data.graphs:[{name:'当前资料草稿',graph:data.graph}];
   records.forEach((r,i)=>select.add(new Option((r.name||r.draft_id)+(r.revision?' / 修订'+r.revision:''),i)));
   const purpose=location.pathname.includes('low-carbon-dispatch')?'dispatch':location.pathname.includes('spatiotemporal-carbon-factor')?(new URLSearchParams(location.search).get('factor_type')==='average'?'average_factor':'direct_factor'):null;
   const preferred=records.findIndex(r=>r.profile===purpose);if(preferred>=0)select.value=String(preferred);
   status.textContent=kind==='release'?`${label||'当前计算输入版本'}：${id.slice(-12)} · 已锁定发布修订`:'当前抽取草稿：尚未发布，不能直接计算。';
   select.hidden=records.length<2;await draw(stamp);
  }catch(e){if(stamp===generation){key='';status.textContent='综合图暂不可读：'+e.message;}}
 }
 document.getElementById('factor')?.addEventListener('change',()=>{const purpose=document.getElementById('factor').value==='average'?'average_factor':'direct_factor',index=records.findIndex(r=>r.profile===purpose);if(index>=0){select.value=String(index);void draw(generation).catch(e=>status.textContent=e.message);}});
 neighbors.onclick=()=>{focus=picked;page=0;void draw(generation);};reset.onclick=()=>{focus=null;search.value='';page=0;void draw(generation);};labels.onclick=()=>{edgeLabels=!edgeLabels;labels.textContent=edgeLabels?'隐藏边文字':'显示边文字';canvas?.setShowEdgeLabels(edgeLabels);};
 search.oninput=()=>{clearTimeout(search.timer);search.timer=setTimeout(()=>{page=0;void draw(generation).catch(e=>status.textContent=e.message);},250);};previous.onclick=()=>{page--;void draw(generation);};next.onclick=()=>{page++;void draw(generation);};
 select.onchange=()=>{page=0;return draw(generation).catch(e=>status.textContent=e.message);};fit.onclick=()=>canvas?.fit();
 window.KGSourceGraph={showRelease:(id,label)=>load('release',id,label),showDraft:id=>load('draft',id)};
})();
