(() => {
    const get = id => document.getElementById(id);
    const kindNames = { text: '普通型', table: '表格型', formula: '公式型' };
    const formulaCategories = ['','单边计算等式','单关系边界约束','双表达式约束','多关系链式约束','花括号组合公式'];
    const params = new URLSearchParams(window.location.search);
    const type = params.get('type');
    const initialDatasetId = params.get('dataset') || '';
    const kind = Object.hasOwn(kindNames, type) ? type : 'all';
    const stageNames = {
        pdf: '转换并读取 PDF', text: '抽取普通实体关系', table: '抽取表格型关系',
        formula: '抽取公式型关系', graph: kind === 'all' ? '合并图谱' : '生成图谱',
    };
    const isCompleteGraphMode = kind === 'all';
    const usesNeo4jDataset = kind === 'table' || kind === 'formula';
    const relationStages = isCompleteGraphMode ? ['table', 'formula'] : [kind];
    const processingStages = ['pdf', ...relationStages];
    const relationNames = { text: '普通实体关系', table: '表格型关系', formula: '公式型关系' };
    const methods = {
        table: {
            patent: '《一种基于实体增强的表格型电碳文档关系抽取方法》',
            evidence: '本次表格列分析',
            steps: [
                ['提取列特征', '读取表头、单位与列值，识别主体、指标和限定列。'],
                ['用实体类型增强列对', '将列的实体类型与列特征结合，判断主体列与其他列之间的关系。'],
                ['联结表格与正文', '专利用异构文档图融合两类信息。这里将表格主体与正文中的同名或简称提及关联，供查看依据。'],
            ],
        },
        formula: {
            patent: '《一种电力碳排放计算公式中的实体关系抽取方法》',
            evidence: '本次公式树与变量释义',
            steps: [
                ['构建公式树', '将等式、不等式拆为运算符与变量组成的树。'],
                ['匹配变量释义', '专利用种子句式和远程监督抽取释义。这里优先匹配本页和邻近页的释义句。'],
                ['沿运算路径抽取关系', '根据运算符的层级与约束，推导计算依赖、满足条件时的正负相关和约束。'],
            ],
        },
    };
    const method = methods[kind];
    const canvasLimit = 350;
    const playbackStageLimit = 120;
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const apiBase = window.APP_CONFIG?.coreApiBaseUrl || `${window.location.origin}/api`;
    const token = localStorage.getItem('token');
    const idleStatus = get('build-status').textContent;
    let file = null;
    let neo4jDatasets = [];
    let selectedNeo4jDataset = null;
    let completeGraphs = [];
    let selectedCompleteGraph = null;
    let controller = null;
    let graph = null;
    let network = null;
    let pdfUrl = null;
    let searchTimer = null;
    let graphFilterText = '';
    let playback = null;
    let relationSelection = null;
    let progressTimer;
    let graphTheme = localStorage.getItem('kg_graph_theme') === 'dark' ? 'dark' : 'light';
    let graphLayout = 'force';
    let collapseValues = isCompleteGraphMode;
    let showEdgeLabels = false;
    let isolatedFormulaTreeKey = null;
    let pathFinderOpen = false;
    let pathPickMode = false;
    let pathPickNext = 'source';
    let activePaths = [];
    let activePathIdx = 0;
    const hiddenNodeTypes = new Set();
    const hiddenEdgeTypes = new Set();

    function applyGraphThemeUI() {
        const panel = document.querySelector('.graph-panel');
        if (panel) panel.classList.toggle('dark-theme', graphTheme === 'dark');
        const btn = get('toggle-graph-theme');
        if (btn) {
            btn.setAttribute('aria-pressed', String(graphTheme === 'dark'));
            btn.textContent = graphTheme === 'dark' ? '浅色画布' : '深色大屏';
        }
    }

    function syncGraphCanvasStats(stats) {
        if (!stats) return;
        const valBtn = get('toggle-values');
        if (valBtn) {
            const expanded = !stats.collapseValues;
            valBtn.setAttribute('aria-pressed', String(expanded));
            valBtn.textContent = expanded
                ? '收起数值'
                : (stats.hiddenValueCount > 0 ? `展开数值 (+${stats.hiddenValueCount})` : '展开数值');
        }
        const labelBtn = get('toggle-edge-labels');
        if (labelBtn) {
            labelBtn.setAttribute('aria-pressed', String(Boolean(stats.showEdgeLabels)));
        }
        const note = get('graph-note');
        if (note && stats.visibleNodes) {
            const extra = stats.hiddenValueCount > 0
                ? `（已折叠 ${stats.hiddenValueCount} 项数值，双击实体可单独展开）`
                : '';
            note.textContent = `当前画布 ${stats.visibleNodes} 节点 · ${stats.visibleEdges} 关系${extra}`;
        }
    }

    function updateGraphHighlightBanner(info) {
        const banner = get('graph-highlight-banner');
        const text = get('graph-highlight-text');
        if (!banner || !text) return;
        if (!info) {
            banner.hidden = true;
            text.textContent = '';
            return;
        }
        const counts = (info.nodeCount || info.edgeCount)
            ? `（${info.nodeCount || 0} 节点 · ${info.edgeCount || 0} 关系）`
            : '';
        text.textContent = `正在高亮公式树：${info.label || info.id}${counts}`;
        banner.hidden = false;
    }

    function graphCanvasOptions() {
        return {
            theme: graphTheme,
            layout: graphLayout,
            collapseValues,
            showEdgeLabels,
            hiddenNodeTypes: [...hiddenNodeTypes],
            hiddenEdgeTypes: [...hiddenEdgeTypes],
            onStateChange: syncGraphCanvasStats,
            onHighlightChange: updateGraphHighlightBanner,
        };
    }

    get('graph-highlight-exit')?.addEventListener('click', () => {
        if (network?.clearFormulaHighlight) void network.clearFormulaHighlight();
        else updateGraphHighlightBanner(null);
    });
    get('graph-highlight-fit')?.addEventListener('click', () => {
        if (network?.fit) void network.fit();
    });
    document.addEventListener('keydown', event => {
        if (event.key !== 'Escape') return;
        if (document.body.classList.contains('patent-modal-open')) return;
        const banner = get('graph-highlight-banner');
        if (banner && !banner.hidden && network?.clearFormulaHighlight) {
            void network.clearFormulaHighlight();
        }
    });

    applyGraphThemeUI();

    if (!token) {
        window.location.replace('index.html');
        return;
    }

    const pageTitles = { text: '实体抽取', table: '表格型关系抽取', formula: '公式型关系抽取' };
    if (kind !== 'all') {
        document.title = get('builder-heading').textContent = pageTitles[kind] || `电碳知识图谱构建-${kindNames[kind]}`;
        get('graph-heading').textContent = (kind === 'table' || kind === 'formula')
            ? `${kindNames[kind]}电碳知识抽取`
            : `${kindNames[kind]}电碳知识图谱`;
        get('graph-stage-label').textContent = stageNames.graph;
        get('graph-filter-field').hidden = true;
        const patentReferences = document.querySelector('.patent-references');
        patentReferences.hidden = !method;
        if (method) {
            const title = document.createElement('li');
            title.className = 'patent-reference-title';
            title.textContent = method.patent;
            patentReferences.querySelector('ul').replaceChildren(title);
            window.PatentViewer?.enhance(patentReferences);
        }
        for (const stage of Object.keys(kindNames)) {
            const shown = stage === kind;
            get(`${stage}-card`).hidden = !shown;
            get(`${stage}-card`).open = shown;
            document.querySelector(`[data-stage="${stage}"]`).hidden = !shown;
            document.querySelector(`.legend .${stage}`).hidden = !shown;
        }
        for (const [index, stage] of [...processingStages, 'graph'].entries()) {
            const step = document.querySelector(`[data-stage="${stage}"]`);
            step.dataset.index = index;
            step.querySelector('.step-dot').textContent = index;
        }
    }
    if (method) get('method-evidence-heading').textContent = method.evidence;
    if (kind === 'formula') {
        const modeSelect = get('extraction-mode');
        modeSelect.closest('.extraction-mode').hidden = false;
        const hybridOption = modeSelect.querySelector('option[value="hybrid"]');
        if (hybridOption) hybridOption.textContent = '模型辅助（默认 + 视觉兜底）';
        modeSelect.add(new Option('模型辅助（强制 Qwen2.5-VL 视觉识别）', 'hybrid-vision'));
        modeSelect.add(new Option('纯规则（不运行模型）', 'rules'));
    } else if (kind === 'table') {
        const modeSelect = get('extraction-mode');
        modeSelect.closest('.extraction-mode').hidden = false;
        const hybridOption = modeSelect.querySelector('option[value="hybrid"]');
        if (hybridOption) hybridOption.textContent = '本地列对模型辅助（默认 + 视觉兜底）';
        modeSelect.add(new Option('模型辅助（强制 Qwen2.5-VL 视觉识别表格）', 'hybrid-vision'));
        modeSelect.add(new Option('纯规则（不运行模型）', 'rules'));
    }
    if (usesNeo4jDataset) {
        get('document-heading').textContent = '输入 统一草稿库 数据集';
        get('neo4j-dataset-picker').hidden = false;
        get('build-button').textContent = kind === 'formula' ? '抽取公式关系并写入 统一草稿库' : '抽取关系并写入 统一草稿库';
        setStatus(`请选择左侧 统一草稿库 实体数据集，然后点击「${get('build-button').textContent}」。`);
    }
    if (isCompleteGraphMode) {
        get('document-heading').textContent = '统一草稿库 图谱草稿';
        get('neo4j-dataset-picker').hidden = false;
        get('neo4j-dataset-picker').querySelector('label').textContent = '选择 统一草稿库 图谱草稿（关系草稿）';
        get('drop-area').hidden = true;
        get('build-button').textContent = '构建/刷新综合图谱';
        get('text-card').hidden = true;
        document.querySelector('.pipeline').hidden = true;
        get('complete-kpi-bar').hidden = false;
        document.querySelector('.workspace').classList.add('complete-mode');
        document.querySelector('.legend .text').hidden = true;
        get('graph-filter').querySelector('option[value="text"]')?.remove();
        
        const nodeLegend = get('node-legend');
        if (nodeLegend) {
            nodeLegend.innerHTML =
                '<li class="factor" data-node-filter="factor" role="button" tabindex="0" aria-pressed="true" title="点击显隐电碳因子">电碳因子</li>' +
                '<li class="variable" data-node-filter="variable" role="button" tabindex="0" aria-pressed="true" title="点击显隐公式变量">变量实体</li>' +
                '<li class="table-node" data-node-filter="table-node" role="button" tabindex="0" aria-pressed="true" title="点击显隐表格客体">表格客体</li>' +
                '<li class="value" data-node-filter="value" role="button" tabindex="0" aria-pressed="true" title="点击显隐数值节点">数值</li>';
        }
        setStatus('正在从统一草稿库读取已保存关系的图谱草稿…');
        const examples = document.querySelector('.relation-examples');
        if (examples) examples.hidden = true;
        const relationSlot = document.createElement('div');
        relationSlot.className = 'complete-relations-slot';
        relationSlot.append(get('evidence'), get('text-card'), get('table-card'), get('formula-card'));
        document.querySelector('.document-panel').append(relationSlot);
        const extractionPanel = document.querySelector('.extraction-panel');
        if (extractionPanel) extractionPanel.hidden = true;
    }
    const showPatentOverview = false;
    if (method && showPatentOverview) {
        get('patent-title').textContent = method.patent;
        for (const [title, description] of method.steps) {
            const step = document.createElement('li');
            const heading = document.createElement('h3');
            const body = document.createElement('p');
            heading.textContent = title;
            body.textContent = description;
            step.append(heading, body);
            get('patent-steps').append(step);
        }
        get('patent-method').hidden = false;
    }

    function setStatus(message, error = false) {
        get('build-status').textContent = message;
        get('build-status').classList.toggle('error', error);
    }

    function setDocumentProgress(label, { completed, total, unit, finished = false, failed = false } = {}) {
        clearInterval(progressTimer);
        const bar = get('document-progress-bar');
        const detail = get('document-progress-detail');
        const countable = Number.isInteger(total) && total > 0 && Number.isInteger(completed);
        bar.classList.toggle('complete', finished);
        bar.hidden = failed;
        get('document-progress-label').textContent = label;
        bar.setAttribute('aria-label', label);
        const counts = countable ? `${completed} / ${total} ${unit}` : '';
        detail.textContent = counts;
        if (countable) {
            bar.max = total;
            bar.value = completed;
            bar.setAttribute('aria-valuetext', counts);
        } else {
            bar.removeAttribute('aria-valuetext');
            bar.max = 1;
            if (finished) bar.value = 1;
            else bar.removeAttribute('value');
        }
        if (!finished && !failed && (!countable || completed < total)) {
            const startedAt = performance.now();
            progressTimer = setInterval(() => {
                const seconds = Math.floor((performance.now() - startedAt) / 1000);
                if (!countable || seconds >= 5) {
                    detail.textContent = counts ? `${counts} · 已等待 ${seconds} 秒` : `已用 ${seconds} 秒`;
                }
            }, 1000);
        }
        get('document-progress').hidden = false;
    }

    function resetResults() {
        clearInterval(progressTimer);
        get('extraction-mode-result').hidden = true;
        graph = null;
        get('method-evidence').hidden = true;
        get('view-method-evidence').hidden = true;
        get('method-evidence-content').replaceChildren();
        get('method-evidence-select').replaceChildren();
        get('playback-controls').hidden = true;
        if (network) {
            network.destroy();
            network = null;
        }
        if (pdfUrl) {
            URL.revokeObjectURL(pdfUrl);
            pdfUrl = null;
        }
        clearTimeout(searchTimer);
        searchTimer = null;
        graphFilterText = '';
        isolatedFormulaTreeKey = null;
        relationSelection = null;
        resetPathExplorerUI(true);
        if (get('next-step-bar')) get('next-step-bar').hidden = true;
        get('graph-search').value = '';
        get('graph-filter').value = '';
        get('graph-count').textContent = '0 个节点 · 0 条关系';
        get('graph-note').textContent = '';
        get('graph-placeholder').textContent = '抽取出的关系将在这里逐条加入图谱。';
        get('graph-placeholder').hidden = false;
        get('relation-examples-placeholder').hidden = false;
        for (const id of ['warnings', 'document-actions', 'document-progress', 'evidence']) {
            get(id).hidden = true;
        }
        for (const id of ['document-count', 'extraction-count', 'relation-examples', 'warnings', 'evidence']) {
            get(id).replaceChildren();
        }
        for (const id of ['export-button', 'graph-search', 'graph-filter', 'graph-layout', 'toggle-path-finder', 'toggle-values', 'toggle-edge-labels', 'fit-graph', 'zoom-in-graph', 'zoom-out-graph', 'export-graph-png', 'fullscreen-graph']) {
            const el = get(id);
            if (el) el.disabled = true;
        }
        for (const step of document.querySelectorAll('[data-stage]')) {
            delete step.dataset.status;
            step.removeAttribute('aria-current');
            step.querySelector('.step-dot').textContent = step.dataset.index;
        }
        for (const stage of relationStages) {
            get(`${stage}-count`).textContent = '待处理';
            get(`${stage}-triples`).replaceChildren();
            get(`${stage}-card`).open = stage === relationStages[0];
        }
    }

    function setStageStatus(stage, state) {
        const step = document.querySelector(`[data-stage="${stage}"]`);
        step.dataset.status = state;
        if (state === 'running') step.setAttribute('aria-current', 'step');
        else step.removeAttribute('aria-current');
        step.querySelector('.step-dot').textContent = state === 'complete' ? '✓' : step.dataset.index;
    }

    function selectFile(nextFile) {
        if (controller) return;
        resetResults();
        file = null;
        get('filename').textContent = '选择文件或拖放到此处';
        if (nextFile && (!nextFile.size || nextFile.size > 15 * 1024 * 1024)) {
            get('source-file').value = '';
            setStatus(nextFile.size ? '文件超过 15 MB，请拆分后重新选择。' : '文件为空，请重新选择。', true);
        } else {
            file = nextFile;
            if (file) get('filename').textContent = file.name;
            setStatus(file ? '' : idleStatus);
        }
        get('build-button').disabled = !file;
        get('reset-button').disabled = !file;
        if (file) void build();
    }

    function relationSources(item) {
        return Array.isArray(item.evidence) ? item.evidence : [{ kind: item.kind, ...item.evidence }];
    }

    function renderLatex(element, latex, fullSize = false) {
        if (!window.katex || !latex || latex.length > 2400) return false;
        const delimiters = [['$$', '$$'], ['\\[', '\\]'], ['\\(', '\\)'], ['$', '$']];
        const wrapper = delimiters.find(([start, end]) =>
            latex.length > start.length + end.length && latex.startsWith(start) && latex.endsWith(end));
        let math = wrapper ? latex.slice(wrapper[0].length, -wrapper[1].length) : latex;
        if (fullSize) {
            const array = math.match(/^\\begin\{array\}\{[lcr]\}\s*\{([\s\S]+)\}\s*\\end\{array\}$/);
            if (array && !array[1].includes('\\\\')) math = array[1];
            // Display-sized operators with inline layout allow line breaks at top-level operators.
            math = '\\displaystyle ' + math;
        }
        try {
            window.katex.render(math, element, { trust: false, maxExpand: 300, maxSize: 16 });
            return true;
        } catch {
            return false;
        }
    }

    function formulaTerm(value, source) {
        value = String(value);
        if (source.symbols?.includes(value) && /^[A-Za-zΑ-Ωα-ω][A-Za-zΑ-Ωα-ω0-9_]*$/.test(value)) {
            const [symbol, superscript] = value.split('__sup__');
            const [name, ...indices] = symbol.split('_');
            const upper = superscript ? '^{\\mathrm{' + superscript + '}}' : '';
            if (!indices.length) return name + upper;
            const latex = source.formula_latex || (source.formula_model ? source.text : '') || '';
            // Match the original notation to preserve subscript punctuation such as OM-adj.
            for (const match of latex.matchAll(/([A-Za-zΑ-Ωα-ω][A-Za-zΑ-Ωα-ω0-9 \t]*)_\{([A-Za-zΑ-Ωα-ω0-9, \t-]+)\}/g)) {
                const base = match[1].replace(/\s+/g, '');
                const subscript = match[2].replace(/\s+/g, '');
                if (base === name && subscript.replace(/[,-]+/g, '_') === indices.join('_')) {
                    return base + '_{' + subscript + '}' + upper;
                }
            }
            return name + '_{' + indices.join(',') + '}' + upper;
        }
        const bound = value.match(/^(<=|>=|!=|=|<|>)\s*(\(?[+-]?\d+(?:\.\d+)?\)?)$/);
        if (!bound) return '';
        const operators = { '<=': '\\le', '>=': '\\ge', '!=': '\\ne' };
        return (operators[bound[1]] || bound[1]) + ' ' + bound[2];
    }

    function appendRelationLabel(element, item) {
        const source = relationSources(item).find(evidence => evidence.kind === 'formula');
        const part = value => {
            if (!source) return value;
            const tag = document.createElement('span');
            const latex = formulaTerm(value, source);
            if (!renderLatex(tag, latex)) return value;
            tag.className = 'relation-formula';
            tag.title = value;
            return tag;
        };
        const predicate = document.createElement('strong');
        predicate.textContent = item.predicate;
        element.append(part(item.subject), ' · ', predicate, ' · ', part(item.object));
    }

    function appendFormula(block, source) {
        const latex = (source.formula_latex || (source.formula_model ? source.text : '') || '').trim();
        if (!latex) return;
        const math = document.createElement('div');
        if (renderLatex(math, latex, true)) {
            math.className = 'formula-display';
            math.tabIndex = 0;
            math.setAttribute('aria-label', '完整公式');
            block.append(math);
        } else {
            const message = document.createElement('p');
            message.className = 'muted';
            message.textContent = '此公式暂无法排版，可查阅来源页。';
            block.append(message);
        }
    }

    function methodText(container, tag, text, className = '') {
        const element = document.createElement(tag);
        element.textContent = text;
        if (className) element.className = className;
        container.append(element);
        return element;
    }

    function methodTable(container, headings, rows, active = () => false) {
        const scroll = document.createElement('div');
        scroll.className = 'method-table';
        const table = document.createElement('table');
        const header = table.createTHead().insertRow();
        for (const title of headings) methodText(header, 'th', title).scope = 'col';
        const body = table.createTBody();
        for (const row of rows) {
            const line = body.insertRow();
            line.classList.toggle('source-column', active(row));
            for (const value of row) {
                const cell = line.insertCell();
                cell.append(value || '—');
            }
        }
        scroll.append(table);
        container.append(scroll);
    }

    function appendTableAnalysis(container, analysis, source) {
        const location = [`第 ${analysis.page} 页`, `表 ${analysis.table}`, `${analysis.header_rows} 行表头`, `${analysis.rows} 条数据`];
        if (analysis.transposed) location.push('已将指标行转为列');
        if (source?.row) location.push(`关系来自第 ${source.row} 行`);
        methodText(container, 'p', location.join(' · '), 'muted');
        const headings = ['原始表头', '识别列名', '实体类型', '列角色', '单位', '识别依据'];
        if (analysis.column_model) {
            const { initial_clusters, clusters } = analysis.column_model;
            methodText(container, 'p', `模型训练从 ${initial_clusters} 个候选簇得到 ${clusters} 个可用簇。`, 'muted');
            headings.push('特征分支', '归属簇', '簇解码类型');
        }
        methodTable(container, headings,
            analysis.columns.map(column => {
                const row = [column.heading, column.name, column.type, column.role, column.unit, column.method];
                if (analysis.column_model) row.push(column.column_kind, String(column.cluster), column.cluster_type || '未采纳');
                return row;
            }),
            row => Boolean(source?.column && row[1] === source.column));
        methodText(container, 'h3', '表格实体在正文中的提及');
        if (analysis.text_links?.length) {
            const grouped = new Map();
            for (const link of analysis.text_links) {
                const key = link.page + '\n' + link.text;
                if (!grouped.has(key)) grouped.set(key, {page: link.page, text: link.text, mentions: []});
                const mention = link.entity === link.mention || link.shared_suffix
                    ? link.entity : `${link.entity}（简称 ${link.mention}）`;
                grouped.get(key).mentions.push(mention);
            }
            const groups = [...grouped.values()];
            const appendLinks = (parent, rows) => {
                const list = document.createElement('ul');
                for (const {page, text, mentions} of rows) {
                    methodText(list, 'li', mentions.join('、') + ' · 第 ' + page + ' 页 · ' + text);
                }
                parent.append(list);
            };
            appendLinks(container, groups.slice(0, 3));
            if (groups.length > 3) {
                const more = document.createElement('details');
                methodText(more, 'summary', '更多提及（' + (groups.length - 3) + ' 处）');
                appendLinks(more, groups.slice(3));
                container.append(more);
            }
        } else {
            methodText(container, 'p', '正文中未匹配到此表主体的同名或简称提及。', 'muted');
        }
        if (graph.joint_extraction) {
            methodText(container, 'h3', '表文联合抽取与异构文档图');
            const relations = analysis.joint_relations || [];
            if (relations.length) {
                methodTable(container, ['主体', '关系', '客体'], relations.map(item => [item.subject, item.predicate, item.object]));
            } else {
                const unavailable = graph.joint_extraction.status === 'unavailable';
                methodText(container, 'p', unavailable ? '表文联合模型暂不可用。' : '本表没有通过联合抽取的跨句关系。', 'muted');
            }
            if (source?.joint) {
                appendJointEvidence(container, source);
            } else if (graph.joint_extraction.document_graph?.nodes?.length) {
                const dg = graph.joint_extraction.document_graph;
                const cap = `异构文档图预览（全图 ${dg.total_nodes} 节点 · ${dg.total_edges} 边，含 ${dg.edge_types.join(' / ')}）`;
                appendHeteroGraph(container, dg, cap);
            }
        }
    }

    function formulaDiagramNode(node, latex) {
        const children = (node.children || []).map(child => formulaDiagramNode(child, latex));
        const pruned = Boolean(node.pruned);
        const role = node.role || '';
        if (node.variable) {
            const [symbol, superscript] = (node.symbol || node.label).split('__sup__');
            const [stem, ...indices] = symbol.split('_');
            if (indices.length) {
                const name = node.symbol || node.label;
                const tex = formulaTerm(name, { symbols: [name], formula_latex: latex });
                const subscript = tex.match(/_\{([^{}]+)\}/)?.[1] || indices.join(',');
                const child = node.children?.findIndex(part => part.role === '下标');
                if (child >= 0) children[child].label = subscript;
                else children.unshift({ label: subscript, shape: 'box', pruned: false, role: '下标', children: [] });
            }
            if (superscript && !node.symbol) children.unshift({ label: superscript, shape: 'box', pruned: false, role: '上标', children: [] });
            return {
                label: stem,
                symbol: node.symbol || node.label,
                shape: node.result_root ? 'result' : 'variable',
                pruned,
                role,
                children,
            };
        }
        if (node.label.startsWith('∑ ')) {
            children.unshift({ label: node.label.slice(2), shape: 'box', pruned: true, role: '下标', children: [] });
            return { label: '∑', shape: 'operator', pruned, role, children };
        }
        const label = { '<=': '≤', '>=': '≥', '!=': '≠', '链式约束': '虚拟根' }[node.label] || node.label;
        return { label, shape: children.length || node.result_root ? 'operator' : 'box', pruned, role, children };
    }

    function svgElement(tag, attributes = {}) {
        const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
        for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, String(value));
        return element;
    }

    function markFormulaPath(node, targetSymbols, matchPruned) {
        let active = false;
        if (node.pruned) {
            if (matchPruned && targetSymbols.size) {
                active = Array.from(targetSymbols).some(sym => node.label.includes(sym));
            }
            node.active = active;
            for (const child of node.children) markFormulaPath(child, targetSymbols, matchPruned);
            return active;
        }
        if (node.symbol && targetSymbols.has(node.symbol) && node.shape !== 'result') {
            active = true;
        }
        for (const child of node.children) {
            if (markFormulaPath(child, targetSymbols, matchPruned)) active = true;
        }
        node.active = active;
        node.signFlip = active && node.shape === 'operator' && (node.label === '−' || node.label === '÷');
        return active;
    }

    function drawFormulaTree(analysis, source) {
        let root = formulaDiagramNode(analysis.patent_tree || analysis.tree, analysis.latex);
        if (analysis.group) {
            const siblings = Object.values(graph.method_evidence).filter(item => item.group?.id === analysis.group.id)
                .sort((first, second) => first.group.index - second.group.index);
            root = { label: '公式组', shape: 'operator', pruned: false, children: siblings.map(item => ({
                label: `子式 ${item.group.index}`, shape: 'operator', pruned: false,
                children: [formulaDiagramNode(item.patent_tree, item.latex)],
            })) };
        } else if (!analysis.patent_tree && Number.isInteger(analysis.result_side) && root.children.length === 2) {
            const result = root.children[analysis.result_side];
            const expression = root.children[1 - analysis.result_side];
            root = { ...result, shape: 'result', children: [...result.children, { ...root, children: [expression] }] };
        }
        const matchPruned = source?.derivation === '求和范围子树';
        const targetSymbols = new Set();
        if (source?.symbols?.length) {
            if (source.symbols.length > 1 && root.shape === 'result') targetSymbols.add(source.symbols[1]);
            else for (const sym of source.symbols) targetSymbols.add(sym);
        }
        if (matchPruned && source?.bound_index) targetSymbols.add(source.bound_index);
        const hasHighlight = targetSymbols.size > 0 && markFormulaPath(root, targetSymbols, matchPruned);
        const pathTone = source?.path_directions?.includes(-1) ? 'neg' : matchPruned ? 'constraint' : 'pos';

        const gap = 16, level = 68, height = 38, padding = 12;
        function measure(node) {
            const children = node.children.map(measure);
            const labelWidth = Array.from(node.label).reduce((total, char) => total + (char.charCodeAt(0) > 255 ? 14 : 8), 0);
            const width = Math.max(height, labelWidth + (node.shape === 'variable' ? 32 : 18));
            const childrenWidth = children.reduce((sum, child) => sum + child.span + gap, -gap);
            return { ...node, children, width, childrenWidth, span: Math.max(width, childrenWidth) };
        }
        const layout = measure(root);
        const svg = svgElement('svg', { role: 'img', 'aria-label': `公式树 · ${analysis.structure}`, width: layout.span + 2 * padding });
        const defs = svgElement('defs');
        for (const [id, cls] of [['formula-tree-arrow', 'formula-arrow'], ['formula-tree-arrow-active', `formula-arrow active-${pathTone}`]]) {
            const marker = svgElement('marker', { id, viewBox: '0 0 8 8', refX: 7, refY: 4, markerWidth: 7, markerHeight: 7, orient: 'auto' });
            marker.append(svgElement('path', { d: 'M0 0 L8 4 L0 8 Z', class: cls }));
            defs.append(marker);
        }
        const edges = svgElement('g', { class: 'formula-tree-edges' });
        const nodes = svgElement('g');
        svg.append(defs, edges, nodes);
        let bottom = 0;
        let hasPruned = false;
        function draw(node, left, y) {
            if (node.pruned) hasPruned = true;
            const x = left + node.span / 2;
            bottom = Math.max(bottom, y + height);
            const classes = ['formula-node', node.shape];
            if (node.pruned) classes.push('pruned');
            if (hasHighlight && node.active) classes.push('active', `active-${pathTone}`);
            if (node.signFlip) classes.push('sign-flip');
            const group = svgElement('g', { transform: `translate(${x}, ${y})`, class: classes.join(' ') });
            const half = node.width / 2;
            const outline = node.shape === 'variable' ? svgElement('polygon', { points: `0,0 ${half},${height / 2} 0,${height} ${-half},${height / 2}` })
                : (node.shape === 'operator' || node.shape === 'result') ? svgElement('ellipse', { rx: half, ry: height / 2, cy: height / 2 })
                    : svgElement('rect', { x: -half, y: 5, width: node.width, height: height - 10, rx: 4, ry: 4 });
            const label = svgElement('text', { x: 0, y: height / 2, 'text-anchor': 'middle', 'dominant-baseline': 'central' });
            label.textContent = node.label;
            group.append(outline, label);
            if (node.pruned) {
                const title = svgElement('title');
                title.textContent = `剪枝子树 P（${node.role || '上下限'}，用于约束推导）`;
                group.append(title);
            } else if (node.signFlip) {
                const title = svgElement('title');
                title.textContent = '符号翻转运算符（正负相关在此取反）';
                group.append(title);
            }
            nodes.append(group);
            let childLeft = left + (node.span - node.childrenWidth) / 2;
            for (const child of node.children) {
                const childX = childLeft + child.span / 2;
                const edgeActive = hasHighlight && node.active && child.active;
                const edgeClasses = [];
                if (child.pruned) edgeClasses.push('pruned-edge');
                if (edgeActive) edgeClasses.push('active-edge', `active-${pathTone}`);
                edges.append(svgElement('line', {
                    x1: x,
                    y1: y + height - (node.shape === 'box' ? 5 : 0),
                    x2: childX,
                    y2: y + level + (child.shape === 'box' ? 5 : 0),
                    class: edgeClasses.join(' '),
                    'marker-end': edgeActive ? 'url(#formula-tree-arrow-active)' : 'url(#formula-tree-arrow)',
                }));
                draw(child, childLeft, y + level);
                childLeft += child.span + gap;
            }
        }
        draw(layout, padding, padding);
        svg.setAttribute('height', bottom + padding);

        const wrap = document.createElement('div');
        wrap.className = 'formula-tree-wrap';
        const legend = document.createElement('div');
        legend.className = 'formula-tree-legend';
        const items = [['result', '结果根'], ['operator', '运算符'], ['variable', '变量'], ['box', '上下标']];
        if (hasPruned) items.push(['pruned', '剪枝子树 P']);
        if (hasHighlight) items.push([`active-${pathTone}`, pathTone === 'neg' ? '负相关推导路径' : matchPruned ? '约束推导路径' : '当前推导路径']);
        for (const [cls, text] of items) {
            const item = document.createElement('span');
            const swatch = document.createElement('i');
            swatch.className = `ft-swatch ${cls}`;
            item.append(swatch, document.createTextNode(text));
            legend.append(item);
        }
        const frame = document.createElement('div');
        frame.className = 'formula-tree';
        frame.tabIndex = 0;
        frame.setAttribute('aria-label', '公式树图，可滚动查看');
        frame.append(svg);
        wrap.append(legend, frame);
        return wrap;
    }

    function variableNotation(symbol, latex) {
        const notation = document.createElement('span');
        if (!renderLatex(notation, formulaTerm(symbol, { symbols: [symbol], formula_latex: latex }))) notation.textContent = symbol;
        return notation;
    }

    function variableEvidence(definition) {
        const text = definition?.text || '';
        const symbol = text.match(/^[A-Za-zΑ-Ωα-ω][\w]*_\{[\w, −-]+\}(?=\s)/u)?.[0];
        const evidence = document.createElement('div');
        const notation = document.createElement('span');
        if (symbol && renderLatex(notation, symbol)) evidence.append(notation, text.slice(symbol.length));
        else evidence.textContent = text;
        if (definition?.seed) {
            const details = document.createElement('details');
            methodText(details, 'summary', '查看释义匹配依据');
            methodText(details, 'div', '种子句 · ' + definition.seed, 'muted');
            if (definition.dependency?.length === 2) {
                methodText(details, 'div', '变量到判断词 · ' + definition.dependency[0], 'muted');
                methodText(details, 'div', '判断词到释义 · ' + definition.dependency[1], 'muted');
                methodText(details, 'div', '句法相似度 · ' + Math.round(definition.score * 100) + '%', 'muted');
            }
            evidence.append(details);
        }
        return evidence;
    }

    function appendFormulaAnalysis(container, analysis, source, treeKey) {
        const category = analysis.patent_category;
        const layoutName = analysis.virtual_root ? '有虚拟根公式树' : '无虚拟根公式树';
        const description = category ? `第 ${category} 类 · ${formulaCategories[category]}` : analysis.structure;
        const branch = analysis.group ? ` · 子式 ${analysis.group.index}（第 ${analysis.subformula_category} 类）` : '';
        methodText(container, 'p', `第 ${analysis.page} 页 · ${description}${branch} · ${layoutName}`, 'muted');
        appendFormula(container, { formula_latex: analysis.latex });
        if (source?.condition) methodText(container, 'p', source.condition, 'muted');
        if (source?.derivation) methodText(container, 'p', `推导依据 · ${source.derivation}`, 'muted');
        if (source?.formula_paths) {
            const paths = document.createElement('ul');
            for (const path of source.formula_paths) methodText(paths, 'li', path.join(' → '));
            container.append(paths);
        }
        if (source?.constraint) {
            const constraint = methodText(container, 'p', '');
            if (!renderLatex(constraint, source.constraint_latex)) constraint.textContent = source.constraint;
        }
        if (source?.constraint_scope) methodText(container, 'p', source.constraint_scope, 'muted');
        if (source?.logical_condition) methodText(container, 'p', `逻辑条件 · ${source.logical_condition}`, 'muted');
        const layout = document.createElement('div');
        layout.className = 'formula-analysis';
        const tree = document.createElement('div');
        const treeHead = document.createElement('div');
        treeHead.className = 'formula-tree-head';
        methodText(treeHead, 'h3', analysis.group ? '组合公式树' : '公式树');
        const formulaHighlightLabel = (() => {
            const select = get('method-evidence-select');
            const selectedText = select?.selectedOptions?.[0]?.textContent?.trim();
            if (selectedText) return selectedText;
            return `第 ${analysis.page} 页 · ${description}`;
        })();
        const triggerFormulaHighlight = () => {
            const meta = { label: formulaHighlightLabel };
            if (isolatedFormulaTreeKey) {
                isolatedFormulaTreeKey = null;
                void renderGraph().then(() => network?.highlightFormulaTree(treeKey, meta));
            } else {
                void network.highlightFormulaTree(treeKey, meta);
            }
            get('graph-view').scrollIntoView({ block: 'center', behavior: reduceMotion ? 'instant' : 'smooth' });
        };
        if (treeKey && network?.highlightFormulaTree) {
            const headBtns = document.createElement('div');
            headBtns.className = 'formula-tree-actions';
            const hlBtn = methodText(headBtns, 'button', '在图谱中高亮', 'button');
            hlBtn.type = 'button';
            hlBtn.addEventListener('click', triggerFormulaHighlight);
            const isoBtn = methodText(headBtns, 'button', isolatedFormulaTreeKey === treeKey ? '显示全部公式' : '仅看此公式子图', 'button');
            isoBtn.type = 'button';
            isoBtn.setAttribute('aria-pressed', String(isolatedFormulaTreeKey === treeKey));
            isoBtn.addEventListener('click', () => {
                isolatedFormulaTreeKey = isolatedFormulaTreeKey === treeKey ? null : treeKey;
                isoBtn.textContent = isolatedFormulaTreeKey === treeKey ? '显示全部公式' : '仅看此公式子图';
                isoBtn.setAttribute('aria-pressed', String(isolatedFormulaTreeKey === treeKey));
                void renderGraph();
                get('graph-view').scrollIntoView({ block: 'center', behavior: reduceMotion ? 'instant' : 'smooth' });
            });
            treeHead.append(headBtns);
        }
        tree.append(treeHead);
        const treeWrap = drawFormulaTree(analysis, source);
        const treeBox = treeWrap.querySelector('.formula-tree');
        if (treeBox && treeKey && network?.highlightFormulaTree) {
            treeBox.classList.add('clickable');
            treeBox.title = '点击在上方图谱中高亮该公式树的全部变量节点与依赖路径';
            treeBox.addEventListener('click', triggerFormulaHighlight);
        }
        tree.append(treeWrap);
        const variables = document.createElement('div');
        methodText(variables, 'h3', '变量释义');
        const rows = Object.entries(analysis.variables).map(([symbol, definition]) => [variableNotation(symbol, analysis.latex),
            definition?.name || '未匹配到释义', definition ? `第 ${definition.page} 页${definition.model ? ' · ' + definition.model : ''}` : '',
            variableEvidence(definition)]);
        if (rows.length) methodTable(variables, ['变量', '含义', '来源', '原文'], rows);
        else methodText(variables, 'p', '该公式没有可匹配的变量。', 'muted');
        layout.append(tree, variables);
        container.append(layout);
        const alignment = graph?.entity_alignment;
        if (alignment?.mappings?.length) {
            const box = document.createElement('details');
            box.className = 'formula-supervision';
            box.open = true;
            methodText(box, 'summary', `公式变量与 统一草稿库 实体对齐（共 ${alignment.total_formula_vars} 个 · 已对齐已有节点 ${alignment.aligned_existing} 个 · 新建 ${alignment.created_new} 个）`);
            methodTable(box, ['变量（LaTeX）', '中文释义', '统一草稿库 对齐节点', '对齐状态'], alignment.mappings.map(item => {
                const symNode = document.createElement('span');
                if (!renderLatex(symNode, item.latex || item.symbol)) symNode.textContent = item.symbol;
                const badge = document.createElement('span');
                badge.className = `align-badge ${item.matched_existing ? 'matched' : 'created'}`;
                badge.textContent = item.matched_existing ? '已对齐已有节点' : '新建变量节点';
                return [symNode, item.meaning || '—', item.aligned_node || '—', badge];
            }));
            container.append(box);
        }
        const expansions = graph?.formula_definition_seed_expansion || [];
        const reviews = graph?.formula_definition_review || [];
        if (expansions.length || reviews.length) {
            const box = document.createElement('details');
            box.className = 'formula-supervision';
            methodText(box, 'summary', `远程监督变量释义（自动扩展种子 ${expansions.length} 条 · 待人工复核 ${reviews.length} 条）`);
            if (expansions.length) {
                methodText(box, 'h4', '高分自动扩展种子句（相似度 ≥ 阈值，专利步骤 2.2.2）');
                methodTable(box, ['变量', '自动释义', '相似度', '匹配种子句', '原文'], expansions.slice(0, 20).map(item => [
                    item.symbol || '—',
                    item.name || '—',
                    typeof item.score === 'number' ? `${Math.round(item.score * 100)}%` : '—',
                    item.seed || '—',
                    item.text || '—',
                ]));
            }
            if (reviews.length) {
                methodText(box, 'h4', '低置信度待人工复核队列（专利步骤 2.2.3，导出 JSON 可回训）');
                methodTable(box, ['页码', '变量', '候选释义', '相似度', '原因', '原文'], reviews.slice(0, 20).map(item => [
                    item.page ? `第 ${item.page} 页` : '—',
                    item.symbol || '—',
                    item.name || '—',
                    typeof item.score === 'number' ? `${Math.round(item.score * 100)}%` : '—',
                    item.reason || '待核对',
                    item.text || '—',
                ]));
            }
            container.append(box);
        }
    }

    function matchesCurrentMethodEvidence(analysis) {
        if (!analysis || typeof analysis !== 'object') return false;
        if (kind === 'table') return Array.isArray(analysis.columns) || analysis.table !== undefined;
        if (kind === 'formula') return Boolean(analysis.patent_tree || analysis.tree || analysis.latex);
        return true;
    }

    function showMethodAnalysis(key, item, source) {
        const analysis = graph?.method_evidence?.[key];
        if (!method || !matchesCurrentMethodEvidence(analysis)) return;
        const container = get('method-evidence-content');
        container.replaceChildren();
        get('method-evidence-select').value = key;
        if (item) appendRelationLabel(methodText(container, 'h3', '', 'method-relation'), item);
        if (kind === 'table') appendTableAnalysis(container, analysis, source);
        else appendFormulaAnalysis(container, analysis, source, key);
    }

    function initializeMethodAnalysis() {
        if (!method) return;
        const entries = Object.entries(graph.method_evidence || {}).filter(([, a]) => matchesCurrentMethodEvidence(a));
        const select = get('method-evidence-select');
        select.replaceChildren();
        get('method-evidence').hidden = false;
        get('view-method-evidence').hidden = false;
        get('view-method-evidence').textContent = `查看${method.evidence}`;
        select.parentElement.hidden = entries.length < 2;
        if (!entries.length) {
            methodText(get('method-evidence-content'), 'p', kind === 'table' ? '未识别到可分析的表格。' : '未识别到可解析的公式。', 'muted');
            return;
        }
        for (const [index, [key, analysis]] of entries.entries()) {
            const category = analysis.patent_category;
            const label = kind === 'table' ? `表 ${analysis.table}` : `公式 ${index + 1} · ${category
                ? `第 ${category} 类 ${formulaCategories[category]}` : analysis.structure}`;
            const option = new Option(`第 ${analysis.page} 页 · ${label}`, key);
            select.add(option);
        }
        showMethodAnalysis(select.value);
    }

    function focusMethodAnalysis() {
        get('method-evidence-heading').focus({ preventScroll: true });
        get('method-evidence').scrollIntoView({ block: 'start', behavior: reduceMotion ? 'instant' : 'smooth' });
    }

    function appendHeteroGraph(container, subgraph, caption) {
        if (!subgraph?.nodes?.length) return;
        const card = document.createElement('div');
        card.className = 'hetero-graph-card';
        const head = document.createElement('div');
        head.className = 'hetero-graph-head';
        const title = document.createElement('span');
        title.textContent = caption || '异构文档图子图';
        const legend = document.createElement('div');
        legend.className = 'hetero-graph-legend';
        for (const [cls, text] of [['triple', '表格三元组'], ['entity', '实体'], ['mention', '提及'], ['sentence', '句子']]) {
            const item = document.createElement('span');
            const dot = document.createElement('i');
            dot.className = 'hetero-dot ' + cls;
            item.append(dot, document.createTextNode(text));
            legend.append(item);
        }
        head.append(title, legend);
        card.append(head);

        const wrap = document.createElement('div');
        wrap.className = 'hetero-graph-wrap';
        const ns = 'http://www.w3.org/2000/svg';
        const el = (tag, attrs = {}, text = '') => {
            const node = document.createElementNS(ns, tag);
            for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
            if (text) node.textContent = text;
            return node;
        };
        const columns = [
            { type: '表格三元组', cls: 'hg-node-triple', title: '表格三元组' },
            { type: '实体', cls: 'hg-node-entity', title: '实体节点' },
            { type: '提及', cls: 'hg-node-mention', title: '提及节点' },
            { type: '句子', cls: 'hg-node-sentence', title: '句子节点' },
        ];
        const buckets = columns.map(col => ({ ...col, items: subgraph.nodes.filter(n => n.type === col.type).slice(0, 6) }));
        const maxRows = Math.max(1, ...buckets.map(b => b.items.length));
        const width = 760;
        const colW = 158;
        const gapX = (width - 24 - colW * 4) / 3;
        const rowH = 38;
        const topY = 30;
        const height = Math.max(120, topY + maxRows * rowH + 16);
        const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': caption || '异构文档图' });
        const pos = new Map();
        buckets.forEach((bucket, colIdx) => {
            const x = 12 + colIdx * (colW + gapX);
            svg.append(el('text', { x: x + colW / 2, y: 15, class: 'hg-col-title' }, bucket.title));
            const startY = topY + ((maxRows - bucket.items.length) * rowH) / 2;
            bucket.items.forEach((node, rowIdx) => {
                const y = startY + rowIdx * rowH;
                pos.set(node.id, { x, y, colIdx, cls: bucket.cls, node });
            });
        });

        for (const edge of (subgraph.edges || []).slice(0, 48)) {
            const a = pos.get(edge.from);
            const b = pos.get(edge.to);
            if (!a || !b) continue;
            const left = a.x <= b.x ? a : b;
            const right = a.x <= b.x ? b : a;
            const x1 = left.x + (left.colIdx === right.colIdx ? colW : colW);
            const y1 = left.y + 14;
            const x2 = right.x + (left.colIdx === right.colIdx ? colW : 0);
            const y2 = right.y + 14;
            const d = left.colIdx === right.colIdx
                ? `M ${x1} ${y1} C ${x1 + 18} ${y1}, ${x2 + 18} ${y2}, ${x2} ${y2}`
                : `M ${x1} ${y1} C ${(x1 + x2) / 2} ${y1}, ${(x1 + x2) / 2} ${y2}, ${x2} ${y2}`;
            const eCls = edge.type === 'E-T' ? 'hg-edge-et'
                : edge.type === 'E-M' ? 'hg-edge-em'
                    : edge.type === 'S-E' ? 'hg-edge-se' : 'hg-edge-other';
            const path = el('path', { d, class: 'hg-edge ' + eCls });
            path.append(el('title', {}, `${edge.type}：${a.node.text} ↔ ${b.node.text}`));
            svg.append(path);
        }

        for (const { x, y, cls, node } of pos.values()) {
            const g = el('g');
            g.append(el('rect', { x, y, width: colW, height: 28, class: 'hg-node-box ' + cls }));
            const short = node.text.length > 11 ? node.text.slice(0, 10) + '…' : node.text;
            g.append(el('text', { x: x + 8, y: y + 14, class: 'hg-node-label' }, short));
            g.append(el('title', {}, `[${node.type}] ${node.text}`));
            svg.append(g);
        }
        wrap.append(svg);
        card.append(wrap);
        container.append(card);
    }

    function appendJointEvidence(container, source) {
        const { joint } = source;
        if (joint.attention === '字符级') {
            const source = joint.candidate_source ? ' · ' + joint.candidate_source : '';
            methodText(container, 'p', '异构文档图 · ' + joint.document_nodes + ' 个节点 · 字符级联合注意力' + source, 'muted');
        }
        const fact = joint.table_fact;
        methodText(container, 'p', `表格证据 · 第 ${source.table_page} 页 · 表 ${source.table} · 第 ${source.row} 行 · ${fact.subject} · ${fact.predicate} · ${fact.object}`);
        methodText(container, 'p', `前文提及 · 第 ${joint.antecedent.page} 页 · ${joint.antecedent.text}`);
        methodText(container, 'p', `关系原文 · 第 ${source.page} 页 · ${source.text}`);
        const nodes = Object.entries(joint.nodes).filter(([, count]) => count > 0).map(([kind, count]) => `${kind} ${count}`);
        methodText(container, 'p', `异构子图 · ${nodes.join(' · ')} · ${joint.subgraph.edges.length} 条边 · R-GCN 模型分数 ${Math.round(joint.score * 100)}%`, 'muted');
        if (joint.subgraph?.nodes?.length) {
            appendHeteroGraph(container, joint.subgraph, `关系异构子图（${joint.edge_types.join(' / ')}）`);
        }
    }

    function activeDatasetIdFor(source) {
        return source?.dataset_id || selectedCompleteGraph?.id || selectedNeo4jDataset?.id || graph?.draft_write?.dataset_id || '';
    }

    function refreshListsAndCountsAfterEdit() {
        if (!graph?.edges) return;
        for (const stage of relationStages) {
            listTriples(stage, graph.edges.filter(edge => edge.kinds.includes(stage)));
        }
        if (isCompleteGraphMode) {
            get('kpi-nodes').textContent = String(graph.nodes.length);
            get('kpi-table-edges').textContent = String(graph.edges.filter(e => e.kinds.includes('table')).length);
            get('kpi-formula-edges').textContent = String(graph.edges.filter(e => e.kinds.includes('formula')).length);
        } else {
            get('extraction-count').textContent = `${kind === 'all' ? '合并后' : '已抽取'} ${graph.edges.length} 条`;
        }
        get('graph-count').textContent = `${graph.nodes.length} 个节点 · ${graph.edges.length} 条关系`;
    }

    async function editRelationEdge(item, source) {
        const current = item.refined_predicate || source?.refined_relation || item.predicate || '';
        const next = window.prompt('修改该条关系的名称（将同步更新画布与 统一草稿库）：', current);
        if (next === null) return;
        const trimmed = next.trim();
        if (!trimmed || trimmed === current) return;
        const datasetId = activeDatasetIdFor(source);
        try {
            if (datasetId) {
                const resp = await fetch(`${apiBase}/entity-extract/complete-graphs/${encodeURIComponent(datasetId)}/relations`, {
                    method: 'PATCH',
                    headers: {
                        Authorization: `Bearer ${token}`,
                        'Content-Type': 'application/json',
                    },
                    body: JSON.stringify({
                        revision: (isCompleteGraphMode ? selectedCompleteGraph : selectedNeo4jDataset)?.revision ?? graph?.dataset?.revision,
                        from: item.from, to: item.to,
                        subject: source?.subject_neo4j_name || item.subject,
                        object: source?.object_neo4j_name || item.object,
                        old_predicate: item.predicate,
                        new_predicate: trimmed,
                        neo4j_rel_type: source?.neo4j_rel_type || '',
                    }),
                });
                const data = await resp.json().catch(() => ({}));
                if (resp.ok && data.revision) { if (selectedCompleteGraph) selectedCompleteGraph.revision = data.revision; if (selectedNeo4jDataset) selectedNeo4jDataset.revision = data.revision; if (graph?.dataset) graph.dataset.revision = data.revision; }
                if (!resp.ok || data.success === false) throw new Error(data.message || '修改关系名失败');
            }
            const isFormulaRel = (item.kinds || []).includes('formula') && source?.neo4j_rel_type !== 'CROSS_MODAL_LINK';
            item.refined_predicate = trimmed;
            if (!isFormulaRel) item.predicate = trimmed;
            for (const ev of relationSources(item)) {
                ev.refined_relation = trimmed;
                ev.refined_by = '人工微调';
            }
            refreshListsAndCountsAfterEdit();
            await renderGraph();
            showEvidence(item);
            setStatus(datasetId ? `已将关系修改为「${trimmed}」并同步写回 统一草稿库。` : `已将关系修改为「${trimmed}」。`);
        } catch (err) {
            setStatus(err.message || '修改关系名失败。', true);
        }
    }

    async function deleteCompleteGraphRelation(item, source) {
        const datasetId = activeDatasetIdFor(source);
        const label = `${item.subject} —[${item.refined_predicate || item.predicate}]→ ${item.object}`;
        const scopeHint = datasetId ? '并同步从 统一草稿库 图库删除' : '从当前图谱移除';
        if (!window.confirm(`确定要删除此条关系（${scopeHint}）吗？\n\n${label}`)) return;
        try {
            if (datasetId) {
                const resp = await fetch(`${apiBase}/entity-extract/complete-graphs/${encodeURIComponent(datasetId)}/relations`, {
                    method: 'DELETE',
                    headers: {
                        Authorization: `Bearer ${token}`,
                        'Content-Type': 'application/json',
                    },
                    body: JSON.stringify({
                        revision: (isCompleteGraphMode ? selectedCompleteGraph : selectedNeo4jDataset)?.revision ?? graph?.dataset?.revision,
                        from: item.from, to: item.to,
                        subject: source?.subject_neo4j_name || item.subject,
                        object: source?.object_neo4j_name || item.object,
                        predicate: item.predicate,
                        neo4j_rel_type: source?.neo4j_rel_type || '',
                    }),
                });
                const data = await resp.json().catch(() => ({}));
                if (resp.ok && data.revision) { if (selectedCompleteGraph) selectedCompleteGraph.revision = data.revision; if (selectedNeo4jDataset) selectedNeo4jDataset.revision = data.revision; if (graph?.dataset) graph.dataset.revision = data.revision; }
                if (!resp.ok || data.success === false) throw new Error(data.message || '删除失败');
            }
            if (graph?.edges) {
                graph.edges = graph.edges.filter(e => e !== item);
                const usedIds = new Set(graph.edges.flatMap(e => [e.from, e.to]));
                graph.nodes = graph.nodes.filter(n => usedIds.has(n.id));
                refreshListsAndCountsAfterEdit();
                showEvidence([]);
                await renderGraph();
                setStatus(datasetId ? '已从 统一草稿库 图库删除该条关系边并同步刷新图谱。' : '已移除该条关系边并刷新图谱。');
            }
        } catch (err) {
            setStatus(err.message || '删除关系边失败。', true);
        }
    }

    async function openProvenancePdf(datasetId, pageNumber, sourceId = '') {
        if (!datasetId) return;
        try {
            if (!pdfUrl || sourceId) {
                const resp = await fetch(`${apiBase}/entity-extract/complete-graphs/${encodeURIComponent(datasetId)}/source-pdf${sourceId ? `?source_file_id=${encodeURIComponent(sourceId)}` : ''}`, {
                    headers: { Authorization: `Bearer ${token}` },
                });
                if (!resp.ok) {
                    const err = await resp.json().catch(() => ({}));
                    throw new Error(err.message || '无法加载溯源原文档。');
                }
                const blob = await resp.blob();
                pdfUrl = URL.createObjectURL(blob);
            }
            const target = pageNumber > 0 ? `${pdfUrl}#page=${pageNumber}` : pdfUrl;
            window.open(target, '_blank', 'noopener,noreferrer');
        } catch (err) {
            setStatus(err.message || '溯源原文档打开失败。', true);
        }
    }

    function appendEvidence(container, item) {
        for (const source of relationSources(item)) {
            const block = document.createElement('article');
            if (source.joint) {
                methodText(block, 'strong', '表文联合抽取');
                appendJointEvidence(block, source);
                container.append(block);
                continue;
            }
            const location = document.createElement('p');
            const metadata = [stageNames[source.kind] || source.kind];
            if (source.page) metadata.push(`第 ${source.page} 页`);
            if (source.table) metadata.push(`表 ${source.table}`);
            if (source.row) metadata.push(`第 ${source.row} 行`);
            if (source.column) metadata.push(`列「${source.column}」`);
            if (source.unit) metadata.push(`单位 ${source.unit}`);
            if (source.scope_text) metadata.push(source.scope_text);
            if (source.scope) {
                for (const [name, value] of Object.entries(source.scope)) metadata.push(`${name} ${value}`);
            }
            if (source.subject_type) metadata.push(`主体类型 ${source.subject_type}`);
            if (source.object_type) metadata.push(`客体类型 ${source.object_type}`);
            if (source.formula_structure) metadata.push(source.formula_structure);
            if (source.derivation) metadata.push(`推导：${source.derivation}`);
            if (source.inferred) metadata.push('链式约束推导');
            if (source.column_model) metadata.push(Object.values(source.column_model).some(result => result.cluster)
                ? '聚类与语义解码列类型' : 'BGE 列类型');
            if (source.pair_model) metadata.push(`列对预测 ${source.pair_model.label}`);
            if (source.formula_model) metadata.push(source.formula_model);
            else if (source.model) metadata.push(source.model);
            location.textContent = metadata.join(' · ');
            block.append(location);
            if (source.source_sha256) {
                const locator = document.createElement('p');
                locator.textContent = `来源 SHA256：${source.source_sha256.slice(0,16)}… · ${source.source_kind || 'document_extracted'}`;
                block.append(locator);
                const sourceButton = document.createElement('button');
                sourceButton.className = 'button'; sourceButton.textContent = '查看该关系原文';
                sourceButton.addEventListener('click', () => void openProvenancePdf(activeDatasetIdFor(source), source.page || 0, source.source_file_id));
                block.append(sourceButton);
            }
            if (source.kind === 'formula') {
                appendFormula(block, source);
                if (source.paths) {
                    const pEl = document.createElement('p');
                    pEl.className = 'muted';
                    pEl.textContent = `依赖路径：${source.paths}`;
                    block.append(pEl);
                }
            } else if (source.text) {
                const text = document.createElement('p');
                text.textContent = source.text;
                block.append(text);
            }
            for (const ref of source.table_context || []) {
                const context = document.createElement('p');
                context.textContent = `表格实体 ${ref.entity}（第 ${ref.page} 页表 ${ref.table} 第 ${ref.row} 行）`;
                block.append(context);
            }
            for (const [symbol, definition] of Object.entries(source.variable_definitions || {})) {
                const meaning = document.createElement('p');
                const symEl = variableNotation(symbol, source.formula_latex || '');
                meaning.append(symEl, document.createTextNode(` 表示 ${definition.name}（第 ${definition.page} 页${definition.model ? ' · ' + definition.model : ''}）`));
                block.append(meaning);
            }
            if (source.refined_relation) {
                const ref = document.createElement('p');
                const tag = document.createElement('span');
                tag.className = 'refined-tag';
                tag.textContent = `细化关系：${source.refined_relation}`;
                ref.append(tag, document.createTextNode(source.refined_reason ? ` · ${source.refined_reason}` : ''));
                if (source.refined_by) ref.append(document.createTextNode(`（${source.refined_by}）`));
                block.append(ref);
            }
            if (source.condition) {
                const condition = document.createElement('p');
                condition.textContent = source.condition;
                block.append(condition);
            }
            const editBar = document.createElement('div');
            editBar.className = 'prov-actions';
            const editBtn = document.createElement('button');
            editBtn.type = 'button';
            editBtn.className = 'button prov-copy';
            editBtn.textContent = '修改关系名';
            editBtn.addEventListener('click', () => void editRelationEdge(item, source));
            const delBtn = document.createElement('button');
            delBtn.type = 'button';
            delBtn.className = 'button prov-delete';
            delBtn.textContent = '删除此边';
            delBtn.addEventListener('click', () => void deleteCompleteGraphRelation(item, source));
            editBar.append(editBtn, delBtn);
            block.append(editBar);
            container.append(block);
        }
    }

    function showEvidence(item, options = {}) {
        const items = Array.isArray(item) ? item : [item];
        const container = get('evidence');
        container.replaceChildren();
        const placeholder = get('evidence-placeholder');
        if (!items.length) {
            container.hidden = true;
            if (placeholder) placeholder.hidden = false;
            return;
        }
        if (placeholder) placeholder.hidden = true;
        const heading = document.createElement('h3');
        const first = items[0];
        if (options.title) heading.textContent = options.title;
        else appendRelationLabel(heading, first);
        container.append(heading);
        if (method && graph?.method_evidence) {
            const sources = relationSources(first);
            const source = sources.find(entry => entry.joint) || sources.find(entry => entry.formula_tree_id || entry.table);
            const key = source?.formula_tree_id || (source?.table ? `${source.table_page || source.page}:${source.table}` : '');
            if (Object.hasOwn(graph.method_evidence, key)) {
                const detail = methodText(container, 'button', '查看此关系的抽取依据', 'button');
                detail.type = 'button';
                detail.addEventListener('click', () => {
                    showMethodAnalysis(key, first, source);
                    focusMethodAnalysis();
                });
            }
        }
        if (options.toggleDefaults || options.clearFocus) {
            const actions = document.createElement('div');
            actions.className = 'evidence-actions';
            if (options.toggleDefaults) {
                const toggle = document.createElement('button');
                toggle.type = 'button';
                toggle.className = 'button';
                toggle.textContent = options.expanded ? '收起默认值连线' : '展开默认值连线';
                toggle.setAttribute('aria-expanded', String(Boolean(options.expanded)));
                toggle.addEventListener('click', async () => {
                    toggle.disabled = true;
                    try {
                        await options.toggleDefaults();
                    } catch (error) {
                        if (toggle.isConnected) {
                            setStatus('默认值连线切换失败，请重试。', true);
                            toggle.disabled = false;
                        }
                        console.error('KG default relation display failed', error);
                    }
                });
                actions.append(toggle);
            }
            if (options.clearFocus) {
                const clear = document.createElement('button');
                clear.type = 'button';
                clear.className = 'button';
                clear.textContent = '取消聚焦';
                clear.addEventListener('click', options.clearFocus);
                actions.append(clear);
            }
            container.append(actions);
        }
        if (!Array.isArray(item)) {
            appendEvidence(container, first);
        } else {
            for (const relation of items) {
                const details = document.createElement('details');
                details.className = 'evidence-relation';
                details.open = !options.clearFocus || (options.expanded
                    ? relation.predicate === '默认值' : relation === first);
                const summary = document.createElement('summary');
                appendRelationLabel(summary, relation);
                details.append(summary);
                appendEvidence(details, relation);
                container.append(details);
            }
        }
        container.hidden = false;
    }

    function relationButton(item, revealEvidence = false) {
        const button = document.createElement('button');
        button.className = 'relation';
        button.type = 'button';
        appendRelationLabel(button, item);
        if (item.refined_predicate && item.refined_predicate !== item.predicate) {
            const tag = document.createElement('span');
            tag.className = 'refined-tag';
            tag.textContent = item.refined_predicate;
            button.append(tag);
        }
        button.addEventListener('click', () => void selectRelation(item, revealEvidence));
        return button;
    }

    async function selectRelation(item, revealEvidence = false) {
        const view = network;
        const request = { item };
        relationSelection = request;
        showEvidence(item);
        try {
            if (view) {
                const pendingSearch = searchTimer !== null;
                clearTimeout(searchTimer);
                searchTimer = null;
                if (pendingSearch && graph) await renderGraph(item);
                if (relationSelection !== request || view !== network) return;
                let focused = await view.focusRelation(item);
                if (!focused && graph && relationSelection === request && view === network) {
                    await renderGraph(item);
                    if (relationSelection !== request || view !== network) return;
                    focused = await view.focusRelation(item);
                }
                if (relationSelection !== request || view !== network) return;
                showEvidence(item, focused ? { clearFocus: () => {
                    relationSelection = null;
                    return view.focus(null);
                } } : {});
                if (focused && window.matchMedia('(max-width: 880px)').matches) {
                    get('graph-view').scrollIntoView({ block: 'nearest' });
                    return;
                }
            }
        } catch (error) {
            console.error('KG relation focus failed', error);
        }
        if (revealEvidence && relationSelection === request) get('evidence').scrollIntoView({ block: 'nearest' });
    }

    function showRelationExamples(groups) {
        const list = get('relation-examples');
        const rows = relationStages.map(stage => {
            const row = document.createElement('li');
            row.classList.add('relation-example', stage);
            const label = document.createElement('span');
            label.className = 'relation-example-label';
            label.textContent = relationNames[stage];
            row.append(label);
            const [example] = groups[stage];
            if (example) {
                const evidence = relationSources(example).filter(source => source.kind === stage);
                row.append(relationButton({ ...example, evidence }, true));
            } else {
                const empty = document.createElement('p');
                empty.className = 'muted';
                empty.textContent = '未抽取到关系';
                row.append(empty);
            }
            return row;
        });
        list.replaceChildren(...rows);
        get('relation-examples-placeholder').hidden = true;
    }

    function listTriples(stage, triples) {
        const list = get(`${stage}-triples`);
        list.replaceChildren();
        get(`${stage}-count`).textContent = `${triples.length} 条`;
        let visible = 0;
        function showNext() {
            more.remove();
            for (const item of triples.slice(visible, visible + 30)) list.append(relationButton(item));
            visible = Math.min(visible + 30, triples.length);
            if (visible < triples.length) list.append(more);
        }
        const more = document.createElement('button');
        more.type = 'button';
        more.className = 'button';
        more.textContent = '加载更多';
        more.addEventListener('click', showNext);
        if (triples.length) {
            showNext();
            list.scrollTop = 0;
        } else {
            const empty = document.createElement('p');
            empty.className = 'muted';
            empty.textContent = '未抽取到此类关系。';
            list.append(empty);
        }
    }

    function canvasError(error) {
        network?.destroy();
        network = null;
        get('graph-placeholder').textContent = '画布组件未加载，可查看三元组或导出图谱。';
        get('graph-placeholder').hidden = false;
        get('fit-graph').disabled = true;
        console.error('KG rendering failed', error);
    }

    function matchesQuery(item, query) {
        return !query || [item.subject, item.object, item.predicate,
            ...item.evidence.flatMap(source => [source.unit || '', ...Object.values(source.scope || {})])
        ].some(value => String(value).toLocaleLowerCase().includes(query));
    }

    async function renderGraph(required) {
        updateGraphHighlightBanner(null);
        if (!graph) return;
        const filterControl = get('graph-filter');
        if (required && filterControl.value && !required.kinds.includes(filterControl.value)) filterControl.value = '';
        if (required && !matchesQuery(required, graphFilterText.trim().toLocaleLowerCase())) {
            graphFilterText = '';
            get('graph-search').value = '';
        }
        const filter = filterControl.value, query = graphFilterText.trim().toLocaleLowerCase();
        const matching = graph.edges.map((item, index) => ({ id: 'edge-' + index, item, kind: filter }))
            .filter(({ item }) => {
                if (filter && !item.kinds.includes(filter)) return false;
                if (isolatedFormulaTreeKey && !(item.evidence || []).some(ev => ev.formula_tree_id === isolatedFormulaTreeKey)) return false;
                return matchesQuery(item, query);
            });
        const shown = matching.slice(0, canvasLimit);
        if (required && matching.length > canvasLimit) {
            const selected = matching.find(({ item }) =>
                item.from === required.from && item.to === required.to && item.predicate === required.predicate);
            if (selected && !shown.includes(selected)) shown[shown.length - 1] = selected;
        }
        get('graph-note').textContent = '显示 ' + shown.length + (matching.length > canvasLimit ? ' / ' + matching.length : '') + ' 条关系';
        get('graph-placeholder').hidden = Boolean(shown.length && network);
        const toolsDisabled = !get('graph-placeholder').hidden;
        for (const id of ['fit-graph', 'zoom-in-graph', 'zoom-out-graph', 'export-graph-png', 'fullscreen-graph', 'graph-layout', 'toggle-path-finder', 'toggle-values', 'toggle-edge-labels']) {
            const btn = get(id);
            if (btn) btn.disabled = toolsDisabled;
        }
        if (!toolsDisabled) populatePathNodeOptions();
        get('graph-placeholder').textContent = shown.length ? '画布组件未加载，可查看三元组或导出图谱。'
            : (graph.edges.length ? '没有匹配的关系。' : '本次未抽取到可以构成图谱的关系。');
        const view = network;
        try {
            if (view) await view.show(shown);
        } catch (error) {
            if (network === view) canvasError(error);
        }
    }

    async function addPlaybackRelation(stage, item, state) {
        const list = get(stage + '-triples');
        list.lastElementChild?.classList.remove('relation-current');
        const row = relationButton(item);
        row.classList.add('relation-current');
        list.append(row);
        list.scrollTop = list.scrollHeight;

        const id = state.edgeIds.get(item);
        const evidence = item.evidence.filter(source => source.kind === stage);
        const existing = state.drawn.get(id);
        if (existing) {
            existing.evidence.push(...evidence);
            return;
        }
        if (!state.canvasIds.has(id)) return;
        const relation = { ...item, evidence };
        state.drawn.set(id, relation);
        state.visibleNodes.add(item.from);
        state.visibleNodes.add(item.to);
        const view = network;
        try {
            if (view) {
                await view.add({ id, item: relation, kind: stage });
                if (state.signal.aborted) return;
                get('graph-placeholder').hidden = true;
                get('fit-graph').disabled = false;
                if (!relationSelection && (state.drawn.size === 1 || state.drawn.size % 8 === 0)) await view.fit();
            }
        } catch (error) {
            if (network === view) canvasError(error);
        }
        if (!state.signal.aborted) {
            get('graph-count').textContent = state.visibleNodes.size + ' 个节点 · ' + state.drawn.size + ' 条关系';
        }
    }

    async function waitPlayback(state, delay) {
        while (!state.signal.aborted && !state.skip) {
            if (state.step) {
                state.step = false;
                return;
            }
            const elapsed = await new Promise(resolve => {
                let timer;
                const finish = passed => {
                    clearTimeout(timer);
                    state.wake = null;
                    state.signal.removeEventListener('abort', wake);
                    resolve(passed);
                };
                const wake = () => finish(false);
                state.wake = wake;
                state.signal.addEventListener('abort', wake, { once: true });
                if (!state.paused) timer = setTimeout(() => finish(true), delay);
            });
            if (elapsed) return;
        }
    }

    function updatePlaybackControls() {
        get('playback-controls').hidden = !playback;
        get('pause-playback').textContent = playback?.paused ? '继续播放' : '暂停播放';
        get('pause-playback').setAttribute('aria-pressed', String(Boolean(playback?.paused)));
    }

    async function playGraph(result, signal) {
        if (signal.aborted) return;
        const edgeIds = new Map(result.edges.map((edge, index) => [edge, `edge-${index}`]));
        const initialEdges = result.edges.slice(0, canvasLimit).map(item => ({ id: edgeIds.get(item), item }));
        if (initialEdges.length && window.G6?.Graph && window.KgG6Canvas) {
            try {
                network = new window.KgG6Canvas(get('graph-view'), result, showEvidence, graphCanvasOptions());
                await network.prepare(initialEdges);
            } catch (error) {
                if (!signal.aborted) canvasError(error);
            }
        }
        if (signal.aborted) return;
        const groups = Object.fromEntries(relationStages.map(stage => [
            stage, result.edges.filter(edge => edge.kinds.includes(stage)),
        ]));
        const count = relationStages.reduce((sum, stage) => sum + Math.min(groups[stage].length, playbackStageLimit), 0);
        const state = {
            signal, paused: false, step: false, skip: false, wake: null, edgeIds,
            canvasIds: new Set(initialEdges.map(entry => entry.id)),
            visibleNodes: new Set(), drawn: new Map(),
        };
        playback = state;
        updatePlaybackControls();
        const interval = Math.max(45, Math.min(175, Math.round(8000 / Math.max(1, count))));
        try {
            for (const stage of relationStages) {
                const items = groups[stage];
                state.stage = stage;
                get(`${stage}-card`).open = true;
                const shown = Math.min(items.length, playbackStageLimit);
                for (let index = 0; index < shown; index++) {
                    await waitPlayback(state, interval);
                    if (signal.aborted) return;
                    if (state.skip) break;
                    await addPlaybackRelation(stage, items[index], state);
                    if (signal.aborted) return;
                    get('graph-note').textContent = `正在展示${relationNames[stage]}`;
                }
                if (!items.length) listTriples(stage, items);
            }
            state.stage = 'graph';
            await waitPlayback(state, state.skip || reduceMotion ? 0 : 220);
            if (signal.aborted) return;
            graph = result;
            get('graph-count').textContent = `${graph.nodes.length} 个节点 · ${graph.edges.length} 条关系`;
            get('extraction-count').textContent = `${kind === 'all' ? '合并后' : '已抽取'} ${graph.edges.length} 条`;
            for (const stage of relationStages) listTriples(stage, groups[stage]);
            showRelationExamples(groups);
            initializeMethodAnalysis();
            const selected = relationSelection;
            await renderGraph(selected?.item);
            if (signal.aborted) return;
            if (selected && relationSelection === selected) await selectRelation(selected.item);
            if (signal.aborted) return;
            for (const id of ['graph-filter', 'graph-search', 'export-button']) get(id).disabled = !graph.edges.length;
            setStageStatus('graph', 'complete');
            setStatus(graph.edges.length ? '构建完成。点击三元组或图谱连线查看来源。' : '构建完成，未发现可抽取的关系。');
        } finally {
            if (playback === state) {
                playback = null;
                updatePlaybackControls();
            }
        }
    }

    function showDocument(event) {
        get('document-count').textContent = `${event.pages} 页 · ${event.tables} 张表`;
        if (file && /\.pdf$/i.test(file.name)) {
            pdfUrl = URL.createObjectURL(file.slice(0, file.size, 'application/pdf'));
        } else if (event.pdf) {
            const bytes = Uint8Array.from(atob(event.pdf), value => value.charCodeAt(0));
            pdfUrl = URL.createObjectURL(new Blob([bytes], { type: 'application/pdf' }));
        }
        get('document-actions').hidden = !pdfUrl;
        showWarnings(event.warnings);
    }

    function showWarnings(warnings) {
        if (warnings.length) {
            const list = get('warnings');
            for (const message of warnings) {
                const item = document.createElement('li');
                item.textContent = message;
                list.append(item);
            }
            list.hidden = false;
        }
    }

    function showExtractionMode(report, data = graph) {
        if (!report) return;
        const result = get('extraction-mode-result');
        result.replaceChildren();
        const badges = [];
        const summaryParts = [];
        const add = (text, tone = '') => badges.push({ text, tone });
        add(report.mode === 'rules' ? '纯规则模式' : '模型辅助模式', 'primary');
        const models = Object.keys(report.models || {});
        if (report.actual_inference?.column_pair_mlp_pairs) add(`本地列对模型实际推理 ${report.actual_inference.column_pair_mlp_pairs} 对`, 'good');
        for (const name of models) add(name, 'good');
        if (kind === 'table' && data?.method_evidence) {
            const tables = Object.values(data.method_evidence);
            if (tables.length) summaryParts.push(`表格 ${tables.length} 张`);
            const firstTable = tables.find(item => item?.column_model);
            if (firstTable?.column_model) {
                add(`RPCL–K-means ${firstTable.column_model.clusters} 簇`, 'good');
            }
            if (data.table_vision?.recovered_tables) {
                const tvModel = data.table_vision.model || 'Qwen2.5-VL';
                summaryParts.push(`视觉兜底 +${data.table_vision.recovered_tables} 张表`);
                add(`视觉兜底 ${tvModel} 补回 ${data.table_vision.recovered_tables} 张表`, 'good');
            }
        }
        if (kind === 'formula' && data?.method_evidence) {
            const entries = Object.values(data.method_evidence);
            if (entries.length) {
                summaryParts.push(`公式 ${entries.length} 条`);
                const counts = new Map();
                let totalVars = 0, matchedVars = 0;
                for (const item of entries) {
                    const cat = item.patent_category;
                    if (cat) counts.set(cat, (counts.get(cat) || 0) + 1);
                    for (const def of Object.values(item.variables || {})) {
                        totalVars += 1;
                        if (def?.name) matchedVars += 1;
                    }
                }
                const summary = Array.from(counts.entries()).sort((a, b) => a[0] - b[0]).map(([c, n]) => `第${c}类×${n}`).join(' / ');
                add(summary ? `公式 ${entries.length} 条（${summary}）` : `公式 ${entries.length} 条`);
                if (totalVars) add(`变量释义 ${matchedVars}/${totalVars}`, matchedVars ? 'good' : '');
            }
            const expanded = data.formula_definition_seed_expansion?.length || 0;
            const pending = data.formula_definition_review?.length || 0;
            if (expanded) add(`种子扩展 ${expanded} 条`, 'good');
            if (pending) add(`待复核释义 ${pending} 条`, 'warn');
            if (data.formula_llm?.refined_count) {
                add(`${data.formula_llm.llm_used ? 'Ollama ' : ''}${data.formula_llm.model} 细化 ${data.formula_llm.refined_count} 条`, data.formula_llm.llm_used ? 'good' : '');
            }
            if (data.formula_vision?.recovered_count) {
                const vModel = data.formula_vision.model || 'Qwen2.5-VL';
                const vText = `视觉兜底 ${vModel} 补回 ${data.formula_vision.recovered_count} 条公式`;
                summaryParts.push(`视觉兜底 +${data.formula_vision.recovered_count}`);
                add(vText, 'good');
            }
            if (data.entity_alignment?.total_formula_vars) {
                const alignedText = `实体对齐 ${data.entity_alignment.aligned_existing}/${data.entity_alignment.total_formula_vars}`;
                summaryParts.push(alignedText);
                add(alignedText, data.entity_alignment.aligned_existing ? 'good' : '');
            }
        }
        const edgeCount = data?.draft_write?.relation_count ?? data?.edges?.length ?? 0;
        if (edgeCount) summaryParts.push(`关系 ${edgeCount} 条`);
        if (data?.joint_extraction?.document_graph) {
            const dg = data.joint_extraction.document_graph;
            add(`异构文档图 ${dg.total_nodes} 节点 · ${dg.total_edges} 边`);
            if (data.joint_extraction.count) add(`跨句融合 ${data.joint_extraction.count} 条`, 'good');
        }
        if (data?.draft_write) {
            const nw = data.draft_write;
            const autoSync = data?.dataset?.automatic_sync;
            add(`${nw.saved_to_neo4j ? 'SQLite + Neo4j' : '统一草稿库'} 已写回 ${nw.relation_count} 条关系`, 'good');
            if (autoSync?.state === 'ready') {
                const modName = autoSync.ready?.dispatch ? '低碳调度' : autoSync.ready?.factor ? '碳排放因子' : '下游计算模块';
                add(`修订 v${nw.revision} · 已自动发布至${modName}`, 'good');
            } else {
                add(`草稿修订 v${nw.revision} · 仅图谱草稿`, 'primary');
            }
        }
        summaryParts.push(`${report.seconds.toFixed(1)}s`);
        add(`耗时 ${report.seconds.toFixed(2)} 秒`);

        const summaryLine = document.createElement('div');
        summaryLine.className = 'extraction-summary-line';
        summaryLine.textContent = `✓ ${summaryParts.join(' · ')}`;
        result.append(summaryLine);

        const details = document.createElement('details');
        details.className = 'extraction-details';
        const toggle = document.createElement('summary');
        toggle.textContent = '查看模型与抽取详情';
        const grid = document.createElement('div');
        grid.className = 'extraction-details-grid';
        for (const { text, tone } of badges) {
            const chip = document.createElement('span');
            chip.className = 'extraction-badge';
            if (tone) chip.dataset.tone = tone;
            chip.textContent = text;
            grid.append(chip);
        }
        details.append(toggle, grid);
        result.append(details);
        result.hidden = false;
        showWarnings(report.warnings || []);
    }

    function handleEvent(event, extractionCounts) {
        if (!processingStages.includes(event.stage) && event.stage !== 'graph') return;
        if (event.event === 'failed') {
            setStageStatus(event.stage, 'failed');
            if (relationStages.includes(event.stage)) get(`${event.stage}-count`).textContent = '失败';
            throw new Error(event.message);
        }
        if (event.event === 'started') {
            setStageStatus(event.stage, 'running');
            if (event.stage === 'pdf') {
                const name = file?.name || selectedNeo4jDataset?.source_filename || '';
                setDocumentProgress(/\.pdf$/i.test(name) ? '正在准备 PDF…' : '正在读取数据集文档…');
            } else {
                const label = `正在${stageNames[event.stage]}…`;
                setStatus(label);
                if (event.stage !== 'graph') setDocumentProgress(label);
            }
        } else if (event.event === 'activity') {
            setDocumentProgress(`正在${event.activity}…`);
        } else if (event.event === 'progress') {
            setDocumentProgress(event.activity || '读取 PDF', {
                completed: event.completed ?? event.pages_read,
                total: event.total ?? event.pages_total,
                unit: event.unit || '页',
            });
        } else if (event.event === 'completed') {
            if (event.stage === 'graph') {
                const writeInfo = event.graph?.draft_write;
                if (writeInfo) {
                    setDocumentProgress(`已写回 统一草稿库 · ${writeInfo.relation_count} 条关系`, { finished: true });
                } else {
                    clearInterval(progressTimer);
                }
                return event.graph;
            }
            setStageStatus(event.stage, 'complete');
            if (event.stage === 'pdf') {
                showDocument(event);
                setDocumentProgress('PDF 已就绪', { completed: event.pages, total: event.pages, unit: '页' });
                return;
            }
            extractionCounts.push(event.count);
            get(`${event.stage}-count`).textContent = `${event.count} 条`;
            if (event.stage === relationStages.at(-1)) {
                const total = extractionCounts.reduce((sum, count) => sum + count, 0);
                setDocumentProgress(`三元组抽取完成 · ${total} 条`, { finished: true });
            }
        }
    }

    function renderNextStepBar(datasetId) {
        const bar = get('next-step-bar');
        if (!bar || !usesNeo4jDataset || !datasetId) return;
        bar.replaceChildren();
        const dsParam = encodeURIComponent(datasetId);
        const peerKind = kind === 'table' ? 'formula' : 'table';
        const peerLabel = kind === 'table' ? '下一步：公式型关系抽取 →' : '下一步：表格型关系抽取 →';
        const toPeer = document.createElement('a');
        toPeer.href = `kg-builder.html?type=${peerKind}&dataset=${dsParam}`;
        toPeer.className = 'button next-step-link';
        toPeer.textContent = peerLabel;
        const toComplete = document.createElement('a');
        toComplete.href = `kg-builder.html?dataset=${dsParam}`;
        toComplete.className = 'button primary next-step-link';
        toComplete.textContent = '查看综合图谱草稿 →';
        bar.append(toPeer, toComplete);
        bar.hidden = false;
    }

    function syncNeo4jDatasetUI() {
        if (!usesNeo4jDataset) return;
        const select = get('neo4j-dataset-select');
        selectedNeo4jDataset = neo4jDatasets.find(ds => ds.id === select.value) || null;
        const delBtn = get('delete-neo4j-dataset');
        if (delBtn) delBtn.disabled = !selectedNeo4jDataset;
        const copyBtn = get('copy-neo4j-cypher');
        if (copyBtn) copyBtn.disabled = !selectedNeo4jDataset;
        const meta = get('neo4j-dataset-meta');
        const drop = get('drop-area');
        if (!selectedNeo4jDataset) {
            meta.textContent = neo4jDatasets.length ? '请选择一个数据集，或直接上传文件独立抽取。' : '统一草稿库 暂无实体数据集，请先到「实体抽取」创建，或直接上传文件。';
            drop.hidden = false;
            get('build-button').disabled = !file;
            get('reset-button').disabled = !file;
            return;
        }
        const relParts = [];
        if (selectedNeo4jDataset.table_relation_count) relParts.push(`表格关系 ${selectedNeo4jDataset.table_relation_count} 条`);
        if (selectedNeo4jDataset.formula_relation_count) relParts.push(`公式关系 ${selectedNeo4jDataset.formula_relation_count} 条`);
        const statusTag = selectedNeo4jDataset.complete_graph
            ? `已保存关系（${relParts.join(' · ') || '已补边'}）`
            : '仅含实体节点（待补关系边）';
        if (selectedNeo4jDataset.has_source_file) {
            meta.textContent = `实体 ${selectedNeo4jDataset.entity_count} 个 · ${statusTag} · 已关联原文档「${selectedNeo4jDataset.source_filename || '已缓存'}」，可直接抽取。`;
            drop.hidden = true;
            get('build-button').disabled = false;
            get('reset-button').disabled = false;
        } else {
            meta.textContent = `实体 ${selectedNeo4jDataset.entity_count} 个 · ${statusTag} · 该草稿未关联原文档，请在下方补充上传对应文件。`;
            drop.hidden = false;
            get('filename').textContent = file ? file.name : '补充上传该数据集对应的原文档（PDF/DOCX）';
            get('build-button').disabled = !file;
            get('reset-button').disabled = false;
        }
    }

    async function loadNeo4jDatasets(keepId = '') {
        if (!usesNeo4jDataset) return;
        const select = get('neo4j-dataset-select');
        try {
            const resp = await fetch(`${apiBase}/entity-extract/datasets`, {
                headers: { Authorization: `Bearer ${token}` },
            });
            const data = await resp.json().catch(() => ({}));
                if (resp.ok && data.revision) { if (selectedCompleteGraph) selectedCompleteGraph.revision = data.revision; if (selectedNeo4jDataset) selectedNeo4jDataset.revision = data.revision; if (graph?.dataset) graph.dataset.revision = data.revision; }
            if (!resp.ok || data.success === false) throw new Error(data.message || '读取失败');
            neo4jDatasets = data.datasets || [];
            select.replaceChildren(new Option('— 请选择 统一草稿库 实体数据集 —', ''));
            for (const ds of neo4jDatasets) {
                const tag = ds.complete_graph ? '图谱草稿' : '仅实体';
                const src = ds.has_source_file ? '含原文档' : '需补传文档';
                select.add(new Option(`${ds.name}（${ds.entity_count}实体 · ${tag} · ${src}）`, ds.id));
            }
            if (keepId && neo4jDatasets.some(ds => ds.id === keepId)) select.value = keepId;
            else if (neo4jDatasets.length) select.value = neo4jDatasets[0].id;
            syncNeo4jDatasetUI();
        } catch (err) {
            select.replaceChildren(new Option('无法连接数据集服务（可直接上传文件）', ''));
            get('neo4j-dataset-meta').textContent = err.message;
            get('drop-area').hidden = false;
        }
    }

    async function loadCompleteGraphList(keepId = '', autoOpen = false) {
        if (!isCompleteGraphMode) return;
        const select = get('neo4j-dataset-select');
        try {
            const resp = await fetch(`${apiBase}/entity-extract/datasets`, {
                headers: { Authorization: `Bearer ${token}` },
            });
            const data = await resp.json().catch(() => ({}));
                if (resp.ok && data.revision) { if (selectedCompleteGraph) selectedCompleteGraph.revision = data.revision; if (selectedNeo4jDataset) selectedNeo4jDataset.revision = data.revision; if (graph?.dataset) graph.dataset.revision = data.revision; }
            if (!resp.ok || data.success === false) throw new Error(data.message || '读取图谱草稿列表失败');
            completeGraphs = data.datasets || [];
            select.replaceChildren(new Option('— 请选择 统一草稿库 图谱草稿 —', ''));
            for (const ds of completeGraphs) {
                const tCount = ds.table_relation_count || 0;
                const fCount = ds.formula_relation_count || 0;
                select.add(new Option(`${ds.name}（${ds.complete_graph?'已构图':'待综合构建'} · 表格${tCount} · 正文${ds.text_relation_count || 0}）`, ds.id));
            }
            if (keepId && !completeGraphs.some(ds => ds.id === keepId)) throw new Error('链接中的草稿不存在或不属于当前账号，请重新选择。');
            if (keepId) select.value = keepId;
            else if (completeGraphs.length && !new URLSearchParams(location.search).has('release_id')) select.value = completeGraphs[0].id;
            syncCompleteGraphSelection();
            if (autoOpen && selectedCompleteGraph) await openSelectedCompleteGraph();
        } catch (err) {
            select.replaceChildren(new Option('读取 统一草稿库 图谱草稿失败', ''));
            selectedCompleteGraph = null;
            resetResults();
            syncCompleteGraphSelection();
            get('neo4j-dataset-meta').textContent = err.message;
            setStatus(err.message, true);
        }
    }

    function syncCompleteGraphSelection() {
        if (!isCompleteGraphMode) return;
        const select = get('neo4j-dataset-select');
        selectedCompleteGraph = completeGraphs.find(ds => ds.id === select.value) || null;
        const delBtn = get('delete-neo4j-dataset');
        if (delBtn) delBtn.disabled = !selectedCompleteGraph;
        const copyBtn = get('copy-neo4j-cypher');
        if (copyBtn) copyBtn.disabled = !selectedCompleteGraph;
        const meta = get('neo4j-dataset-meta');
        if (!selectedCompleteGraph) {
            meta.textContent = completeGraphs.length
                ? '请选择一个已保存关系的图谱草稿数据集。'
                : '统一草稿库 暂无 关系草稿 图谱草稿，请先在「表格型 / 公式型关系抽取」写入关系边。';
            get('build-button').disabled = true;
            get('reset-button').disabled = !graph;
            return;
        }
        const tCount = selectedCompleteGraph.table_relation_count || 0;
        const fCount = selectedCompleteGraph.formula_relation_count || 0;
        meta.textContent = `实体 ${selectedCompleteGraph.entity_count} 个 · 表格关系 ${tCount} 条 · 正文关系 ${selectedCompleteGraph.text_relation_count || 0} 条${selectedCompleteGraph.source_filename ? ' · 原文档：' + selectedCompleteGraph.source_filename : ''}`;
        get('build-button').disabled = false;
        get('reset-button').disabled = false;
    }

    async function openSelectedCompleteGraph() {
        if (!isCompleteGraphMode || !selectedCompleteGraph) return;
        resetResults();
        setStageStatus('pdf', 'complete');
        setStageStatus('table', 'running');
        setStageStatus('formula', 'running');
        setStatus(`正在从 统一草稿库 加载图谱草稿「${selectedCompleteGraph.name}」…`);
        get('build-button').disabled = true;
        try {
            const resp = await fetch(`${apiBase}/entity-extract/complete-graphs/${encodeURIComponent(selectedCompleteGraph.id)}`, {
                headers: { Authorization: `Bearer ${token}` },
            });
            const payload = await resp.json().catch(() => ({}));
            if (resp.ok && payload.revision) { if (selectedCompleteGraph) selectedCompleteGraph.revision = payload.revision; if (selectedNeo4jDataset) selectedNeo4jDataset.revision = payload.revision; }
                if (!resp.ok || payload.success === false) throw new Error(payload.message || '加载图谱草稿失败');
            const loaded = payload.graph;
            selectedCompleteGraph.revision = loaded.dataset.revision;
            graph = loaded;
            const groups = {
                table: loaded.edges.filter(edge => edge.kinds.includes('table')),
                formula: loaded.edges.filter(edge => edge.kinds.includes('formula')),
                text: loaded.edges.filter(edge => edge.kinds.includes('text')),
            };
            setStageStatus('table', 'complete');
            setStageStatus('formula', 'complete');
            setStageStatus('graph', 'complete');
            get('table-card').open = false;
            get('formula-card').open = false;
            listTriples('table', groups.table);
            listTriples('formula', groups.formula);
            listTriples('text', groups.text);
            get('kpi-nodes').textContent = String(loaded.nodes.length);
            get('kpi-table-edges').textContent = String(groups.table.length);
            get('kpi-formula-edges').textContent = String(groups.formula.length);
            const docName = loaded.dataset?.source_filename || loaded.dataset?.name || '—';
            get('kpi-source-doc').textContent = docName;
            get('kpi-source-doc').title = docName;
            get('graph-count').textContent = `${loaded.nodes.length} 个节点 · ${loaded.edges.length} 条关系`;
            get('extraction-count').textContent = '';
            get('document-count').textContent = `${loaded.dataset?.source_filename || loaded.dataset?.name || ''}`;

            const badgesEl = get('extraction-mode-result');
            badgesEl.replaceChildren();
            const chips = [
                { text: payload.storage?.neo4j_connected ? 'SQLite + Neo4j 已同步' : '统一草稿库（SQLite）', tone: payload.storage?.neo4j_connected ? 'good' : 'primary' },
                { text: `表格关系 ${groups.table.length} 条`, tone: groups.table.length ? 'good' : '' },
                { text: `公式关系 ${groups.formula.length} 条`, tone: groups.formula.length ? 'good' : '' },
                { text: `正文关系 ${groups.text.length} 条`, tone: groups.text.length ? 'good' : '' },
            ];
            for (const { text, tone } of chips) {
                const chip = document.createElement('span');
                chip.className = 'extraction-badge';
                if (tone) chip.dataset.tone = tone;
                chip.textContent = text;
                badgesEl.append(chip);
            }
            badgesEl.hidden = false;
            get('document-actions').hidden = !loaded.dataset?.has_source_file;

            if (loaded.edges.length && window.G6?.Graph && window.KgG6Canvas) {
                const initialEdges = loaded.edges.slice(0, canvasLimit).map((item, idx) => ({ id: `edge-${idx}`, item }));
                network = new window.KgG6Canvas(get('graph-view'), loaded, showEvidence, graphCanvasOptions());
                await network.prepare(initialEdges);
                await renderGraph();
            } else {
                await renderGraph();
            }
            for (const id of ['graph-filter', 'graph-search', 'export-button']) get(id).disabled = !loaded.edges.length;
            setStatus(loaded.edges.length
                ? '图谱草稿加载完成（尚未发布给专利模块）。点击节点或连线可聚焦高亮，双击实体节点可展开/收起关联数值。'
                : '该图谱草稿暂无关系边，请先在表格型页面抽取并写入关系。');
        } catch (err) {
            setStageStatus('graph', 'failed');
            setStatus(err.message || '无法加载图谱草稿。', true);
        } finally {
            syncCompleteGraphSelection();
        }
    }

    async function build(event) {
        event?.preventDefault();
        if (isCompleteGraphMode) {
            if (!selectedCompleteGraph) return;
            const selectedId = selectedCompleteGraph.id;
            get('build-button').disabled = true;
            setStatus('正在从原文重新构建正文、表格及公式关系，完成后保存草稿修订…');
            try {
                const form = new FormData();
                form.append('dataset_id', selectedId);
                form.append('revision', String(selectedCompleteGraph.revision));
                form.append('kind', 'all'); form.append('mode', 'hybrid');
                const response = await fetch(`${apiBase}/kg/build-from-dataset`, {method:'POST', body:form, headers:{Authorization:`Bearer ${token}`}});
                if (!response.ok) {const err = await response.json(); throw new Error(err.message || '综合构图请求失败');}
                const events = (await response.text()).trim().split('\n').filter(Boolean).map(line => JSON.parse(line));
                const failed = events.find(event => event.event === 'failed');
                if (failed) throw new Error(failed.message);
                const final = events.at(-1);
                if (final?.stage !== 'graph' || final.event !== 'completed') throw new Error('综合构图未完成，未保存成功状态');
                await loadCompleteGraphList(selectedId, true);window.dispatchEvent(new CustomEvent('kg-graph-updated',{detail:{draft_id:selectedId}}));
            } catch (error) {setStatus(error.message || '综合构图失败', true);}
            finally {syncCompleteGraphSelection();}
            return;
        }
        const useDataset = usesNeo4jDataset && Boolean(selectedNeo4jDataset);
        if (controller) return;
        if (useDataset && !selectedNeo4jDataset.has_source_file && !file) return;
        if (!useDataset && !file) return;
        resetResults();
        const active = new AbortController();
        controller = active;
        get('source-file').disabled = true;
        get('extraction-mode').disabled = true;
        if (get('neo4j-dataset-select')) get('neo4j-dataset-select').disabled = true;
        get('build-button').disabled = true;
        setStatus('');
        setDocumentProgress(useDataset ? '正在加载 统一草稿库 数据集文档…' : '正在上传文件…');
        const form = new FormData();
        if (useDataset) {
            form.append('dataset_id', selectedNeo4jDataset.id);
            form.append('revision', String(selectedNeo4jDataset.revision));
            form.append('kind', kind);
            if (file) form.append('file', file);
        } else {
            form.append('file', file);
        }
        const mode = get('extraction-mode').value;
        form.append('mode', (mode === 'hybrid-pix2text' || mode === 'hybrid-vision') ? 'hybrid' : mode);
        if (mode === 'hybrid-pix2text') form.append('formula_preprocessor', 'patent');
        if (mode === 'hybrid-vision') {
            if (kind === 'table') form.append('table_vision', 'force');
            else form.append('formula_vision', 'force');
        }
        if (!useDataset && kind !== 'all') form.append('kind', kind);
        try {
            const endpoint = useDataset ? `${apiBase}/kg/build-from-dataset` : `${apiBase}/kg/build`;
            const response = await fetch(endpoint, {
                method: 'POST', body: form, signal: active.signal,
                headers: { Authorization: `Bearer ${token}` },
            });
            if (response.status === 401) {
                localStorage.removeItem('token');
                window.location.replace('index.html');
                return;
            }
            if (!response.ok) {
                const error = await response.json().catch(() => ({}));
                if (response.status === 422 && error.msg && /token|segment|subject|signature|authorization|expired/i.test(String(error.msg))) {
                    localStorage.removeItem('token');
                    window.location.replace('index.html');
                    return;
                }
                const message = response.status === 404
                    ? '图谱构建接口不可用（HTTP 404），请确认当前网页和后端已部署同一版本。'
                    : response.status === 502 || response.status === 503 || response.status === 504
                        ? `请求没有得到后端响应（HTTP ${response.status}），可重试或检查服务状态。`
                        : error.message || error.msg || `上传失败（HTTP ${response.status}）。`;
                throw new Error(message);
            }
            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let pending = '';
            let result;
            const extractionCounts = [];
            try {
                for (;;) {
                    const { done, value } = await reader.read();
                    if (active.signal.aborted) return;
                    pending += decoder.decode(value, { stream: !done });
                    const lines = pending.split('\n');
                    pending = lines.pop();
                    for (const line of lines) if (line.trim()) result = handleEvent(JSON.parse(line), extractionCounts) ?? result;
                    if (done) break;
                }
                if (pending.trim()) result = handleEvent(JSON.parse(pending), extractionCounts) ?? result;
                if (!result) throw new Error('连接在构建完成前结束，请重新运行。');
                if (kind !== 'all' && result.kind !== kind) throw new Error('构建服务尚未支持此图谱类型，请检查前后端版本。');
            } finally {
                await reader.cancel().catch(() => {});
                reader.releaseLock();
            }
            showExtractionMode(result.extraction, result);
            await playGraph(result, active.signal);
            if (useDataset && result.draft_write) {
                const relKind = kind === 'formula' ? '公式关系边' : '表格关系边';
                const autoSync = result?.dataset?.automatic_sync;
                if (autoSync?.state === 'ready') {
                    const modName = autoSync.ready?.dispatch ? '低碳发电调度优化' : autoSync.ready?.factor ? '时空碳排放因子分析' : '下游计算模块';
                    setStatus(`关系抽取完成！已写回 ${result.draft_write.relation_count} 条${relKind}，并已自动校验发布，可直接前往「${modName}」选择此图谱。`);
                } else {
                    setStatus(`关系抽取完成！已向 统一草稿库 写回 ${result.draft_write.relation_count} 条${relKind}（当前为图谱草稿，如需用于调度/碳因子计算请附带配套业务表）。`);
                }
                renderNextStepBar(selectedNeo4jDataset.id);
                await loadNeo4jDatasets(selectedNeo4jDataset.id);
            }
        } catch (error) {
            if (!active.signal.aborted) {
                const step = document.querySelector('[data-status="running"]');
                if (step) {
                    step.dataset.status = 'failed';
                    step.removeAttribute('aria-current');
                }
                if (!get('document-progress-bar').classList.contains('complete')) {
                    const documentReady = document.querySelector('[data-stage="pdf"]').dataset.status === 'complete';
                    setDocumentProgress(documentReady ? '三元组抽取失败' : '文档处理失败', { failed: true });
                }
                setStatus(error.message || '无法完成构建。', true);
            }
        } finally {
            if (controller === active) {
                controller = null;
                get('source-file').disabled = false;
                get('extraction-mode').disabled = false;
                if (get('neo4j-dataset-select')) get('neo4j-dataset-select').disabled = false;
                if (usesNeo4jDataset) syncNeo4jDatasetUI();
                else get('build-button').disabled = !file;
            }
        }
    }

    const dropArea = get('drop-area');
    get('view-method-evidence').addEventListener('click', focusMethodAnalysis);
    get('method-evidence-select').addEventListener('change', event => showMethodAnalysis(event.target.value));
    get('source-file').addEventListener('change', event => selectFile(event.target.files[0]));
    if (get('source-file').files.length) selectFile(get('source-file').files[0]);
    for (const name of ['dragover', 'dragleave', 'drop']) {
        dropArea.addEventListener(name, event => {
            event.preventDefault();
            dropArea.classList.toggle('dragging', name === 'dragover' && !controller);
            if (name === 'drop') selectFile(event.dataTransfer.files[0]);
        });
    }
    get('reset-button').addEventListener('click', () => {
        controller?.abort();
        controller = null;
        playback = null;
        get('source-file').value = '';
        get('source-file').disabled = false;
        get('extraction-mode').disabled = false;
        selectFile(null);
    });
    get('build-form').addEventListener('submit', build);
    get('pause-playback').addEventListener('click', () => {
        if (!playback) return;
        playback.paused = !playback.paused;
        setStatus(playback.paused ? '已暂停，可点「下一条」继续逐条查看。'
            : playback.stage === 'graph' ? `正在${stageNames.graph}…` : `正在加入${relationNames[playback.stage]}…`);
        playback.wake?.();
        updatePlaybackControls();
    });
    get('step-playback').addEventListener('click', () => {
        if (!playback) return;
        playback.paused = true;
        playback.step = true;
        setStatus('单步播放。点「下一条」继续逐条查看。');
        playback.wake?.();
        updatePlaybackControls();
    });
    get('skip-playback').addEventListener('click', () => {
        if (!playback) return;
        playback.skip = true;
        playback.wake?.();
    });
    get('view-pdf').addEventListener('click', () => {
        if (isCompleteGraphMode && selectedCompleteGraph?.has_source_file) {
            void openProvenancePdf(selectedCompleteGraph.id, 0);
        } else if (pdfUrl) {
            window.open(pdfUrl, '_blank', 'noopener,noreferrer');
        }
    });
    get('fit-graph').addEventListener('click', () => {
        if (network) void network.fit();
    });

    // ---------------- Cross-Modal Conduction Path Explorer ----------------
    function nodeCategoryTag(node) {
        if (!node) return '实体';
        if (node.type === 'value') return '数值';
        const labels = node.neo4j_labels || [];
        if (labels.includes('VariableEntity') || node.category === 'variable') return '公式变量';
        if (labels.includes('TableNode') || node.category === 'table') return '表格客体';
        return '电碳因子';
    }

    function nodeDisplayName(node) {
        if (!node) return '';
        if (node.type === 'value') {
            const unit = (node.unit || '').replace(/CO2/g, 'CO₂');
            if (unit && !String(node.label).replace(/CO2/g, 'CO₂').endsWith(unit)) {
                return `${node.label}${/^[%‰]$/.test(unit) ? '' : ' '}${unit}`;
            }
        }
        return String(node.label || '');
    }

    function buildPathAdjacency() {
        const adj = new Map();
        if (!graph?.edges) return adj;
        for (const edge of graph.edges) {
            if (!edge.from || !edge.to || edge.from === edge.to) continue;
            for (const [u, v, dir] of [[edge.from, edge.to, 'fwd'], [edge.to, edge.from, 'rev']]) {
                if (!adj.has(u)) adj.set(u, new Map());
                const nbrs = adj.get(u);
                if (!nbrs.has(v)) nbrs.set(v, []);
                nbrs.get(v).push({ edge, dir });
            }
        }
        // Sort parallel edges so informative calculation/table edges come first
        const kindScore = item => {
            const kinds = item.edge.kinds || [];
            let s = 0;
            if (kinds.includes('formula')) s += 3;
            if (kinds.includes('table')) s += 2;
            if (item.edge.refined_predicate && item.edge.refined_predicate !== item.edge.predicate) s += 1;
            if (item.dir === 'fwd') s += 0.5;
            return s;
        };
        for (const nbrs of adj.values()) {
            for (const list of nbrs.values()) list.sort((a, b) => kindScore(b) - kindScore(a));
        }
        return adj;
    }

    function populatePathNodeOptions() {
        const srcSel = get('path-source-select');
        const dstSel = get('path-target-select');
        if (!srcSel || !dstSel || !graph?.nodes) return;
        const prevSrc = srcSel.value;
        const prevDst = dstSel.value;
        const degree = new Map();
        for (const edge of (graph.edges || [])) {
            degree.set(edge.from, (degree.get(edge.from) || 0) + 1);
            degree.set(edge.to, (degree.get(edge.to) || 0) + 1);
        }
        const sorted = [...graph.nodes]
            .filter(n => (degree.get(n.id) || 0) > 0)
            .sort((a, b) => {
                const aVal = a.type === 'value' ? 1 : 0;
                const bVal = b.type === 'value' ? 1 : 0;
                if (aVal !== bVal) return aVal - bVal;
                const diff = (degree.get(b.id) || 0) - (degree.get(a.id) || 0);
                return diff !== 0 ? diff : String(a.label).localeCompare(String(b.label), 'zh-CN');
            });
        const fill = (sel, placeholder) => {
            sel.replaceChildren(new Option(placeholder, ''));
            for (const n of sorted) {
                const tag = nodeCategoryTag(n);
                const label = nodeDisplayName(n);
                const short = label.length > 26 ? `${label.slice(0, 25)}…` : label;
                sel.add(new Option(`[${tag}] ${short}`, n.id));
            }
        };
        fill(srcSel, '— 请选择起点实体 —');
        fill(dstSel, '— 请选择终点实体 —');
        if (prevSrc && sorted.some(n => n.id === prevSrc)) srcSel.value = prevSrc;
        if (prevDst && sorted.some(n => n.id === prevDst)) dstSel.value = prevDst;
    }

    function summarizePathHops(hops) {
        const kinds = new Set();
        let tableCount = 0, formulaCount = 0, textCount = 0;
        for (const hop of hops) {
            const k = hop.primaryKind;
            kinds.add(k);
            if (k === 'table') tableCount += 1;
            else if (k === 'formula') formulaCount += 1;
            else textCount += 1;
        }
        return {
            hops: hops.length,
            isCrossModal: tableCount > 0 && formulaCount > 0,
            tableCount,
            formulaCount,
            textCount,
            kindCount: kinds.size,
        };
    }

    function pickBestHopEdge(candidates, preferredKind = null) {
        if (preferredKind) {
            const hit = candidates.find(c => (c.edge.kinds || []).includes(preferredKind));
            if (hit) return hit;
        }
        return candidates[0];
    }

    function findConductionPaths(sourceId, targetId, maxPaths = 3, maxDepth = 6) {
        if (!sourceId || !targetId || sourceId === targetId) return [];
        const adj = buildPathAdjacency();
        if (!adj.has(sourceId) || !adj.has(targetId)) return [];
        const found = [];
        const queue = [{ node: sourceId, nodes: [sourceId], hops: [] }];
        let shortestLen = Infinity;
        let expanded = 0;
        const maxExpansions = 4000;
        while (queue.length && expanded < maxExpansions) {
            const cur = queue.shift();
            expanded += 1;
            if (cur.hops.length > Math.min(maxDepth, shortestLen + 1)) continue;
            const nbrs = adj.get(cur.node);
            if (!nbrs) continue;
            for (const [nextId, edgeList] of nbrs.entries()) {
                if (cur.nodes.includes(nextId)) continue;
                const chosen = pickBestHopEdge(edgeList);
                const primaryKind = (chosen.edge.kinds || []).includes('formula')
                    ? 'formula'
                    : (chosen.edge.kinds || []).includes('table') ? 'table' : (chosen.edge.kinds?.[0] || 'text');
                const nextHops = [...cur.hops, { from: cur.node, to: nextId, edge: chosen.edge, dir: chosen.dir, allEdges: edgeList, primaryKind }];
                const nextNodes = [...cur.nodes, nextId];
                if (nextId === targetId) {
                    if (nextHops.length < shortestLen) shortestLen = nextHops.length;
                    found.push({ nodes: nextNodes, hops: nextHops, stats: summarizePathHops(nextHops) });
                    if (found.length >= 12) break;
                } else if (nextHops.length < Math.min(maxDepth, shortestLen + 1)) {
                    queue.push({ node: nextId, nodes: nextNodes, hops: nextHops });
                }
            }
            if (found.length >= 12) break;
        }
        found.sort((a, b) => {
            if (a.stats.isCrossModal !== b.stats.isCrossModal) return a.stats.isCrossModal ? -1 : 1;
            if (a.stats.hops !== b.stats.hops) return a.stats.hops - b.stats.hops;
            return b.stats.formulaCount - a.stats.formulaCount;
        });
        const dedup = [];
        const seen = new Set();
        for (const p of found) {
            const key = p.nodes.join('>');
            if (seen.has(key)) continue;
            seen.add(key);
            dedup.push(p);
            if (dedup.length >= maxPaths) break;
        }
        return dedup;
    }

    function findBestDemoPath() {
        if (!graph?.nodes?.length || !graph?.edges?.length) return null;
        const adj = buildPathAdjacency();
        const nodeMap = new Map(graph.nodes.map(n => [n.id, n]));
        const entityIds = [...adj.keys()]
            .filter(id => nodeMap.get(id)?.type !== 'value')
            .sort((a, b) => (adj.get(b)?.size || 0) - (adj.get(a)?.size || 0))
            .slice(0, 60);
        let best = null;
        let bestScore = -1;
        for (const startId of entityIds) {
            const visited = new Set([startId]);
            const queue = [{ node: startId, nodes: [startId], hops: [] }];
            while (queue.length) {
                const cur = queue.shift();
                if (cur.hops.length >= 2 && nodeMap.get(cur.node)?.type !== 'value') {
                    const stats = summarizePathHops(cur.hops);
                    const score = (stats.isCrossModal ? 100 : 0)
                        + (stats.hops >= 2 && stats.hops <= 4 ? 30 : 12)
                        + stats.hops * 6
                        + stats.formulaCount * 4
                        + stats.tableCount * 3;
                    if (score > bestScore) {
                        bestScore = score;
                        best = { sourceId: startId, targetId: cur.node, path: { nodes: cur.nodes, hops: cur.hops, stats } };
                    }
                }
                if (cur.hops.length >= 5) continue;
                for (const [nextId, edgeList] of (adj.get(cur.node) || new Map()).entries()) {
                    if (visited.has(nextId)) continue;
                    visited.add(nextId);
                    const chosen = pickBestHopEdge(edgeList);
                    const primaryKind = (chosen.edge.kinds || []).includes('formula')
                        ? 'formula'
                        : (chosen.edge.kinds || []).includes('table') ? 'table' : (chosen.edge.kinds?.[0] || 'text');
                    queue.push({
                        node: nextId,
                        nodes: [...cur.nodes, nextId],
                        hops: [...cur.hops, { from: cur.node, to: nextId, edge: chosen.edge, dir: chosen.dir, allEdges: edgeList, primaryKind }],
                    });
                }
            }
        }
        if (best) return best;
        // Fallback to any 1-hop entity edge
        const firstEdge = graph.edges.find(e => e.from !== e.to);
        return firstEdge ? { sourceId: firstEdge.from, targetId: firstEdge.to } : null;
    }

    function setPathPickMode(enabled) {
        pathPickMode = Boolean(enabled);
        pathPickNext = 'source';
        const btn = get('path-pick-btn');
        if (btn) {
            btn.setAttribute('aria-pressed', String(pathPickMode));
            btn.textContent = pathPickMode ? '选点中（点起点）' : '点图选点';
        }
        if (network?.setNodePickHandler) {
            network.setNodePickHandler(pathPickMode ? handleCanvasPathPick : null);
        }
    }

    function handleCanvasPathPick(nodeId) {
        if (!pathPickMode || !graph) return false;
        const srcSel = get('path-source-select');
        const dstSel = get('path-target-select');
        const btn = get('path-pick-btn');
        const node = graph.nodes.find(n => n.id === nodeId);
        const label = node ? nodeDisplayName(node) : nodeId;
        if (pathPickNext === 'source') {
            if (srcSel) srcSel.value = nodeId;
            pathPickNext = 'target';
            if (btn) btn.textContent = '选点中（点终点）';
            get('path-summary').innerHTML = `<span class="path-badge">已选起点</span> <strong>${label}</strong>，请继续点击画布上的终点节点。`;
        } else {
            if (dstSel) dstSel.value = nodeId;
            setPathPickMode(false);
            runPathQuery();
        }
        return true;
    }

    function resetPathExplorerUI(closePanel = false) {
        setPathPickMode(false);
        activePaths = [];
        activePathIdx = 0;
        if (get('path-summary')) get('path-summary').replaceChildren();
        if (get('path-tabs')) {
            get('path-tabs').replaceChildren();
            get('path-tabs').hidden = true;
        }
        if (get('path-steps')) {
            get('path-steps').replaceChildren();
            get('path-steps').hidden = true;
        }
        if (closePanel) {
            pathFinderOpen = false;
            if (get('path-explorer')) get('path-explorer').hidden = true;
            if (get('toggle-path-finder')) get('toggle-path-finder').setAttribute('aria-pressed', 'false');
        }
        if (network?.clearPathHighlight) void network.clearPathHighlight();
    }

    function renderSelectedPath(index = 0) {
        if (!activePaths.length || !graph) return;
        activePathIdx = Math.max(0, Math.min(index, activePaths.length - 1));
        const chosen = activePaths[activePathIdx];
        const nodeMap = new Map(graph.nodes.map(n => [n.id, n]));
        const summary = get('path-summary');
        const tabs = get('path-tabs');
        const stepsEl = get('path-steps');
        summary.replaceChildren();
        const badge = document.createElement('span');
        badge.className = `path-badge${chosen.stats.isCrossModal ? ' cross-modal' : ''}`;
        badge.textContent = chosen.stats.isCrossModal ? '跨模态传导路径' : '最短传导路径';
        const parts = [`共 ${chosen.stats.hops} 跳`];
        if (chosen.stats.tableCount) parts.push(`表格关系 ${chosen.stats.tableCount} 条`);
        if (chosen.stats.formulaCount) parts.push(`公式关系 ${chosen.stats.formulaCount} 条`);
        if (chosen.stats.textCount) parts.push(`普通关系 ${chosen.stats.textCount} 条`);
        const info = document.createElement('span');
        info.textContent = `${parts.join(' · ')}（点击下方步骤卡片可定位该条完整依据）`;
        summary.append(badge, info);

        tabs.replaceChildren();
        if (activePaths.length > 1) {
            activePaths.forEach((p, idx) => {
                const tab = document.createElement('button');
                tab.type = 'button';
                tab.className = `path-tab${idx === activePathIdx ? ' active' : ''}`;
                tab.textContent = `路径 ${idx + 1} · ${p.stats.hops} 跳${p.stats.isCrossModal ? '（跨模态）' : ''}`;
                tab.addEventListener('click', () => renderSelectedPath(idx));
                tabs.append(tab);
            });
            tabs.hidden = false;
        } else {
            tabs.hidden = true;
        }

        stepsEl.replaceChildren();
        chosen.hops.forEach((hop, idx) => {
            const card = document.createElement('li');
            card.className = `path-step-card kind-${hop.primaryKind}`;
            const head = document.createElement('div');
            head.className = 'path-step-head';
            const num = document.createElement('span');
            num.className = 'path-step-num';
            num.textContent = String(idx + 1);
            const kindTag = document.createElement('span');
            kindTag.className = 'path-step-kind';
            kindTag.textContent = hop.primaryKind === 'formula' ? '公式依据' : hop.primaryKind === 'table' ? '表格依据' : '文本依据';
            head.append(num, kindTag);

            const chain = document.createElement('div');
            chain.className = 'path-step-chain';
            const fromLabel = nodeDisplayName(nodeMap.get(hop.from));
            const toLabel = nodeDisplayName(nodeMap.get(hop.to));
            const relText = hop.edge.refined_predicate || hop.edge.predicate || '关联';
            const relPill = document.createElement('span');
            relPill.className = 'path-step-rel';
            relPill.textContent = hop.dir === 'fwd' ? `— ${relText} →` : `← ${relText} —`;
            chain.append(document.createTextNode(fromLabel), relPill, document.createTextNode(toLabel));

            const evBox = document.createElement('div');
            evBox.className = 'path-step-evidence';
            const sources = relationSources(hop.edge);
            const primaryEv = sources.find(s => s.kind === hop.primaryKind) || sources[0] || {};
            if (hop.primaryKind === 'formula') {
                const latex = (primaryEv.formula_latex || '').trim();
                if (latex) {
                    const mathEl = document.createElement('div');
                    mathEl.className = 'path-step-formula';
                    if (!renderLatex(mathEl, latex, false)) mathEl.textContent = latex;
                    evBox.append(mathEl);
                }
                const meta = [];
                if (primaryEv.page) meta.push(`第 ${primaryEv.page} 页`);
                if (primaryEv.derivation) meta.push(primaryEv.derivation);
                if (primaryEv.refined_reason) meta.push(primaryEv.refined_reason);
                if (meta.length) {
                    const p = document.createElement('div');
                    p.textContent = meta.join(' · ');
                    evBox.append(p);
                }
            } else {
                const meta = [];
                if (primaryEv.page) meta.push(`第 ${primaryEv.page} 页`);
                if (primaryEv.table) meta.push(`表 ${primaryEv.table}`);
                if (primaryEv.row) meta.push(`第 ${primaryEv.row} 行`);
                if (primaryEv.column) meta.push(`列「${primaryEv.column}」`);
                if (primaryEv.unit) meta.push(`单位 ${primaryEv.unit}`);
                if (meta.length) {
                    const p = document.createElement('div');
                    p.textContent = meta.join(' · ');
                    evBox.append(p);
                }
                if (primaryEv.text) {
                    const snippet = document.createElement('div');
                    snippet.textContent = primaryEv.text.length > 72 ? `${primaryEv.text.slice(0, 70)}…` : primaryEv.text;
                    evBox.append(snippet);
                }
            }

            card.append(head, chain, evBox);
            card.addEventListener('click', () => {
                showEvidence(hop.edge);
                get('evidence')?.scrollIntoView({ block: 'nearest' });
            });
            stepsEl.append(card);
        });
        stepsEl.hidden = false;

        const pairs = chosen.hops.map(h => [h.from, h.to]);
        if (network?.highlightPath) {
            void network.highlightPath(chosen.nodes, pairs);
        }
    }

    function runPathQuery() {
        const srcId = get('path-source-select')?.value || '';
        const dstId = get('path-target-select')?.value || '';
        const summary = get('path-summary');
        if (!srcId || !dstId) {
            summary.innerHTML = '<span class="path-badge warn">提示</span> 请先选择起点实体和终点实体（或点击「示例路径」自动演示）。';
            return;
        }
        if (srcId === dstId) {
            summary.innerHTML = '<span class="path-badge warn">提示</span> 起点与终点不能相同，请选择两个不同的实体节点。';
            return;
        }
        const paths = findConductionPaths(srcId, dstId, 3, 6);
        activePaths = paths;
        if (!paths.length) {
            if (get('path-tabs')) get('path-tabs').hidden = true;
            if (get('path-steps')) get('path-steps').hidden = true;
            summary.innerHTML = '<span class="path-badge warn">未连通</span> 当前图谱中这两个节点 6 跳内暂无连通传导路径，可换选其他实体或点击「示例路径」。';
            if (network?.clearPathHighlight) void network.clearPathHighlight();
            return;
        }
        renderSelectedPath(0);
    }

    get('toggle-path-finder')?.addEventListener('click', () => {
        pathFinderOpen = !pathFinderOpen;
        const box = get('path-explorer');
        const btn = get('toggle-path-finder');
        if (box) box.hidden = !pathFinderOpen;
        if (btn) btn.setAttribute('aria-pressed', String(pathFinderOpen));
        if (pathFinderOpen) {
            populatePathNodeOptions();
            if (!activePaths.length) {
                get('path-summary').textContent = '选择起点与终点实体（或点击「示例路径」），高亮最短传导路径并查看沿途公式与表格依据。';
            }
        } else {
            resetPathExplorerUI(false);
        }
    });
    get('path-close-btn')?.addEventListener('click', () => resetPathExplorerUI(true));
    get('path-clear-btn')?.addEventListener('click', () => {
        if (get('path-source-select')) get('path-source-select').value = '';
        if (get('path-target-select')) get('path-target-select').value = '';
        resetPathExplorerUI(false);
        get('path-summary').textContent = '已清除路径高亮。';
    });
    get('path-swap-btn')?.addEventListener('click', () => {
        const s = get('path-source-select');
        const t = get('path-target-select');
        if (!s || !t) return;
        [s.value, t.value] = [t.value, s.value];
        if (s.value && t.value) runPathQuery();
    });
    get('path-pick-btn')?.addEventListener('click', () => setPathPickMode(!pathPickMode));
    get('path-run-btn')?.addEventListener('click', runPathQuery);
    get('path-demo-btn')?.addEventListener('click', () => {
        const demo = findBestDemoPath();
        if (!demo) {
            get('path-summary').innerHTML = '<span class="path-badge warn">无示例</span> 当前图谱暂无可探索的连通路径。';
            return;
        }
        populatePathNodeOptions();
        if (get('path-source-select')) get('path-source-select').value = demo.sourceId;
        if (get('path-target-select')) get('path-target-select').value = demo.targetId;
        runPathQuery();
    });
    get('graph-layout')?.addEventListener('change', event => {
        graphLayout = event.target.value || 'force';
        if (network?.setLayout) void network.setLayout(graphLayout);
    });
    get('toggle-values')?.addEventListener('click', () => {
        collapseValues = !collapseValues;
        if (network?.setCollapseValues) void network.setCollapseValues(collapseValues);
    });
    get('toggle-edge-labels')?.addEventListener('click', () => {
        showEdgeLabels = !showEdgeLabels;
        const btn = get('toggle-edge-labels');
        if (btn) btn.setAttribute('aria-pressed', String(showEdgeLabels));
        if (network?.setShowEdgeLabels) void network.setShowEdgeLabels(showEdgeLabels);
    });
    get('toggle-graph-theme')?.addEventListener('click', () => {
        graphTheme = graphTheme === 'dark' ? 'light' : 'dark';
        localStorage.setItem('kg_graph_theme', graphTheme);
        applyGraphThemeUI();
        if (network?.setTheme) void network.setTheme(graphTheme);
    });
    function handleLegendToggle(item) {
        if (!item) return;
        const nodeFilter = item.dataset.nodeFilter;
        const edgeFilter = item.dataset.edgeFilter;
        if (!nodeFilter && !edgeFilter) return;
        const set = nodeFilter ? hiddenNodeTypes : hiddenEdgeTypes;
        const key = nodeFilter || edgeFilter;
        const isHidden = set.has(key);
        if (isHidden) set.delete(key);
        else set.add(key);
        item.classList.toggle('is-off', !isHidden);
        item.setAttribute('aria-pressed', String(isHidden));
        if (network?.setVisibilityFilter) {
            void network.setVisibilityFilter({ hiddenNodeTypes, hiddenEdgeTypes });
        }
    }
    for (const legendId of ['node-legend', 'edge-legend']) {
        const el = get(legendId);
        if (!el) continue;
        el.addEventListener('click', event => handleLegendToggle(event.target.closest('li')));
        el.addEventListener('keydown', event => {
            if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                handleLegendToggle(event.target.closest('li'));
            }
        });
    }
    get('zoom-in-graph')?.addEventListener('click', () => {
        if (network?.zoomBy) void network.zoomBy(1.22);
    });
    get('zoom-out-graph')?.addEventListener('click', () => {
        if (network?.zoomBy) void network.zoomBy(0.82);
    });
    get('export-graph-png')?.addEventListener('click', () => {
        if (!network?.exportPng) return;
        const base = file?.name || selectedCompleteGraph?.name || selectedNeo4jDataset?.name || '电碳知识图谱';
        void network.exportPng(`${base.replace(/\.[^.]+$/, '')}-图谱.png`);
    });
    get('fullscreen-graph')?.addEventListener('click', () => {
        const panel = document.querySelector('.graph-panel');
        if (!panel) return;
        if (document.fullscreenElement === panel) void document.exitFullscreen();
        else void panel.requestFullscreen?.();
    });
    document.addEventListener('fullscreenchange', () => {
        const btn = get('fullscreen-graph');
        if (btn) btn.textContent = document.fullscreenElement ? '退出全屏' : '全屏';
        if (network) setTimeout(() => void network.fit(), 120);
    });
    get('graph-filter').addEventListener('change', () => {
        relationSelection = null;
        clearTimeout(searchTimer);
        searchTimer = null;
        void renderGraph();
    });
    get('graph-search').addEventListener('input', event => {
        relationSelection = null;
        clearTimeout(searchTimer);
        graphFilterText = event.target.value;
        searchTimer = setTimeout(() => {
            searchTimer = null;
            void renderGraph();
        }, 180);
    });
    get('neo4j-dataset-select')?.addEventListener('change', () => {
        if (isCompleteGraphMode) {
            syncCompleteGraphSelection();
            if (selectedCompleteGraph) void openSelectedCompleteGraph();
            return;
        }
        file = null;
        get('source-file').value = '';
        syncNeo4jDatasetUI();
    });
    get('copy-neo4j-cypher')?.addEventListener('click', async () => {
        const target = isCompleteGraphMode ? selectedCompleteGraph : selectedNeo4jDataset;
        if (!target) return;
        const safeId = String(target.id || '').replace(/'/g, "\\'");
        const relPattern = kind === 'table'
            ? 'TABLE_RELATION'
            : kind === 'formula'
                ? 'FORMULA_RELATION|CROSS_MODAL_LINK'
                : 'TABLE_RELATION|FORMULA_RELATION|CROSS_MODAL_LINK';
        const cypher = `MATCH (s:CarbonEntity {dataset_id: '${safeId}'})-[r:${relPattern}]->(o:CarbonEntity {dataset_id: '${safeId}'})\nRETURN s, r, o`;
        const btn = get('copy-neo4j-cypher');
        try {
            if (navigator.clipboard?.writeText) {
                await navigator.clipboard.writeText(cypher);
            } else {
                const ta = document.createElement('textarea');
                ta.value = cypher;
                ta.style.position = 'fixed';
                ta.style.opacity = '0';
                document.body.append(ta);
                ta.select();
                document.execCommand('copy');
                ta.remove();
            }
            if (btn) {
                btn.textContent = '✓ 已复制';
                setTimeout(() => { btn.textContent = '复制 Cypher'; }, 1600);
            }
            setStatus(`已复制「${target.name}」的 统一草稿库 Cypher 查询语句，可直接粘贴到 统一草稿库 Browser 运行。`);
        } catch {
            setStatus('复制失败，请检查浏览器剪贴板权限。', true);
        }
    });
    get('refresh-neo4j-datasets')?.addEventListener('click', () => {
        if (isCompleteGraphMode) void loadCompleteGraphList(selectedCompleteGraph?.id || '', false);
        else void loadNeo4jDatasets(selectedNeo4jDataset?.id || '');
    });
    get('delete-neo4j-dataset')?.addEventListener('click', async () => {
        const target = isCompleteGraphMode ? selectedCompleteGraph : selectedNeo4jDataset;
        if (!target) return;
        if (!window.confirm(`确定要从 统一草稿库 中移除（保留来源与修订历史）数据集「${target.name}」及其所有实体与关系边吗？`)) return;
        try {
            const resp = await fetch(`${apiBase}/entity-extract/datasets/${encodeURIComponent(target.id)}`, {
                method: 'DELETE',
                headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
                body: JSON.stringify({ revision: target.revision }),
            });
            const data = await resp.json().catch(() => ({}));
                if (resp.ok && data.revision) { if (selectedCompleteGraph) selectedCompleteGraph.revision = data.revision; if (selectedNeo4jDataset) selectedNeo4jDataset.revision = data.revision; if (graph?.dataset) graph.dataset.revision = data.revision; }
            if (!resp.ok || data.success === false) throw new Error(data.message || '删除数据集失败');
            resetResults();
            setStatus(`已从 统一草稿库 删除数据集「${target.name}」。`);
            if (isCompleteGraphMode) await loadCompleteGraphList('', true);
            else await loadNeo4jDatasets('');
        } catch (err) {
            setStatus(err.message || '删除数据集失败', true);
        }
    });
    if (usesNeo4jDataset) void loadNeo4jDatasets(initialDatasetId);
    if (isCompleteGraphMode) void loadCompleteGraphList(initialDatasetId, true);
    get('export-button').addEventListener('click', () => {
        if (!graph) return;
        const baseName = file?.name || selectedCompleteGraph?.name || selectedNeo4jDataset?.name || 'neo4j-dataset';
        const contents = JSON.stringify({ document: baseName, ...graph }, null, 2);
        const url = URL.createObjectURL(new Blob([contents], { type: 'application/json' }));
        const link = document.createElement('a');
        link.href = url;
        const suffix = kind === 'all' ? 'kg' : `${kind}-kg`;
        link.download = `${baseName.replace(/\.[^.]+$/, '')}-${suffix}.json`;
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
})();
