(() => {
    if (!window.G6?.DragElement) return;

    const LIGHT_PALETTE = {
        bg: '#f8fbff',
        edge: { text: '#3b82f6', table: '#7c3aed', formula: '#d97706' },
        edgeInk: { text: '#1d4ed8', table: '#5b21b6', formula: '#9a3412' },
        labelFill: '#1e293b',
        labelBg: 'rgba(255, 255, 255, 0.90)',
        edgeLabelBg: 'rgba(255, 255, 255, 0.94)',
        node: {
            factor: { fill: '#dbeafe', hubFill: '#2563eb', stroke: '#2563eb', hubStroke: '#ffffff', shadow: 'rgba(37, 99, 235, 0.22)' },
            variable: { fill: '#fef3c7', hubFill: '#d97706', stroke: '#d97706', hubStroke: '#ffffff', shadow: 'rgba(217, 119, 6, 0.22)' },
            'table-node': { fill: '#f3e8ff', hubFill: '#7c3aed', stroke: '#7c3aed', hubStroke: '#ffffff', shadow: 'rgba(124, 58, 237, 0.20)' },
            value: { fill: '#ffedd5', hubFill: '#ea580c', stroke: '#c2410c', hubStroke: '#ffffff', shadow: 'rgba(194, 65, 12, 0.16)' },
        },
        halo: '#2563eb',
        highlight: {
            nodeStroke: '#dc2626',
            nodeHalo: '#f97316',
            nodeShadow: 'rgba(220, 38, 38, 0.36)',
            edgeStroke: '#dc2626',
            edgeHalo: '#fb923c',
            edgeShadow: 'rgba(220, 38, 38, 0.38)',
            edgeLabelBg: '#1e293b',
            edgeLabelFill: '#ffffff',
            edgeLabelStroke: '#f97316',
            inactiveFill: '#e2e8f0',
            inactiveStroke: '#cbd5e1',
            inactiveLabel: '#94a3b8',
            inactiveEdge: '#cbd5e1',
        },
        badgeBg: '#2563eb',
        badgeText: '#ffffff',
        minimapBg: 'rgba(248, 251, 255, 0.92)',
        minimapEdge: 'rgba(100, 116, 139, 0.35)',
        minimapViewport: 'rgba(37, 99, 235, 0.14)',
        minimapViewportStroke: '#2563eb',
    };

    const DARK_PALETTE = {
        bg: '#0b1220',
        edge: { text: '#60a5fa', table: '#a78bfa', formula: '#fbbf24' },
        edgeInk: { text: '#93c5fd', table: '#ddd6fe', formula: '#fde68a' },
        labelFill: '#e2e8f0',
        labelBg: 'rgba(15, 23, 42, 0.88)',
        edgeLabelBg: 'rgba(15, 23, 42, 0.92)',
        node: {
            factor: { fill: '#1e3a5f', hubFill: '#3b82f6', stroke: '#60a5fa', hubStroke: '#bfdbfe', shadow: 'rgba(59, 130, 246, 0.40)' },
            variable: { fill: '#451a03', hubFill: '#f59e0b', stroke: '#fbbf24', hubStroke: '#fef3c7', shadow: 'rgba(245, 158, 11, 0.40)' },
            'table-node': { fill: '#2e1065', hubFill: '#8b5cf6', stroke: '#a78bfa', hubStroke: '#ede9fe', shadow: 'rgba(139, 92, 246, 0.38)' },
            value: { fill: '#431407', hubFill: '#fb923c', stroke: '#fdba74', hubStroke: '#ffedd5', shadow: 'rgba(251, 146, 60, 0.32)' },
        },
        halo: '#38bdf8',
        highlight: {
            nodeStroke: '#fbbf24',
            nodeHalo: '#38bdf8',
            nodeShadow: 'rgba(251, 191, 36, 0.52)',
            edgeStroke: '#38bdf8',
            edgeHalo: '#38bdf8',
            edgeShadow: 'rgba(56, 189, 248, 0.55)',
            edgeLabelBg: '#0f172a',
            edgeLabelFill: '#fef08a',
            edgeLabelStroke: '#38bdf8',
            inactiveFill: '#1e293b',
            inactiveStroke: '#334155',
            inactiveLabel: '#475569',
            inactiveEdge: '#334155',
        },
        badgeBg: '#38bdf8',
        badgeText: '#0b1220',
        minimapBg: 'rgba(15, 23, 42, 0.92)',
        minimapEdge: 'rgba(148, 163, 184, 0.32)',
        minimapViewport: 'rgba(56, 189, 248, 0.16)',
        minimapViewportStroke: '#38bdf8',
    };

    const CATEGORY_NAMES = {
        factor: '电碳因子',
        variable: '公式变量',
        'table-node': '表格客体',
        value: '数值指标',
    };

    const EDGE_KIND_NAMES = {
        text: '普通关系',
        table: '表格关系',
        formula: '公式关系',
    };

    const font = 'Microsoft YaHei, PingFang SC, sans-serif';
    const maximumNodeFont = 20;
    const groupGap = 72;
    const dragSettleMs = 320;
    const dragAlpha = 0.75;
    const metrics = document.createElement('canvas').getContext('2d');

    function textWidth(text, size) {
        metrics.font = `${size}px ${font}`;
        return metrics.measureText(text).width;
    }

    function formatValue(node) {
        if (!node) return '';
        const unit = (node.unit || '').replace(/CO2/g, 'CO₂');
        if (!unit || node.label.replace(/CO2/g, 'CO₂').endsWith(unit)) return node.label;
        return node.label + (/^[%‰]$/.test(unit) ? '' : ' ') + unit;
    }

    function getNodeCategory(node) {
        if (!node) return 'factor';
        if (node.type === 'value') return 'value';
        const labels = node.neo4j_labels || [];
        if (labels.includes('VariableEntity') || node.category === 'variable') return 'variable';
        if (labels.includes('TableNode') || node.category === 'table') return 'table-node';
        return 'factor';
    }

    function isFormulaSymbol(label) {
        if (!label || typeof label !== 'string') return false;
        const s = label.trim();
        return (/^[A-Za-zΑ-Ωα-ω][A-Za-z0-9]*(?:_[A-Za-z0-9,−-]+)+$/.test(s)
            || /^[A-Za-zΑ-Ωα-ω][A-Za-z0-9]*_\{[^{}]+\}$/.test(s)
            || s.includes('__sup__'));
    }

    function symbolToLatex(label) {
        const s = String(label || '').trim();
        const greek = { α: '\\alpha', β: '\\beta', η: '\\eta', γ: '\\gamma', δ: '\\delta',
            ρ: '\\rho', σ: '\\sigma', λ: '\\lambda', μ: '\\mu', θ: '\\theta', Ω: '\\Omega', ω: '\\omega', τ: '\\tau' };
        const mapGreek = str => Array.from(str).map(ch => greek[ch] ? greek[ch] + ' ' : ch).join('').trim();
        const [base, sup] = s.split('__sup__');
        const brace = base.match(/^([A-Za-zΑ-Ωα-ω][A-Za-z0-9]*)_\{([^{}]+)\}$/);
        let stem, sub;
        if (brace) {
            stem = brace[1];
            sub = brace[2];
        } else {
            const idx = base.indexOf('_');
            stem = idx >= 0 ? base.slice(0, idx) : base;
            sub = idx >= 0 ? base.slice(idx + 1).replaceAll('_', ',') : '';
        }
        let tex = mapGreek(stem);
        if (sub) tex += `_{${mapGreek(sub)}}`;
        if (sup) tex += `^{\\mathrm{${sup}}}`;
        return tex;
    }

    function nodeStyle(node, defaults, degree, hiddenValueCount, theme) {
        const palette = theme === 'dark' ? DARK_PALETTE : LIGHT_PALETTE;
        const cat = getNodeCategory(node);
        const value = cat === 'value';
        const isMath = !value && Boolean(window.katex) && isFormulaSymbol(node.label);
        const name = Array.from(value ? formatValue(node) : node.label);
        const lines = name.length <= 12 || value ? [name.join('')] : [
            name.slice(0, 12).join(''),
            name.slice(12, 22).join('') + (name.length > 22 ? '…' : ''),
        ];
        if (defaults.length) lines.push(defaults.length === 1 ? `默认值 ${defaults[0]}` : `${defaults.length} 个默认值`);
        const isHub = !value && degree >= 3;
        const c = palette.node[cat] || palette.node.factor;
        const size = value ? 20 : Math.min(46, 26 + Math.round(6 * Math.sqrt(Math.max(1, degree))));
        const badges = hiddenValueCount > 0 ? [{
            text: `+${hiddenValueCount}`,
            placement: 'right-top',
            fill: palette.badgeText,
            backgroundFill: palette.badgeBg,
            fontSize: 10,
            fontWeight: 700,
            padding: [2, 5],
            offsetX: 2,
            offsetY: -2,
        }] : [];
        return {
            labelText: isMath ? '' : lines.join('\n'),
            rawLabelText: lines.join('\n'),
            isMath,
            labelFontSize: isHub ? 13 : 12,
            labelLineHeight: isHub ? 17 : 16,
            labelFontWeight: isHub ? 650 : 500,
            labelFill: palette.labelFill,
            labelBackground: true,
            labelBackgroundFill: palette.labelBg,
            labelBackgroundRadius: 5,
            labelPadding: [2, 6],
            size,
            fill: isHub ? c.hubFill : c.fill,
            stroke: isHub ? c.hubStroke : c.stroke,
            lineWidth: isHub ? 2.6 : 1.8,
            shadowColor: c.shadow,
            shadowBlur: isHub ? 14 : 6,
            shadowOffsetY: isHub ? 3 : 1,
            badges,
        };
    }

    function footprint(style) {
        const lines = (style.rawLabelText || style.labelText || '').split('\n');
        return {
            halfWidth: Math.max(style.size / 2, ...lines.map(line => textWidth(line, maximumNodeFont) / 2)) + 14,
            top: style.size / 2 + 12,
            bottom: style.size / 2 + lines.length * (maximumNodeFont + 4) + 16,
        };
    }

    function arrowId(from, to) {
        return `arrow:${from}:${to}`;
    }

    function edgeLabelLines(label) {
        const chars = Array.from(label || '');
        if (chars.length <= 12) return [label || ''];
        const first = chars.slice(0, 12).join('');
        const last = chars.length <= 24 ? chars.slice(12).join('') : `…${chars.slice(-11).join('')}`;
        return [first, last];
    }

    function bundleRelations(entries) {
        const groups = new Map();
        for (const entry of entries) {
            const { from, to } = entry.item;
            const id = arrowId(from, to);
            if (!groups.has(id)) groups.set(id, { id, from, to, relations: [] });
            groups.get(id).relations.push(entry);
        }
        return [...groups.values()].map(group => ({
            ...group,
            labelLines: [...new Set(group.relations.map(entry => entry.item.refined_predicate || entry.item.predicate))].flatMap(edgeLabelLines),
        }));
    }

    function connectedGroups(edges) {
        const incident = new Map();
        for (const entry of edges) {
            for (const id of [entry.from, entry.to]) {
                if (!incident.has(id)) incident.set(id, []);
                incident.get(id).push(entry);
            }
        }
        const remaining = new Set(incident.keys());
        const groups = [];
        while (remaining.size) {
            const [first] = remaining;
            remaining.delete(first);
            const ids = [first];
            const links = new Set();
            for (const id of ids) {
                for (const entry of incident.get(id)) {
                    links.add(entry);
                    for (const peer of [entry.from, entry.to]) {
                        if (remaining.delete(peer)) ids.push(peer);
                    }
                }
            }
            groups.push({ ids, links: [...links] });
        }
        return groups;
    }

    async function arrangeGroupForce(group, styles) {
        const layout = new G6.D3ForceLayout();
        const bounds = new Map(group.ids.map(id => [id, footprint(styles.get(id))]));
        const distances = new Map(group.links.map(({ id, from, to, labelLines }) => {
            const captionWidth = Math.min(180, Math.max(...labelLines.map(label => textWidth(label, 14))));
            const nodeWidth = bounds.get(from).halfWidth + bounds.get(to).halfWidth;
            const length = nodeWidth * 0.9 + captionWidth * 0.45 + 36;
            return [id, Math.min(285, Math.max(135, length))];
        }));
        let seed = 0;
        for (const char of group.ids[0]) seed = (Math.imul(31, seed) + char.charCodeAt(0)) >>> 0;
        const start = (seed % 360) * Math.PI / 180;
        const radius = 42 * Math.sqrt(group.ids.length);
        await layout.execute({
            nodes: group.ids.map((id, index) => {
                const angle = start + index * 2 * Math.PI / group.ids.length;
                return { id, x: radius * Math.cos(angle), y: radius * Math.sin(angle) };
            }),
            edges: group.links.map(({ id, from, to }) => ({ id, source: from, target: to })),
        }, {
            animate: false, node: node => node, edge: edge => edge, center: { x: 0, y: 0 },
            link: { distance: edge => distances.get(edge.id) },
            manyBody: { strength: -420 },
            collide: {
                radius: node => {
                    const { halfWidth, top, bottom } = bounds.get(node.id);
                    return Math.max(58, halfWidth * 0.85, (top + bottom) / 2 + 8);
                },
                iterations: 4,
            },
        });
        layout.stop();
        layout.tick(260);
        const centers = new Map();
        layout.forEachNode(node => centers.set(node.id, [node.x, node.y]));
        return finalizeGroupPlacements(group, centers, bounds);
    }

    function arrangeGroupLayered(group, styles, nodesMap) {
        const bounds = new Map(group.ids.map(id => [id, footprint(styles.get(id))]));
        const adj = new Map(group.ids.map(id => [id, []]));
        const inDeg = new Map(group.ids.map(id => [id, 0]));
        for (const { from, to } of group.links) {
            if (from === to) continue;
            adj.get(from)?.push(to);
            inDeg.set(to, (inDeg.get(to) || 0) + 1);
        }
        // Assign semantic + topological layers: Factor/Hub -> Variable/TableNode -> Value leaves
        const layerOf = new Map();
        const catRank = id => {
            const cat = getNodeCategory(nodesMap.get(id));
            if (cat === 'factor') return 0;
            if (cat === 'table-node') return 1;
            if (cat === 'variable') return 1;
            return 2;
        };
        const roots = group.ids.filter(id => (inDeg.get(id) || 0) === 0);
        const queue = roots.length ? [...roots] : [group.ids[0]];
        for (const id of queue) layerOf.set(id, catRank(id));
        const visited = new Set(queue);
        let ptr = 0;
        while (ptr < queue.length) {
            const u = queue[ptr++];
            const nextLayer = (layerOf.get(u) || 0) + 1;
            for (const v of (adj.get(u) || [])) {
                const candidate = Math.max(catRank(v), Math.min(nextLayer, 4));
                if (!visited.has(v)) {
                    visited.add(v);
                    layerOf.set(v, candidate);
                    queue.push(v);
                } else if (candidate > (layerOf.get(v) || 0) && candidate <= 4) {
                    layerOf.set(v, candidate);
                }
            }
        }
        for (const id of group.ids) {
            if (!layerOf.has(id)) layerOf.set(id, catRank(id));
        }
        const layers = new Map();
        for (const id of group.ids) {
            const lv = layerOf.get(id);
            if (!layers.has(lv)) layers.set(lv, []);
            layers.get(lv).push(id);
        }
        const sortedLevels = [...layers.keys()].sort((a, b) => a - b);
        const centers = new Map();
        let curY = 0;
        const maxPerRow = 10;
        for (const lv of sortedLevels) {
            const list = layers.get(lv);
            // Sort by parent average X if available
            list.sort((a, b) => {
                const pa = group.links.filter(l => l.to === a && centers.has(l.from)).map(l => centers.get(l.from)[0]);
                const pb = group.links.filter(l => l.to === b && centers.has(l.from)).map(l => centers.get(l.from)[0]);
                const ax = pa.length ? pa.reduce((s, v) => s + v, 0) / pa.length : 0;
                const bx = pb.length ? pb.reduce((s, v) => s + v, 0) / pb.length : 0;
                return ax - bx;
            });
            for (let start = 0; start < list.length; start += maxPerRow) {
                const row = list.slice(start, start + maxPerRow);
                const widths = row.map(id => Math.max(130, bounds.get(id).halfWidth * 2 + 24));
                const totalW = widths.reduce((s, w) => s + w, 0);
                let curX = -totalW / 2;
                let rowHeight = 0;
                row.forEach((id, i) => {
                    const w = widths[i];
                    centers.set(id, [curX + w / 2, curY]);
                    curX += w;
                    const box = bounds.get(id);
                    rowHeight = Math.max(rowHeight, box.top + box.bottom);
                });
                curY += Math.max(135, rowHeight + 46);
            }
        }
        return finalizeGroupPlacements(group, centers, bounds, false);
    }

    function arrangeGroupRadial(group, styles) {
        const bounds = new Map(group.ids.map(id => [id, footprint(styles.get(id))]));
        const adj = new Map(group.ids.map(id => [id, new Set()]));
        for (const { from, to } of group.links) {
            adj.get(from)?.add(to);
            adj.get(to)?.add(from);
        }
        // Pick highest-degree hub as center
        let root = group.ids[0];
        let bestDeg = -1;
        for (const id of group.ids) {
            const d = adj.get(id)?.size || 0;
            if (d > bestDeg) { bestDeg = d; root = id; }
        }
        const depth = new Map([[root, 0]]);
        const rings = [[root]];
        const queue = [root];
        while (queue.length) {
            const u = queue.shift();
            const d = depth.get(u);
            for (const v of adj.get(u)) {
                if (!depth.has(v)) {
                    depth.set(v, d + 1);
                    if (!rings[d + 1]) rings[d + 1] = [];
                    rings[d + 1].push(v);
                    queue.push(v);
                }
            }
        }
        const centers = new Map();
        centers.set(root, [0, 0]);
        let prevR = 0;
        for (let rIdx = 1; rIdx < rings.length; rIdx++) {
            const ring = rings[rIdx];
            const minCircumference = ring.reduce((sum, id) => sum + Math.max(120, bounds.get(id).halfWidth * 1.9 + 20), 0);
            const radius = Math.max(prevR + 175, minCircumference / (2 * Math.PI));
            prevR = radius;
            const step = (2 * Math.PI) / ring.length;
            ring.forEach((id, i) => {
                const angle = -Math.PI / 2 + i * step;
                centers.set(id, [radius * Math.cos(angle), radius * Math.sin(angle)]);
            });
        }
        return finalizeGroupPlacements(group, centers, bounds);
    }

    function finalizeGroupPlacements(group, centers, bounds, allowAbove = true) {
        const captionDirection = new Map(group.ids.map(id => [id, 0]));
        if (allowAbove) {
            for (const { from, to } of group.links) {
                const p1 = centers.get(from);
                const p2 = centers.get(to);
                if (!p1 || !p2) continue;
                const distance = Math.hypot(p2[0] - p1[0], p2[1] - p1[1]);
                if (!distance) continue;
                const direction = (p2[1] - p1[1]) / distance;
                captionDirection.set(from, captionDirection.get(from) + direction);
                captionDirection.set(to, captionDirection.get(to) - direction);
            }
        }
        const placements = new Map();
        let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
        for (const [id, [x, y]] of centers) {
            const box = bounds.get(id);
            const captionAbove = allowAbove && captionDirection.get(id) > 0.45;
            left = Math.min(left, x - box.halfWidth);
            top = Math.min(top, y - (captionAbove ? box.bottom : box.top));
            right = Math.max(right, x + box.halfWidth);
            bottom = Math.max(bottom, y + (captionAbove ? box.top : box.bottom));
            placements.set(id, { x, y, captionAbove });
        }
        return { placements, left, top, width: right - left, height: bottom - top };
    }

    function packAtWidth(groups, width) {
        const skyline = [{ left: 0, right: width, height: 0 }];
        const placements = [];
        let totalWidth = 0, totalHeight = 0;
        for (const group of groups) {
            let best = null;
            for (let start = 0; start < skyline.length; start++) {
                const x = skyline[start].left;
                const right = x + group.width + groupGap;
                if (right > width) break;
                let end = start, y = 0;
                while (end < skyline.length && skyline[end].left < right) {
                    y = Math.max(y, skyline[end].height);
                    end++;
                }
                if (!best || y < best.y) best = { start, end, x, y, right };
                if (y === 0) break;
            }
            const { start, end, x, y, right } = best;
            const bottom = y + group.height;
            const intervals = [{ left: x, right, height: bottom + groupGap }];
            const last = skyline[end - 1];
            if (last.right > right) intervals.push({ ...last, left: right });
            skyline.splice(start, end - start, ...intervals);
            placements.push({ group, x, y });
            totalWidth = Math.max(totalWidth, x + group.width);
            totalHeight = Math.max(totalHeight, bottom);
        }
        return { placements, totalWidth, totalHeight };
    }

    function packGroups(groups, canvas) {
        const { clientWidth, clientHeight } = canvas;
        const aspect = clientWidth > 1 && clientHeight > 1 ? Math.min(2.6, Math.max(0.65, clientWidth / clientHeight)) : 1.5;
        const area = groups.reduce((sum, group) => sum + (group.width + groupGap) * (group.height + groupGap), 0);
        const target = Math.sqrt(area * aspect);
        const widest = Math.max(...groups.map(group => group.width + groupGap));
        const candidates = [0.75, 0.9, 1, 1.12, 1.25, 1.4].map(factor => {
            const result = packAtWidth(groups, Math.max(widest, target * factor));
            const relativeWidth = result.totalWidth / aspect;
            const score = Math.max(relativeWidth, result.totalHeight) + 0.12 * Math.abs(relativeWidth - result.totalHeight);
            return { ...result, score };
        });
        return candidates.reduce((best, candidate) => candidate.score < best.score ? candidate : best);
    }

    class DragWithForce extends G6.DragElement {
        onDragStart(event) {
            super.onDragStart(event);
            if (this.enable) this.options.onStart();
        }

        moveElement([id], offset) {
            this.options.move(id, this.clampByRotation(offset));
        }
    }

    G6.register(G6.ExtensionCategory.BEHAVIOR, 'kg-drag-with-force', DragWithForce);

    class DragSimulation {
        constructor(view) {
            this.view = view;
            this.session = null;
        }

        start(id) {
            const nodes = this.view.getNodeData().map(node => {
                const [x, y] = this.view.getElementPosition(node.id);
                return { id: node.id, x, y, radius: (node.style.size || 28) / 2 + 18 };
            });
            const byId = new Map(nodes.map(node => [node.id, node]));
            const edges = this.view.getEdgeData().filter(edge => edge.source !== edge.target);
            const distances = new Map(edges.map(edge => {
                const from = byId.get(edge.source), to = byId.get(edge.target);
                return [edge.id, Math.max(from.radius + to.radius, Math.hypot(from.x - to.x, from.y - to.y))];
            }));
            const layout = new G6.D3ForceLayout();
            const anchor = byId.get(id);
            const session = { id, layout, x: anchor.x, y: anchor.y, until: 0, frame: 0, ready: false, released: false };
            this.session = session;
            layout.execute({ nodes, edges }, {
                animate: false, center: false, node: node => node, edge: edge => edge,
                alpha: 0, alphaDecay: 0.018, velocityDecay: 0.47,
                link: {
                    distance: edge => distances.get(edge.id),
                    strength: edge => edge.source.id === id || edge.target.id === id ? 0.65 : 0.38,
                },
                manyBody: { strength: -45, distanceMax: 150 },
                collide: { radius: node => byId.get(node.id).radius, iterations: 3 },
            }).then(() => {
                layout.stop();
                if (this.session !== session) return;
                layout.setAlpha(dragAlpha);
                session.ready = true;
                this.schedule(session);
            }).catch(error => {
                if (this.session !== session) return;
                this.stop();
                console.error('G6 drag simulation failed', error);
            });
            return session;
        }

        move(id, [dx, dy]) {
            if ((!dx && !dy) || !this.view.hasNode(id)) return;
            const session = this.session || this.start(id);
            session.x += dx;
            session.y += dy;
            if (session.ready) session.layout.setAlpha(dragAlpha);
            session.until = performance.now() + dragSettleMs;
            this.schedule(session);
        }

        schedule(session) {
            if (!session.ready || session.frame) return;
            session.frame = requestAnimationFrame(now => {
                session.frame = 0;
                if (this.session !== session) return;
                const { layout, id, x, y } = session;
                layout.setFixedPosition(id, [x, y]);
                layout.tick(2);
                const positions = Object.create(null);
                layout.forEachNode(node => {
                    const [oldX, oldY] = this.view.getElementPosition(node.id);
                    if (node.id === id || Math.hypot(node.x - oldX, node.y - oldY) >= 0.1) {
                        positions[node.id] = [node.x, node.y];
                    }
                });
                void this.view.translateElementTo(positions, false);
                if (now < session.until) this.schedule(session);
                else if (session.released) this.stop();
            });
        }

        finish() {
            const session = this.session;
            if (!session) return;
            session.released = true;
            if (session.frame || !session.ready) session.until = performance.now() + dragSettleMs;
            else this.stop();
        }

        stop() {
            const session = this.session;
            if (!session) return;
            this.session = null;
            cancelAnimationFrame(session.frame);
            session.layout.stop();
        }
    }

    class KgG6Canvas {
        constructor(container, result, showEvidence, options = {}) {
            this.container = container;
            this.nodes = new Map(result.nodes.map(node => [node.id, node]));
            const defaultValues = new Map();
            const neighbors = new Map(result.nodes.map(node => [node.id, new Set()]));
            for (const item of result.edges) {
                if (this.isDefault(item)) {
                    if (!defaultValues.has(item.from)) defaultValues.set(item.from, []);
                    defaultValues.get(item.from).push(formatValue(this.nodes.get(item.to)));
                } else {
                    neighbors.get(item.from)?.add(item.to);
                    neighbors.get(item.to)?.add(item.from);
                }
            }
            this.degrees = new Map([...neighbors].map(([id, peers]) => [id, peers.size]));
            this.theme = options.theme === 'dark' ? 'dark' : 'light';
            this.layoutMode = options.layout || 'force';
            this.collapseValues = options.collapseValues !== undefined ? Boolean(options.collapseValues) : true;
            this.showEdgeLabels = options.showEdgeLabels !== undefined ? Boolean(options.showEdgeLabels) : false;
            this.hiddenNodeTypes = new Set(options.hiddenNodeTypes || []);
            this.hiddenEdgeTypes = new Set(options.hiddenEdgeTypes || []);
            this.onStateChange = options.onStateChange || null;
            this.onHighlightChange = options.onHighlightChange || null;

            this.styles = new Map(result.nodes.map(node => [node.id,
                nodeStyle(node, defaultValues.get(node.id) || [], this.degrees.get(node.id) || 0, 0, this.theme)]));
            this.positions = new Map();
            this.upperCaptions = new Set();
            this.edges = new Map();
            this.nodeIds = new Set();
            this.entries = [];
            this.defaultEntries = new Map();
            this.collapsedValuesByNode = new Map();
            this.expanded = new Set();
            this.expandedValueNodes = new Set();
            this.focused = null;
            this.focusedRelation = null;
            this.hoveredNode = null;
            this.hoveredEdge = null;
            this.hoverSeq = 0;
            this.hoverFrame = 0;
            this.flowFrame = 0;
            this.flowOffset = 0;
            this.flowingEdgeIds = [];
            this.activeFormulaMeta = null;
            this.overview = false;
            this.showEvidence = showEvidence;
            this.nextRow = 0;
            this.destroyed = false;
            this.initialized = false;
            this.queue = Promise.resolve();
            this.minimapVisible = true;
            this.minimapBounds = null;
            this.pointerPos = { x: 0, y: 0 };

            const palette = this.palette();
            this.view = new G6.Graph({
                container, padding: 28, zoomRange: [0.08, 3],
                animation: false,
                node: {
                    type: node => node.type,
                    style: {
                        lineWidth: 1.8, opacity: 1,
                        labelFontFamily: font, labelFill: palette.labelFill,
                        cursor: 'grab',
                    },
                    state: this._nodeStates(palette),
                },
                edge: {
                    type: 'cubic',
                    style: {
                        opacity: 0.88, endArrow: true, endArrowSize: 7, lineCap: 'round',
                        curvePosition: [0.24, 0.76], curveOffset: [26, 26],
                        labelAutoRotate: false, labelPlacement: 0.56, labelFontFamily: font,
                        labelBackground: true, labelBackgroundFill: palette.edgeLabelBg,
                        labelBackgroundRadius: 5, labelPadding: [2, 6],
                        increasedLineWidthForHitTesting: 10,
                        cursor: 'pointer',
                    },
                    state: this._edgeStates(palette),
                },
                behaviors: [
                    'drag-canvas', 'zoom-canvas',
                    {
                        type: 'kg-drag-with-force', dropEffect: 'none', onStart: () => this.drag.stop(),
                        move: (id, offset) => this.drag.move(id, offset), onFinish: () => this.drag.finish(),
                    },
                    { type: 'auto-adapt-label', padding: 2 },
                ],
            });

            this.katexLayer = document.createElement('div');
            this.katexLayer.className = 'kg-katex-layer';
            this.katexNodes = new Map();
            this.activeFormulaTree = null;
            this.activePath = null;
            this.onNodePick = null;
            this.nodeStates = new Map();
            container.style.position = 'relative';
            container.append(this.katexLayer);

            this.tooltipEl = document.createElement('div');
            this.tooltipEl.className = 'kg-hover-tooltip';
            this.tooltipEl.hidden = true;
            container.append(this.tooltipEl);

            this._initMinimap();

            this._onPointerMove = event => {
                const rect = this.container.getBoundingClientRect();
                this.pointerPos = { x: event.clientX - rect.left, y: event.clientY - rect.top };
                if (!this.tooltipEl.hidden) this._positionTooltip();
            };
            this._onPointerLeaveContainer = () => {
                if (!this.hoveredNode && !this.hoveredEdge && this.tooltipEl.hidden) return;
                this.hoveredNode = null;
                this.hoveredEdge = null;
                this.tooltipEl.hidden = true;
                if (!this.focused && !this.focusedRelation && !this.activeFormulaTree && !this.activePath) {
                    this._scheduleHoverSpotlight();
                }
            };
            this.container.addEventListener('pointermove', this._onPointerMove);
            this.container.addEventListener('pointerleave', this._onPointerLeaveContainer);

            this.drag = new DragSimulation(this.view);
            const syncOverlays = () => {
                this.syncKatexLabels();
                this.renderMinimap();
            };
            this.view.on('afterrender', syncOverlays);
            this.view.on('afterdraw', syncOverlays);
            this.view.on('viewportchange', syncOverlays);
            this.view.on('node:dragstart', () => {
                this.hoveredNode = null;
                this.hoveredEdge = null;
                this.tooltipEl.hidden = true;
                if (!this.focused && !this.focusedRelation && !this.activeFormulaTree && !this.activePath) {
                    this._scheduleHoverSpotlight();
                }
            });
            this.view.on('node:drag', syncOverlays);

            this.view.on('node:pointerenter', event => {
                const id = event.target.id;
                if (!this.nodeIds.has(id)) return;
                this.hoveredNode = id;
                this.hoveredEdge = null;
                this._showNodeTooltip(id);
                if (!this.focused && !this.focusedRelation && !this.activeFormulaTree && !this.activePath) {
                    this._scheduleHoverSpotlight();
                }
            });
            this.view.on('node:pointerleave', () => {
                if (!this.hoveredNode) return;
                this.hoveredNode = null;
                this.tooltipEl.hidden = true;
                if (!this.focused && !this.focusedRelation && !this.activeFormulaTree && !this.activePath) {
                    this._scheduleHoverSpotlight();
                }
            });
            this.view.on('edge:pointerenter', event => {
                const id = event.target.id;
                if (!this.edges.has(id)) return;
                this.hoveredEdge = id;
                this.hoveredNode = null;
                this._showEdgeTooltip(id);
                if (!this.focused && !this.focusedRelation && !this.activeFormulaTree && !this.activePath) {
                    this._scheduleHoverSpotlight();
                }
            });
            this.view.on('edge:pointerleave', () => {
                if (!this.hoveredEdge) return;
                this.hoveredEdge = null;
                this.tooltipEl.hidden = true;
                if (!this.focused && !this.focusedRelation && !this.activeFormulaTree && !this.activePath) {
                    this._scheduleHoverSpotlight();
                }
            });

            this.view.on('edge:click', event => {
                const edge = this.edges.get(event.target.id);
                if (!edge) return;
                this.tooltipEl.hidden = true;
                this._clearFormulaTreeState();
                this.activePath = null;
                this.focusRelation(edge.relations[0].item, true).catch(error => {
                    if (!this.destroyed) console.error('G6 edge focus failed', error);
                });
            });
            this.view.on('node:click', event => {
                const id = event.target.id;
                if (typeof this.onNodePick === 'function' && this.onNodePick(id)) {
                    this.tooltipEl.hidden = true;
                    return;
                }
                this.tooltipEl.hidden = true;
                this._clearFormulaTreeState();
                this.activePath = null;
                this.focus(id);
            });
            this.view.on('node:dblclick', event => {
                const id = event.target.id;
                if (!this.nodeIds.has(id)) return;
                if (this.collapsedValuesByNode.has(id)) {
                    this.tooltipEl.hidden = true;
                    void this.toggleNodeValues(id);
                }
            });
            this.view.on('canvas:click', () => {
                this.tooltipEl.hidden = true;
                if (!this.activePath && (this.focused || this.focusedRelation || this.activeFormulaTree)) {
                    this._clearFormulaTreeState();
                    this.focus(null);
                }
            });
            this.resizeObserver = new ResizeObserver(() => {
                if (!this.initialized || this.destroyed) return;
                this.enqueue(() => this.resizeToContainer()).catch(error => {
                    if (!this.destroyed) console.error('G6 viewport resize failed', error);
                });
            });
            this.resizeObserver.observe(container);
        }

        palette() {
            return this.theme === 'dark' ? DARK_PALETTE : LIGHT_PALETTE;
        }

        _nodeStates(palette) {
            const hl = palette.highlight;
            return {
                active: { lineWidth: 2.8, opacity: 1, halo: true, haloStroke: palette.halo, haloStrokeOpacity: 0.24, haloLineWidth: 8 },
                selected: { halo: true, haloStroke: palette.halo, haloStrokeOpacity: 0.38, haloLineWidth: 12 },
                'formula-active': {
                    stroke: hl.nodeStroke,
                    lineWidth: 3.8,
                    opacity: 1,
                    halo: true,
                    haloStroke: hl.nodeHalo,
                    haloStrokeOpacity: 0.46,
                    haloLineWidth: 16,
                    shadowColor: hl.nodeShadow,
                    shadowBlur: 18,
                    labelFontWeight: 700,
                    zIndex: 10,
                },
                inactive: {
                    fill: hl.inactiveFill,
                    stroke: hl.inactiveStroke,
                    labelFill: hl.inactiveLabel,
                    opacity: 0.26,
                    halo: false,
                    shadowBlur: 0,
                },
            };
        }

        _edgeStates(palette) {
            const hl = palette.highlight;
            return {
                active: { lineWidth: 2.8, opacity: 1 },
                'formula-active': {
                    stroke: hl.edgeStroke,
                    lineWidth: 3.8,
                    opacity: 1,
                    endArrow: true,
                    endArrowSize: 10,
                    endArrowFill: hl.edgeStroke,
                    halo: true,
                    haloStroke: hl.edgeHalo,
                    haloStrokeOpacity: 0.28,
                    haloLineWidth: 10,
                    shadowColor: hl.edgeShadow,
                    shadowBlur: 10,
                    labelFill: hl.edgeLabelFill,
                    labelFontWeight: 600,
                    labelBackground: true,
                    labelBackgroundFill: hl.edgeLabelBg,
                    labelBackgroundStroke: hl.edgeLabelStroke,
                    labelBackgroundLineWidth: 1.2,
                    labelBackgroundRadius: 9,
                    labelPadding: [4, 9],
                    zIndex: 9,
                },
                inactive: {
                    stroke: hl.inactiveEdge,
                    endArrowFill: hl.inactiveEdge,
                    opacity: 0.22,
                    labelOpacity: 0.14,
                    halo: false,
                    shadowBlur: 0,
                },
            };
        }

        _clearFormulaTreeState() {
            const had = Boolean(this.activeFormulaTree);
            this.activeFormulaTree = null;
            this.activeFormulaMeta = null;
            this._stopEdgeFlow();
            if (had && typeof this.onHighlightChange === 'function') {
                this.onHighlightChange(null);
            }
        }

        _startEdgeFlow(edgeIds) {
            this._stopEdgeFlow();
            if (this.destroyed || !this.initialized || !edgeIds?.length) return;
            if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
            this.flowingEdgeIds = [...edgeIds];
            this.flowOffset = 0;
            const dashPattern = [10, 6];
            const initUpdates = this.flowingEdgeIds
                .filter(id => this.edges.has(id))
                .map(id => ({ id, style: { lineDash: dashPattern, lineDashOffset: 0 } }));
            if (initUpdates.length) {
                this.view.updateEdgeData(initUpdates);
                void this.view.draw();
            }
            let lastTick = performance.now();
            const step = now => {
                if (this.destroyed || !this.flowingEdgeIds.length) return;
                if (!this.drag.session && now - lastTick >= 55) {
                    lastTick = now;
                    this.flowOffset = (this.flowOffset - 2) % 16;
                    const updates = [];
                    for (const id of this.flowingEdgeIds) {
                        if (this.edges.has(id)) {
                            updates.push({ id, style: { lineDash: dashPattern, lineDashOffset: this.flowOffset } });
                        }
                    }
                    if (updates.length) {
                        this.view.updateEdgeData(updates);
                        void this.view.draw();
                    }
                }
                this.flowFrame = requestAnimationFrame(step);
            };
            this.flowFrame = requestAnimationFrame(step);
        }

        _stopEdgeFlow() {
            if (this.flowFrame) {
                cancelAnimationFrame(this.flowFrame);
                this.flowFrame = 0;
            }
            const prev = this.flowingEdgeIds || [];
            this.flowingEdgeIds = [];
            if (!this.destroyed && this.initialized && prev.length) {
                const resets = [];
                for (const id of prev) {
                    if (this.edges.has(id)) {
                        resets.push({ id, style: { lineDash: [], lineDashOffset: 0 } });
                    }
                }
                if (resets.length) {
                    this.view.updateEdgeData(resets);
                    void this.view.draw();
                }
            }
        }

        _initMinimap() {
            this.minimapWrap = document.createElement('div');
            this.minimapWrap.className = 'kg-minimap';
            const header = document.createElement('div');
            header.className = 'kg-minimap-head';
            const title = document.createElement('span');
            title.textContent = '缩略图';
            const toggle = document.createElement('button');
            toggle.type = 'button';
            toggle.className = 'kg-minimap-toggle';
            toggle.title = '收起/展开缩略图';
            toggle.textContent = '−';
            header.append(title, toggle);

            this.minimapCanvas = document.createElement('canvas');
            this.minimapCanvas.width = 164;
            this.minimapCanvas.height = 104;
            this.minimapCanvas.className = 'kg-minimap-canvas';
            this.minimapWrap.append(header, this.minimapCanvas);
            this.container.append(this.minimapWrap);

            toggle.addEventListener('click', event => {
                event.stopPropagation();
                this.minimapVisible = !this.minimapVisible;
                this.minimapCanvas.hidden = !this.minimapVisible;
                toggle.textContent = this.minimapVisible ? '−' : '+';
                this.minimapWrap.classList.toggle('collapsed', !this.minimapVisible);
                if (this.minimapVisible) this.renderMinimap();
            });

            this.minimapCanvas.addEventListener('click', event => {
                event.stopPropagation();
                if (!this.minimapBounds || !this.initialized) return;
                const rect = this.minimapCanvas.getBoundingClientRect();
                const mx = (event.clientX - rect.left) * (this.minimapCanvas.width / rect.width);
                const my = (event.clientY - rect.top) * (this.minimapCanvas.height / rect.height);
                const { minX, minY, scale, padX, padY } = this.minimapBounds;
                const gx = (mx - padX) / scale + minX;
                const gy = (my - padY) / scale + minY;
                const [vw, vh] = this.view.getSize();
                const [vx, vy] = this.view.getViewportByCanvas([gx, gy]);
                void this.view.translateBy([vw / 2 - vx, vh / 2 - vy], false).then(() => {
                    this.syncKatexLabels();
                    this.renderMinimap();
                });
            });
        }

        renderMinimap() {
            if (this.destroyed || !this.initialized || !this.minimapVisible || !this.minimapCanvas) return;
            const canvas = this.minimapCanvas;
            const ctx = canvas.getContext('2d');
            const w = canvas.width;
            const h = canvas.height;
            const palette = this.palette();
            ctx.clearRect(0, 0, w, h);
            ctx.fillStyle = palette.minimapBg;
            ctx.fillRect(0, 0, w, h);

            if (!this.nodeIds.size) return;
            let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
            const coords = new Map();
            for (const id of this.nodeIds) {
                const pos = this.view.getElementPosition(id);
                if (!pos) continue;
                coords.set(id, pos);
                if (pos[0] < minX) minX = pos[0];
                if (pos[1] < minY) minY = pos[1];
                if (pos[0] > maxX) maxX = pos[0];
                if (pos[1] > maxY) maxY = pos[1];
            }
            if (!coords.size) return;
            const margin = 45;
            minX -= margin; minY -= margin; maxX += margin; maxY += margin;
            const spanX = Math.max(1, maxX - minX);
            const spanY = Math.max(1, maxY - minY);
            const scale = Math.min((w - 14) / spanX, (h - 14) / spanY);
            const padX = (w - spanX * scale) / 2;
            const padY = (h - spanY * scale) / 2;
            this.minimapBounds = { minX, minY, scale, padX, padY };

            const toMini = ([gx, gy]) => [(gx - minX) * scale + padX, (gy - minY) * scale + padY];

            ctx.strokeStyle = palette.minimapEdge;
            ctx.lineWidth = 0.8;
            ctx.beginPath();
            for (const edge of this.edges.values()) {
                const p1 = coords.get(edge.from);
                const p2 = coords.get(edge.to);
                if (!p1 || !p2) continue;
                const [x1, y1] = toMini(p1);
                const [x2, y2] = toMini(p2);
                ctx.moveTo(x1, y1);
                ctx.lineTo(x2, y2);
            }
            ctx.stroke();

            for (const [id, pos] of coords) {
                const [mx, my] = toMini(pos);
                const cat = getNodeCategory(this.nodes.get(id));
                const c = palette.node[cat] || palette.node.factor;
                ctx.fillStyle = c.hubFill;
                ctx.beginPath();
                ctx.arc(mx, my, cat === 'value' ? 1.8 : 2.8, 0, Math.PI * 2);
                ctx.fill();
            }

            // Draw live viewport box
            try {
                const [vw, vh] = this.view.getSize();
                const tl = this.view.getCanvasByViewport([0, 0]);
                const br = this.view.getCanvasByViewport([vw, vh]);
                const [vx1, vy1] = toMini(tl);
                const [vx2, vy2] = toMini(br);
                ctx.fillStyle = palette.minimapViewport;
                ctx.strokeStyle = palette.minimapViewportStroke;
                ctx.lineWidth = 1.2;
                ctx.fillRect(vx1, vy1, vx2 - vx1, vy2 - vy1);
                ctx.strokeRect(vx1, vy1, vx2 - vx1, vy2 - vy1);
            } catch {
                // Ignore if viewport transform not ready
            }
        }

        _positionTooltip() {
            const el = this.tooltipEl;
            const cw = this.container.clientWidth || 600;
            const ch = this.container.clientHeight || 400;
            const tw = el.offsetWidth || 220;
            const th = el.offsetHeight || 72;
            let left = this.pointerPos.x + 14;
            let top = this.pointerPos.y + 14;
            if (left + tw > cw - 12) left = Math.max(10, this.pointerPos.x - tw - 14);
            if (top + th > ch - 12) top = Math.max(10, this.pointerPos.y - th - 14);
            el.style.left = `${left}px`;
            el.style.top = `${top}px`;
        }

        _showNodeTooltip(id) {
            const node = this.nodes.get(id);
            if (!node) return;
            const cat = getNodeCategory(node);
            const deg = this.degrees.get(id) || 0;
            const hiddenVals = this._hiddenValueCount(id);
            const totalVals = (this.collapsedValuesByNode.get(id) || []).length;
            this.tooltipEl.replaceChildren();
            const head = document.createElement('div');
            head.className = 'kg-tip-head';
            const badge = document.createElement('span');
            badge.className = `kg-tip-badge cat-${cat}`;
            badge.textContent = CATEGORY_NAMES[cat] || '实体';
            const title = document.createElement('strong');
            title.textContent = node.type === 'value' ? formatValue(node) : node.label;
            head.append(badge, title);
            const meta = document.createElement('div');
            meta.className = 'kg-tip-meta';
            const parts = [`关联边 ${deg} 条`];
            if (hiddenVals > 0) parts.push(`已折叠 ${hiddenVals} 项数值（双击展开）`);
            else if (totalVals > 0 && this.collapseValues) parts.push(`已展开 ${totalVals} 项数值（双击收起）`);
            meta.textContent = parts.join(' · ');
            this.tooltipEl.append(head, meta);
            this.tooltipEl.hidden = false;
            this._positionTooltip();
        }

        _showEdgeTooltip(edgeId) {
            const edge = this.edges.get(edgeId);
            if (!edge) return;
            const first = edge.relations[0];
            const category = first.kind || first.item.kinds[0] || 'table';
            const fromNode = this.nodes.get(edge.from);
            const toNode = this.nodes.get(edge.to);
            const preds = [...new Set(edge.relations.map(r => r.item.refined_predicate || r.item.predicate))];
            this.tooltipEl.replaceChildren();
            const head = document.createElement('div');
            head.className = 'kg-tip-head';
            const badge = document.createElement('span');
            badge.className = `kg-tip-badge edge-${category}`;
            badge.textContent = EDGE_KIND_NAMES[category] || '关系';
            const title = document.createElement('strong');
            title.textContent = preds.join(' / ');
            head.append(badge, title);
            const meta = document.createElement('div');
            meta.className = 'kg-tip-meta';
            meta.textContent = `${fromNode?.label || edge.from} → ${formatValue(toNode) || edge.to}`;
            this.tooltipEl.append(head, meta);
            this.tooltipEl.hidden = false;
            this._positionTooltip();
        }

        isDefault(item) {
            return item.predicate === '默认值' && this.nodes.get(item.to)?.type === 'value';
        }

        _valueHostOf(item) {
            const fromVal = this.nodes.get(item.from)?.type === 'value';
            const toVal = this.nodes.get(item.to)?.type === 'value';
            if (toVal && !fromVal) return item.from;
            if (fromVal && !toVal) return item.to;
            return null;
        }

        _hiddenValueCount(nodeId) {
            if (!this.overview || !this.collapseValues) return 0;
            const list = this.collapsedValuesByNode.get(nodeId);
            if (!list || !list.length || this.expandedValueNodes.has(nodeId)) return 0;
            return list.filter(e => this.focusedRelation?.id !== e.id).length;
        }

        _isEdgeVisibleByLegend(entry) {
            const kinds = entry.kind ? [entry.kind] : (entry.item.kinds || []);
            if (kinds.length && kinds.every(k => this.hiddenEdgeTypes.has(k))) return false;
            const fromCat = getNodeCategory(this.nodes.get(entry.item.from));
            const toCat = getNodeCategory(this.nodes.get(entry.item.to));
            if (this.hiddenNodeTypes.has(fromCat) || this.hiddenNodeTypes.has(toCat)) return false;
            if (this.hiddenNodeTypes.has('entity') && (fromCat !== 'value' || toCat !== 'value')) return false;
            return true;
        }

        async prepare(edges) {
            if (!edges.length) return;
            await this._computeLayoutPositions(edges, false);
        }

        async _computeLayoutPositions(edges, overwrite = false) {
            if (!edges.length) return;
            const grouped = connectedGroups(bundleRelations(edges));
            const arranged = await Promise.all(grouped.map(group => {
                if (this.layoutMode === 'dagre') return arrangeGroupLayered(group, this.styles, this.nodes);
                if (this.layoutMode === 'radial') return arrangeGroupRadial(group, this.styles);
                return arrangeGroupForce(group, this.styles);
            }));
            if (this.destroyed) return;
            arranged.sort((a, b) => b.width * b.height - a.width * a.height);
            const { placements, totalHeight } = packGroups(arranged, this.container);
            const baseRow = overwrite ? 0 : this.nextRow;
            if (overwrite) {
                this.positions.clear();
                this.upperCaptions.clear();
            }
            for (const { group, x, y } of placements) {
                const dx = x - group.left, dy = baseRow + y - group.top;
                for (const [id, node] of group.placements) {
                    if (!overwrite && this.positions.has(id)) continue;
                    this.positions.set(id, [node.x + dx, node.y + dy]);
                    if (node.captionAbove) this.upperCaptions.add(id);
                }
            }
            this.nextRow = baseRow + totalHeight + groupGap;
        }

        node(id) {
            const pos = this.positions.get(id) || [0, 0];
            const [x, y] = pos;
            const defaults = this.defaultEntries.get(id) || [];
            const valueTexts = defaults.map(({ item }) => formatValue(this.nodes.get(item.to)));
            const node = this.nodes.get(id);
            const hiddenVals = this._hiddenValueCount(id);
            const style = nodeStyle(node, valueTexts, this.degrees.get(id) || 0, hiddenVals, this.theme);
            const above = this.upperCaptions.has(id);
            return {
                id,
                type: node.type === 'value' ? 'diamond' : 'circle',
                states: [],
                style: {
                    ...style, x, y,
                    labelPlacement: above ? 'top' : 'bottom',
                    labelOffsetY: above ? -7 : 7,
                },
            };
        }

        edge({ id, from, to, labelLines, relations }, forceLabel = false) {
            const palette = this.palette();
            const first = relations[0];
            const category = first.kind || first.item.kinds[0] || 'table';
            const stroke = palette.edge[category] || palette.edge.table;
            const showLabel = forceLabel || this.showEdgeLabels || !this.overview;
            return {
                id, source: from, target: to, states: [],
                style: {
                    stroke,
                    lineWidth: 1.9,
                    endArrowFill: stroke,
                    labelFill: palette.edgeInk[category] || palette.labelFill,
                    labelBackgroundFill: palette.edgeLabelBg,
                    labelText: showLabel ? labelLines.join('\n') : '',
                    labelFontSize: 12,
                    labelLineHeight: 16,
                },
            };
        }

        add(entry) {
            return this.enqueue(async () => {
                if (this.destroyed) return;
                this.entries.push(entry);
                const { from, to } = entry.item;
                const previous = this.edges.get(arrowId(from, to));
                const [group] = bundleRelations([...(previous?.relations || []), entry]);
                const nodes = [...new Set([from, to])].filter(id => !this.nodeIds.has(id));
                nodes.forEach(id => this.nodeIds.add(id));
                this.edges.set(group.id, group);
                const edge = this.edge(group, true);
                if (!this.initialized) {
                    this.view.setData({ nodes: nodes.map(id => this.node(id)), edges: [edge] });
                    await this.view.render();
                    this.initialized = true;
                } else {
                    if (previous) this.view.updateEdgeData([edge]);
                    else this.view.addData({ nodes: nodes.map(id => this.node(id)), edges: [edge] });
                    await this.view.draw();
                }
                if (this.focusedRelation) await this.applyFocus();
                this.renderMinimap();
            });
        }

        show(entries) {
            return this.enqueue(async () => {
                if (this.destroyed) return;
                this.overview = true;
                this.entries = entries;
                if (this.focused || this.focusedRelation) this.showEvidence([]);
                this.focused = null;
                this.focusedRelation = null;
                this.hoveredNode = null;
                this.hoveredEdge = null;
                const visible = this._computeVisibleEntries();
                await this._computeLayoutPositions(visible, true);
                if (this.destroyed) return;
                await this.drawEntries(false);
                if (visible.length && !this.destroyed) await this.fit();
            });
        }

        enqueue(action) {
            this.queue = this.queue.catch(() => {}).then(action);
            return this.queue;
        }

        _computeVisibleEntries() {
            this.defaultEntries.clear();
            this.collapsedValuesByNode.clear();
            const legendFiltered = this.entries.filter(e => this._isEdgeVisibleByLegend(e));
            const skeletonCheck = [];
            for (const entry of legendFiltered) {
                const { item } = entry;
                if (this.overview && this.isDefault(item)) {
                    if (!this.defaultEntries.has(item.from)) this.defaultEntries.set(item.from, []);
                    this.defaultEntries.get(item.from).push(entry);
                    if (this.expanded.has(item.from) || this.focusedRelation?.id === entry.id) {
                        skeletonCheck.push(entry);
                    }
                    continue;
                }
                const hostId = this._valueHostOf(item);
                if (this.overview && hostId) {
                    if (!this.collapsedValuesByNode.has(hostId)) this.collapsedValuesByNode.set(hostId, []);
                    this.collapsedValuesByNode.get(hostId).push(entry);
                    if (!this.collapseValues || this.expandedValueNodes.has(hostId) || this.focusedRelation?.id === entry.id) {
                        skeletonCheck.push(entry);
                    }
                    continue;
                }
                skeletonCheck.push(entry);
            }
            // Safety fallback: if collapsing value leaves would leave 0 edges (e.g., pure value-only table), show all legend-filtered edges
            if (!skeletonCheck.length && legendFiltered.length && this.collapseValues) {
                return legendFiltered;
            }
            return skeletonCheck;
        }

        async drawEntries(preservePositions = true) {
            this.drag.stop();
            if (preservePositions && this.initialized) {
                for (const id of this.nodeIds) {
                    if (this.view.hasNode(id)) this.positions.set(id, this.view.getElementPosition(id));
                }
            }
            const visible = this._computeVisibleEntries();
            const missing = visible.filter(({ item }) => !this.positions.has(item.from) || !this.positions.has(item.to));
            if (missing.length) {
                // Place newly revealed value leaves neatly in an arc around their host node if host already has a position
                const stillMissing = [];
                const byHost = new Map();
                for (const entry of missing) {
                    const hostId = this._valueHostOf(entry.item);
                    const leafId = hostId === entry.item.from ? entry.item.to : entry.item.from;
                    if (hostId && this.positions.has(hostId) && !this.positions.has(leafId)) {
                        if (!byHost.has(hostId)) byHost.set(hostId, []);
                        byHost.get(hostId).push(leafId);
                    } else {
                        stillMissing.push(entry);
                    }
                }
                for (const [hostId, leaves] of byHost) {
                    const [hx, hy] = this.positions.get(hostId);
                    const uniqueLeaves = [...new Set(leaves)];
                    const r = 138;
                    const step = (2 * Math.PI) / Math.max(uniqueLeaves.length, 1);
                    uniqueLeaves.forEach((leafId, idx) => {
                        const angle = -Math.PI / 2 + idx * step;
                        this.positions.set(leafId, [hx + r * Math.cos(angle), hy + r * Math.sin(angle)]);
                    });
                }
                if (stillMissing.length) await this._computeLayoutPositions(stillMissing, false);
            }

            const grouped = bundleRelations(visible);
            this.edges = new Map(grouped.map(edge => [edge.id, edge]));
            this.nodeIds = new Set([
                ...visible.flatMap(({ item }) => [item.from, item.to]),
                ...this.defaultEntries.keys(),
            ]);
            // Ensure host nodes with collapsed value leaves stay visible even if all their other edges were filtered
            if (this.collapseValues && this.overview) {
                for (const hostId of this.collapsedValuesByNode.keys()) {
                    const cat = getNodeCategory(this.nodes.get(hostId));
                    if (!this.hiddenNodeTypes.has(cat) && !this.hiddenNodeTypes.has('entity') && this.positions.has(hostId)) {
                        this.nodeIds.add(hostId);
                    }
                }
            }

            this.view.setData({
                nodes: [...this.nodeIds].map(id => this.node(id)),
                edges: grouped.map(edge => this.edge(edge)),
            });
            if (!this.initialized) {
                await this.view.render();
                this.initialized = true;
            } else {
                await this.view.draw();
            }
            this.syncKatexLabels();
            this.renderMinimap();
            this._emitStats();
        }

        _emitStats() {
            if (typeof this.onStateChange !== 'function') return;
            let hiddenValues = 0;
            for (const hostId of this.collapsedValuesByNode.keys()) {
                hiddenValues += this._hiddenValueCount(hostId);
            }
            this.onStateChange({
                visibleNodes: this.nodeIds.size,
                totalNodes: this.nodes.size,
                visibleEdges: this.edges.size,
                totalEntries: this.entries.length,
                hiddenValueCount: hiddenValues,
                collapseValues: this.collapseValues,
                showEdgeLabels: this.showEdgeLabels,
                layoutMode: this.layoutMode,
                theme: this.theme,
            });
        }

        _scheduleHoverSpotlight() {
            const seq = ++this.hoverSeq;
            if (this.hoverFrame) cancelAnimationFrame(this.hoverFrame);
            this.hoverFrame = requestAnimationFrame(() => {
                this.hoverFrame = 0;
                if (this.destroyed || seq !== this.hoverSeq) return;
                void this.enqueue(() => this.applyHoverSpotlight(seq));
            });
        }

        async applyHoverSpotlight(seq = this.hoverSeq) {
            if (this.destroyed || !this.initialized || seq !== this.hoverSeq) return;
            if (this.focused || this.focusedRelation || this.activeFormulaTree || this.activePath) return;
            const hNode = this.hoveredNode;
            const hEdge = this.hoveredEdge;
            const hasHover = Boolean(hNode || hEdge);
            const activeNodes = new Set(hNode ? [hNode] : []);
            const states = {};
            const labels = [];
            for (const [key, edge] of this.edges) {
                const connected = (hEdge && key === hEdge) || (hNode && (edge.from === hNode || edge.to === hNode));
                if (connected) {
                    activeNodes.add(edge.from);
                    activeNodes.add(edge.to);
                }
                states[key] = hasHover ? [connected ? 'active' : 'inactive'] : [];
                const wantText = (connected || this.showEdgeLabels || !this.overview) ? edge.labelLines.join('\n') : '';
                if (this.view.getEdgeData(key)?.style?.labelText !== wantText) {
                    labels.push({ id: key, style: { labelText: wantText } });
                }
            }
            for (const nodeId of this.nodeIds) {
                states[nodeId] = hasHover ? [activeNodes.has(nodeId) ? 'active' : 'inactive'] : [];
                if (nodeId === hNode) states[nodeId].push('selected');
            }
            if (labels.length) {
                this.view.updateEdgeData(labels);
                await this.view.draw();
                if (this.destroyed || seq !== this.hoverSeq) return;
            }
            this.nodeStates.clear();
            for (const [nid, st] of Object.entries(states)) {
                if (this.nodeIds.has(nid)) this.nodeStates.set(nid, st);
            }
            await this.view.setElementState(states, false);
            this.syncKatexLabels();
        }

        async applyFocus() {
            if (this.destroyed || !this.initialized) return;
            const id = this.focused;
            const relation = this.focusedRelation?.item;
            const selectedArrow = relation ? arrowId(relation.from, relation.to) : null;
            const hasFocus = Boolean(id || relation);
            const activeNodes = new Set(id ? [id] : []);
            const states = {};
            const labels = [];
            for (const [key, edge] of this.edges) {
                const isSelected = key === selectedArrow;
                const connected = isSelected || (id && (edge.from === id || edge.to === id));
                if (connected) {
                    activeNodes.add(edge.from);
                    activeNodes.add(edge.to);
                }
                states[key] = hasFocus ? [connected ? 'active' : 'inactive'] : [];
                const showText = connected || this.showEdgeLabels || !this.overview;
                const labelText = !showText ? '' : (isSelected && !this.focusedRelation.wholeArrow
                    ? edgeLabelLines(relation.refined_predicate || relation.predicate) : edge.labelLines).join('\n');
                if (this.view.getEdgeData(key)?.style?.labelText !== labelText) {
                    labels.push({ id: key, style: { labelText } });
                }
            }
            for (const nodeId of this.nodeIds) {
                states[nodeId] = hasFocus ? [activeNodes.has(nodeId) ? 'active' : 'inactive'] : [];
                if (nodeId === id) states[nodeId].push('selected');
            }
            if (labels.length) {
                this.view.updateEdgeData(labels);
                await this.view.draw();
                if (this.destroyed) return;
            }
            this.nodeStates.clear();
            for (const [nid, st] of Object.entries(states)) {
                if (this.nodeIds.has(nid)) this.nodeStates.set(nid, st);
            }
            await this.view.setElementState(states, false);
            this.syncKatexLabels();
        }

        directlyRevealed(entry) {
            if (!this.overview || !entry) return false;
            if (this.isDefault(entry.item) && !this.expanded.has(entry.item.from)) return true;
            const hostId = this._valueHostOf(entry.item);
            if (this.collapseValues && hostId && !this.expandedValueNodes.has(hostId)) return true;
            return false;
        }

        async centerSelection(elements) {
            const bounds = elements.map(id => this.view.getElementRenderBounds(id));
            const [width, height] = this.view.getSize();
            const span = axis => Math.max(...bounds.map(({ max }) => max[axis])) -
                Math.min(...bounds.map(({ min }) => min[axis]));
            const limit = Math.min((width - 52) / Math.max(span(0), 1), (height - 52) / Math.max(span(1), 1));
            const zoom = this.view.getZoom();
            const targetZoom = Math.min(limit, Math.max(zoom, 1));
            if (targetZoom > 0 && Math.abs(zoom - targetZoom) > .02) await this.view.zoomTo(targetZoom, false);
            if (!this.destroyed) await this.view.focusElement(elements, false);
            this.renderMinimap();
        }

        focusRelation(item, wholeArrow = false) {
            return this.enqueue(async () => {
                if (this.destroyed) return false;
                const entry = this.entries.find(({ item: candidate }) =>
                    candidate.from === item.from && candidate.to === item.to && candidate.predicate === item.predicate);
                if (!entry) return false;
                const previous = this.focusedRelation;
                const selection = { ...entry, wholeArrow };
                this.focusedRelation = selection;
                this.focused = null;
                this.drag.stop();
                if (previous?.id !== entry.id && (this.directlyRevealed(previous) || this.directlyRevealed(entry))) {
                    await this.drawEntries();
                }
                if (this.destroyed) return false;
                await this.applyFocus();
                if (this.destroyed) return false;
                const id = arrowId(item.from, item.to);
                if (this.edges.has(id)) await this.centerSelection([item.from, item.to, id]);
                if (wholeArrow && !this.destroyed && this.edges.has(id)) {
                    const edge = this.edges.get(id);
                    this.showEvidence(edge.relations.map(relation => relation.item), {
                        title: `${this.nodes.get(edge.from).label} → ${formatValue(this.nodes.get(edge.to))}`,
                        clearFocus: () => this.focus(null),
                    });
                }
                return !this.destroyed;
            });
        }

        focus(id) {
            return this.enqueue(async () => {
                if (this.destroyed || (id && !this.nodeIds.has(id))) return;
                const hideDefault = this.directlyRevealed(this.focusedRelation);
                const related = this.entries.filter(({ item }) => item.from === id || item.to === id);
                this.focusedRelation = null;
                this.focused = id;
                if (hideDefault) await this.drawEntries();
                if (this.destroyed) return;
                await this.applyFocus();
                if (this.destroyed) return;
                if (!id) {
                    this.showEvidence(related.map(entry => entry.item));
                    return;
                }
                await this.centerSelection([id]);
                if (this.destroyed) return;
                const defaults = this.defaultEntries.get(id) || [];
                const collapsedVals = this.collapsedValuesByNode.get(id) || [];
                this.showEvidence(related.map(entry => entry.item), {
                    title: formatValue(this.nodes.get(id)),
                    clearFocus: () => this.focus(null),
                    expanded: collapsedVals.length ? this.expandedValueNodes.has(id) : this.expanded.has(id),
                    toggleDefaults: collapsedVals.length
                        ? () => this.toggleNodeValues(id)
                        : (defaults.length ? () => this.toggleDefaults(id) : null),
                });
            }).catch(error => {
                if (!this.destroyed) console.error('G6 focus failed', error);
            });
        }

        toggleDefaults(id) {
            return this.enqueue(async () => {
                if (this.destroyed || this.focused !== id || !this.defaultEntries.has(id)) return;
                if (!this.expanded.delete(id)) this.expanded.add(id);
                await this.drawEntries();
                if (!this.destroyed) this.focus(id);
            });
        }

        toggleNodeValues(id) {
            return this.enqueue(async () => {
                if (this.destroyed || !this.collapsedValuesByNode.has(id)) return;
                if (!this.expandedValueNodes.delete(id)) this.expandedValueNodes.add(id);
                await this.drawEntries(true);
                if (!this.destroyed && this.focused === id) await this.applyFocus();
            });
        }

        setCollapseValues(collapse) {
            return this.enqueue(async () => {
                if (this.destroyed) return;
                this.collapseValues = Boolean(collapse);
                this.expandedValueNodes.clear();
                const visible = this._computeVisibleEntries();
                await this._computeLayoutPositions(visible, true);
                if (this.destroyed) return;
                await this.drawEntries(false);
                if (!this.destroyed) {
                    if (this.focused || this.focusedRelation) await this.applyFocus();
                    await this.fit();
                }
            });
        }

        setShowEdgeLabels(show) {
            return this.enqueue(async () => {
                if (this.destroyed || !this.initialized) return;
                this.showEdgeLabels = Boolean(show);
                if (this.focused || this.focusedRelation) {
                    await this.applyFocus();
                } else {
                    const updates = [...this.edges.entries()].map(([id, edge]) => ({
                        id,
                        style: { labelText: this.showEdgeLabels ? edge.labelLines.join('\n') : '' },
                    }));
                    if (updates.length) {
                        this.view.updateEdgeData(updates);
                        await this.view.draw();
                    }
                }
                this._emitStats();
            });
        }

        setLayout(mode) {
            return this.enqueue(async () => {
                if (this.destroyed) return;
                const prevTreeId = this.activeFormulaTree;
                const prevTreeMeta = this.activeFormulaMeta;
                this._stopEdgeFlow();
                this.layoutMode = mode || 'force';
                const visible = this._computeVisibleEntries();
                await this._computeLayoutPositions(visible, true);
                if (this.destroyed) return;
                await this.drawEntries(false);
                if (!this.destroyed) {
                    if (prevTreeId) {
                        await this._applyFormulaTreeHighlight(prevTreeId, prevTreeMeta, true);
                    } else {
                        if (this.focused || this.focusedRelation) await this.applyFocus();
                        await this.fit();
                    }
                }
            });
        }

        setTheme(theme) {
            return this.enqueue(async () => {
                if (this.destroyed) return;
                this.theme = theme === 'dark' ? 'dark' : 'light';
                const palette = this.palette();
                this.view.setNode({
                    style: { labelFill: palette.labelFill },
                    state: this._nodeStates(palette),
                });
                this.view.setEdge({
                    style: { labelBackgroundFill: palette.edgeLabelBg },
                    state: this._edgeStates(palette),
                });
                if (this.initialized) {
                    const prevTreeId = this.activeFormulaTree;
                    const prevTreeMeta = this.activeFormulaMeta;
                    this._stopEdgeFlow();
                    await this.drawEntries(true);
                    if (this.destroyed) return;
                    if (prevTreeId) {
                        await this._applyFormulaTreeHighlight(prevTreeId, prevTreeMeta, false);
                    } else if (this.focused || this.focusedRelation) {
                        await this.applyFocus();
                    }
                }
            });
        }

        setVisibilityFilter({ hiddenNodeTypes, hiddenEdgeTypes } = {}) {
            return this.enqueue(async () => {
                if (this.destroyed) return;
                const prevTreeId = this.activeFormulaTree;
                const prevTreeMeta = this.activeFormulaMeta;
                this._stopEdgeFlow();
                if (hiddenNodeTypes) this.hiddenNodeTypes = new Set(hiddenNodeTypes);
                if (hiddenEdgeTypes) this.hiddenEdgeTypes = new Set(hiddenEdgeTypes);
                const visible = this._computeVisibleEntries();
                await this._computeLayoutPositions(visible, true);
                if (this.destroyed) return;
                await this.drawEntries(false);
                if (visible.length && !this.destroyed) {
                    if (prevTreeId) {
                        await this._applyFormulaTreeHighlight(prevTreeId, prevTreeMeta, true);
                    } else {
                        await this.fit();
                    }
                }
            });
        }

        syncCanvasSize() {
            const { clientWidth: width, clientHeight: height } = this.container;
            if (!width || !height) return false;
            const [currentWidth, currentHeight] = this.view.getSize();
            if (width === currentWidth && height === currentHeight) return false;
            this.view.resize(width, height);
            return true;
        }

        async resizeToContainer() {
            if (this.destroyed || !this.syncCanvasSize() || !this.nodeIds.size) return;
            const relation = this.focusedRelation?.item;
            if (relation) await this.centerSelection([relation.from, relation.to, arrowId(relation.from, relation.to)]);
            else if (this.focused) await this.centerSelection([this.focused]);
            else await this.fit();
        }

        async fit() {
            if (!this.destroyed && this.initialized && this.nodeIds.size) {
                this.syncCanvasSize();
                await this.view.fitView({ when: 'always', direction: 'both' }, false);
                if (!this.destroyed && this.view.getZoom() > 1.15) await this.view.zoomTo(1.15, false);
                if (!this.destroyed) {
                    const zoom = this.view.getZoom();
                    const edgeSize = Math.min(22, Math.max(12, Math.ceil(9.5 / zoom)));
                    const nodeSize = Math.min(maximumNodeFont, Math.max(12, Math.ceil(10.5 / zoom)));
                    this.view.updateNodeData([...this.nodeIds].map(id => ({
                        id, style: { labelFontSize: nodeSize, labelLineHeight: nodeSize + 4 },
                    })));
                    this.view.updateEdgeData([...this.edges.keys()].map(id => ({
                        id, style: {
                            labelFontSize: edgeSize, labelLineHeight: edgeSize + 3,
                            lineWidth: Math.min(3.0, Math.max(1.7, 1.1 / zoom)),
                        },
                    })));
                    await this.view.draw();
                    this.syncKatexLabels();
                    this.renderMinimap();
                }
            }
        }

        syncKatexLabels() {
            if (this.destroyed || !this.initialized || !window.katex || !this.katexLayer) return;
            const zoom = this.view.getZoom();
            const fontSize = Math.max(11, Math.min(18, Math.round(13.5 * Math.sqrt(Math.max(0.45, zoom)))));
            const activeIds = new Set();
            for (const id of this.nodeIds) {
                const node = this.nodes.get(id);
                if (!node || node.type === 'value' || !isFormulaSymbol(node.label)) continue;
                activeIds.add(id);
                let el = this.katexNodes.get(id);
                if (!el) {
                    el = document.createElement('div');
                    el.className = 'kg-katex-label';
                    try {
                        window.katex.render(symbolToLatex(node.label), el, { throwOnError: false, displayMode: false });
                    } catch {
                        el.textContent = node.label;
                    }
                    this.katexLayer.append(el);
                    this.katexNodes.set(id, el);
                }
                const pos = this.view.getElementPosition(id);
                if (!pos) continue;
                const [vx, vy] = this.view.getViewportByCanvas([pos[0], pos[1]]);
                const radius = (this.styles.get(id)?.size || 28) * zoom / 2;
                const above = this.upperCaptions.has(id);
                el.style.left = `${vx}px`;
                el.style.top = `${above ? vy - radius - 6 : vy + radius + 6}px`;
                el.style.transform = above ? 'translate(-50%, -100%)' : 'translate(-50%, 0)';
                el.style.fontSize = `${fontSize}px`;
                const st = this.nodeStates.get(id) || [];
                el.dataset.state = st.includes('inactive')
                    ? 'inactive'
                    : st.includes('formula-active')
                        ? 'formula-active'
                        : st.includes('selected') ? 'selected' : '';
            }
            for (const [id, el] of this.katexNodes) {
                if (!activeIds.has(id)) {
                    el.remove();
                    this.katexNodes.delete(id);
                }
            }
        }

        async frameHighlightedWithContext(elements) {
            if (this.destroyed || !this.initialized || !elements?.length) return;
            const allIds = [...this.nodeIds];
            if (!allIds.length) return;
            const allBounds = allIds.map(id => this.view.getElementRenderBounds(id)).filter(Boolean);
            const selBounds = elements.map(id => this.view.getElementRenderBounds(id)).filter(Boolean);
            if (!selBounds.length) return;
            const [width, height] = this.view.getSize();
            const spanOf = (list, axis) => Math.max(...list.map(({ max }) => max[axis])) -
                Math.min(...list.map(({ min }) => min[axis]));
            const allW = Math.max(spanOf(allBounds, 0), 1);
            const allH = Math.max(spanOf(allBounds, 1), 1);
            const allZoom = Math.min((width - 96) / allW, (height - 124) / allH, 1.15);

            if (allIds.length <= 36 || allZoom >= 0.48) {
                const targetZoom = Math.max(0.28, allZoom);
                if (Math.abs(this.view.getZoom() - targetZoom) > 0.02) {
                    await this.view.zoomTo(targetZoom, false);
                }
                if (!this.destroyed) await this.view.focusElement(allIds, false);
                this.renderMinimap();
                return;
            }

            const selW = Math.max(spanOf(selBounds, 0), 1);
            const selH = Math.max(spanOf(selBounds, 1), 1);
            const selLimit = Math.min((width - 140) / selW, (height - 160) / selH);
            const targetZoom = Math.max(0.35, Math.min(selLimit * 0.78, 1.0));
            if (Math.abs(this.view.getZoom() - targetZoom) > 0.02) {
                await this.view.zoomTo(targetZoom, false);
            }
            if (!this.destroyed) await this.view.focusElement(elements, false);
            this.renderMinimap();
        }

        async _applyFormulaTreeHighlight(formulaTreeId, meta = null, reframe = true) {
            if (this.destroyed || !this.initialized) return false;
            if (!formulaTreeId) {
                this._clearFormulaTreeState();
                await this.applyFocus();
                return true;
            }
            const treeNodes = new Set();
            const treeEdges = new Set();
            let relationCount = 0;
            for (const [edgeId, edge] of this.edges) {
                const matched = edge.relations.filter(({ item }) =>
                    (item.evidence || []).some(ev => ev.formula_tree_id === formulaTreeId));
                if (matched.length) {
                    treeEdges.add(edgeId);
                    treeNodes.add(edge.from);
                    treeNodes.add(edge.to);
                    relationCount += matched.length;
                }
            }
            if (!treeNodes.size) return false;
            this.activeFormulaTree = formulaTreeId;
            this.activeFormulaMeta = meta || this.activeFormulaMeta || null;
            this.focused = null;
            this.focusedRelation = null;
            this.activePath = null;

            const states = {};
            const labels = [];
            this.nodeStates.clear();
            for (const [edgeId, edge] of this.edges) {
                const hit = treeEdges.has(edgeId);
                states[edgeId] = [hit ? 'formula-active' : 'inactive'];
                const wantText = (hit || this.showEdgeLabels) ? edge.labelLines.join('\n') : '';
                if (this.view.getEdgeData(edgeId)?.style?.labelText !== wantText) {
                    labels.push({ id: edgeId, style: { labelText: wantText } });
                }
            }
            for (const nodeId of this.nodeIds) {
                const st = treeNodes.has(nodeId) ? ['formula-active'] : ['inactive'];
                states[nodeId] = st;
                this.nodeStates.set(nodeId, st);
            }
            if (labels.length) {
                this.view.updateEdgeData(labels);
                await this.view.draw();
                if (this.destroyed) return false;
            }
            await this.view.setElementState(states, false);
            if (reframe) {
                await this.frameHighlightedWithContext([...treeNodes]);
            }
            this._startEdgeFlow([...treeEdges]);
            this.syncKatexLabels();
            if (typeof this.onHighlightChange === 'function') {
                this.onHighlightChange({
                    type: 'formula',
                    id: formulaTreeId,
                    label: this.activeFormulaMeta?.label || formulaTreeId,
                    nodeCount: treeNodes.size,
                    edgeCount: relationCount || treeEdges.size,
                });
            }
            return true;
        }

        highlightFormulaTree(formulaTreeId, meta = null) {
            return this.enqueue(async () => this._applyFormulaTreeHighlight(formulaTreeId, meta, true));
        }

        clearFormulaHighlight() {
            return this.enqueue(async () => {
                if (this.destroyed || !this.initialized) return;
                this._clearFormulaTreeState();
                await this.applyFocus();
            });
        }

        setNodePickHandler(handler) {
            this.onNodePick = typeof handler === 'function' ? handler : null;
        }

        highlightPath(pathNodeIds, pathPairs = []) {
            return this.enqueue(async () => {
                if (this.destroyed || !this.initialized) return false;
                const wantedNodes = new Set(pathNodeIds || []);
                if (!wantedNodes.size) {
                    this.activePath = null;
                    await this.applyFocus();
                    return false;
                }
                // Expand any collapsed value hosts needed to reveal all nodes along the path
                let needRedraw = false;
                if (this.collapseValues) {
                    for (const [hostId, entries] of this.collapsedValuesByNode.entries()) {
                        const hitsHost = wantedNodes.has(hostId) || entries.some(({ item }) => wantedNodes.has(item.from) || wantedNodes.has(item.to));
                        if (hitsHost && !this.expandedValueNodes.has(hostId)) {
                            this.expandedValueNodes.add(hostId);
                            needRedraw = true;
                        }
                    }
                }
                for (const nid of wantedNodes) {
                    if (this.defaultEntries.has(nid) && !this.expanded.has(nid)) {
                        this.expanded.add(nid);
                        needRedraw = true;
                    }
                }
                if (needRedraw) {
                    await this.drawEntries(true);
                    if (this.destroyed) return false;
                }
                const pathEdges = new Set();
                for (const [u, v] of pathPairs) {
                    const fwd = arrowId(u, v);
                    const rev = arrowId(v, u);
                    if (this.edges.has(fwd)) pathEdges.add(fwd);
                    if (this.edges.has(rev)) pathEdges.add(rev);
                }
                this.focused = null;
                this.focusedRelation = null;
                this._clearFormulaTreeState();
                this.activePath = { nodes: wantedNodes, edges: pathEdges };

                const states = {};
                const labels = [];
                this.nodeStates.clear();
                for (const [edgeId, edge] of this.edges) {
                    const hit = pathEdges.has(edgeId);
                    states[edgeId] = [hit ? 'active' : 'inactive'];
                    const wantText = (hit || this.showEdgeLabels) ? edge.labelLines.join('\n') : '';
                    if (this.view.getEdgeData(edgeId)?.style?.labelText !== wantText) {
                        labels.push({ id: edgeId, style: { labelText: wantText } });
                    }
                }
                const visiblePathNodes = [];
                for (const nodeId of this.nodeIds) {
                    const hit = wantedNodes.has(nodeId);
                    const st = hit ? ['active', 'selected'] : ['inactive'];
                    states[nodeId] = st;
                    this.nodeStates.set(nodeId, st);
                    if (hit) visiblePathNodes.push(nodeId);
                }
                if (labels.length) {
                    this.view.updateEdgeData(labels);
                    await this.view.draw();
                    if (this.destroyed) return false;
                }
                await this.view.setElementState(states, false);
                if (visiblePathNodes.length) {
                    await this.centerSelection([...visiblePathNodes, ...pathEdges]);
                }
                this.syncKatexLabels();
                this.renderMinimap();
                return visiblePathNodes.length > 0;
            });
        }

        clearPathHighlight() {
            return this.enqueue(async () => {
                if (this.destroyed || !this.initialized) return;
                this.activePath = null;
                await this.applyFocus();
            });
        }

        zoomBy(factor) {
            return this.enqueue(async () => {
                if (this.destroyed || !this.initialized) return;
                const current = this.view.getZoom();
                const next = Math.max(0.25, Math.min(3.0, current * factor));
                await this.view.zoomTo(next, false);
                this.syncKatexLabels();
                this.renderMinimap();
            });
        }

        async exportPng(filename = '电碳知识图谱.png') {
            if (this.destroyed || !this.initialized) return;
            const canvas = this.container.querySelector('canvas');
            if (!canvas) return;
            const out = document.createElement('canvas');
            out.width = canvas.width;
            out.height = canvas.height;
            const ctx = out.getContext('2d');
            ctx.fillStyle = this.palette().bg;
            ctx.fillRect(0, 0, out.width, out.height);
            ctx.drawImage(canvas, 0, 0);
            const link = document.createElement('a');
            link.href = out.toDataURL('image/png');
            link.download = filename;
            link.click();
        }

        destroy() {
            this.destroyed = true;
            this._stopEdgeFlow();
            if (this.hoverFrame) cancelAnimationFrame(this.hoverFrame);
            this.container.removeEventListener('pointermove', this._onPointerMove);
            this.container.removeEventListener('pointerleave', this._onPointerLeaveContainer);
            this.katexLayer?.remove();
            this.katexNodes?.clear();
            this.tooltipEl?.remove();
            this.minimapWrap?.remove();
            this.resizeObserver.disconnect();
            this.drag.stop();
            this.view.destroy();
        }
    }

    window.KgG6Canvas = KgG6Canvas;
})();
