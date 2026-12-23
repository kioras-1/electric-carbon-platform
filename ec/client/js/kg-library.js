/* The existing KG screen browses saved documents and published business graphs. */
(() => {
 const token=localStorage.getItem('token');
 async function get(path){const r=await fetch(location.pathname.replace(/[^/]*$/,'')+'api/'+path,{headers:{Authorization:'Bearer '+token}}),b=await r.json();if(!r.ok||b.success===false)throw Error(b.error?.message||b.message||'资料图谱读取失败');return b.data??b;}
 const titles={dispatch:'进入低碳调度',factor_direct:'进入直接因子计算',factor_average:'进入平均因子计算'};
 function anchor(parent,text,href){const a=document.createElement('a');a.textContent=text;a.href=href;a.style.marginRight='14px';parent.append(a);}
 window.KGCatalog={
  async list(){const [drafts,releases]=await Promise.all([get('entity-extract/datasets?summary=1'),get('knowledge-graph/v1/datasets')]);return [...releases.releases.map(r=>({...r,library:true,key:'release:'+r.release_id,title:'已发布：'+r.dataset_id+' / v'+r.version})),...drafts.datasets.map(d=>({...d,library:true,key:'draft:'+d.id,title:'资料草稿：'+d.name+' / 修订'+d.revision}))];},
  async load(item,graph,stamp){
   const published=item.key.startsWith('release:');if(published)void window.KGSourceGraph?.showRelease(item.release_id);else void window.KGSourceGraph?.showDraft(item.id);const payload=published?await get('knowledge-graph/v1/releases/'+item.release_id+'/graph'):await get('entity-extract/complete-graphs/'+item.id);const data=published?payload:payload.graph;
   if(stamp!==graph.sourceRevision)return {stale:true};
   const overview=published?await get('knowledge-graph/workflow/releases/'+item.release_id):null;
   const guidance=published?null:await get('knowledge-graph/documents/'+encodeURIComponent(item.id)+'/guidance');
   if(stamp!==graph.sourceRevision)return {stale:true};
   const rawNodes=data.nodes||[],rawEdges=data.relations||data.edges||[];
   const nodes=rawNodes.map((n,i)=>({...n,name:n.name||n.label||n.id,label:n.name||n.label||n.id,kind:n.kind||'document_entity',type:({region:'region',plant:'facility',unit:'equipment',energy:'resource'})[n.kind]||n.type||'factor',x:90+(i%7)*170,y:100+Math.floor(i/7)*145}));
   const links=rawEdges.map(e=>({source:e.source_id||e.from,target:e.target_id||e.to,label:e.relation||e.predicate||'',type:e.relation||'document'}));
   let bar=graph.libraryActions;if(!bar){bar=document.createElement('div');bar.className='dispatch-graph-toolbar';graph.dispatchToolbar.bar.after(bar);graph.libraryActions=bar;}bar.replaceChildren();
   graph.dispatchContext={dataset_key:item.key,provider:published?'published':'draft'};graph.libraryRecord={item,published};
   graph.dispatchToolbar.scenario.replaceChildren(new Option(published?'发布版本固定资料':'草稿资料，尚未发布',''));graph.dispatchToolbar.scenario.disabled=true;
   graph.dispatchToolbar.status.textContent=`${item.title}：${nodes.length}实体 / ${links.length}关系；${published?'计算须通过用途和模型检查':'文档构图成功不等于核算数据完整'}`;
   if(published){for(const [key,title]of Object.entries(titles))if(overview.links[key])anchor(bar,title,overview.links[key]);if(!Object.keys(titles).some(k=>overview.links[k]))bar.append(document.createTextNode('尚无可运行资格，请查看缺口并完善数据。 '));anchor(bar,'用途资格与来源',overview.links.sources);}
   else{const note=document.createElement('p');note.textContent=guidance.message;note.setAttribute('role',guidance.training_examples?'alert':'status');bar.append(note);anchor(bar,'完善数据、检查缺口并发布',guidance.builder_url);const fields=document.createElement('details'),head=document.createElement('summary');head.textContent='两个专利分别需要什么业务数据';fields.append(head);for(const [key,items]of Object.entries(guidance.requirements)){const line=document.createElement('p');line.textContent=({dispatch:'低碳调度',direct_factor:'直接因子',average_factor:'调入修正平均因子'})[key]+'：'+items.join('；');fields.append(line);}bar.append(fields);}
   sessionStorage.setItem('a2-dispatch-graph-selection',JSON.stringify(graph.dispatchContext));window.DispatchGraphSelection=graph.dispatchContext;
   const limited=links.slice(0,100),ids=new Set(limited.flatMap(e=>[e.source,e.target]));return {nodes:nodes.filter(n=>ids.has(n.id)),links:limited,data:{}};
  },
  details(graph,node){const body=KGVisual.openDialog(node.name||node.label);body.replaceChildren();const pre=document.createElement('pre');pre.style.whiteSpace='pre-wrap';pre.textContent=JSON.stringify(node,null,2);body.append(pre);const item=graph.libraryRecord.item;anchor(body,'查看原资料图谱与来源',graph.libraryRecord.published?'kg-builder.html?type=all&release_id='+encodeURIComponent(item.release_id):'kg-builder.html?type=all&dataset='+encodeURIComponent(item.id));}
 };
})();
