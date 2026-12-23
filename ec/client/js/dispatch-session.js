/* Shared A2 session adapter for the migrated workbench and legacy graph views. */
(() => {
 const nativeFetch=window.fetch.bind(window);let redirected=false;
 const base=location.pathname.replace(/[^/]*$/,''),dispatchPrefix=base+'api/dispatch';
 function login(){if(!redirected){redirected=true;window.location.replace('index.html');}}
 window.dispatchSessionReady=(async()=>{
  const token=localStorage.getItem('token');if(!token){login();throw new Error('请先登录');}
  const response=await nativeFetch(dispatchPrefix+'/session',{headers:{Authorization:'Bearer '+token}}),body=await response.json();
  if(!response.ok){login();throw new Error(body.error?.message||'登录已失效');}
  window.DISPATCH_SESSION=body.data;return body.data;
 })();
 window.dispatchSessionReady.catch(()=>{});
 window.fetch=async(input,options={})=>{
  const url=new URL(typeof input==='string'?input:input.url,location.href);
  if(url.origin!==location.origin||!url.pathname.startsWith(dispatchPrefix))return nativeFetch(input,options);
  await window.dispatchSessionReady;
  const headers=new Headers(options.headers||(input instanceof Request?input.headers:undefined));
  headers.set('Authorization','Bearer '+localStorage.getItem('token'));
  const response=await nativeFetch(input,{...options,headers});if(response.status===401)login();return response;
 };
 document.addEventListener('click',async event=>{
  const link=event.target.closest('a[href]');if(!link)return;const url=new URL(link.href,location.href);
  if(url.origin!==location.origin||!url.pathname.startsWith(dispatchPrefix))return;
  event.preventDefault();try{const r=await fetch(url.href);if(!r.ok){const e=await r.json();throw new Error(e.error?.message||'下载失败');}
   const blob=await r.blob(),target=URL.createObjectURL(blob),a=document.createElement('a');a.href=target;
   a.download=r.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/)?.[1]||'dispatch-data.json';a.click();setTimeout(()=>URL.revokeObjectURL(target),1000);
  }catch(e){alert(e.message);}
 });
 async function configure(){try{
  const user=await window.dispatchSessionReady;
  if(!user.is_admin){
   document.querySelectorAll('[data-tab="training"],[data-panel="training"]').forEach(e=>{e.hidden=true;});
   document.getElementById('generate')?.closest('.controls')?.setAttribute('hidden','');
  }
  if(document.getElementById('workspaceTabs')){
   const bar=document.createElement('div');bar.className='controls';const home=document.createElement('a');home.href='dashboard.html';home.textContent='返回系统首页';
   const name=document.createElement('span');name.textContent=`${user.username} · ${user.is_admin?'管理员':'普通用户'}`;bar.append(home,name);document.querySelector('header').append(bar);
  }
 }catch(e){console.warn(e.message);}}
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',configure);else configure();
})();
