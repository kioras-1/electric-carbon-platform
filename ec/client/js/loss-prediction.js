const API_BASE_URL = window.APP_CONFIG?.coreApiBaseUrl || `${window.location.origin}/api`;

function lpGetToken() { return localStorage.getItem('token'); }
function lpGetRole() { return localStorage.getItem('userRole'); }

async function lpApi(endpoint, options={}) {
  const token = lpGetToken();
  const cfg = { headers: { 'Content-Type':'application/json', ...(token && { 'Authorization': `Bearer ${token}` }) }, ...options };
  try {
    const res = await fetch(`${API_BASE_URL}${endpoint}`, cfg);
    const data = await res.json();
    if (!res.ok) throw new Error(data.message || '请求失败');
    return data;
  } catch(e) {
    return { success:false, error:e.message };
  }
}

function lpCheckLogin() { if (!lpGetToken()) { window.location.href='index.html'; return false; } return true; }

async function lpOverview(timeRange='30d', regionId='all', nodeType='all') {
  const r = await lpApi(`/loss-prediction/overview?timeRange=${encodeURIComponent(timeRange)}&regionId=${encodeURIComponent(regionId)}`);
  if (r && r.success) return r.result || r.data || r;
  const times = Array.from({length:30}).map((_,i)=>{ const d=new Date(); d.setDate(d.getDate()- (29-i)); return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`; });
  const actual = times.map((_,i)=>Math.round(90+15*Math.sin(i/5)+10*Math.random()));
  const pred   = actual.map(v=>Math.round(v*(0.96+Math.random()*0.08)));
  const threshold = Array(times.length).fill(110);
  return {
    metrics: {
      station_avg: Math.round(pred.reduce((a,b)=>a+b,0)/pred.length),
      line_avg: Math.round(actual.reduce((a,b)=>a+b,0)/actual.length),
      accuracy: 0.91,
      max_bias: 0.12,
      warning_station: 3,
      warning_line: 2,
    },
    series: { times, pred, actual, threshold },
    nodeType,
  };
}

async function lpFeature(nodeType='station', nodeId='A') {
  const r = await lpApi(`/loss-prediction/feature?nodeType=${encodeURIComponent(nodeType)}&nodeId=${encodeURIComponent(nodeId)}`);
  if (r && r.success) return r.result || r.data || r;
  const embed = Array.from({length:60}).map(()=>({x: Math.random()*2-1, y: Math.random()*2-1, type: Math.random()>0.5?'station':'line'}));
  const topo = { nodes:[{id:'S1',loss:0.08},{id:'S2',loss:0.06},{id:'L1',loss:0.12},{id:'L2',loss:0.05}], edges:[['S1','L1'],['S2','L2'],['L1','L2']] };
  const radar = { indicators:['联通密度','节点重要性','拓扑复杂度','冗余度','聚类度','跨区域性'], values:[0.7,0.6,0.55,0.4,0.5,0.45] };
  const heatAttrs = ['电流','电压','负荷']; const heatTimes=['t-1','t-2','t-3'];
  const heat = heatAttrs.map(a=>heatTimes.map(()=>Number((0.3+Math.random()*0.7).toFixed(2))));
  return { embed, topo, radar, heat, heatAttrs, heatTimes };
}

async function lpDetail(nodeType='station', nodeId='A', range='30d') {
  const r = await lpApi(`/loss-prediction/detail?nodeType=${encodeURIComponent(nodeType)}&nodeId=${encodeURIComponent(nodeId)}`);
  if (r && r.success) return r.result || r.data || r;
  const days = 14;
  const times = Array.from({length:days}).map((_,i)=>{ const d=new Date(); d.setDate(d.getDate()- (days-1-i)); return `${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`; });
  const actual = times.map((_,i)=>Math.round(95+10*Math.sin(i/3)+8*Math.random()));
  const pred   = actual.map(v=>Math.round(v*(0.95+Math.random()*0.1)));
  const fusion = { struct: 0.6, temporal: 0.4, explain: '结构特征占比更高，主要来源于联通密度与节点重要性' };
  const table = [
    { metric:'准确率', node: '91%', region: '88%' },
    { metric:'偏差率', node: '9%', region: '12%' },
    { metric:'MAE', node: '6.1', region: '7.3' },
    { metric:'RMSE', node: '7.5', region: '8.9' },
  ];
  const contrib = ['t-1 负荷','联通密度','t-2 电压'];
  return { times, actual, pred, fusion, table, contrib };
}

async function lpCompare(modelType='fusion', timeRange='30d') {
  const r = await lpApi(`/loss-prediction/compare?modelType=${encodeURIComponent(modelType)}&timeRange=${encodeURIComponent(timeRange)}`);
  if (r && r.success) return r.result || r.data || r;
  const times = Array.from({length:30}).map((_,i)=>`D${i+1}`);
  const history = { thisMonth: times.map(()=>Number((0.05+Math.random()*0.1).toFixed(2))), lastMonth: times.map(()=>Number((0.05+Math.random()*0.1).toFixed(2))) };
  const models = [{name:'FNN', acc:0.88, mae:6.9},{name:'融合FNN', acc:0.92, mae:6.2}];
  const warnings = [
    { name:'台区A', type:'台区', loss:118, threshold:'+8%', reason:'可能为设备老化导致漏电', advice:'安排检修，更换老化部件' },
    { name:'配电线1', type:'配电线', loss:132, threshold:'+9%', reason:'线路负载过高，局部发热', advice:'调整负荷，进行巡检' },
  ];
  return { times, history, models, warnings };
}

window.LP = { overview: lpOverview, feature: lpFeature, detail: lpDetail, compare: lpCompare, checkLogin: lpCheckLogin, getRole: lpGetRole };
