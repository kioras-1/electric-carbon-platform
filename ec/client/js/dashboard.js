/* ==========================================================================
   EC-KG Neural Grid Command Center — Interactive Dashboard Controller
   ========================================================================== */

const apiBase = window.APP_CONFIG?.coreApiBaseUrl || `${window.location.origin}/api`;
const formatNumber = new Intl.NumberFormat('zh-CN');
const byId = id => document.getElementById(id);

const THEME_KEY = 'ec_dashboard_theme';

function logout() {
    for (const key of ['token', 'username', 'userEmail', 'userRole', 'isSuperAdmin']) {
        localStorage.removeItem(key);
    }
    window.location.href = 'index.html';
}

/* ---------- Theme Switcher (Aero Light Default <-> Dark Holo) ---------- */
function applyTheme(theme) {
    const mode = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', mode);
    localStorage.setItem(THEME_KEY, mode);
    const label = byId('theme-toggle-label');
    if (label) label.textContent = mode === 'dark' ? '极昼科技' : '深空全息';
}

function initThemeToggle() {
    const saved = localStorage.getItem(THEME_KEY) || 'light';
    applyTheme(saved);
    const btn = byId('theme-toggle');
    if (btn) {
        btn.addEventListener('click', () => {
            const current = document.documentElement.getAttribute('data-theme') || 'light';
            applyTheme(current === 'dark' ? 'light' : 'dark');
        });
    }
}

/* ---------- Live Digital Clock ---------- */
function initClock() {
    const el = byId('hud-clock');
    if (!el) return;
    const tick = () => {
        const now = new Date();
        const pad = n => String(n).padStart(2, '0');
        el.textContent = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
    };
    tick();
    setInterval(tick, 1000);
}

/* ---------- Cursor-Tracking Spotlight for Bento Cards ---------- */
function initCardSpotlights() {
    const cards = document.querySelectorAll('.bento-card');
    for (const card of cards) {
        card.addEventListener('mousemove', e => {
            const rect = card.getBoundingClientRect();
            card.style.setProperty('--mx', `${e.clientX - rect.left}px`);
            card.style.setProperty('--my', `${e.clientY - rect.top}px`);
        });
    }
}

/* ---------- Header Quick Nav Active Highlight + ScrollSpy ---------- */
function initNavSync() {
    const links = [...document.querySelectorAll('.hud-nav a')];
    const sections = links
        .map(link => ({ link, el: document.querySelector(link.getAttribute('href')) }))
        .filter(item => item.el);

    const setActive = targetLink => {
        for (const item of links) item.classList.toggle('active', item === targetLink);
    };

    for (const link of links) {
        link.addEventListener('click', () => setActive(link));
    }

    if (!sections.length) return;

    const updateByScroll = () => {
        const nearBottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 40;
        if (nearBottom) {
            setActive(sections[sections.length - 1].link);
            return;
        }
        const offset = 150;
        let current = sections[0];
        for (const sec of sections) {
            if (sec.el.getBoundingClientRect().top <= offset) {
                current = sec;
            }
        }
        setActive(current.link);
    };

    let ticking = false;
    window.addEventListener('scroll', () => {
        if (ticking) return;
        ticking = true;
        requestAnimationFrame(() => {
            updateByScroll();
            ticking = false;
        });
    }, { passive: true });
    updateByScroll();
}

const topologyNodeSubs = new Map();
function setTopologyNodeSub(id, text) {
    topologyNodeSubs.set(id, text);
}

/* ---------- Backend Telemetry Loader ---------- */
function setMetric(key, value, note) {
    const valEl = byId(`kpi-${key}`);
    const subEl = byId(`kpi-${key.split('-')[0]}-sub`);
    if (valEl) valEl.textContent = value;
    if (subEl) subEl.textContent = note;
}

async function getJson(path, token) {
    const response = await fetch(apiBase + path, {
        headers: { Authorization: `Bearer ${token}` },
        signal: AbortSignal.timeout(path === '/entity-extract/status' ? 60000 : 12000),
    });
    if (response.status === 401 && localStorage.getItem('token') === token) logout();
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const result = await response.json();
    if (result?.success !== true) throw new Error('接口未返回有效数据');
    return result;
}

function readyGraphIds(releases, names) {
    return releases
        .filter(row => row.source_kind === 'unified' && row.state === 'valid' && row.view_registered)
        .filter(row => !names[row.release_id]?.deleted)
        .map(row => names[row.release_id]?.draft_id || row.canonical_dataset_id || row.release_id);
}

function renderDrafts(data) {
    const drafts = data.datasets || [];
    const entities = drafts.reduce((total, draft) => total + (draft.entity_count || 0), 0);
    const complete = drafts.filter(draft => draft.complete_graph).length;
    setMetric(
        'draft-count',
        `${formatNumber.format(drafts.length)} 份`,
        `累计 ${formatNumber.format(entities)} 个实体 · ${formatNumber.format(complete)} 份含关系图谱`
    );
    const badge = byId('canvas-node-stat');
    if (badge) {
        badge.textContent = `${formatNumber.format(drafts.length)} 份草稿 · ${formatNumber.format(entities)} 个实体`;
    }
    setTopologyNodeSub('hub', `综合图谱工作台 · 当前 ${formatNumber.format(drafts.length)} 份图谱 / ${formatNumber.format(entities)} 个实体`);
    setTopologyNodeSub('entity', `PDF / Excel 实体识别 · 本地已存 ${formatNumber.format(drafts.length)} 份草稿`);
}

function renderReadiness(dispatch, factor, releaseNames) {
    const names = releaseNames?.value?.data?.names;
    if (!names || !Array.isArray(dispatch.value?.data) || !Array.isArray(factor.value?.data)) {
        setMetric('release-count', '—', '暂无法读取完整的就绪状态');
        return;
    }
    const dispatchIds = new Set(readyGraphIds(dispatch.value.data, names));
    const factorIds = new Set(readyGraphIds(factor.value.data, names));
    const total = new Set([...dispatchIds, ...factorIds]).size;
    setMetric(
        'release-count',
        `${formatNumber.format(total)} 份`,
        `低碳调度 ${formatNumber.format(dispatchIds.size)} 份 · 碳因子 ${formatNumber.format(factorIds.size)} 份`
    );
    setTopologyNodeSub('dispatch', `GAT-LSTM 多源优化 · ${formatNumber.format(dispatchIds.size)} 份已登记调度图谱`);
    setTopologyNodeSub('factor', `时空直接与调入修正 · ${formatNumber.format(factorIds.size)} 份已登记核算图谱`);
}

function renderStatus(status) {
    const beacon = byId('service-status');
    const beaconText = byId('service-status-text');
    if (beacon) beacon.dataset.state = status ? 'online' : 'offline';
    if (beaconText) beaconText.textContent = status ? '图谱引擎在线' : '服务连接异常';

    if (!status) {
        setMetric('model-count', '—', '暂无法读取引擎状态');
        setMetric('storage-state', '—', '暂无法读取存储状态');
        return;
    }
    const models = status.models || {};
    const ready = [
        models.bge_encoder?.ready && 'BGE',
        models.document_graph?.ready && 'R-GCN',
        models.spacy_ner?.ready && 'spaCy',
        models.ollama?.vision_ready ? 'Qwen2.5-VL' : models.ollama?.ready && 'Qwen2.5',
    ].filter(Boolean);
    setMetric(
        'model-count',
        status.models ? `${ready.length} / 4 就绪` : '—',
        ready.join(' · ') || '当前无已就绪引擎'
    );
    if (models.bge_encoder?.ready && models.document_graph?.ready) {
        setTopologyNodeSub('table', 'BGE-ONNX + 异构图 R-GCN · 模型已就绪');
    }
    if (models.ollama?.vision_ready) {
        setTopologyNodeSub('formula', '公式依赖树 · Qwen2.5-VL 视觉兜底已就绪');
    }

    const storage = status.storage;
    const sqlite = storage?.backend === 'local_authority';
    const neo4j = storage?.neo4j_connected;
    const label = typeof neo4j === 'boolean'
        ? (neo4j ? 'Neo4j 图库已实时同步' : 'Neo4j 未启动 · SQLite 自动兜底')
        : 'Neo4j 状态未知';
    setMetric('storage-state', sqlite ? 'SQLite 主库' : '—', label);
}

async function loadTelemetry(token) {
    const status = getJson('/entity-extract/status', token)
        .then(renderStatus, () => renderStatus(null));
    const drafts = getJson('/entity-extract/datasets?summary=1', token)
        .then(data => {
            if (!Array.isArray(data.datasets)) throw new Error('草稿列表不可用');
            renderDrafts(data);
        })
        .catch(() => byId('canvas-node-stat').textContent = '图谱统计暂不可用');
    const releases = Promise.allSettled([
        getJson('/dispatch/unified/releases', token),
        getJson('/carbon-factor/unified/datasets', token),
        getJson('/knowledge-graph/automatic/release-names', token),
    ]).then(([dispatch, factor, names]) => renderReadiness(dispatch, factor, names));
    await Promise.all([status, drafts, releases]);
}

/* ---------- Interactive Live Electric-Carbon Knowledge Graph Canvas ---------- */
function initTopologyCanvas() {
    const canvas = byId('kg-topology-canvas');
    const tooltip = byId('canvas-tooltip');
    const tooltipTitle = byId('tooltip-title');
    const tooltipDesc = byId('tooltip-desc');
    if (!canvas) return;

    const ctx = canvas.getContext('2d');
    const shell = canvas.parentElement;

    const nodes = [
        { id: 'hub', label: '电碳融合图谱', sub: '点击进入综合图谱工作台', rx: 0.50, ry: 0.48, r: 25, color: '#818cf8', href: 'kg-builder.html', phase: 0 },
        { id: 'entity', label: '文档实体抽取', sub: 'PDF/Excel 实体识别与入库', rx: 0.17, ry: 0.29, r: 16, color: '#38bdf8', href: 'entity-extract.html', phase: 0.8 },
        { id: 'table', label: '表格异构图', sub: 'BGE + RPCL-K-means + R-GCN', rx: 0.17, ry: 0.67, r: 16, color: '#38bdf8', href: 'kg-builder.html?type=table', phase: 1.7 },
        { id: 'formula', label: '公式依赖树', sub: '算术依赖抽取 + Qwen2.5-VL 兜底', rx: 0.50, ry: 0.21, r: 15, color: '#a78bfa', href: 'kg-builder.html?type=formula', phase: 2.5 },
        { id: 'dispatch', label: '低碳调度优化', sub: 'GAT-LSTM 多能源发电分配', rx: 0.83, ry: 0.29, r: 18, color: '#34d399', href: 'low-carbon-dispatch.html', phase: 3.4 },
        { id: 'factor', label: '时空碳因子', sub: '逐时直接与调入修正核算', rx: 0.83, ry: 0.67, r: 18, color: '#34d399', href: 'spatiotemporal-carbon-factor.html', phase: 4.3 },
        { id: 'forecast', label: 'KG-TCN 预测', sub: '知识图谱引导发电量预测', rx: 0.50, ry: 0.75, r: 16, color: '#fbbf24', href: 'generation-forecast.html', phase: 5.1 },
    ];

    const edges = [
        ['entity', 'hub', '#38bdf8'],
        ['table', 'hub', '#38bdf8'],
        ['formula', 'hub', '#a78bfa'],
        ['entity', 'table', '#38bdf8'],
        ['entity', 'formula', '#38bdf8'],
        ['hub', 'dispatch', '#34d399'],
        ['hub', 'factor', '#34d399'],
        ['hub', 'forecast', '#fbbf24'],
        ['dispatch', 'factor', '#34d399'],
        ['forecast', 'dispatch', '#fbbf24'],
    ];

    const nodeMap = Object.fromEntries(nodes.map(n => [n.id, n]));
    const pulses = edges.map((e, i) => ({
        edge: e,
        t: (i * 0.17) % 1,
        speed: 0.0038 + (i % 3) * 0.0012,
    }));

    // Subtle background star/grid particles
    const sparks = Array.from({ length: 28 }, (_, i) => ({
        x: Math.random(),
        y: Math.random(),
        vx: (Math.random() - 0.5) * 0.00045,
        vy: (Math.random() - 0.5) * 0.00045,
        r: 1 + (i % 3) * 0.6,
    }));

    let width = 600;
    let height = 360;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);
    let hovered = null;
    let pointer = { x: -999, y: -999 };
    let tick = 0;

    function resize() {
        const rect = shell.getBoundingClientRect();
        width = Math.max(320, Math.floor(rect.width));
        height = Math.max(320, Math.floor(rect.height));
        dpr = Math.min(window.devicePixelRatio || 1, 2);
        canvas.width = width * dpr;
        canvas.height = height * dpr;
        canvas.style.width = `${width}px`;
        canvas.style.height = `${height}px`;
    }

    function computeNodePositions(time) {
        for (const n of nodes) {
            const floatX = Math.cos(time * 0.015 + n.phase) * (n.id === 'hub' ? 3 : 6);
            const floatY = Math.sin(time * 0.018 + n.phase) * (n.id === 'hub' ? 3 : 7);
            n.x = n.rx * width + floatX;
            n.y = n.ry * height + floatY;
        }
    }

    function hitTest(px, py) {
        for (const n of nodes) {
            const dx = px - n.x;
            const dy = py - n.y;
            if (Math.hypot(dx, dy) <= n.r + 12) return n;
        }
        return null;
    }

    canvas.addEventListener('mousemove', e => {
        const rect = canvas.getBoundingClientRect();
        pointer.x = e.clientX - rect.left;
        pointer.y = e.clientY - rect.top;
        hovered = hitTest(pointer.x, pointer.y);
        canvas.style.cursor = hovered ? 'pointer' : 'default';
        if (tooltip && hovered) {
            tooltipTitle.textContent = hovered.label;
            tooltipDesc.textContent = topologyNodeSubs.get(hovered.id) || hovered.sub;
            tooltip.style.left = `${hovered.x}px`;
            tooltip.style.top = `${hovered.y - hovered.r - 4}px`;
            tooltip.classList.add('visible');
        } else if (tooltip) {
            tooltip.classList.remove('visible');
        }
    });

    canvas.addEventListener('mouseleave', () => {
        hovered = null;
        pointer.x = -999;
        pointer.y = -999;
        if (tooltip) tooltip.classList.remove('visible');
    });

    canvas.addEventListener('click', e => {
        const rect = canvas.getBoundingClientRect();
        const target = hitTest(e.clientX - rect.left, e.clientY - rect.top);
        if (target) window.location.href = target.href;
    });

    function draw() {
        tick += 1;
        // Topology viewport is always a deep-sapphire holographic HUD screen
        ctx.save();
        ctx.scale(dpr, dpr);
        ctx.clearRect(0, 0, width, height);

        computeNodePositions(tick);

        // 1. Subtle Radar Concentric Rings around Hub
        const hub = nodeMap.hub;
        const ringColor = 'rgba(56, 189, 248, 0.2)';
        for (const rad of [64, 118, 175]) {
            ctx.beginPath();
            ctx.arc(hub.x, hub.y, rad, 0, Math.PI * 2);
            ctx.strokeStyle = ringColor;
            ctx.lineWidth = 1;
            ctx.setLineDash([4, 6]);
            ctx.stroke();
        }
        ctx.setLineDash([]);

        // Crosshair axis lines
        ctx.beginPath();
        ctx.moveTo(hub.x - 190, hub.y);
        ctx.lineTo(hub.x + 190, hub.y);
        ctx.moveTo(hub.x, hub.y - 160);
        ctx.lineTo(hub.x, hub.y + 160);
        ctx.strokeStyle = 'rgba(56, 189, 248, 0.08)';
        ctx.lineWidth = 1;
        ctx.stroke();

        // Rotating scanner arc
        const scanAngle = (tick * 0.009) % (Math.PI * 2);
        ctx.beginPath();
        ctx.arc(hub.x, hub.y, 118, scanAngle, scanAngle + 0.9);
        ctx.strokeStyle = 'rgba(56, 189, 248, 0.65)';
        ctx.lineWidth = 2.2;
        ctx.stroke();

        // 2. Ambient floating particles
        for (const s of sparks) {
            s.x = (s.x + s.vx + 1) % 1;
            s.y = (s.y + s.vy + 1) % 1;
            ctx.beginPath();
            ctx.arc(s.x * width, s.y * height, s.r, 0, Math.PI * 2);
            ctx.fillStyle = 'rgba(125, 211, 252, 0.28)';
            ctx.fill();
        }

        // 3. Edges
        for (const [srcId, dstId, color] of edges) {
            const a = nodeMap[srcId];
            const b = nodeMap[dstId];
            const active = hovered && (hovered.id === srcId || hovered.id === dstId);
            ctx.beginPath();
            ctx.moveTo(a.x, a.y);
            ctx.lineTo(b.x, b.y);
            ctx.strokeStyle = active ? color : 'rgba(125, 211, 252, 0.26)';
            ctx.lineWidth = active ? 2.4 : 1.35;
            ctx.stroke();
        }

        // 4. Flowing Energy Packets along Edges
        for (const p of pulses) {
            p.t = (p.t + p.speed) % 1;
            const [srcId, dstId, color] = p.edge;
            const a = nodeMap[srcId];
            const b = nodeMap[dstId];
            const px = a.x + (b.x - a.x) * p.t;
            const py = a.y + (b.y - a.y) * p.t;

            const grad = ctx.createRadialGradient(px, py, 0.5, px, py, 9);
            grad.addColorStop(0, '#ffffff');
            grad.addColorStop(0.4, color);
            grad.addColorStop(1, 'transparent');
            ctx.beginPath();
            ctx.arc(px, py, 9, 0, Math.PI * 2);
            ctx.fillStyle = grad;
            ctx.fill();
        }

        // 5. Nodes
        for (const n of nodes) {
            const isHover = hovered && hovered.id === n.id;
            const radius = isHover ? n.r + 3.5 : n.r;

            // Outer glow halo
            const halo = ctx.createRadialGradient(n.x, n.y, radius * 0.35, n.x, n.y, radius * 2.25);
            halo.addColorStop(0, `${n.color}${isHover ? '66' : '38'}`);
            halo.addColorStop(1, 'transparent');
            ctx.beginPath();
            ctx.arc(n.x, n.y, radius * 2.25, 0, Math.PI * 2);
            ctx.fillStyle = halo;
            ctx.fill();

            // Core circle
            ctx.beginPath();
            ctx.arc(n.x, n.y, radius, 0, Math.PI * 2);
            ctx.fillStyle = '#091b38';
            ctx.fill();
            ctx.lineWidth = isHover ? 2.8 : 2;
            ctx.strokeStyle = n.color;
            ctx.stroke();

            // Inner glowing dot
            ctx.beginPath();
            ctx.arc(n.x, n.y, radius * 0.36, 0, Math.PI * 2);
            ctx.fillStyle = n.color;
            ctx.fill();

            // Node label
            ctx.font = `${n.id === 'hub' ? '700 12.5px' : '600 11.5px'} "Microsoft YaHei UI", "PingFang SC", sans-serif`;
            ctx.textAlign = 'center';
            ctx.textBaseline = 'top';
            ctx.fillStyle = '#e8f4ff';
            ctx.fillText(n.label, n.x, n.y + radius + 6);
        }

        ctx.restore();
        requestAnimationFrame(draw);
    }

    resize();
    window.addEventListener('resize', resize);
    requestAnimationFrame(draw);
}

/* ---------- Full-Viewport Animated Tech Backdrop (Particles + Grid Pulses + Ripples) ---------- */
function initBackdropCanvas() {
    const canvas = byId('bg-energy-canvas');
    if (!canvas) return;
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

    const ctx = canvas.getContext('2d');
    const GRID_STEP = 44;
    let width = window.innerWidth;
    let height = window.innerHeight;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);

    const mouse = { x: -9999, y: -9999 };
    window.addEventListener('mousemove', e => {
        mouse.x = e.clientX;
        mouse.y = e.clientY;
    }, { passive: true });
    window.addEventListener('mouseleave', () => {
        mouse.x = -9999;
        mouse.y = -9999;
    });

    // 1. Drifting neural constellation particles
    const PARTICLE_COUNT = 54;
    const particles = Array.from({ length: PARTICLE_COUNT }, (_, i) => ({
        x: Math.random() * width,
        y: Math.random() * height,
        vx: (Math.random() - 0.5) * 0.42,
        vy: (Math.random() - 0.5) * 0.42,
        r: 1.8 + (i % 3) * 0.85,
        tone: i % 4 === 0 ? 'emerald' : (i % 5 === 0 ? 'indigo' : 'cyan'),
    }));

    // 2. Orthogonal energy streaks gliding strictly along the 44px blueprint grid
    function createGridPulse() {
        const horizontal = Math.random() > 0.42;
        const speed = (1.6 + Math.random() * 1.9) * (Math.random() > 0.5 ? 1 : -1);
        const col = Math.floor(Math.random() * Math.max(1, Math.floor(width / GRID_STEP))) * GRID_STEP;
        const row = Math.floor(Math.random() * Math.max(1, Math.floor(height / GRID_STEP))) * GRID_STEP;
        return {
            horizontal,
            x: horizontal ? (speed > 0 ? -90 : width + 90) : col,
            y: horizontal ? row : (speed > 0 ? -90 : height + 90),
            speed,
            length: 75 + Math.random() * 85,
            tone: Math.random() > 0.35 ? 'cyan' : 'emerald',
        };
    }
    const gridPulses = Array.from({ length: 11 }, () => {
        const p = createGridPulse();
        if (p.horizontal) p.x = Math.random() * width;
        else p.y = Math.random() * height;
        return p;
    });

    // 3. Soft expanding telemetry ripples at grid intersections
    const ripples = [];
    let rippleCooldown = 60;

    function resize() {
        width = window.innerWidth;
        height = window.innerHeight;
        dpr = Math.min(window.devicePixelRatio || 1, 2);
        canvas.width = width * dpr;
        canvas.height = height * dpr;
        canvas.style.width = `${width}px`;
        canvas.style.height = `${height}px`;
    }

    function toneRgb(tone, isLight) {
        if (tone === 'emerald') return isLight ? '5, 150, 105' : '52, 211, 153';
        if (tone === 'indigo') return isLight ? '79, 70, 229' : '129, 140, 248';
        return isLight ? '2, 132, 199' : '56, 189, 248';
    }

    function drawBackdrop() {
        if (document.hidden) {
            requestAnimationFrame(drawBackdrop);
            return;
        }
        const isLight = document.documentElement.getAttribute('data-theme') === 'light';
        ctx.save();
        ctx.scale(dpr, dpr);
        ctx.clearRect(0, 0, width, height);

        // A. Orthogonal grid energy pulses (smart-grid data streams)
        for (let i = 0; i < gridPulses.length; i++) {
            const p = gridPulses[i];
            if (p.horizontal) p.x += p.speed;
            else p.y += p.speed;

            const out = p.horizontal
                ? (p.speed > 0 ? p.x - p.length > width : p.x + p.length < 0)
                : (p.speed > 0 ? p.y - p.length > height : p.y + p.length < 0);
            if (out) {
                gridPulses[i] = createGridPulse();
                continue;
            }

            const rgb = toneRgb(p.tone, isLight);
            const dir = Math.sign(p.speed);
            const tailX = p.horizontal ? p.x - dir * p.length : p.x;
            const tailY = p.horizontal ? p.y : p.y - dir * p.length;
            const grad = ctx.createLinearGradient(tailX, tailY, p.x, p.y);
            grad.addColorStop(0, `rgba(${rgb}, 0)`);
            grad.addColorStop(0.75, `rgba(${rgb}, ${isLight ? 0.36 : 0.42})`);
            grad.addColorStop(1, `rgba(${rgb}, ${isLight ? 0.82 : 0.92})`);

            ctx.beginPath();
            ctx.moveTo(tailX, tailY);
            ctx.lineTo(p.x, p.y);
            ctx.strokeStyle = grad;
            ctx.lineWidth = 2;
            ctx.stroke();

            // Luminous pulse head
            ctx.beginPath();
            ctx.arc(p.x, p.y, 2.8, 0, Math.PI * 2);
            ctx.fillStyle = `rgba(${rgb}, ${isLight ? 0.85 : 0.95})`;
            ctx.fill();
        }

        // B. Ambient telemetry ripples at grid intersections
        rippleCooldown -= 1;
        if (rippleCooldown <= 0 && ripples.length < 3) {
            const gx = (1 + Math.floor(Math.random() * Math.max(1, Math.floor(width / GRID_STEP) - 2))) * GRID_STEP;
            const gy = (1 + Math.floor(Math.random() * Math.max(1, Math.floor(height / GRID_STEP) - 2))) * GRID_STEP;
            ripples.push({ x: gx, y: gy, r: 4, maxR: 72 + Math.random() * 48, tone: Math.random() > 0.35 ? 'cyan' : 'emerald' });
            rippleCooldown = 95 + Math.floor(Math.random() * 75);
        }
        for (let i = ripples.length - 1; i >= 0; i--) {
            const rp = ripples[i];
            rp.r += 0.65;
            const alpha = (1 - rp.r / rp.maxR) * (isLight ? 0.34 : 0.38);
            if (alpha <= 0.01) {
                ripples.splice(i, 1);
                continue;
            }
            const rgb = toneRgb(rp.tone, isLight);
            ctx.beginPath();
            ctx.arc(rp.x, rp.y, rp.r, 0, Math.PI * 2);
            ctx.strokeStyle = `rgba(${rgb}, ${alpha.toFixed(3)})`;
            ctx.lineWidth = 1.4;
            ctx.stroke();
        }

        // C. Drifting knowledge-graph particles & proximity connections
        const linkDist = 148;
        const mouseDist = 185;
        for (let i = 0; i < particles.length; i++) {
            const a = particles[i];
            a.x += a.vx;
            a.y += a.vy;
            if (a.x < -10) a.x = width + 10;
            else if (a.x > width + 10) a.x = -10;
            if (a.y < -10) a.y = height + 10;
            else if (a.y > height + 10) a.y = -10;

            for (let j = i + 1; j < particles.length; j++) {
                const b = particles[j];
                const d = Math.hypot(a.x - b.x, a.y - b.y);
                if (d < linkDist) {
                    const op = (1 - d / linkDist) * (isLight ? 0.24 : 0.22);
                    ctx.beginPath();
                    ctx.moveTo(a.x, a.y);
                    ctx.lineTo(b.x, b.y);
                    ctx.strokeStyle = `rgba(${isLight ? '2, 132, 199' : '56, 189, 248'}, ${op.toFixed(3)})`;
                    ctx.lineWidth = 1;
                    ctx.stroke();
                }
            }

            // Mouse magnetic filament
            const md = Math.hypot(a.x - mouse.x, a.y - mouse.y);
            if (md < mouseDist) {
                const op = (1 - md / mouseDist) * (isLight ? 0.42 : 0.46);
                ctx.beginPath();
                ctx.moveTo(a.x, a.y);
                ctx.lineTo(mouse.x, mouse.y);
                ctx.strokeStyle = `rgba(${isLight ? '3, 105, 161' : '103, 232, 249'}, ${op.toFixed(3)})`;
                ctx.lineWidth = 1.2;
                ctx.stroke();
            }

            // Particle node
            const rgb = toneRgb(a.tone, isLight);
            ctx.beginPath();
            ctx.arc(a.x, a.y, a.r, 0, Math.PI * 2);
            ctx.fillStyle = `rgba(${rgb}, ${isLight ? 0.56 : 0.62})`;
            ctx.fill();
        }

        ctx.restore();
        requestAnimationFrame(drawBackdrop);
    }

    resize();
    window.addEventListener('resize', resize);
    requestAnimationFrame(drawBackdrop);
}

/* ---------- Initialize ---------- */
function initialize() {
    const token = localStorage.getItem('token');
    if (!token) {
        window.location.replace('index.html');
        return;
    }

    const username = localStorage.getItem('username') || '账户';
    const nameEl = byId('username-display');
    const avatarEl = byId('user-avatar');
    if (nameEl) nameEl.textContent = username;
    if (avatarEl) avatarEl.textContent = username.trim().charAt(0).toUpperCase();

    if (localStorage.getItem('userRole') === 'admin') {
        for (const item of document.querySelectorAll('[data-admin-only]')) {
            item.hidden = false;
        }
    }

    const logoutBtn = byId('logout-button');
    if (logoutBtn) logoutBtn.addEventListener('click', logout);

    initThemeToggle();
    initClock();
    initNavSync();
    initCardSpotlights();
    initBackdropCanvas();
    initTopologyCanvas();
    void loadTelemetry(token);
}

document.addEventListener('DOMContentLoaded', initialize);
