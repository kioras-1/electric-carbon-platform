/* Unified publication controls, inside the existing independent builder page. */
(() => {
  return; // Automatic snapshot workflow replaces manual publication controls. 
  if (new URLSearchParams(location.search).get('type') && new URLSearchParams(location.search).get('type') !== 'all') return;
  const token=localStorage.getItem('token');if(!token)return;
  const api=window.APP_CONFIG?.coreApiBaseUrl || `${location.origin}/api`;
  const panel=document.createElement('details');panel.className='panel';panel.hidden=true;panel.id='kg-publications';
  panel.innerHTML=`<summary style="padding:16px;font-weight:700;cursor:pointer">统一图谱版本发布与查询</summary>
  <div style="padding:0 16px 16px;display:grid;gap:12px">
  <p>选择已完成业务映射的草稿并核查后发布。图谱已发布、数据完整、模型可运行是三个不同状态。两项专利可选择统一发布版；已保存的历史任务保持原输入。</p>
  <button type="button" class="button" id="kg-release-refresh">刷新草稿与发布版本</button>
  <div id="kg-release-drafts"></div>
  <label>统一数据集标识 <input id="kg-release-dataset" value="unified-business"></label>
  <label>新版本号 <input id="kg-release-version" type="number" min="1" value="1"></label>
  <div><button type="button" class="button" id="kg-release-validate">核查选中草稿</button> <button type="button" class="button primary" id="kg-release-publish">发布新版本（管理员）</button></div>
  <label>已发布版本 <select id="kg-release-select"><option value="">请选择版本</option></select></label>
  <div><button type="button" class="button" id="kg-release-query">查看用途资格与来源</button> <button type="button" class="button" id="kg-release-export">下载此版本图谱</button></div>
  <div><button type="button" class="button" id="kg-release-dispatch-qualify">核准低碳调度资格</button> <button type="button" class="button" id="kg-release-factor-qualify">核准碳因子资格</button></div><div id="kg-release-navigation"></div>
  <p id="kg-release-status" role="status"></p><div id="kg-release-results"></div>
  <p>版本只读；继续修改请回上方草稿。缺口不会补零，未通过模型资格不会启动计算。从下方入口进入模块时，会明确选择此发布版；历史结果不会跟随新版本改变。</p>
  </div>`;
  const footer=document.querySelector('.patent-references');(footer?.parentNode || document.querySelector('main')).insertBefore(panel,footer || null);
  const el=id=>document.getElementById(id);let drafts=[],busy=false,idempotency=null,refreshPending=false;
  async function call(path,options={}) {
    const response=await fetch(api+path,{...options,headers:{Authorization:`Bearer ${token}`,...options.headers}});const result=await response.json();
    if(!response.ok || result.success===false)throw new Error(result.error?.message || result.message || '请求失败');return result.data ?? result;
  }
  const post=value=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(value)});
  function line(parent,text){const p=document.createElement('p');p.textContent=text;parent.append(p);}
  async function operate(action){if(busy)return;busy=true;el('kg-release-select').disabled=true;panel.querySelectorAll('button').forEach(b=>b.disabled=true);try{await action();}catch(error){el('kg-release-status').textContent=error.message;}finally{busy=false;el('kg-release-select').disabled=false;panel.querySelectorAll('button').forEach(b=>b.disabled=false);if(refreshPending){refreshPending=false;void operate(refresh);}}}
  async function refresh(){
    const old=el('kg-release-select').value,checked=new Set([...panel.querySelectorAll('#kg-release-drafts input:checked')].map(input=>input.value));const session=await call('/knowledge-graph/v1/session');
    panel.dataset.admin=String(session.is_admin);const data=await call('/entity-extract/datasets');drafts=data.datasets;
    el('kg-release-drafts').replaceChildren();
    for(const draft of drafts){const label=document.createElement('label');label.style.display='block';const input=document.createElement('input');input.type='checkbox';input.value=draft.id;input.dataset.revision=draft.revision;input.disabled=!draft.business_preparation;
      input.checked=checked.has(draft.id)&&!input.disabled;label.append(input,document.createTextNode(` ${draft.name}，修订 ${draft.revision}${draft.business_preparation?'（已准备，请核查是否过期）':'（尚未准备）'}`));el('kg-release-drafts').append(label);}
    const releases=await call('/knowledge-graph/v1/datasets');el('kg-release-select').replaceChildren(new Option('请选择版本',''));
    for(const release of releases.releases)el('kg-release-select').add(new Option(`${release.dataset_id} / v${release.version} / ${release.release_id.slice(-8)}`,release.release_id));
    el('kg-release-select').value=old;el('kg-release-status').textContent=`读取${drafts.length}个草稿、${releases.releases.length}个版本；${session.is_admin?'管理员可以发布':'当前账号可核查，发布需管理员'}。`;
  }
  function selected(){const refs=[...panel.querySelectorAll('#kg-release-drafts input:checked')].map(input=>({draft_id:input.value,revision:Number(input.dataset.revision)}));if(!refs.length)throw new Error('请先勾选已准备的草稿。');return refs;}
  function show(manifest){const box=el('kg-release-results');box.replaceChildren();for(const [profile,p] of Object.entries(manifest.profiles || {}))line(box,`${{dispatch:'低碳调度',direct_factor:'直接碳因子',average_factor:'调入修正平均因子'}[profile]}：已检查${p.assessed_cases}个范围，数据${p.data_ready?'完整':'未就绪'}，模型${p.runtime_ready?'符合运行资格':'未获运行资格'}。`);
    for(const c of manifest.cases || manifest.capabilities || []){line(box,`${c.query.target_id}，${c.query.time_start} 至 ${c.query.time_end}`);for(const gap of [...(c.gaps||[]),...(c.runtime_gaps||[])].slice(0,20))line(box,`${gap.code}：${gap.message}`);}}
  el('kg-release-refresh').onclick=()=>operate(refresh);
  el('kg-release-validate').onclick=()=>operate(async()=>{const data=await call('/knowledge-graph/v1/validate',post({drafts:selected(),dataset_id:el('kg-release-dataset').value,version:Number(el('kg-release-version').value)}));show(data);el('kg-release-status').textContent='合并核查完成；未发布，不会运行模型。发布前会再次核查修订和冲突。';});
  el('kg-release-publish').onclick=()=>operate(async()=>{
    if(panel.dataset.admin!=='true')throw new Error('发布需要管理员账号。');
    const body={drafts:selected(),dataset_id:el('kg-release-dataset').value,version:Number(el('kg-release-version').value)};
    const signature=JSON.stringify(body);if(!idempotency || idempotency.signature!==signature)idempotency={signature,key:`browser-${crypto.randomUUID()}`};
    const data=await call('/knowledge-graph/v1/releases',post({...body,idempotency_key:idempotency.key}));await refresh();el('kg-release-select').value=data.release_id;show(data);await navigation(data.release_id);el('kg-release-status').textContent=`版本${data.version}已发布并保留；核准相应资格后，可从此处进入两个专利模块。`;
  });
  el('kg-release-query').onclick=()=>operate(async()=>{const rid=el('kg-release-select').value;if(!rid)throw new Error('请选择已发布版本。');const data=await navigation(rid);show(data.capabilities);line(el('kg-release-results'),`规范摘要：${data.canonical_sha256}；状态：${data.state}`);for(const source of data.sources)line(el('kg-release-results'),`来源：${source.title}（${source.kind}），SHA256 ${source.sha256.slice(0,16)}…`);el('kg-release-status').textContent='已读取发布版本的用途资格和来源。资格仅针对列出的地区、时段及口径。';});
  async function navigation(rid){const data=await call(`/knowledge-graph/workflow/releases/${encodeURIComponent(rid)}`);const host=el('kg-release-navigation');host.replaceChildren();for(const [name,label]of [['dispatch','进入此版本的低碳调度'],['factor_direct','进入此版本的直接因子'],['factor_average','进入此版本的平均因子'],['sources','查看此版本的原件与定位']])if(data.links[name]){const link=document.createElement('a');link.href=data.links[name];link.target='_blank';link.rel='noopener';link.title='在新标签中打开现有模块';link.textContent=label;link.dataset.workflowLink=name;link.style.marginRight='12px';host.append(link);}return data;}
  for(const [id,consumer]of [['kg-release-dispatch-qualify','dispatch'],['kg-release-factor-qualify','factor']])el(id).onclick=()=>operate(async()=>{if(panel.dataset.admin!=='true')throw new Error('模型资格核准需要管理员。');const rid=el('kg-release-select').value;if(!rid)throw new Error('请选择已发布版本。');el('kg-release-status').textContent='正在逐条核对发布版与现有模型资源，不会训练或替换模型…';await call(`/knowledge-graph/projected/releases/${encodeURIComponent(rid)}/qualify`,post({consumer}));show((await navigation(rid)).capabilities);el('kg-release-status').textContent=(consumer==='dispatch'?'低碳调度':'碳因子')+'资格核准完成，请按已核查的条件进入核算。';});
  el('kg-release-select').onchange=()=>{el('kg-release-navigation').replaceChildren();el('kg-release-results').replaceChildren();el('kg-release-status').textContent='已切换所选发布版，请查看该版本的用途资格。';};
  window.addEventListener('kg-draft-updated',()=>{if(busy)refreshPending=true;else void operate(refresh);});
  el('kg-release-export').onclick=()=>operate(async()=>{const rid=el('kg-release-select').value;if(!rid)throw new Error('请选择版本。');const graph=await call(`/knowledge-graph/v1/releases/${rid}/graph`);const url=URL.createObjectURL(new Blob([JSON.stringify(graph,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download=`${rid}-graph.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
  void operate(refresh);
})();
