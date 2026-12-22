(() => {
    const get = id => document.getElementById(id);
    const token = localStorage.getItem('token');
    if (!token) {
        window.location.replace('index.html');
        return;
    }

    const apiBase = window.APP_CONFIG?.coreApiBaseUrl || `${window.location.origin}/api`;
    const CATEGORY_META = {
        factor: { title: '电碳因子实体', sub: '普通实体' },
        variable: { title: '电碳变量实体', sub: '公式型实体' },
        table: { title: '电碳表格节点', sub: '附表参数节点' },
    };
    const CATEGORY_ORDER = ['all', 'factor', 'variable', 'table'];

    let entities = [];
    let datasets = [];
    let activeCategory = 'all';
    let previewUrl = null;
    let previewKind = ''; // 'pdf' | 'image' | ''
    let sourceFileId = '';
    let extractionRunId = '';
    let loadedRevision = null;
    let sourceFilename = '';
    let companionFiles = [];
    let writtenLocked = false;
    let busy = false;

    const sourceText = get('source-text');
    const targetDataset = get('target-dataset');
    const datasetName = get('dataset-name');
    const datasetCategory = get('dataset-category');
    const datasetDesc = get('dataset-desc');

    function setStep(step) {
        for (const li of document.querySelectorAll('.pipeline li[data-step]')) {
            const num = Number(li.dataset.step);
            if (num < step) li.dataset.status = 'complete';
            else if (num === step) li.dataset.status = 'running';
            else delete li.dataset.status;
        }
    }

    function showStatus(id, message, error = false) {
        const el = get(id);
        el.textContent = message;
        el.dataset.error = String(error);
        el.hidden = !message;
    }

    async function apiFetch(path, options = {}) {
        const headers = { Authorization: `Bearer ${token}`, ...(options.headers || {}) };
        const response = await fetch(`${apiBase}/entity-extract${path}`, { ...options, headers });
        const payload = await response.json().catch(() => ({}));
        if (response.status === 401 || (response.status === 422 && payload.msg && !payload.message)) {
            localStorage.removeItem('token');
            window.location.replace('index.html');
            throw new Error('登录状态已失效。');
        }
        if (!response.ok || payload.success === false) {
            throw new Error(payload.message || `请求失败（HTTP ${response.status}）。`);
        }
        return payload;
    }

    function updateStoragePill(storage) {
        if (!storage) return;
        const pill = get('storage-pill');
        if (storage.neo4j_connected) {
            pill.textContent = 'SQLite + Neo4j 已同步';
            pill.dataset.tone = 'good';
        } else {
            pill.textContent = '统一草稿库（SQLite）';
            pill.dataset.tone = 'good';
        }
        pill.title = storage.message || '已保存至本地统一草稿库（SQLite 主库）。';
    }

    function formatEntityName(entity) {
        const span = document.createElement('span');
        if (entity.category === 'variable') {
            const brace = entity.name.match(/^([A-Za-zΑ-Ωα-ω][A-Za-z0-9]*)_\{([^{}]+)\}$/);
            if (brace) {
                span.append(document.createTextNode(brace[1]));
                const sub = document.createElement('sub');
                sub.textContent = brace[2];
                span.append(sub);
                return span;
            }
            if (/^[A-Za-zΑ-Ωα-ω][A-Za-z0-9]*_[A-Za-z0-9_]+$/.test(entity.name)) {
                const idx = entity.name.indexOf('_');
                span.append(document.createTextNode(entity.name.slice(0, idx)));
                const sub = document.createElement('sub');
                sub.textContent = entity.name.slice(idx + 1).replaceAll('_', ',');
                span.append(sub);
                return span;
            }
            const zhSub = entity.name.match(/^([A-Za-zΑ-Ωα-ω]{1,4})([\u4e00-\u9fff]{1,4})$/);
            if (zhSub) {
                span.append(document.createTextNode(zhSub[1]));
                const sub = document.createElement('sub');
                sub.textContent = zhSub[2];
                span.append(sub);
                return span;
            }
        }
        if (entity.category === 'table') {
            span.textContent = entity.name.replace(/^[\[【]表[^\]】]{1,22}[\]】]\s*/, '').replace(/\s*\|\s*/g, ' · ');
            return span;
        }
        span.textContent = entity.name;
        return span;
    }

    function selectedEntities() {
        return entities.filter(item => item.selected !== false);
    }

    function updateCountsAndSummary() {
        const counts = { all: entities.length, factor: 0, variable: 0, table: 0 };
        for (const item of entities) counts[item.category] = (counts[item.category] || 0) + 1;
        for (const key of CATEGORY_ORDER) get(`count-${key}`).textContent = String(counts[key]);
        get('extracted-count').textContent = String(entities.length);

        const picked = selectedEntities();
        const fCount = picked.filter(e => e.category === 'factor').length;
        const vCount = picked.filter(e => e.category === 'variable').length;
        const tCount = picked.filter(e => e.category === 'table').length;
        const summary = get('write-summary');
        const isOverwrite = Boolean(targetDataset.value);
        const saveBtn = get('save-dataset');
        if (writtenLocked) {
            summary.textContent = '当前抽取结果已写入统一图谱库。如需继续插入，请先在左侧导入新文档或重新输入文本并抽取。';
            saveBtn.disabled = true;
            saveBtn.textContent = '✓ 已写入统一图谱库（导入新文档后解锁）';
            return;
        }
        saveBtn.textContent = isOverwrite ? '↻ 保存新修订至统一图谱库' : '＋ 创建并写入统一图谱库';
        if (!picked.length) {
            summary.textContent = '完成左侧三类实体抽取后，即可一键写入统一图谱库。';
        } else {
            summary.textContent = `准备${isOverwrite ? '覆盖写入' : '创建写入'} ${picked.length} 个已勾选实体（电碳因子 ${fCount} · 变量 ${vCount} · 表格节点 ${tCount}）。`;
        }
        saveBtn.disabled = busy || !picked.length || !datasetName.value.trim();
    }

    function renderEntities() {
        const container = get('entity-results');
        container.replaceChildren();
        for (const tab of get('category-tabs').querySelectorAll('.ee-tab')) {
            tab.dataset.active = String(tab.dataset.cat === activeCategory);
        }
        if (!entities.length) {
            const empty = document.createElement('div');
            empty.className = 'ee-empty';
            empty.innerHTML = '<strong>等待执行实体抽取</strong><p>在左侧输入文本并点击「自动抽取三类实体」，将在此分类展示普通实体、公式型实体与表格节点实体。</p>';
            container.append(empty);
            updateCountsAndSummary();
            return;
        }

        const groups = activeCategory === 'all' ? ['factor', 'variable', 'table'] : [activeCategory];
        let renderedAny = false;
        for (const cat of groups) {
            const rows = entities.filter(item => item.category === cat);
            if (!rows.length) continue;
            renderedAny = true;
            const meta = CATEGORY_META[cat];
            const section = document.createElement('div');
            section.className = `ee-group ${cat}`;
            const head = document.createElement('div');
            head.className = 'ee-group-head';
            head.innerHTML = `<span><i class="ee-dot ${cat}"></i> ${meta.title} <small>(${meta.sub})</small></span><span>${rows.length} 个</span>`;
            const list = document.createElement('div');
            list.className = 'ee-card-list';

            for (const item of rows) {
                const card = document.createElement('div');
                card.className = `ee-entity-card${item.selected === false ? ' unchecked' : ''}`;

                const main = document.createElement('label');
                main.className = 'ee-entity-main';
                const cb = document.createElement('input');
                cb.type = 'checkbox';
                cb.checked = item.selected !== false;
                cb.addEventListener('change', () => {
                    item.selected = cb.checked;
                    card.classList.toggle('unchecked', !cb.checked);
                    updateCountsAndSummary();
                });

                const textBox = document.createElement('div');
                textBox.className = 'ee-entity-text';
                const nameEl = document.createElement('div');
                nameEl.className = 'ee-entity-name';
                nameEl.append(formatEntityName(item));
                const descEl = document.createElement('div');
                descEl.className = 'ee-entity-desc';
                const descParts = [item.description, item.unit ? `(${item.unit})` : ''].filter(Boolean);
                descEl.textContent = descParts.join(' ') || '已识别实体';
                textBox.append(nameEl, descEl);
                main.append(cb, textBox);

                const actions = document.createElement('div');
                actions.className = 'ee-entity-actions';
                const editBtn = document.createElement('button');
                editBtn.type = 'button';
                editBtn.className = 'button ee-btn-sm';
                editBtn.textContent = '编辑';
                editBtn.addEventListener('click', () => {
                    const nextName = window.prompt('修改实体名称：', item.name);
                    if (nextName === null) return;
                    const trimmed = nextName.trim();
                    if (trimmed) item.name = trimmed;
                    const nextDesc = window.prompt('修改实体含义/说明：', item.description || '');
                    if (nextDesc !== null) item.description = nextDesc.trim();
                    renderEntities();
                });

                const delBtn = document.createElement('button');
                delBtn.type = 'button';
                delBtn.className = 'button ee-btn-sm ee-danger';
                delBtn.textContent = '移除';
                delBtn.addEventListener('click', () => {
                    entities = entities.filter(e => e !== item);
                    renderEntities();
                });
                actions.append(editBtn, delBtn);

                card.append(main, actions);
                list.append(card);
            }
            section.append(head, list);
            container.append(section);
        }

        if (!renderedAny) {
            const empty = document.createElement('div');
            empty.className = 'ee-empty';
            empty.innerHTML = '<strong>该分类暂无实体</strong><p>点击上方其他分类标签或「全部实体」查看全部抽取结果。</p>';
            container.append(empty);
        }
        updateCountsAndSummary();
    }

    function syncDatasetModeUI() {
        const id = targetDataset.value;
        const found = datasets.find(item => item.id === id);
        const banner = get('dataset-banner');
        const modeTag = get('dataset-mode-tag');
        const heading = get('dataset-heading');
        const saveBtn = get('save-dataset');
        const bar = get('existing-dataset-bar');

        if (found) {
            banner.dataset.mode = 'overwrite';
            modeTag.textContent = '修订模式';
            modeTag.dataset.tone = 'warn';
            heading.textContent = '保存新修订至统一图谱库';
            saveBtn.dataset.mode = 'overwrite';
            saveBtn.textContent = '↻ 保存新修订至统一图谱库';
            datasetName.value = found.name || '';
            datasetCategory.value = found.category || 'mixed';
            datasetDesc.value = found.description || '';
            get('existing-dataset-meta').textContent = `已存 ${found.entity_count ?? 0} 个实体 · 更新于 ${found.updated_at || '—'}`;
            bar.hidden = false;
        } else {
            banner.dataset.mode = 'create';
            modeTag.textContent = '新建模式';
            modeTag.dataset.tone = 'good';
            heading.textContent = '写入统一图谱库';
            saveBtn.dataset.mode = 'create';
            saveBtn.textContent = '＋ 创建并写入统一图谱库';
            bar.hidden = true;
        }
        updateCountsAndSummary();
    }

    function renderDatasetOptions(keepSelectedId = '') {
        targetDataset.replaceChildren(new Option('＋ 直接创建新数据集（默认）', ''));
        for (const ds of datasets) {
            const label = `${ds.name}（${ds.entity_count ?? 0} 个实体 · ${(ds.updated_at || '').slice(0, 10)}）`;
            targetDataset.add(new Option(label, ds.id));
        }
        if (keepSelectedId && datasets.some(d => d.id === keepSelectedId)) {
            targetDataset.value = keepSelectedId;
        } else {
            targetDataset.value = '';
        }
        get('dataset-count').textContent = String(datasets.length);
        syncDatasetModeUI();
    }

    async function refreshDatasets(keepId = '') {
        try {
            const data = await apiFetch('/datasets');
            datasets = data.datasets || [];
            updateStoragePill(data.storage);
            renderDatasetOptions(keepId);
        } catch (err) {
            showStatus('dataset-status', err.message, true);
        }
    }

    async function loadInitialStatus() {
        try {
            const info = await apiFetch('/status');
            updateStoragePill(info.storage);
            get('extract-model-hint').textContent = info.llm_model
                ? `抽取方式：${info.llm_model}`
                : '抽取模型：电碳领域规则引擎';
            await refreshDatasets();
        } catch (err) {
            showStatus('extract-status', err.message, true);
        }
    }

    async function runExtract() {
        const text = sourceText.value.trim();
        if (!text) {
            showStatus('extract-status', '请先输入源文本或导入文档。', true);
            return;
        }
        busy = true;
        get('run-extract').disabled = true;
        get('run-extract').textContent = '正在抽取三类实体…';
        showStatus('extract-status', '');
        try {
            const data = await apiFetch('/extract', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text }),
            });
            extractionRunId = data.extraction_run_id || "";
            entities = (data.entities || []).map(item => ({ ...item, selected: true }));
            writtenLocked = false;
            activeCategory = 'all';
            renderEntities();
            showStatus('dataset-status', '');
            setStep(entities.length ? 2 : 1);
            if (!targetDataset.value && !datasetName.value.trim()) {
                datasetName.value = `电碳实体数据集_${new Date().toISOString().slice(0, 10)}`;
            }
            const note = data.fallback_reason
                ? `（${data.fallback_reason}）`
                : `（模型：${data.model}）`;
            showStatus('extract-status', `抽取完成：共 ${entities.length} 个实体${note}`);
            updateCountsAndSummary();
        } catch (err) {
            showStatus('extract-status', err.message, true);
        } finally {
            busy = false;
            get('run-extract').disabled = false;
            get('run-extract').textContent = '开始抽取三类实体';
            updateCountsAndSummary();
        }
    }

    async function saveDataset() {
        const picked = selectedEntities();
        if (!picked.length) return;
        const name = datasetName.value.trim();
        if (!name) {
            showStatus('dataset-status', '请填写数据集名称。', true);
            return;
        }
        const overwriteId = targetDataset.value;
        busy = true;
        get('save-dataset').disabled = true;
        showStatus('dataset-status', '');
        try {
            const path = overwriteId ? `/datasets/${encodeURIComponent(overwriteId)}` : '/datasets';
            const method = overwriteId ? 'PUT' : 'POST';
            const data = await apiFetch(path, {
                method,
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name,
                    category: datasetCategory.value,
                    description: datasetDesc.value.trim(),
                    entities: picked.map(({ selected, ...rest }) => rest),
                    source_text: sourceText.value.trim(),
                    source_file_id: sourceFileId,
                    source_filename: sourceFilename,
                    companion_file_ids: companionFiles.map(item => item.source_file_id),
                    revision: datasets.find(d => d.id === overwriteId)?.revision,
                    extraction_run_id: extractionRunId || undefined,
                }),
            });
            updateStoragePill(data.storage);
            writtenLocked = true;
            setStep(3);
            const targetLabel = data.storage?.neo4j_connected ? '统一图谱库（SQLite + Neo4j）' : '统一图谱库';
            const statusEl = get('dataset-status');
            statusEl.dataset.error = 'false';
            statusEl.hidden = false;
            statusEl.replaceChildren();
            const title = document.createElement('strong');
            title.textContent = `✓ ${overwriteId ? '保存新修订成功' : '写入成功'} · 已存入${targetLabel}`;
            const detail = document.createElement('div');
            const companionNote = companionFiles.length
                ? `（已自动附带 ${companionFiles.length} 份配套业务表，完成表格抽取后将自动就绪于低碳调度 / 碳排放因子模块）`
                : '';
            detail.textContent = `数据集「${data.dataset.name}」共写入 ${data.dataset.entity_count} 个实体${companionNote}。可直接进入下一步抽取表格型或公式型关系，再查看综合图谱：`;
            const nextSteps = document.createElement('div');
            nextSteps.className = 'ee-next-steps';
            const dsParam = encodeURIComponent(data.dataset.id);
            const toTable = document.createElement('a');
            toTable.href = `kg-builder.html?type=table&dataset=${dsParam}`;
            toTable.className = 'button ee-btn-sm ee-next-link';
            toTable.textContent = '下一步：表格型关系抽取 →';
            const toFormula = document.createElement('a');
            toFormula.href = `kg-builder.html?type=formula&dataset=${dsParam}`;
            toFormula.className = 'button ee-btn-sm ee-next-link';
            toFormula.textContent = '下一步：公式型关系抽取 →';
            const toComplete = document.createElement('a');
            toComplete.href = `kg-builder.html?dataset=${dsParam}`;
            toComplete.className = 'button ee-btn-sm ee-next-link';
            toComplete.textContent = '查看综合图谱草稿 →';
            nextSteps.append(toTable, toFormula, toComplete);
            statusEl.append(title, detail, nextSteps);
            if (data.storage?.neo4j_connected) {
                const link = document.createElement('a');
                link.href = 'http://127.0.0.1:7474';
                link.target = '_blank';
                link.rel = 'noopener noreferrer';
                link.className = 'ee-neo4j-link';
                link.textContent = '打开 Neo4j Browser (127.0.0.1:7474) →';
                statusEl.append(link);
            }
            loadedRevision = data.dataset.revision;
            await refreshDatasets(data.dataset.id);
        } catch (err) {
            showStatus('dataset-status', err.message, true);
        } finally {
            busy = false;
            updateCountsAndSummary();
        }
    }

    async function loadExistingEntities() {
        const id = targetDataset.value;
        if (!id) return;
        try {
            const data = await apiFetch(`/datasets/${encodeURIComponent(id)}`);
            loadedRevision = data.dataset.revision;
            sourceFileId = data.dataset.source_file_id || '';
            sourceFilename = data.dataset.source_filename || '';
            sourceText.value = data.dataset.source_text || '';
            extractionRunId = '';
            entities = (data.dataset.entities || []).map(item => ({ ...item, selected: true }));
            activeCategory = 'all';
            renderEntities();
            setStep(2);
            showStatus('dataset-status', `已加载「${data.dataset.name}」中已存储的 ${entities.length} 个实体。`);
        } catch (err) {
            showStatus('dataset-status', err.message, true);
        }
    }

    async function deleteExistingDataset() {
        const id = targetDataset.value;
        const found = datasets.find(d => d.id === id);
        if (!id || !found) return;
        if (!window.confirm(`确定要从图库中删除数据集「${found.name}」及其所有实体吗？`)) return;
        try {
            await apiFetch(`/datasets/${encodeURIComponent(id)}`, { method: 'DELETE', headers: {'Content-Type':'application/json'}, body: JSON.stringify({revision: found.revision}) });
            showStatus('dataset-status', `已删除数据集「${found.name}」。`);
            datasetName.value = '';
            datasetDesc.value = '';
            await refreshDatasets('');
        } catch (err) {
            showStatus('dataset-status', err.message, true);
        }
    }

    function setSourceView(mode) {
        const hasVisual = Boolean(previewUrl && previewKind);
        const showVisual = hasVisual && mode === 'visual';
        get('source-pdf-frame').hidden = !(showVisual && previewKind === 'pdf');
        get('source-image-wrap').hidden = !(showVisual && previewKind === 'image');
        sourceText.hidden = showVisual;
        get('source-view-switch').hidden = !hasVisual;
        for (const btn of get('source-view-switch').querySelectorAll('.ee-switch-btn')) {
            btn.dataset.active = String(btn.dataset.view === (showVisual ? 'visual' : 'text'));
        }
    }

    function clearPdfPreview() {
        if (previewUrl) {
            URL.revokeObjectURL(previewUrl);
            previewUrl = null;
        }
        previewKind = '';
        get('source-pdf-frame').removeAttribute('src');
        get('source-image-preview').removeAttribute('src');
        get('source-doc-label').textContent = '选择文件或拖放到此处';
        setSourceView('text');
    }

    function renderCompanionFiles() {
        const list = get('companion-file-list');
        if (!list) return;
        list.replaceChildren();
        for (const item of companionFiles) {
            const li = document.createElement('li');
            li.className = 'ee-companion-chip';
            const label = document.createElement('span');
            label.textContent = `配套表：${item.filename}`;
            const removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.title = '移除配套业务表';
            removeBtn.textContent = '×';
            removeBtn.addEventListener('click', () => {
                companionFiles = companionFiles.filter(f => f.source_file_id !== item.source_file_id);
                renderCompanionFiles();
            });
            li.append(label, removeBtn);
            list.append(li);
        }
    }

    async function uploadCompanionFiles(fileList) {
        const items = [...(fileList || [])];
        if (!items.length) return;
        for (const file of items) {
            const form = new FormData();
            form.append('file', file);
            showStatus('extract-status', `正在上传配套业务表「${file.name}」…`);
            const data = await apiFetch('/upload-companion', { method: 'POST', body: form });
            if (!companionFiles.some(f => f.source_file_id === data.source_file_id)) {
                companionFiles.push({ source_file_id: data.source_file_id, filename: data.filename || file.name });
            }
        }
        renderCompanionFiles();
        showStatus('extract-status', `已附带 ${companionFiles.length} 份配套业务表；保存实体集并完成表格抽取后将自动就绪于调度/碳因子模块。`);
    }

    async function importDocument(event) {
        const picked = [...(event.target.files || [])];
        if (!picked.length) return;
        // If user selects both a PDF/Word doc and a companion Excel/JSON together, split them automatically!
        let file = picked[0];
        let extraCompanions = [];
        if (picked.length > 1) {
            const primary = picked.find(f => /\.(pdf|docx?|txt|md|png|jpe?g|bmp|webp)$/i.test(f.name)) || picked[0];
            file = primary;
            extraCompanions = picked.filter(f => f !== primary);
        }
        writtenLocked = false;
        showStatus('dataset-status', '');
        clearPdfPreview();
        if (/\.pdf$/i.test(file.name)) {
            previewUrl = URL.createObjectURL(file);
            previewKind = 'pdf';
            get('source-pdf-frame').src = previewUrl + '#toolbar=0&navpanes=0';
            get('source-visual-tab').textContent = 'PDF 预览';
            setSourceView('visual');
        } else if (/\.(png|jpe?g|bmp|webp|gif|tiff?)$/i.test(file.name)) {
            previewUrl = URL.createObjectURL(file);
            previewKind = 'image';
            get('source-image-preview').src = previewUrl;
            get('source-visual-tab').textContent = '图片预览';
            setSourceView('visual');
        }
        get('source-doc-label').textContent = file.name;
        const form = new FormData();
        form.append('file', file);
        showStatus('extract-status', `正在读取文档「${file.name}」…`);
        try {
            const data = await apiFetch('/read-file', { method: 'POST', body: form });
            sourceText.value = data.text || '';
            sourceFileId = data.source_file_id || '';
            extractionRunId = '';
            loadedRevision = null;
            sourceFilename = data.filename || file.name;
            get('char-count').textContent = `${sourceText.value.length} 字`;
            if (!targetDataset.value) {
                datasetName.value = file.name.replace(/\.[^.]+$/, '') + '_实体集';
            }
            if (extraCompanions.length) {
                await uploadCompanionFiles(extraCompanions);
            } else {
                showStatus('extract-status', `已导入文档「${data.filename}」，可点击右上角开始抽取。${data.truncated ? " 文本超出预览上限，原文件已完整保存。" : ""}${(data.warnings || []).join("；")}`);
            }
        } catch (err) {
            showStatus('extract-status', err.message, true);
        } finally {
            event.target.value = '';
        }
    }

    function resetWorkbench() {
        clearPdfPreview();
        sourceFileId = '';
        sourceFilename = '';
        companionFiles = [];
        renderCompanionFiles();
        writtenLocked = false;
        sourceText.value = '';
        get('char-count').textContent = '0 字';
        entities = [];
        activeCategory = 'all';
        targetDataset.value = '';
        datasetName.value = '';
        datasetCategory.value = 'mixed';
        datasetDesc.value = '';
        showStatus('extract-status', '');
        showStatus('dataset-status', '');
        setStep(1);
        renderEntities();
        syncDatasetModeUI();
    }

    sourceText.addEventListener('input', () => {
        get('char-count').textContent = `${sourceText.value.length} 字`;
    });
    get('source-view-switch').addEventListener('click', event => {
        const btn = event.target.closest('.ee-switch-btn[data-view]');
        if (btn) setSourceView(btn.dataset.view);
    });
    get('source-doc-file').addEventListener('change', importDocument);
    get('companion-doc-file')?.addEventListener('change', async event => {
        try {
            await uploadCompanionFiles(event.target.files);
        } catch (err) {
            showStatus('extract-status', err.message, true);
        } finally {
            event.target.value = '';
        }
    });
    get('run-extract').addEventListener('click', runExtract);
    get('category-tabs').addEventListener('click', event => {
        const tab = event.target.closest('.ee-tab[data-cat]');
        if (!tab) return;
        activeCategory = tab.dataset.cat;
        renderEntities();
    });
    get('cycle-category').addEventListener('click', () => {
        const nextIndex = (CATEGORY_ORDER.indexOf(activeCategory) + 1) % CATEGORY_ORDER.length;
        activeCategory = CATEGORY_ORDER[nextIndex];
        renderEntities();
    });
    targetDataset.addEventListener('change', syncDatasetModeUI);
    datasetName.addEventListener('input', updateCountsAndSummary);
    get('save-dataset').addEventListener('click', saveDataset);
    get('load-dataset-entities').addEventListener('click', loadExistingEntities);
    get('delete-dataset').addEventListener('click', deleteExistingDataset);
    get('reset-workbench').addEventListener('click', resetWorkbench);

    loadInitialStatus();
})();
