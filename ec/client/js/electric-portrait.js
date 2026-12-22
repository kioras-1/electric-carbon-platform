const API_BASE_URL = window.APP_CONFIG?.coreApiBaseUrl || `${window.location.origin}/api`;

function epGetToken() {
  return localStorage.getItem('token');
}

function epGetUserRole() {
  return localStorage.getItem('userRole');
}

async function epApiRequest(endpoint, options = {}) {
  const token = epGetToken();
  const config = {
    headers: {
      'Content-Type': 'application/json',
      ...(token && { 'Authorization': `Bearer ${token}` }),
    },
    ...options,
  };
  try {
    const res = await fetch(`${API_BASE_URL}${endpoint}`, config);
    const data = await res.json();
    if (!res.ok) throw new Error(data.message || '请求失败');
    return data;
  } catch (e) {
    return { success: false, error: e.message };
  }
}

function epParseQuery() {
  const params = new URLSearchParams(window.location.search);
  const obj = {};
  for (const [k, v] of params.entries()) obj[k] = v;
  return obj;
}

function epFormatTimeSlice(ts) {
  if (!ts) return '';
  const d = new Date(ts);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  return `${y}-${m}-${day} ${hh}:${mm}`;
}

function epGenerateDates(days = 30) {
  const arr = [];
  const now = new Date();
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(now);
    d.setDate(now.getDate() - i);
    arr.push(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:00`);
  }
  return arr;
}

async function epOverview(timeRange = '30d') {
  const r = await epApiRequest(`/electric-portrait/overview?timeRange=${encodeURIComponent(timeRange)}`);
  if (r && r.success) return r.result || r.data || r;
  const len = timeRange === '7d' ? 7 : timeRange === '28d' ? 28 : timeRange === '90d' ? 90 : 30;
  const dates = epGenerateDates(len);
  const load = dates.map((_, i) => 50 + Math.round(20 * Math.sin(i / 5) + 10 * Math.random()));
  const industry = load.map(v => Math.round(v * (0.92 + Math.random() * 0.06)));
  return {
    tags: {
      type: '工业生产用电',
      load_feature: '峰谷分明型',
      stability: '高稳定（参数变化度 < 10%）',
    },
    metrics: {
      anomaly_prob: 0.08,
      industry_similarity: 0.86,
      valley_share: 0.31,
      peak_load_avg: Math.max(...load),
    },
    series: {
      times: dates,
      load,
      industry,
    },
    mode_share: [
      { name: '峰', value: 35 },
      { name: '平', value: 34 },
      { name: '谷', value: 31 },
    ],
  };
}

async function epAttribute(timeSlice) {
  const r = await epApiRequest(`/electric-portrait/attribute?timeSlice=${encodeURIComponent(timeSlice)}`);
  if (r && r.success) return r.result || r.data || r;
  const attrs = {
    load_level: 78,
    power_fluctuation: 42,
    peak_valley_sensitivity: 68,
    continuity: 74,
  };
  const times = epGenerateDates(30);
  const genSeries = k => times.map((_, i) => {
    const base = attrs[k];
    return Math.max(10, Math.min(100, Math.round(base + 10 * Math.sin(i / 4) + 6 * (Math.random() - 0.5))));
  });
  return {
    timeSlice,
    attributes: attrs,
    series: {
      load_level: genSeries('load_level'),
      power_fluctuation: genSeries('power_fluctuation'),
      peak_valley_sensitivity: genSeries('peak_valley_sensitivity'),
      continuity: genSeries('continuity'),
      times,
    },
    table: [
      { key: '负荷水平', raw: 0.78, mapped: 78, desc: '用电强度相对较高' },
      { key: '功率波动', raw: 0.42, mapped: 42, desc: '波动较低' },
      { key: '峰谷敏感度', raw: 0.68, mapped: 68, desc: '峰谷分明' },
      { key: '用电连续性', raw: 0.74, mapped: 74, desc: '连续性良好' },
    ],
  };
}

async function epDbnStructure(topN = 5, relation = 'all') {
  const r = await epApiRequest(`/electric-portrait/dbn-structure?topN=${encodeURIComponent(topN)}`);
  if (r && r.success) {
    const data = r.result || r.data || r;
    data.relation = relation;
    return data;
  }
  const baseNodes = [
    { id: 'A', name: '负荷水平', size: 28 },
    { id: 'B', name: '功率波动', size: 20 },
    { id: 'C', name: '峰谷敏感度', size: 22 },
    { id: 'D', name: '用电连续性', size: 24 },
  ];
  const interNodes = [
    { id: 'A_t+1', name: '负荷水平(t+1)', size: 18 },
    { id: 'B_t+1', name: '功率波动(t+1)', size: 18 },
    { id: 'C_t+1', name: '峰谷敏感度(t+1)', size: 18 },
    { id: 'D_t+1', name: '用电连续性(t+1)', size: 18 },
  ];
  const nodes = relation === 'intra' ? baseNodes : [...baseNodes, ...interNodes];
  const edges = [
    { source: 'A', target: 'B', weight: 0.70, type: 'intra' },
    { source: 'C', target: 'B', weight: 0.55, type: 'intra' },
    { source: 'D', target: 'A', weight: 0.48, type: 'intra' },
    { source: 'A', target: 'A_t+1', weight: 0.60, type: 'inter' },
    { source: 'B', target: 'B_t+1', weight: 0.50, type: 'inter' },
    { source: 'C', target: 'C_t+1', weight: 0.45, type: 'inter' },
    { source: 'D', target: 'D_t+1', weight: 0.40, type: 'inter' },
  ];
  return { nodes, edges, relation };
}

async function epCompare(ids = ['1', '2', '3']) {
  const r = await epApiRequest(`/electric-portrait/compare?ids=${encodeURIComponent(ids.join(','))}`);
  if (r && r.success) return r.result || r.data || r;
  const subjects = ids.map((id, i) => ({
    id,
    name: `主体${id}`,
    radar: [
      Math.round(70 + 10 * Math.random()),
      Math.round(40 + 15 * Math.random()),
      Math.round(60 + 15 * Math.random()),
      Math.round(65 + 15 * Math.random()),
    ],
    color: ['#667eea', '#f5576c', '#00d2ff'][i % 3],
  }));
  const times = epGenerateDates(30);
  const trend = subjects.map(s => ({
    id: s.id,
    name: s.name,
    values: times.map((_, i) => Math.round(60 + 20 * Math.sin(i / (2 + subjects.indexOf(s))) + 10 * Math.random())),
    color: s.color,
  }));
  const anomalies = times.filter((_, i) => i % 9 === 0).map(t => ({ time: t, deviation: Math.round(10 + 40 * Math.random()), reason: '负荷突增' }));
  return { subjects, trend, times, anomalies };
}

function epCheckLogin() {
  const token = epGetToken();
  if (!token) {
    window.location.href = 'index.html';
    return false;
  }
  return true;
}

function epGoAttribute(timeSlice) {
  window.location.href = `electric-portrait-attribute.html?timeSlice=${encodeURIComponent(timeSlice)}`;
}

function epGoOverview(params = {}) {
  const qs = new URLSearchParams(params).toString();
  window.location.href = `electric-portrait-overview.html${qs ? `?${qs}` : ''}`;
}

window.EP = {
  overview: epOverview,
  attribute: epAttribute,
  dbn: epDbnStructure,
  compare: epCompare,
  parseQuery: epParseQuery,
  formatTimeSlice: epFormatTimeSlice,
  checkLogin: epCheckLogin,
  goAttribute: epGoAttribute,
  goOverview: epGoOverview,
  getRole: epGetUserRole,
};
