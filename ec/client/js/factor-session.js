/* A2-owned session and authenticated downloads for the patent-2 page. */
(() => {
 const nativeFetch=window.fetch.bind(window);let redirected=false;
 const base=location.pathname.replace(/[^/]*$/,''),factorPrefix=base+'api/carbon-factor';
 function login(){if(!redirected){redirected=true;if(localStorage.getItem('token')===initialToken){for(const key of ['token','username','userEmail','userRole','isSuperAdmin'])localStorage.removeItem(key);}window.location.replace('index.html');}}
 const initialToken=localStorage.getItem('token');
 window.factorSessionReady=(async()=>{
  if(!initialToken){login();throw new Error('请先登录');}
  const response=await nativeFetch(factorPrefix+'/session',{headers:{Authorization:'Bearer '+initialToken}}),body=await response.json();
  if(!response.ok){login();throw new Error(body.error?.message||'登录已失效');}
  window.FACTOR_SESSION=body.data;return body.data;
 })();
 window.factorSessionReady.catch(()=>{});
 window.fetch=async(input,options={})=>{
  const url=new URL(typeof input==='string'?input:input.url,location.href);
  if(url.origin!==location.origin||!url.pathname.startsWith(factorPrefix))return nativeFetch(input,options);
  await window.factorSessionReady;
  const token=localStorage.getItem('token');if(token!==initialToken){login();throw new Error('账号会话已切换，请重新进入模块');}
  const headers=new Headers(options.headers||(input instanceof Request?input.headers:undefined));headers.set('Authorization','Bearer '+token);
  const response=await nativeFetch(input,{...options,headers});if(response.status===401)login();return response;
 };
 document.addEventListener('click',async event=>{
  const link=event.target.closest('a[href]');if(!link)return;const url=new URL(link.href,location.href);
  if(url.origin!==location.origin||!url.pathname.startsWith(factorPrefix))return;
  event.preventDefault();try{
   const response=await fetch(url.href);if(!response.ok){const body=await response.json();throw new Error(body.error?.message||'导出失败');}
   const objectURL=URL.createObjectURL(await response.blob()),a=document.createElement('a');a.href=objectURL;
   a.download=response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/)?.[1]||'carbon-factor.json';a.click();setTimeout(()=>URL.revokeObjectURL(objectURL),1000);
  }catch(error){const label=document.getElementById('jobStatus');if(label)label.textContent=error.message;}
 });
 document.addEventListener('DOMContentLoaded',async()=>{try{const user=await window.factorSessionReady;document.getElementById('sessionLabel').textContent=`${user.username} · ${user.is_admin?'管理员':'普通用户'}`;}catch{}});
})();
