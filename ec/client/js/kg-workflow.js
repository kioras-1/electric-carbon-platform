/* Stage10: small source/history links across the existing independent pages. */
(() => {
 const token=localStorage.getItem('token');if(!token)return;
 const base=window.APP_CONFIG?.coreApiBaseUrl || `${location.origin}/api`;
 const make=(tag,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;};
 async function call(path){const response=await fetch(base+'/knowledge-graph/workflow'+path,{headers:{Authorization:'Bearer '+token}});const value=await response.json();if(!response.ok||!value.success)throw new Error(value.error?.message||'来源读取失败');return value.data;}
 function link(parent,label,url){const a=make('a',label);a.href=url;a.target='_blank';a.rel='noopener';a.title='在新标签中查看，保留当前任务或资料';a.style.marginRight='12px';parent.append(a);return a;}
 let taskKey='',taskGeneration=0;const cache=new Map();
 async function showTask(module,id){
  const key=module+':'+id;if(taskKey===key)return;taskKey=key;const generation=++taskGeneration;
  try{let data=cache.get(key);if(!data){data=await call(`/tasks/${module}/${encodeURIComponent(id)}`);cache.set(key,data);}if(generation!==taskGeneration)return;
   if(data.release_id){void window.KGSourceGraph?.showRelease(data.release_id,'当前结果任务固定版本');}
   else {void window.KGSourceGraph?.showRelease(null);}
  }catch{}
 }
 function clearTask(){taskKey='';taskGeneration++;document.getElementById('kg-task-lineage')?.remove();}
 window.KGWorkflow={showTask,clearTask};
 const params=new URLSearchParams(location.search);if(!location.pathname.endsWith('/kg-builder.html')||!params.get('release_id'))return;
 const panel=make('details');panel.id='kg-release-trace';panel.className='panel';panel.open=true;panel.style.padding='16px';panel.append(make('summary','发布版本、原始资料与历史来源（只读）'));
 const status=make('p','正在读取固定发布版…');status.id='kg-trace-status';const contents=make('div');panel.append(status,contents);document.querySelector('main')?.prepend(panel);
 async function download(rid,source){const response=await fetch(base+`/knowledge-graph/workflow/releases/${encodeURIComponent(rid)}/sources/${encodeURIComponent(source.id)}/download`,{headers:{Authorization:'Bearer '+token}});if(!response.ok){const value=await response.json();throw new Error(value.error?.message||'原件读取失败');}const url=URL.createObjectURL(await response.blob()),a=make('a');a.href=url;a.download=source.filename||source.title||'source.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
 (async()=>{
  let rid=params.get('release_id');const module=params.get('task_module'),id=params.get('task_id');
  if(module&&id){const task=await call(`/tasks/${encodeURIComponent(module)}/${encodeURIComponent(id)}`);if(task.release_id!==rid)throw new Error('任务固定版本与链接版本不一致，已停止读取。');contents.append(make('p',`任务 ${task.task_id}；历史输入已固定；原生摘要 ${task.tickets[0].native_payload_sha256}。`));}
  const data=await call('/releases/'+encodeURIComponent(rid));contents.append(make('strong',`${data.dataset_id} / v${data.version} / ${data.state==='valid'?'已发布':'已隔离'}`),make('p',`版本 ${rid}；摘要 ${data.canonical_sha256}；${data.counts.entities}个实体、${data.counts.relations}条关系。`),make('p','本栏显示已发布版本；草稿修改不会改变此版本。'));
  const nav=make('div');for(const [name,label]of [['dispatch','进入低碳调度'],['factor_direct','进入直接因子核算'],['factor_average','进入平均因子核算']])if(data.links[name])link(nav,label,data.links[name]);contents.append(nav);
  for(const draft of data.drafts)link(contents,`查看当前草稿（发布时为修订${draft.revision}，编辑不改本版本）`,draft.url);
  for(const source of data.sources){const box=make('details');box.dataset.sourceId=source.id;const kinds={document:'上传文档',manual:'人工确认/补充',generated:'规则生成',legacy:'已有场景资料'};box.append(make('summary',`${source.title}（${kinds[source.kind]||source.kind}）`),make('p',`SHA256 ${source.sha256}；资料性质 ${source.data_nature}；${source.origin||'原文单元格定位见下方'}`));
   const save=make('button','下载此来源原件');save.type='button';save.onclick=()=>download(rid,source).catch(e=>status.textContent=e.message);box.append(save);
   const positions=make('div'),more=make('button','查看来源定位');more.type='button';let offset=0;
   more.onclick=async()=>{more.disabled=true;try{const value=await call(`/releases/${encodeURIComponent(rid)}/sources/${encodeURIComponent(source.id)}/evidence?limit=30&offset=${offset}`);for(const item of value.evidence)positions.append(make('p',`${item.locator_type}：${JSON.stringify(item.locator)}`));if(value.next_offset===null)more.hidden=true;else{offset=value.next_offset;more.textContent=`继续查看定位（共${value.total}条）`;}}catch(e){status.textContent=e.message;}finally{more.disabled=false;}};box.append(more,positions);contents.append(box);
  }
  status.textContent='已读取此发布版本的固定来源；下载原件前会再次校验摘要。';panel.scrollIntoView({block:'start'});
 })().catch(error=>{status.textContent='来源暂不可读：'+error.message+'。历史结果仍应在原模块中按任务查看，不会换用其他发布版本。';});
})();
