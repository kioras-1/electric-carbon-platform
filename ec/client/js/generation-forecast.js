(() => {
    const get = id => document.getElementById(id);
    const token = localStorage.getItem('token');
    if (!token) {
        window.location.replace('index.html');
        return;
    }

    const api = window.APP_CONFIG?.coreApiBaseUrl || window.location.origin + '/api';
    const input = get('history-file');
    const time = get('time-column');
    const targets = get('target-columns');
    const horizon = get('forecast-horizon');
    const horizonPresets = get('horizon-presets');
    const resultColumn = get('result-column');
    const chartWindowGroup = get('chart-window-group');
    const baselineToggle = get('toggle-baseline-curve');
    const graphFile = get('forecast-graph-file');
    const reportFile = get('forecast-report-file');
    const graphColumn = get('graph-generation-column');
    const graphTarget = get('graph-target-node');
    const factorRows = get('graph-factor-rows');
    const factorMappings = new Map();
    const staleMappings = new Map();
    const forecastColumnLabels = new Map();
    const status = get('forecast-status');
    const number = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 3});
    const modelLabels = {patent_tcn: '专利图谱 TCN', graph: '图谱因素回归', history: '仅时序回归', seasonal: '周期基线',
        observed_cycle: '历史周期', persistence: '延续最近值'};
    let file;
    let chart;
    let generationColumns = new Set();
    let graphInfo;
    let extractedGraphFile;
    let graphProfileKey;
    let mappingNotice = '';
    let predictions = new Map();
    let models = {};
    let history = null;
    let stepSeconds = null;
    let horizonLimit = 720;
    let selectedPoint = -1;
    let chartWindow = '7';
    let showBaseline = false;
    let busy = false;

    function report(text, error = false) {
        status.textContent = text;
        status.dataset.error = String(error);
    }

    function syncControls() {
        input.disabled = busy;
        horizon.disabled = busy;
        syncHorizonUI();
        time.disabled = busy || !file;
        targets.disabled = busy || !file;
        if (graphFile) graphFile.disabled = busy || !file;
        reportFile.disabled = busy || !file;
        get('report-hint').hidden = Boolean(file);
        const hasGraph = Boolean(activeGraph());
        const removeGraph = get('clear-forecast-graph');
        removeGraph.disabled = busy;
        removeGraph.hidden = !hasGraph;
        graphColumn.disabled = graphTarget.disabled = busy;
        for (const select of factorRows.querySelectorAll('select')) select.disabled = busy;
        get('start-forecast').disabled = busy || !file || !targets.selectedOptions.length
            || (hasGraph && (!graphInfo?.graph_target || staleMappings.size > 0));
        get('export-forecast').disabled = busy || !predictions.size;
        get('reset-forecast').disabled = busy || (!file && !predictions.size && !hasGraph);
    }

    function activeGraph() {
        return extractedGraphFile || graphFile?.files?.[0];
    }

    function reportExtraction(message, error = false) {
        const output = get('forecast-report-status');
        output.textContent = message;
        output.hidden = !message;
        output.classList.toggle('forecast-error', error);
    }

    async function extractReportGraph() {
        if (busy || !reportFile.files[0]) return;
        busy = true;
        syncControls();
        reportExtraction('正在识别运行报告中的实体和关系…');
        try {
            const form = new FormData();
            const document = reportFile.files[0];
            form.append('report', document);
            const extracted = checkResponse(await post('/generation-forecast/report-graph', form));
            extractedGraphFile = new File([JSON.stringify(extracted)], document.name + '.kg.json', {type: 'application/json'});
            if (graphFile) graphFile.value = '';
            reportExtraction('已抽取 ' + extracted.edges.length + ' 条关系，其中 '
                + extracted.report_dated_edges + ' 条带时间信息。');
            await loadGraphMapping('', true);
        } catch (error) {
            reportExtraction(error.message, true);
        } finally {
            busy = false;
            syncControls();
        }
    }

    function clearResults() {
        predictions.clear();
        models = {};
        history = null;
        stepSeconds = null;
        selectedPoint = -1;
        chartWindow = '7';
        showBaseline = false;
        if (baselineToggle) baselineToggle.checked = false;
        chart?.destroy();
        chart = undefined;
        for (const id of ['forecast-chart', 'forecast-chart-range', 'forecast-stats', 'forecast-detail', 'result-picker',
            'model-backtests', 'forecast-point-detail', 'patent-forecast-process', 'forecast-kg-card',
            'model-badges', 'patent-trace']) {
            get(id).hidden = true;
        }
        get('result-meta').textContent = '';
        get('model-badges').replaceChildren();
        get('forecast-placeholder').textContent = '上传 CSV 并选择预测列后开始预测。';
        get('forecast-placeholder').hidden = false;
    }

    async function post(path, form) {
        const response = await fetch(api + path, {
            method: 'POST', body: form, headers: {Authorization: 'Bearer ' + token},
        });
        const payload = await response.json().catch(() => ({}));
        if (response.status === 401 || (response.status === 422 && payload.msg && !payload.message)) {
            localStorage.removeItem('token');
            window.location.replace('index.html');
            throw new Error('登录状态已失效。');
        }
        return {response, payload};
    }

    function checkResponse({response, payload}) {
        if (!response.ok || payload.success === false || payload.error) {
            throw new Error(payload.message || payload.error || '预测请求失败（HTTP ' + response.status + '）。');
        }
        return payload;
    }

    function reportGraph(text, error = false) {
        const message = get('graph-mapping-status');
        message.textContent = text;
        message.dataset.error = String(error);
    }

    function savedGraphMapping() {
        try {
            return JSON.parse(localStorage.getItem(graphProfileKey) || 'null');
        } catch {
            return null;
        }
    }

    function saveGraphMapping() {
        if (!graphProfileKey || !graphInfo?.graph_target) return;
        try {
            localStorage.setItem(graphProfileKey, JSON.stringify({target: graphInfo.graph_target,
                generation: graphColumn.value, time: time.value, factors: Object.fromEntries([...factorMappings, ...staleMappings])}));
        } catch {
            // The current mapping stays available when browser storage is unavailable.
        }
    }

    function refreshForecastColumnLabels() {
        for (const picker of [targets, resultColumn]) {
            const options = Array.from(picker.options);
            const labels = options.map(({value}) => {
                const entity = forecastColumnLabels.get(value);
                const unit = seriesUnit(value);
                return entity ? entity + (unit && !seriesUnit(entity) ? '(' + unit + ')' : '') : value;
            });
            const counts = new Map();
            for (const label of labels) counts.set(label, (counts.get(label) || 0) + 1);
            options.forEach((option, index) => {
                const label = labels[index];
                const renamed = label !== option.value;
                option.textContent = renamed && counts.get(label) > 1 ? label + '（' + option.value + '）' : label;
                option.title = renamed ? '原 CSV 列 ' + option.value : '';
            });
        }
    }

    function showFactorMappings(model, focusEntity) {
        if (!graphInfo?.graph_target) return;
        forecastColumnLabels.clear();
        const assigned = new Set(factorMappings.values());
        let matched = 0;
        let focus;
        const rows = graphInfo.factors.map(({entity, auto_columns: automaticOptions}) => {
            const automatic = automaticOptions.find(column => !assigned.has(column));
            const manual = factorMappings.has(entity);
            const oldColumn = staleMappings.get(entity);
            const column = manual ? factorMappings.get(entity) : automatic;
            const inputQuality = graphInfo.column_quality[column];
            const select = document.createElement('select');
            select.setAttribute('aria-label', entity + '对应的 CSV 列');
            select.disabled = busy;
            select.add(new Option(automatic ? '自动（' + automatic + '）' : '自动匹配', ''));
            select.add(new Option('不使用', ''));
            for (const name of graphInfo.csv_columns) {
                if (!assigned.has(name) || name === column) select.add(new Option(name, name));
            }
            if (oldColumn) {
                const missing = new Option('原列 ' + oldColumn + ' 已不存在', '');
                missing.disabled = true;
                select.add(missing);
                select.selectedIndex = select.length - 1;
            } else if (manual) {
                if (column === null) select.selectedIndex = 1;
                else select.value = column;
            }
            select.addEventListener('change', () => {
                staleMappings.delete(entity);
                if (select.selectedIndex === 0) factorMappings.delete(entity);
                else factorMappings.set(entity, select.selectedIndex === 1 ? null : select.value);
                saveGraphMapping();
                showFactorMappings(null, entity);
                syncControls();
            });
            if (focusEntity === entity) focus = select;

            const line = document.createElement('tr');
            const quality = document.createElement('td');
            if (oldColumn) {
                quality.textContent = '列名变化，待确认';
                quality.dataset.review = 'true';
            } else if (column) {
                forecastColumnLabels.set(column, entity);
                matched++;
                const mode = manual ? '手动匹配' : '自动匹配';
                const fit = model?.selected === 'graph' && model.factors.some(factor => factor.entity === entity);
                const issue = inputQuality === 'missing' ? '数据缺失或无效' : inputQuality === 'constant' ? '常量' : '';
                quality.textContent = [mode, issue, fit ? '本次使用' : ''].filter(Boolean).join(' · ');
                quality.dataset.review = String(Boolean(issue));
            } else {
                quality.textContent = manual ? '已停用' : '无对应列（作为上下文）';
            }
            const nameCell = document.createElement('th');
            nameCell.scope = 'row';
            nameCell.textContent = entity;
            const columnCell = document.createElement('td');
            columnCell.append(select);
            line.append(nameCell, columnCell, quality);
            return line;
        });
        factorRows.replaceChildren(...rows);
        refreshForecastColumnLabels();
        get('graph-factor-table').hidden = !rows.length;
        if (focus) focus.focus();
        const notice = staleMappings.size ? '请确认 ' + staleMappings.size + ' 个列名已变化的匹配。' : mappingNotice;
        reportGraph('图谱用于「' + graphColumn.value + '」。已匹配 ' + matched + ' 个关联因素。' + notice,
            staleMappings.size > 0);
    }

    async function fetchGraphMapping(anchor) {
        const form = forecastForm([graphColumn.value]);
        form.append('graph', activeGraph());
        form.append('graph_target', anchor);
        return checkResponse(await post('/generation-forecast/graph-mapping', form));
    }

    async function loadGraphMapping(anchor = '', restoreContext = false) {
        graphInfo = undefined;
        graphProfileKey = undefined;
        mappingNotice = '';
        factorMappings.clear();
        staleMappings.clear();
        forecastColumnLabels.clear();
        refreshForecastColumnLabels();
        get('graph-factor-table').hidden = true;
        factorRows.replaceChildren();
        get('graph-mapping-fields').hidden = !file || !activeGraph();
        if (!file || !activeGraph()) {
            reportGraph('');
            return;
        }
        graphTarget.replaceChildren(new Option('自动匹配', ''));
        if (!graphColumn.value) {
            reportGraph('请指定图谱对应的 CSV 发电量列。');
            return;
        }
        reportGraph('正在匹配图谱与 CSV…');
        try {
            graphInfo = await fetchGraphMapping(anchor);
            graphProfileKey = 'forecast-graph-mapping:' + graphInfo.graph_key + ':' + activeGraph().name;
            const saved = savedGraphMapping();
            if (restoreContext && saved) {
                const initialTarget = graphColumn.value;
                const initialTime = time.value;
                if (Array.from(graphColumn.options).some(option => option.value === saved.generation)) {
                    graphColumn.value = saved.generation;
                } else if (saved.generation) {
                    mappingNotice = '原发电量列已变化，请核对当前列。';
                }
                if (Array.from(time.options).some(option => option.value === saved.time)) {
                    time.value = saved.time;
                } else if (saved.time) {
                    mappingNotice += '原时间列已变化，请核对当前列。';
                }
                const savedAnchor = graphInfo.graph_targets.includes(saved.target) ? saved.target : '';
                if (initialTarget !== graphColumn.value || initialTime !== time.value
                    || (savedAnchor && savedAnchor !== graphInfo.graph_target)) {
                    graphInfo = await fetchGraphMapping(savedAnchor);
                }
            }
            for (const name of graphInfo.graph_targets) graphTarget.add(new Option(name, name));
            graphTarget.value = graphInfo.graph_target;
            if (graphInfo.target_is_power) {
                graphInfo = undefined;
                reportGraph('请选择每个采样区间的发电量列，例如 MWh。', true);
                return;
            }
            if (!graphInfo.graph_target) {
                reportGraph('请选择图谱中与发电量列对应的目标实体。');
                return;
            }
            for (const option of targets.options) {
                if (option.value === graphColumn.value) option.selected = true;
            }
            if (saved?.target === graphInfo.graph_target) {
                for (const {entity} of graphInfo.factors) {
                    if (!Object.hasOwn(saved.factors || {}, entity)) continue;
                    const column = saved.factors[entity];
                    if (column === null || graphInfo.csv_columns.includes(column)) {
                        factorMappings.set(entity, column);
                    } else if (typeof column === 'string') {
                        staleMappings.set(entity, column);
                    }
                }
                if (factorMappings.size && !mappingNotice) mappingNotice = '已复用上次的手动列匹配。';
            }
            showFactorMappings();
        } catch (error) {
            graphInfo = undefined;
            reportGraph(error.message, true);
        }
    }

    async function refreshGraphMapping(anchor = '', restoreContext = false) {
        if (busy) return;
        busy = true;
        syncControls();
        try {
            await loadGraphMapping(anchor, restoreContext);
        } finally {
            busy = false;
            syncControls();
        }
    }

    function formatDurationSteps(steps) {
        const perDay = stepSeconds ? Math.round(86400 / stepSeconds) : 24;
        if (!perDay || perDay <= 0) return '';
        const days = steps / perDay;
        if (days >= 1 && Math.abs(days - Math.round(days)) < 0.05) return `约 ${Math.round(days)} 天`;
        if (days >= 1) return `约 ${days.toFixed(1)} 天`;
        const hours = (steps * (stepSeconds || 3600)) / 3600;
        return hours >= 1 ? `约 ${Number.isInteger(hours) ? hours : hours.toFixed(1)} 小时` : `约 ${Math.round(hours * 60)} 分钟`;
    }

    function syncHorizonUI() {
        const perDay = stepSeconds ? Math.round(86400 / stepSeconds) : 24;
        const current = Math.max(1, Number(horizon.value) || 0);
        for (const button of horizonPresets.querySelectorAll('button')) {
            const days = Number(button.dataset.days);
            const needed = Math.max(1, Math.round(days * perDay));
            const allowed = needed <= horizonLimit;
            button.disabled = busy || !allowed;
            button.title = allowed ? `预测未来 ${days} 天（${needed} 步）` : `当前历史数据不足以预测 ${days} 天`;
            button.dataset.active = String(allowed && current === needed);
        }
        const readable = formatDurationSteps(current);
        get('horizon-readable').textContent = readable ? `步（${readable}）` : '步';
    }

    function applyHorizonLimit(records) {
        horizonLimit = Math.max(1, Math.min(720, records - 88));
        horizon.max = String(horizonLimit);
        if (Number(horizon.value) > horizonLimit) horizon.value = String(Math.min(168, horizonLimit));
        const maxReadable = formatDurationSteps(horizonLimit);
        get('horizon-hint').textContent = maxReadable
            ? `当前数据最多支持预测未来 ${maxReadable.replace(/^约\s*/, '')}（${horizonLimit} 步）`
            : `当前数据最多支持预测 ${horizonLimit} 步`;
        syncHorizonUI();
    }

    function renderModelBadges(model, method, unit) {
        const container = get('model-badges');
        container.replaceChildren();
        if (!model) {
            container.hidden = true;
            return;
        }
        const badges = [];
        const add = (text, tone = '') => badges.push({text, tone});
        add(modelLabels[method] || method, 'primary');
        const result = model[method];
        const trace = result?.trace;
        if (model.station?.label) {
            add(`${model.station.label}（目标：${model.graph_target || '发电量'}）`);
        } else if (model.graph_source === '导入图谱') {
            add(`导入图谱（目标：${model.graph_target}）`);
        }
        if (result?.reused_weights) {
            add(`自动复用 ${result.width} 维权重`, 'good');
        } else if (trace?.counts) {
            add(`${trace.counts.used_nodes} 实体 · ${trace.counts.used_edges} 关系 · ${result.width} 维`);
        }
        if (result?.mapped_factors?.length) {
            add(`因素：${result.mapped_factors.join('、')}`);
        } else if (trace?.counts?.factors_dropped) {
            add(`已排除 ${trace.counts.factors_dropped} 个无效因素`, 'warn');
        }
        if (result?.corrected_outliers) {
            add(`修正异常值 ${result.corrected_outliers} 个`, 'good');
        }
        if (model.backtest_folds && model.metrics?.[method]) {
            const mae = number.format(model.metrics[method].mae);
            add(`回测 ${model.backtest_folds} 折 · MAE ${mae}${unit ? ' ' + unit : ''}`);
        }
        if (model.patent_note) add(model.patent_note, 'warn');
        for (const {text, tone} of badges) {
            const chip = document.createElement('span');
            chip.className = 'model-badge';
            if (tone) chip.dataset.tone = tone;
            chip.textContent = text;
            container.append(chip);
        }
        container.hidden = !badges.length;
    }

    async function loadColumns() {
        if (busy) return;
        const selected = input.files[0];
        file = undefined;
        clearResults();
        graphInfo = undefined;
        factorMappings.clear();
        get('graph-mapping-fields').hidden = true;
        reportGraph('');
        time.replaceChildren(new Option('自动识别', ''));
        targets.replaceChildren();
        get('history-filename').textContent = selected?.name || '选择历史数据 CSV';
        if (!selected) {
            report('');
            syncControls();
            return;
        }
        busy = true;
        syncControls();
        report('正在读取 CSV…');
        try {
            const form = new FormData();
            form.append('file', selected);
            const metadata = checkResponse(await post('/generation-forecast/columns', form));
            const numeric = metadata.numeric_columns;
            generationColumns = new Set(metadata.target_columns);
            for (const name of metadata.time_columns) time.add(new Option(name, name));
            time.value = metadata.time_column;
            for (const name of numeric) targets.add(new Option(name, name));
            const clients = numeric.filter(name => /^Client_/i.test(name)).slice(0, 3);
            const preferred = metadata.target_column || numeric.find(name => /用电|电量|负荷|usage|power|electric/i.test(name))
                || metadata.target_column || numeric[0];
            const defaults = clients.length ? clients : [preferred];
            for (const option of targets.options) option.selected = defaults.includes(option.value);
            graphColumn.replaceChildren(...numeric.map(name => new Option(name, name)));
            graphColumn.value = preferred || '';
            applyHorizonLimit(metadata.records);
            file = selected;
            await loadGraphMapping('', true);
            report(numeric.length ? '已读取 ' + metadata.records + ' 条记录，请确认要预测的列。'
                : 'CSV 中没有可预测的数值列。', !numeric.length);
        } catch (error) {
            report(error.message, true);
        } finally {
            busy = false;
            syncControls();
        }
    }

    function forecastForm(selected, includeGraph = false) {
        const form = new FormData();
        form.append('file', file);
        form.append('target_columns', JSON.stringify(selected));
        form.append('time_column', time.value);
        form.append('horizon', horizon.value);
        if (includeGraph && graphInfo?.graph_target && selected.includes(graphColumn.value)) {
            form.append('graph', activeGraph());
            form.append('graph_generation_column', graphColumn.value);
            form.append('graph_target', graphInfo.graph_target);
            form.append('factor_columns', JSON.stringify(Object.fromEntries(factorMappings)));
        }
        return form;
    }

    let progressTimer;
    let progressStarted = 0;

    function startProgress() {
        const box = get('forecast-progress');
        const track = get('forecast-progress-track');
        const fill = get('forecast-progress-fill');
        box.hidden = false;
        box.dataset.collapsed = 'false';
        track.dataset.indeterminate = 'true';
        fill.style.width = '';
        get('forecast-progress-title').textContent = '正在运行发电量预测…';
        for (const item of get('forecast-stages').querySelectorAll('li')) {
            item.dataset.state = 'pending';
            item.querySelector('small').textContent = '等待中';
            item.querySelector('.stage-time').textContent = '';
        }
        progressStarted = performance.now();
        clearInterval(progressTimer);
        const tick = () => {
            const elapsed = ((performance.now() - progressStarted) / 1000).toFixed(1);
            const meta = get('forecast-progress-meta');
            const suffix = meta.dataset.ratio ? ' · ' + meta.dataset.ratio : '';
            meta.textContent = '已用时 ' + elapsed + 's' + suffix;
        };
        get('forecast-progress-meta').dataset.ratio = '';
        tick();
        progressTimer = setInterval(tick, 100);
    }

    function updateProgressStage(event) {
        const item = get('forecast-stages').querySelector(`li[data-stage="${event.stage}"]`);
        if (item) {
            item.dataset.state = event.status === 'done' ? 'done' : 'running';
            if (event.detail) item.querySelector('small').textContent = event.detail;
            if (typeof event.seconds === 'number') {
                item.querySelector('.stage-time').textContent = event.seconds.toFixed(event.seconds < 10 ? 2 : 1) + 's';
            }
        }
        if (event.detail) get('forecast-progress-title').textContent = event.detail;
        const track = get('forecast-progress-track');
        const fill = get('forecast-progress-fill');
        const meta = get('forecast-progress-meta');
        if (typeof event.done === 'number' && typeof event.total === 'number' && event.total > 0) {
            const pct = Math.min(100, Math.round((event.done / event.total) * 100));
            track.dataset.indeterminate = 'false';
            fill.style.width = pct + '%';
            meta.dataset.ratio = event.total > 1 ? `${event.done} / ${event.total} 轮` : '';
        } else if (event.status === 'running') {
            track.dataset.indeterminate = 'true';
            fill.style.width = '';
            meta.dataset.ratio = '';
        }
    }

    function finishProgress(ok, message = '') {
        clearInterval(progressTimer);
        const track = get('forecast-progress-track');
        const fill = get('forecast-progress-fill');
        if (ok) {
            track.dataset.indeterminate = 'false';
            fill.style.width = '100%';
            get('forecast-progress').dataset.collapsed = 'true';
            get('forecast-progress-title').textContent = '✓ 预测完成';
            const total = ((performance.now() - progressStarted) / 1000).toFixed(2);
            get('forecast-progress-meta').textContent = '总耗时 ' + total + 's · 点击展开各阶段耗时';
        } else {
            track.dataset.indeterminate = 'false';
            const active = get('forecast-stages').querySelector('li[data-state="running"]');
            if (active) active.dataset.state = 'error';
            get('forecast-progress-title').textContent = message || '预测未完成';
        }
    }

    async function postSeriesStream(form) {
        const response = await fetch(`${api}/generation-forecast/series/stream`, {
            method: 'POST', headers: {Authorization: 'Bearer ' + token}, body: form,
        });
        if (response.status === 401) {
            localStorage.removeItem('token');
            window.location.replace('index.html');
            throw new Error('登录已失效，请重新登录。');
        }
        // Gracefully fall back if an older server instance does not expose /series/stream yet.
        if (response.status === 404) {
            return checkResponse(await post('/generation-forecast/series', form));
        }
        if (!response.ok) {
            const payload = await response.json().catch(() => ({}));
            throw new Error(payload.message || payload.error || '预测请求失败。');
        }
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        let result = null;
        while (true) {
            const {value, done} = await reader.read();
            buffer += decoder.decode(value || new Uint8Array(), {stream: !done});
            const lines = buffer.split('\n');
            buffer = lines.pop() || '';
            for (const raw of lines) {
                const line = raw.trim();
                if (!line) continue;
                const event = JSON.parse(line);
                if (event.event === 'stage') updateProgressStage(event);
                else if (event.event === 'result') result = event.data;
                else if (event.event === 'error') throw new Error(event.message || '预测失败。');
            }
            if (done) break;
        }
        if (!result) throw new Error('预测服务未返回结果。');
        return result;
    }

    async function requestForecast(form, selected) {
        const imported = form.get('graph_generation_column');
        const generic = selected.filter(name => name !== imported && !generationColumns.has(name));
        if (!generic.length) return postSeriesStream(form);
        const mixed = generic.length < selected.length;
        const primary = await post('/predict', mixed ? forecastForm(generic) : form);
        const unavailable = [502, 503, 504].includes(primary.response.status)
            || (primary.response.status === 400 && /预测端点未配置/.test(primary.payload.error || ''));
        if (unavailable) {
            return postSeriesStream(form);
        }
        const external = checkResponse(primary);
        if (!mixed) return external;
        const generation = selected.filter(name => name === imported || generationColumns.has(name));
        const local = await postSeriesStream(forecastForm(generation, true));
        return {predictions: {...Object.fromEntries(readPredictions(external, generic)), ...local.predictions},
            models: local.models, step_seconds: local.step_seconds, source: 'mixed'};
    }

    function readPredictions(payload, targets) {
        const data = payload.result || payload;
        const groups = Array.isArray(data.predictions)
            ? [[data.target || data.target_columns?.[0] || targets[0], data.predictions]]
            : Object.entries(data.predictions || {});
        return new Map(groups.flatMap(([name, rows]) => {
            if (!Array.isArray(rows)) return [];
            const values = rows.flatMap((item, index) => {
                const raw = item?.value ?? item?.prediction ?? item?.y;
                const value = Number(raw);
                if (raw == null || String(raw).trim() === '' || !Number.isFinite(value)) return [];
                return [{time: item.timestamp || item.time || item.date || 't+' + (index + 1), value}];
            });
            return values.length ? [[name, values]] : [];
        }));
    }

    function observedValues(name) {
        const columns = history?.values || {};
        const names = Object.keys(columns);
        const observed = Object.hasOwn(columns, name) ? columns[name]
            : predictions.size === 1 && names.length === 1 ? columns[names[0]] : [];
        return Array.isArray(observed) && observed.length === history?.labels?.length
            && observed.some(Number.isFinite) ? observed : [];
    }

    function seriesUnit(name) {
        return name.match(/[(（]([^()（）]*)[)）]\s*$/)?.[1]?.trim()
            || name.match(/(?:^|[_\s])([kmg]?wh|m[³3]\/s|mm)\s*$/i)?.[1] || '';
    }

    function formatValue(value, unit) {
        return number.format(value) + (unit ? ' ' + unit : '');
    }

    function sampleSeconds(rows) {
        if (rows.length < 2 || rows.every(row => /^t\+\d+$/.test(row.time))) return stepSeconds;
        const times = rows.map(row => Date.parse(row.time.replace(' ', 'T')));
        const interval = times[1] - times[0];
        return interval > 0 && times.slice(1).every((stamp, i) => stamp - times[i] === interval) ? interval / 1000 : null;
    }

    function displayTotal(name, rows, sum, unit) {
        const card = get('forecast-total-card');
        const normalized = unit.normalize('NFKC').replace(/\s/g, '').toLowerCase();
        let label, value;
        if (/^(?:[kmg]?wh|(?:万|亿)?千瓦时)$/.test(normalized)) {
            label = '电量合计';
            value = formatValue(sum, unit);
        } else if (/^(?:mm|毫米)$/.test(normalized) && /降水量|降雨量|rainfall|precipitation/i.test(name)) {
            label = '累计降水量';
            value = formatValue(sum, unit);
        } else if (normalized === 'm3/s') {
            const seconds = sampleSeconds(rows);
            if (seconds) {
                label = '预测总水量';
                value = formatValue(sum * seconds, 'm³');
            }
        }
        card.hidden = !label;
        if (label) {
            get('forecast-total-label').textContent = label;
            get('forecast-total').textContent = value;
        }
    }

    function displayBacktests(backtests, format) {
        const panel = get('model-backtests');
        panel.hidden = !backtests?.length;
        if (panel.hidden) return;

        const rows = [];
        for (const comparison of backtests) {
            const span = comparison.days ? comparison.days + ' 天' : comparison.steps + ' 步';
            const methods = Object.entries(comparison.metrics).sort((a, b) => a[1].mae - b[1].mae);
            if (!methods.length) {
                const row = document.createElement('tr');
                const label = document.createElement('td');
                label.textContent = span;
                const message = document.createElement('td');
                message.colSpan = 5;
                message.textContent = '暂无至少两轮可共同比较的同跨度回测';
                row.append(label, message);
                rows.push(row);
                continue;
            }
            for (const [method, metrics] of methods) {
                const row = document.createElement('tr');
                const selected = method === comparison.selected;
                row.dataset.selected = String(selected);
                const label = (modelLabels[method] || method) + (selected ? '（MAE 最低）' : '');
                const cells = [span + ' · ' + comparison.folds + ' 轮', label,
                    format(metrics.mae), format(metrics.rmse), format(metrics.peak_mae), format(metrics.trough_mae)];
                for (const value of cells) {
                    const cell = document.createElement('td');
                    cell.textContent = value;
                    row.append(cell);
                }
                rows.push(row);
            }
        }
        get('backtest-rows').replaceChildren(...rows);
    }

    function shownMethod(name) {
        return Object.hasOwn(models, name) ? models[name].selected : undefined;
    }

    function seriesRows(name) {
        return predictions.get(name);
    }

    function displaySeries(name) {
        const model = Object.hasOwn(models, name) ? models[name] : null;
        const method = shownMethod(name);
        const rows = seriesRows(name);
        if (!rows?.length) return;
        const values = rows.map(row => row.value);
        const observations = observedValues(name).length;
        const total = values.reduce((sum, value) => sum + value, 0);
        const unit = seriesUnit(name);
        const label = '预测值' + (unit ? ' (' + unit + ')' : '');
        const display = value => formatValue(value, unit);
        get('forecast-peak').textContent = display(Math.max(...values));
        get('forecast-min').textContent = display(Math.min(...values));
        get('forecast-average').textContent = display(total / rows.length);
        displayTotal(name, rows, total, unit);
        get('result-meta').textContent = (observations ? '历史 ' + observations + ' 条 · ' : '')
            + '预测 ' + rows[0].time + ' 至 ' + rows.at(-1).time + ' · ' + rows.length + ' 步';
        renderModelBadges(model, method, unit);
        const patent = model?.[method]?.contributions ? model[method] : model?.patent_tcn;
        get('patent-forecast-process').hidden = !patent;
        get('patent-graph-summary').textContent = patent
            ? patent.entities.length + ' 个实体 · ' + patent.edges + ' 条关系 · '
                + (patent.reused_weights ? '自动复用已训练权重' : patent.training_rows + ' 条历史训练记录')
                + ' · 输入窗口 ' + patent.window + ' 步 · 嵌入维度 ' + patent.width
                + (patent.validation_rows ? ' · ' + patent.validation_rows + ' 步历史验证' : '')
                + (patent.corrected_outliers ? ' · 拉格朗日插值修正 ' + patent.corrected_outliers + ' 个异常测量值' : '')
            : '';
        renderKnowledgeGraph(patent, unit);
        displayBacktests(model?.backtests, display);
        get('value-heading').textContent = label;
        const tableRows = rows.map((row, index) => {
            const tr = document.createElement('tr');
            for (const value of [index + 1, row.time, number.format(row.value)]) {
                const cell = document.createElement('td');
                cell.textContent = value;
                tr.append(cell);
            }
            return tr;
        });
        get('detail-rows').replaceChildren(...tableRows);
        get('forecast-detail').hidden = false;
        get('forecast-stats').hidden = false;
        selectedPoint = -1;
        const picker = get('forecast-point-time');
        picker.replaceChildren(new Option('选择预测时间', ''),
            ...rows.map((row, index) => new Option(row.time, String(index))));
        get('forecast-point-detail').hidden = false;
        get('forecast-point-summary').textContent = '点选蓝色预测曲线或选择时间，查看对应时步的依据。';
        get('forecast-point-factors').hidden = true;
        displayChart(name);
    }

    function displayForecastPoint(name, index) {
        const rows = seriesRows(name);
        const point = rows?.[index];
        if (!point) return;
        selectedPoint = index;
        const details = get('forecast-point-detail');
        details.open = true;
        get('forecast-point-time').value = String(index);

        const unit = seriesUnit(name);
        const model = Object.hasOwn(models, name) ? models[name] : null;
        const earlier = index ? rows[index - 1].value : observedValues(name).at(-1);
        const change = Number.isFinite(earlier) ? point.value - earlier : null;
        const text = [point.time, '预测值 ' + formatValue(point.value, unit)];
        if (change !== null) {
            const source = index ? '上一预测值' : '最后一个历史值';
            text.push(change === 0 ? '与' + source + '相同'
                : '较' + source + (change > 0 ? '上升 ' : '下降 ') + formatValue(Math.abs(change), unit));
        }
        const method = shownMethod(name);
        if (model) text.push(modelLabels[method]);
        const traces = method === 'graph' ? model.factors.filter(factor => Array.isArray(factor.projection)) : [];
        const patent = model?.[method]?.contributions ? model[method] : null;
        if (traces.length) text.push('关联因素由历史数据推算');
        if (patent) text.push('各实体的模型分量相加得到该时步预测值');
        get('forecast-point-summary').textContent = text.join(' · ');
        get('forecast-point-factors').hidden = !traces.length && !patent;
        get('point-factor-label').textContent = patent ? '图谱实体' : '图谱因素';
        get('point-factor-value').textContent = patent ? '当前分量' : '当前时步估计';
        get('point-factor-method').textContent = patent ? '来源' : '估计方式';
        const factorDetails = traces.map(factor => {
            const unit = seriesUnit(factor.column);
            const previous = index ? factor.projection[index - 1] : factor.last_observed;
            const label = factor.entity && factor.entity !== factor.column
                ? factor.entity + '（' + factor.column + '）' : factor.column;
            const row = document.createElement('tr');
            for (const value of [label, formatValue(previous, unit), formatValue(factor.projection[index], unit),
                factor.forecast_method]) {
                const cell = document.createElement('td');
                cell.textContent = value;
                row.append(cell);
            }
            if (previous !== factor.projection[index]) row.dataset.changed = 'true';
            return row;
        });
        displayTrace(patent?.trace, name, model);
        const componentRows = patent ? patent.entities.map((entity, i) => {
            const row = document.createElement('tr');
            const components = patent.contributions[i];
            for (const value of [entity, index ? formatValue(components[index - 1], unit) : '—',
                formatValue(components[index], unit), i ? '图谱 TCN 分量' : '图谱 TCN 分量（含单位还原项）']) {
                const cell = document.createElement('td');
                cell.textContent = value;
                row.append(cell);
            }
            return row;
        }) : factorDetails;
        get('forecast-point-rows').replaceChildren(...componentRows);
        chart?.update('none');
    }

    function displayTrace(trace, targetName, model) {
        const panel = get('patent-trace');
        if (!trace) {
            panel.hidden = true;
            return;
        }
        panel.hidden = false;
        const counts = trace.counts || {};
        const labels = history?.labels || [];
        get('trace-summary').textContent = '图谱关系 ' + (counts.graph_edges || 0) + ' 条 → 实际进入 '
            + (counts.used_edges || 0) + ' 条；实体 ' + (counts.used_nodes || 0) + ' 个；丢弃因素 '
            + (counts.factors_dropped || 0) + ' 个';
        const roleLabel = {target: '目标', factor: '因素', context: '上下文'};
        const reasonLabel = {coverage: '观测不足', constant: '常量列', edge_inactive: '关系无效',
            duplicate: '重名', factor_cap: '超出因素上限'};
        const normalize = value => String(value || '').replace(/\([^)]*\)/g, '').replace(/[（(].*$/, '').trim();
        const traced = new Set();
        for (const node of trace.nodes || []) {
            traced.add(normalize(node.name));
            if (node.column) traced.add(normalize(node.column));
        }
        const skipped = (model?.skipped_factors || []).filter(name => !traced.has(normalize(name))).map(name => {
            const row = document.createElement('tr');
            row.dataset.excluded = 'true';
            const cells = [name, '因素', '—', '—', '—', '—', '排除：整列缺测或为常量'];
            for (const value of cells) {
                const cell = document.createElement('td');
                cell.textContent = value;
                row.append(cell);
            }
            return row;
        });
        const entityRows = (trace.nodes || []).map(node => {
            const row = document.createElement('tr');
            const column = node.role === 'target' ? (targetName || node.column) : node.column;
            const cells = [node.name, roleLabel[node.role] || node.role || '', column || '—',
                node.role === 'context' ? '—' : (node.observed ?? 0) + ' / ' + (node.filled ?? 0),
                node.coverage == null ? '—' : (100 * node.coverage).toFixed(1) + '%',
                node.share == null ? '—' : (100 * node.share).toFixed(1) + '%', '进入'];
            for (const value of cells) {
                const cell = document.createElement('td');
                cell.textContent = value;
                row.append(cell);
            }
            return row;
        });
        entityRows.push(...skipped);
        for (const item of trace.dropped || []) {
            const row = document.createElement('tr');
            row.dataset.excluded = 'true';
            const status = '排除：' + (reasonLabel[item.reason] || item.reason)
                + (item.detail ? '（' + item.detail + '）' : '');
            for (const value of [item.key, '因素', item.column || '—', '—', '—', '—', status]) {
                const cell = document.createElement('td');
                cell.textContent = value;
                row.append(cell);
            }
            entityRows.push(row);
        }
        get('trace-entities').replaceChildren(...entityRows);
        const relationRows = (trace.edges || []).map(edge => {
            const row = document.createElement('tr');
            const spans = (edge.ranges || []).map(([from, to]) => {
                const start = labels[from] ?? ('#' + from);
                const stop = labels[Math.max(from, to - 1)] ?? ('#' + (to - 1));
                return start === stop ? start : start + ' ~ ' + stop;
            }).join('；') || '—';
            const provenance = edge.provenance || {};
            const source = provenance.source || provenance.id || '—';
            for (const value of [edge.head, edge.predicate, edge.tail, spans, source]) {
                const cell = document.createElement('td');
                cell.textContent = value;
                row.append(cell);
            }
            return row;
        });
        get('trace-relations').replaceChildren(...relationRows);
        const last = labels.length - 1;
        const windowSteps = trace.window || 0;
        const windowStart = windowSteps ? labels[Math.max(0, labels.length - windowSteps)] : '';
        get('trace-window').textContent = (windowStart ? '输入窗口 ' + windowStart + ' 至 ' : '历史至 ')
            + (labels[last] || '—') + '（' + windowSteps + ' 步）'
            + '；训练 ' + (trace.training_rows ?? '—') + ' 条，验证 ' + (trace.validation_rows ?? 0) + ' 条';
        const observedRows = (trace.nodes || []).filter(node => node.role !== 'context').map(node => {
            const row = document.createElement('tr');
            const column = node.role === 'target' ? (targetName || node.column) : node.column;
            const raw = column && last >= 0 ? history?.values?.[column]?.[last] : undefined;
            const rawText = column && Number.isFinite(raw)
                ? (labels[last] || '') + ' · ' + number.format(raw) : '—';
            for (const value of [node.name, column || '—', node.observed ?? 0, node.filled ?? 0, rawText]) {
                const cell = document.createElement('td');
                cell.textContent = value;
                row.append(cell);
            }
            return row;
        });
        get('trace-observations').replaceChildren(...observedRows);
    }

    function displayChart(name) {
        const rows = seriesRows(name);
        if (!rows?.length) return;
        if (!window.Chart) {
            get('forecast-placeholder').textContent = '趋势图暂不可用，请查看预测明细。';
            return;
        }
        const unit = seriesUnit(name);
        const values = rows.map(row => row.value);
        const observed = observedValues(name);
        const perDay = stepSeconds ? Math.round(86400 / stepSeconds) : 24;
        const count = chartWindow === 'all' ? observed.length
            : chartWindow === '0' ? 0 : Math.min(observed.length, Math.max(1, Number(chartWindow) * perDay));
        const displayed = count > 0 ? observed.slice(-count) : [];
        const hasHistory = displayed.length > 0;
        const past = hasHistory ? history.labels.slice(-displayed.length) : [];
        const baseline = Object.hasOwn(models, name) ? models[name].baseline_curve : null;
        const hasBaseline = Array.isArray(baseline) && baseline.length === values.length;
        get('forecast-chart-range').hidden = !observed.length && !hasBaseline;
        get('baseline-toggle-wrap').hidden = !hasBaseline;
        for (const btn of chartWindowGroup.querySelectorAll('button[data-window]')) {
            btn.dataset.active = String(btn.dataset.window === chartWindow);
        }
        chart?.destroy();
        const canvas = get('forecast-chart');
        canvas.hidden = false;
        get('forecast-placeholder').hidden = true;
        const datasets = [];
        if (hasHistory) {
            datasets.push({
                label: '历史数据', data: [...displayed, ...values.map(() => null)],
                borderColor: '#425b73', borderWidth: 2, pointRadius: past.length === 1 ? 3 : 0,
            });
        }
        const prefix = past.map(() => null);
        if (Number.isFinite(displayed.at(-1))) prefix[prefix.length - 1] = displayed.at(-1);
        if (hasBaseline && showBaseline) {
            datasets.push({
                label: '周期基线对照', data: [...prefix, ...baseline],
                borderColor: '#9aa8b8', borderWidth: 1.5, borderDash: [3, 3], pointRadius: 0,
            });
        }
        datasets.push({
            label: '预测结果', data: [...prefix, ...values],
            borderColor: '#245cba', borderWidth: 2, borderDash: [6, 4],
            pointRadius: ({dataIndex}) => dataIndex >= past.length
                && (rows.length === 1 || dataIndex - past.length === selectedPoint) ? 4 : 0,
            pointHoverRadius: ({dataIndex}) => dataIndex >= past.length ? 4 : 0,
        });
        chart = new Chart(canvas, {
            type: 'line',
            data: {labels: [...past, ...rows.map(row => row.time)], datasets},
            plugins: [{
                id: 'forecastBoundary',
                beforeDatasetsDraw({ctx, chartArea, scales}) {
                    if (!hasHistory) return;
                    const x = scales.x.getPixelForValue(past.length - 0.5);
                    ctx.save();
                    ctx.strokeStyle = '#8da2b8';
                    ctx.lineWidth = 1;
                    ctx.setLineDash([4, 4]);
                    ctx.beginPath();
                    ctx.moveTo(x, chartArea.top);
                    ctx.lineTo(x, chartArea.bottom);
                    ctx.stroke();
                    ctx.restore();
                },
            }],
            options: {
                responsive: true, maintainAspectRatio: false, animation: false,
                interaction: {mode: 'index', intersect: false},
                onClick(event, _active, instance) {
                    const index = instance.scales.x.getValueForPixel(event.x) - past.length;
                    if (index >= 0 && index < rows.length) displayForecastPoint(name, index);
                },
                scales: {
                    x: {ticks: {maxTicksLimit: 7, maxRotation: 0, sampleSize: 60}},
                    y: {title: {display: Boolean(unit), text: unit}},
                },
                plugins: {
                    legend: {display: hasHistory, position: 'bottom', labels: {boxWidth: 16}},
                    tooltip: {filter: item => item.datasetIndex < datasets.length - 1 || item.dataIndex >= past.length},
                },
            },
        });
    }

    function renderKnowledgeGraph(patent, unit) {
        const card = get('forecast-kg-card');
        const svg = get('forecast-kg-svg');
        const trace = patent?.trace;
        if (!trace?.nodes?.length || !trace?.edges?.length) {
            card.hidden = true;
            svg.replaceChildren();
            return;
        }
        card.hidden = false;
        const counts = trace.counts || {};
        const caption = [`${trace.nodes.length} 个参与实体`, `${trace.edges.length} 条生效关系`];
        if (counts.factors_dropped) caption.push(`已排除 ${counts.factors_dropped} 个无效因素`);
        if (patent.reused_weights) caption.push(`已复用 ${patent.width} 维预训练权重`);
        caption.push('连线粗细表示实体对预测值的相对贡献占比');
        get('forecast-kg-caption').textContent = caption.join(' · ');

        const ns = 'http://www.w3.org/2000/svg';
        const el = (tag, attrs = {}, text = '') => {
            const node = document.createElementNS(ns, tag);
            for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
            if (text) node.textContent = text;
            return node;
        };

        const targetNode = trace.nodes.find(n => n.role === 'target') || trace.nodes[0];
        const sources = trace.nodes.filter(n => n.name !== targetNode.name);
        const factors = sources.filter(n => n.role === 'factor');
        const contexts = sources.filter(n => n.role !== 'factor');
        const orderedSources = [...factors, ...contexts];

        const width = 720;
        const rowH = 56;
        const height = Math.max(190, orderedSources.length * rowH + 40);
        svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
        svg.replaceChildren();

        const defs = el('defs');
        const mkArrow = (id, color) => {
            const m = el('marker', {id, viewBox: '0 0 10 10', refX: 8, refY: 5, markerWidth: 6, markerHeight: 6, orient: 'auto-start-reverse'});
            m.append(el('path', {d: 'M 0 1 L 10 5 L 0 9 z', fill: color}));
            return m;
        };
        defs.append(mkArrow('kg-arrow', '#4c78a8'), mkArrow('kg-arrow-ctx', '#9bb0c4'));
        svg.append(defs);

        const boxW = 190;
        const boxH = 44;
        const leftX = 36;
        const rightX = width - boxW - 36;
        const pos = new Map();
        pos.set(targetNode.name, {x: rightX, y: (height - boxH) / 2, node: targetNode});
        const topPad = (height - (orderedSources.length * rowH - (rowH - boxH))) / 2;
        orderedSources.forEach((node, idx) => {
            pos.set(node.name, {x: leftX, y: topPad + idx * rowH, node});
        });

        // Draw edges first so nodes sit cleanly on top.
        for (const edge of trace.edges) {
            const from = pos.get(edge.head);
            const to = pos.get(edge.tail);
            if (!from || !to) continue;
            const isCtx = from.node.role === 'context';
            const share = Number(from.node.share || 0);
            const strokeWidth = isCtx ? 1.5 : Math.max(1.8, Math.min(5.5, 1.8 + share * 8));
            const x1 = from.x + (from.x < to.x ? boxW : 0);
            const y1 = from.y + boxH / 2;
            const x2 = to.x + (from.x < to.x ? -4 : boxW + 4);
            const y2 = to.y + boxH / 2;
            const midX = (x1 + x2) / 2;
            const d = `M ${x1} ${y1} C ${midX} ${y1}, ${midX} ${y2}, ${x2} ${y2}`;
            const path = el('path', {
                d,
                class: isCtx ? 'kg-edge-path kg-edge-context' : 'kg-edge-path',
                'stroke-width': strokeWidth.toFixed(1),
                'marker-end': isCtx ? 'url(#kg-arrow-ctx)' : 'url(#kg-arrow)',
            });
            svg.append(path);

            const lx = midX;
            const ly = (y1 + y2) / 2;
            const pred = edge.predicate || '关联';
            const pillW = Math.max(40, pred.length * 14 + 16);
            svg.append(el('rect', {x: lx - pillW / 2, y: ly - 10, width: pillW, height: 20, rx: 10, class: 'kg-edge-pill'}));
            svg.append(el('text', {x: lx, y: ly, class: 'kg-edge-label'}, pred));
        }

        // Draw nodes with role styling, contribution share and hover tooltip.
        for (const [name, {x, y, node}] of pos.entries()) {
            const g = el('g');
            const roleClass = node.role === 'target' ? 'kg-node-target'
                : node.role === 'factor' ? 'kg-node-factor' : 'kg-node-context';
            g.append(el('rect', {x, y, width: boxW, height: boxH, class: 'kg-node-box ' + roleClass}));
            const sharePct = typeof node.share === 'number' ? ` · ${(node.share * 100).toFixed(1)}%` : '';
            const shortName = name.length > 10 ? name.slice(0, 9) + '…' : name;
            g.append(el('text', {x: x + 12, y: y + 19, class: 'kg-node-title'}, shortName + sharePct));
            const sub = node.role === 'target'
                ? `预测目标${unit ? ' (' + unit + ')' : ''}`
                : node.column
                    ? `CSV 列：${node.column.length > 14 ? node.column.slice(0, 13) + '…' : node.column}`
                    : '上下文结构实体';
            g.append(el('text', {x: x + 12, y: y + 35, class: 'kg-node-sub'}, sub));
            const tipParts = [name];
            if (node.column) tipParts.push('绑定列：' + node.column);
            if (typeof node.coverage === 'number') tipParts.push('有效观测：' + (node.coverage * 100).toFixed(1) + '%');
            if (node.outliers) tipParts.push('修正异常值：' + node.outliers + ' 个');
            if (typeof node.contribution_mean === 'number') {
                tipParts.push('平均贡献：' + number.format(node.contribution_mean) + (unit ? ' ' + unit : ''));
            }
            if (typeof node.share === 'number') tipParts.push('贡献占比：' + (node.share * 100).toFixed(1) + '%');
            g.append(el('title', {}, tipParts.join('\n')));
            svg.append(g);
        }
    }

    async function predict(event) {
        event.preventDefault();
        if (busy || !file) return;
        const selected = Array.from(targets.selectedOptions, option => option.value);
        if (!selected.length) return;
        busy = true;
        clearResults();
        syncControls();
        startProgress();
        report(selected.some(name => generationColumns.has(name) || graphColumn.value === name)
            ? '正在运行专利图谱预测与回测…' : '正在预测…');
        try {
            const form = forecastForm(selected, true);
            if (form.has('graph')) saveGraphMapping();
            const data = await requestForecast(form, selected);
            const received = readPredictions(data, selected);
            predictions = new Map(selected.filter(name => received.has(name)).map(name => [name, received.get(name)]));
            for (const [name, rows] of received) predictions.set(name, rows);
            models = data.models || {};
            stepSeconds = data.step_seconds || null;
            if (!predictions.size) throw new Error('预测服务未返回可显示的数值。');
            let historyError = '';
            if (Array.isArray(data.history?.labels)) {
                history = data.history;
            } else {
                try {
                    const recovered = checkResponse(await post('/generation-forecast/history', form));
                    history = recovered.history;
                    stepSeconds ||= recovered.step_seconds;
                } catch (error) {
                    historyError = error.message;
                }
            }
            resultColumn.replaceChildren(...Array.from(predictions.keys(), name => new Option(name, name)));
            refreshForecastColumnLabels();
            get('result-picker').hidden = predictions.size < 2;
            displaySeries(resultColumn.value);
            if (form.has('graph')) showFactorMappings(models[graphColumn.value]);
            finishProgress(true);
            const done = data.source === 'local' ? '本机预测完成。' : '预测完成。';
            report(historyError ? done + '历史数据读取失败，' + historyError : done, Boolean(historyError));
        } catch (error) {
            finishProgress(false, error.message);
            report(error.message, true);
        } finally {
            busy = false;
            syncControls();
        }
    }

    function exportCsv() {
        const name = resultColumn.value;
        const rows = seriesRows(name);
        if (!rows?.length) return;
        function quote(value) {
            const text = String(value);
            const safe = /^[=+\-@\t\r]/.test(text) ? "'" + text : text;
            return '"' + safe.replaceAll('"', '""') + '"';
        }
        const csv = '\ufeff序号,时间,列名,预测值\r\n' + rows.map((row, index) =>
            [index + 1, quote(row.time), quote(name), row.value].join(',')).join('\r\n');
        const url = URL.createObjectURL(new Blob([csv], {type: 'text/csv;charset=utf-8'}));
        const link = document.createElement('a');
        link.href = url;
        link.download = '电碳预测结果.csv';
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

    horizon.addEventListener('input', syncHorizonUI);
    horizonPresets.addEventListener('click', event => {
        const button = event.target.closest('button[data-days]');
        if (!button || button.disabled) return;
        const perDay = stepSeconds ? Math.round(86400 / stepSeconds) : 24;
        horizon.value = String(Math.min(horizonLimit, Math.max(1, Math.round(Number(button.dataset.days) * perDay))));
        syncHorizonUI();
    });
    input.addEventListener('change', loadColumns);
    targets.addEventListener('change', syncControls);
    time.addEventListener('change', () => {
        if (activeGraph()) refreshGraphMapping(graphTarget.value);
    });
    graphFile.addEventListener('change', () => {
        extractedGraphFile = undefined;
        reportFile.value = '';
        reportExtraction('');
        refreshGraphMapping('', true);
    });
    reportFile.addEventListener('change', extractReportGraph);
    graphColumn.addEventListener('change', () => refreshGraphMapping(graphTarget.value));
    graphTarget.addEventListener('change', () => refreshGraphMapping(graphTarget.value));
    get('clear-forecast-graph').addEventListener('click', () => {
        if (graphFile) graphFile.value = '';
        extractedGraphFile = undefined;
        reportFile.value = '';
        reportExtraction('');
        refreshGraphMapping();
    });
    resultColumn.addEventListener('change', () => displaySeries(resultColumn.value));
    get('forecast-point-time').addEventListener('change', event => {
        if (event.target.value !== '') displayForecastPoint(resultColumn.value, Number(event.target.value));
    });
    chartWindowGroup.addEventListener('click', event => {
        const btn = event.target.closest('button[data-window]');
        if (!btn) return;
        chartWindow = btn.dataset.window;
        displayChart(resultColumn.value);
    });
    baselineToggle.addEventListener('change', () => {
        showBaseline = baselineToggle.checked;
        displayChart(resultColumn.value);
    });
    function saveChartImage() {
        if (!chart) return;
        const source = chart.canvas;
        const out = document.createElement('canvas');
        out.width = source.width;
        out.height = source.height;
        const ctx = out.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, out.width, out.height);
        ctx.drawImage(source, 0, 0);
        const link = document.createElement('a');
        link.href = out.toDataURL('image/png');
        link.download = `电碳预测趋势_${(resultColumn.value || 'chart').replace(/[\\/:*?"<>|]/g, '_')}.png`;
        link.click();
    }

    get('forecast-progress-toggle').addEventListener('click', () => {
        const box = get('forecast-progress');
        if (busy) return;
        const collapsed = box.dataset.collapsed === 'true';
        box.dataset.collapsed = String(!collapsed);
        const meta = get('forecast-progress-meta');
        meta.textContent = meta.textContent.replace(/点击(展开|收起)各阶段耗时/, collapsed ? '点击收起各阶段耗时' : '点击展开各阶段耗时');
    });
    get('save-forecast-chart').addEventListener('click', saveChartImage);
    function resetPage() {
        if (busy) return;
        file = undefined;
        input.value = '';
        get('history-filename').textContent = '选择历史数据 CSV';
        time.replaceChildren(new Option('自动识别', ''));
        targets.replaceChildren();
        resultColumn.replaceChildren();
        horizonLimit = 720;
        horizon.max = '720';
        horizon.value = '168';
        get('horizon-hint').textContent = '';
        if (graphFile) graphFile.value = '';
        reportFile.value = '';
        extractedGraphFile = undefined;
        graphInfo = undefined;
        graphProfileKey = undefined;
        generationColumns = new Set();
        mappingNotice = '';
        factorMappings.clear();
        staleMappings.clear();
        forecastColumnLabels.clear();
        graphColumn.replaceChildren();
        graphTarget.replaceChildren(new Option('自动匹配', ''));
        factorRows.replaceChildren();
        get('graph-mapping-fields').hidden = true;
        get('graph-factor-table').hidden = true;
        const graphDetails = document.querySelector('.forecast-graph-input');
        if (graphDetails) graphDetails.open = false;
        reportExtraction('');
        reportGraph('');
        clearResults();
        get('forecast-progress').hidden = true;
        report('');
        syncControls();
    }

    get('reset-forecast').addEventListener('click', resetPage);
    get('forecast-form').addEventListener('submit', predict);
    get('export-forecast').addEventListener('click', exportCsv);
    syncControls();
})();

