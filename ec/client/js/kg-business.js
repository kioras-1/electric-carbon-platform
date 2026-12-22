/* Stage6: source-bound business enrichment inside the existing independent builder page. */
(() => {
    if (new URLSearchParams(location.search).get('type') && new URLSearchParams(location.search).get('type') !== 'all') return;
    const token = localStorage.getItem('token');
    if (!token) return;
    const api = window.APP_CONFIG?.coreApiBaseUrl || `${location.origin}/api`;
    let state = null, busy = false, draftId = '';

    const ISSUE_TIPS = {
        SOURCE_PARSE_FAILED: '部分文档表头含空列或重复列（若该文档为普通政策/论文 PDF，可直接在步骤 1 补充对应 Excel 业务明细表）。',
        TARGET_UNRESOLVED: '未在当前文档中找到对应的电厂/区域核算目标（请核对「目标 ID」或在步骤 1 关联配套业务表）。',
        TARGET_MISSING: '目标实体在当前业务数据中不存在，请补充对应的基础台账与机组归属信息。',
        LOCAL_UNITS_MISSING: '目标电厂/区域下缺少完整的机组归属清单，请补充机组明细表。',
        TARGET_TYPE: '当前目标实体类型与所选业务用途不匹配，请检查业务用途和目标 ID。',
        SCOPE_DECLARATION_MISSING: '缺少完整的机组/调入/燃料范围声明，系统不会自动猜测补全。',
        ZERO_DENOMINATOR: '当前时段发电量或分母为 0（缺少对应时段发电明细），暂不能计算碳排放因子。',
    };

    const panel = document.createElement('details');
    panel.className = 'panel';
    panel.id = 'business-workbench';
    panel.open = location.hash === '#kg-business';
    panel.innerHTML = `
      <summary class="bw-header" id="kg-business">
        <div class="bw-header-left">
          <span class="bw-icon" aria-hidden="true">⇄</span>
          <div class="bw-title-group">
            <span class="bw-title">业务映射与专利计算桥接</span>
            <span class="bw-subtitle">将综合图谱与配套 Excel/Word 资料校验后衔接「低碳发电调度」与「时空碳排放因子」；仅查看图谱时可保持收起</span>
          </div>
        </div>
        <div class="bw-header-right">
          <span class="bw-pill" id="business-header-badge">未检查</span>
          <span class="bw-pill" id="business-revision">等待读取草稿</span>
          <span class="bw-chevron">展开配置</span>
        </div>
      </summary>
      <div class="bw-body">
        <section class="bw-step-card">
          <div class="bw-step-head">
            <div class="bw-step-title"><span class="bw-step-num">1</span>关联业务资料</div>
            <button type="button" class="button small" id="business-reload">刷新当前草稿</button>
          </div>
          <p class="bw-step-desc">数值严格来自已关联原件，不自动补零。若当前草稿仅含文字报告或政策 PDF，可在此补充配套 Excel/Word 明细表（可多选，每批 ≤ 15MB）。</p>
          <div class="bw-upload-row">
            <label class="bw-file-picker">
              <input class="bw-file-input" type="file" id="business-files" multiple accept=".xlsx,.csv,.docx,.pdf,.txt,.md,.json,.png,.jpg,.jpeg">
              <span class="bw-file-trigger">选择业务文件…</span>
              <span class="bw-file-hint" id="business-files-label">支持 .xlsx / .docx / .csv / .pdf / .json / 图片</span>
            </label>
            <button type="button" class="button" id="business-attach">关联所选文件</button>
          </div>
          <ul class="bw-source-list" id="business-sources"></ul>
        </section>

        <section class="bw-step-card">
          <div class="bw-step-head">
            <div class="bw-step-title"><span class="bw-step-num">2</span>核算目标与时段配置</div>
          </div>
          <div class="bw-form-grid">
            <label class="bw-field">
              <span>业务用途</span>
              <select id="business-profile">
                <option value="direct_factor">直接碳因子</option>
                <option value="average_factor">调入修正平均因子</option>
                <option value="dispatch">低碳调度</option>
              </select>
            </label>
            <label class="bw-field">
              <span>资料上下文</span>
              <select id="business-context">
                <option value="factor_v1">地区发电与调入核算场景</option>
                <option value="dispatch_v1">三厂联合调度场景</option>
                <option value="member_dataset">其他文档（需明确身份）</option>
              </select>
            </label>
            <label class="bw-field">
              <span>目标 ID 或已确认别名</span>
              <input id="business-target" value="plant-01" placeholder="例如 plant-01 / area-b / region-01">
            </label>
          </div>
          <div class="bw-form-grid two-col">
            <label class="bw-field">
              <span>查询起点</span>
              <input id="business-start" value="2026-01-04T12:00:00+08:00">
            </label>
            <label class="bw-field">
              <span>查询终点</span>
              <input id="business-end" value="2026-01-04T13:00:00+08:00">
            </label>
          </div>

          <details class="bw-subdetails">
            <summary>高级核对与人工干预（可选，仅在缺项或需人工裁决时展开）</summary>
            <div class="bw-subdetails-body">
              <div class="bw-check-grid">
                <label class="bw-check-item"><input type="checkbox" id="business-reference"><span>明确补充已有场景的实体身份和拓扑（不补充数值，不冒充原文）</span></label>
                <label class="bw-check-item"><input type="checkbox" id="business-coverage"><span>采用该场景已核对的完整机组、调入边和燃料清单声明</span></label>
                <label class="bw-check-item"><input type="checkbox" id="business-parameter-scope"><span>确认静态排放参数适用于已上传场景的时段（用于全量调度资料）</span></label>
                <label class="bw-check-item"><input type="checkbox" id="business-ocr"><span>已核对图片 OCR 中的主体、时间、单位和数值</span></label>
              </div>
              <label class="bw-field">
                <span>补充或裁决说明</span>
                <input id="business-note" placeholder="说明别名、单位补充、资料性质或冲突取舍的依据">
              </label>
              <div class="bw-inline-row">
                <label class="bw-field">
                  <span>核对所关联资料的性质</span>
                  <select id="business-nature">
                    <option value="unknown">尚未确认</option>
                    <option value="simulated">场景仿真资料</option>
                    <option value="observed">实测资料</option>
                    <option value="mixed">混合来源</option>
                  </select>
                </label>
                <button type="button" class="button" id="business-confirm-nature">保存资料性质确认</button>
              </div>
              <details class="bw-subdetails">
                <summary>字段映射、别名与默认字段（JSON）</summary>
                <div class="bw-subdetails-body">
                  <p class="bw-step-desc">格式：bindings 为明确别名绑定，field_maps 按文件名设置原字段到业务字段，defaults 仅用于有说明的补充；不会把实际发电量变成能力或需求。</p>
                  <textarea class="bw-textarea" id="business-config" rows="5">{}</textarea>
                </div>
              </details>
              <details class="bw-subdetails">
                <summary>人工补充记录（JSON，需先填写上方裁决说明）</summary>
                <div class="bw-subdetails-body">
                  <p class="bw-step-desc">按集合提交 JSON，如 fuel_records、capacity_records、entities、relations、scope_declarations。补充来源会标记为人工，不会标记为原文。</p>
                  <textarea class="bw-textarea" id="business-manual" rows="5">{}</textarea>
                  <div><button type="button" class="button" id="business-supplement">保存人工补充</button></div>
                </div>
              </details>
            </div>
          </details>
        </section>

        <section class="bw-step-card">
          <div class="bw-step-head">
            <div class="bw-step-title"><span class="bw-step-num">3</span>完整性检查与校验结果</div>
          </div>
          <div class="bw-action-bar">
            <button type="button" class="button primary" id="business-prepare">执行映射与完整性检查</button>
            <button type="button" class="button" id="business-download" disabled>下载规范候选数据</button>
          </div>
          <p class="bw-status-line" id="business-status" role="status"></p>
          <div id="business-summary"></div>
          <div class="bw-conflict-box" id="business-conflicts"></div>
          <details class="bw-subdetails">
            <summary>业务实体对应与来源溯源</summary>
            <div class="bw-subdetails-body">
              <div class="bw-bindings-list" id="business-bindings"></div>
            </div>
          </details>
        </section>
      </div>`;

    const footer = document.querySelector('.patent-references');
    (footer?.parentNode || document.querySelector('main')).insertBefore(panel, footer || null);

    const get = id => document.getElementById(id);
    const updateChevronText = () => {
        const chev = panel.querySelector('.bw-chevron');
        if (chev) chev.textContent = panel.open ? '收起面板' : '展开配置';
    };
    panel.addEventListener('toggle', updateChevronText);
    updateChevronText();

    const openForHash = () => {
        if (location.hash === '#kg-business') {
            panel.open = true;
            updateChevronText();
            panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
    };
    window.addEventListener('hashchange', openForHash);
    window.addEventListener('kg-open-business-workbench', () => {
        panel.open = true;
        updateChevronText();
        panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });

    get('business-files').addEventListener('change', () => {
        const files = [...get('business-files').files];
        get('business-files-label').textContent = files.length
            ? `已选 ${files.length} 个文件：${files.map(f => f.name).join('、')}`
            : '支持 .xlsx / .docx / .csv / .pdf / .json / 图片';
    });

    function setHeaderBadge(text, tone = '') {
        const badge = get('business-header-badge');
        if (!badge) return;
        badge.textContent = text;
        badge.className = 'bw-pill' + (tone ? ` ${tone}` : '');
    }

    function status(message, error = false) {
        const el = get('business-status');
        el.textContent = message;
        el.classList.toggle('is-error', Boolean(error));
    }

    async function call(path, options = {}) {
        const response = await fetch(api + path, { ...options, headers: { Authorization: `Bearer ${token}`, ...options.headers } });
        const result = await response.json().catch(() => ({}));
        if (!response.ok || result.success === false) throw new Error(result.error?.message || result.message || `请求失败 ${response.status}`);
        return result.data;
    }

    const base = () => `/knowledge-graph/drafts/${encodeURIComponent(draftId)}/business`;
    const json = value => ({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) });
    function selected() { return get('neo4j-dataset-select')?.value || new URLSearchParams(location.search).get('dataset') || ''; }

    function addLine(parent, text, cls = '') {
        const p = document.createElement('p');
        if (cls) p.className = cls;
        p.textContent = text;
        parent.append(p);
        return p;
    }

    function renderSources() {
        const list = get('business-sources');
        list.replaceChildren();
        for (const source of state.inputs?.sources || []) {
            const li = document.createElement('li');
            li.className = 'bw-source-chip';

            const nameSpan = document.createElement('span');
            nameSpan.textContent = source.filename;

            const kindBadge = document.createElement('span');
            kindBadge.className = `bw-source-kind${source.kind === 'manual' ? ' manual' : ''}`;
            kindBadge.textContent = source.kind === 'manual' ? '人工补充' : '文档资料';

            const hashSpan = document.createElement('span');
            hashSpan.className = 'bw-source-hash';
            hashSpan.textContent = `#${source.sha256.slice(0, 8)}`;

            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'button small danger-outline';
            button.textContent = '解除关联';
            button.onclick = () => operate(async () => {
                await call(base() + '/sources/' + encodeURIComponent(source.source_file_id), { method: 'DELETE', ...json({ revision: state.revision }) });
                await reload(false);
                status('已解除业务关联，原文件和历史仍保留。');
            });

            li.append(nameSpan, kindBadge, hashSpan, button);
            list.append(li);
        }
    }

    async function renderPreparation(preparation) {
        const box = get('business-summary');
        box.replaceChildren();
        get('business-conflicts').replaceChildren();
        if (!preparation?.available) {
            get('business-download').disabled = true;
            setHeaderBadge('仅作图谱展示', '');
            const banner = document.createElement('div');
            banner.className = 'bw-result-banner';
            addLine(banner, '尚未执行业务映射检查', 'bw-result-headline');
            addLine(banner, '若仅查看综合知识图谱无需操作；如需用于低碳调度或碳排放因子计算，请在步骤 1 关联配套业务表后点击上方检查按钮。', 'bw-step-desc');
            box.append(banner);
            return;
        }
        const summary = preparation.summary;
        get('business-download').disabled = !!preparation.stale;

        const tone = preparation.stale ? 'stale' : summary.profile_data_complete ? 'ready' : 'warn';
        setHeaderBadge(
            preparation.stale ? '草稿已变更 · 需重检' : summary.profile_data_complete ? '数据完整 · 可计算' : '待补充业务表',
            tone
        );

        const banner = document.createElement('div');
        banner.className = `bw-result-banner ${tone}`;
        addLine(
            banner,
            preparation.stale
                ? '草稿内容已变化，上次映射结果已过期，请重新执行完整性检查。'
                : summary.profile_data_complete
                    ? '✓ 本用途业务数据完整，系统已自动完成模型适配检查并生成可用快照。'
                    : '当前文档尚缺少完整的计算业务明细，暂不能直接用于调度或碳因子计算。',
            'bw-result-headline'
        );

        const metrics = document.createElement('div');
        metrics.className = 'bw-metric-row';
        const addMetric = (text, extra = '') => {
            const span = document.createElement('span');
            span.className = 'bw-metric' + (extra ? ` ${extra}` : '');
            span.textContent = text;
            metrics.append(span);
        };
        addMetric(`结构校验：${summary.schema_valid ? '通过' : '未通过'}`, summary.schema_valid ? 'ok' : 'bad');
        addMetric(`语义校验：${summary.semantic_valid ? '通过' : '未通过'}`, summary.semantic_valid ? 'ok' : 'bad');
        addMetric(`去重识别：${summary.duplicates.length} 组`);
        addMetric(`数值冲突：${summary.conflicts.length} 组`, summary.conflicts.length ? 'bad' : 'ok');
        banner.append(metrics);

        const problems = [...summary.issues, ...(summary.validation.errors || []), ...(summary.validation.profiles || []).flatMap(p => p.missing || [])];
        if (problems.length) {
            const guidance = document.createElement('ul');
            guidance.className = 'bw-guidance-list';
            const seenTips = new Set();
            for (const issue of problems) {
                const tip = ISSUE_TIPS[issue.code] || issue.message;
                if (tip && !seenTips.has(tip)) {
                    seenTips.add(tip);
                    const li = document.createElement('li');
                    li.textContent = tip;
                    guidance.append(li);
                    if (seenTips.size >= 5) break;
                }
            }
            banner.append(guidance);
        }

        const techDetails = document.createElement('details');
        techDetails.className = 'bw-subdetails';
        const techSummary = document.createElement('summary');
        techSummary.textContent = `查看技术校验明细（规范摘要 ${summary.canonical_sha256.slice(0, 12)}… · ${problems.length} 条原始校验项）`;
        techDetails.append(techSummary);
        const techBody = document.createElement('div');
        techBody.className = 'bw-subdetails-body';
        const countText = Object.entries(summary.counts).filter(([, n]) => n).map(([k, n]) => `${k}=${n}`).join(' · ');
        if (countText) addLine(techBody, `记录计数：${countText}`, 'bw-step-desc');
        addLine(techBody, `规范快照摘要：${summary.canonical_sha256}（缺失字段不会自动补零）`, 'bw-step-desc');
        if (problems.length) {
            const techList = document.createElement('ul');
            techList.className = 'bw-tech-list';
            for (const issue of problems.slice(0, 100)) {
                const li = document.createElement('li');
                li.textContent = `${issue.code}：${issue.message}`;
                techList.append(li);
            }
            techBody.append(techList);
            if (problems.length > 100) addLine(techBody, `仅显示前 100 项，共 ${problems.length} 项；完整问题保留在业务快照中。`, 'bw-step-desc');
        }
        techDetails.append(techBody);
        banner.append(techDetails);
        box.append(banner);

        for (const conflict of summary.conflicts) {
            const label = document.createElement('label');
            label.className = 'bw-field';
            const title = document.createElement('span');
            title.textContent = `数值冲突裁决 · ${conflict.id}`;
            const select = document.createElement('select');
            select.dataset.businessConflict = conflict.id;
            select.add(new Option('保留冲突，不自动选择', ''));
            for (const alternative of conflict.alternatives) {
                const row = alternative.record;
                const fields = Object.entries(row).filter(([, value]) => typeof value === 'number').map(([key, value]) => `${key}=${value}`).join('，');
                select.add(new Option(`${fields}（${row.source_id.slice(-10)}）`, alternative.variant_id));
            }
            select.value = conflict.selected_variant || '';
            label.append(title, select);
            get('business-conflicts').append(label);
        }

        const mappings = await call(base() + '/result?view=mappings');
        const target = get('business-bindings');
        target.replaceChildren();
        const entities = new Map(mappings.entities.map(e => [e.id, e]));
        for (const binding of mappings.bindings.slice(0, 100)) {
            const row = document.createElement('div');
            row.className = 'bw-binding-row';
            row.textContent = `${binding.namespace}/${binding.external_dataset_id}/${binding.external_id} → ${binding.entity_id}（${entities.get(binding.entity_id)?.name || ''}）`;
            target.append(row);
        }
        for (const source of mappings.sources) {
            const row = document.createElement('div');
            row.className = 'bw-binding-row';
            row.textContent = `${source.kind}：${source.title} · 性质 ${source.data_nature} · SHA256 ${source.sha256.slice(0, 16)}…`;
            target.append(row);
        }
        if (!target.children.length) addLine(target, '暂无实体绑定记录。', 'bw-step-desc');
    }

    async function reload(applyConfig = true) {
        draftId = selected();
        if (!draftId) {
            state = null;
            setHeaderBadge('未选草稿', '');
            get('business-revision').textContent = '等待选择';
            status('请先在上方选择一个已保存的图谱草稿。');
            return;
        }
        state = await call(base());
        get('business-revision').textContent = `草稿修订 v${state.revision}`;
        renderSources();
        if (applyConfig && state.last_config) {
            const c = state.last_config;
            get('business-profile').value = c.query.profile;
            get('business-context').value = c.namespace;
            get('business-target').value = c.query.target_id;
            get('business-start').value = c.query.time_start;
            get('business-end').value = c.query.time_end;
            get('business-reference').checked = !!c.use_reference_topology;
            get('business-coverage').checked = !!c.declare_reference_coverage;
            get('business-parameter-scope').checked = !!c.static_parameter_scope_confirmed;
            get('business-ocr').checked = !!c.ocr_confirmed;
            get('business-note').value = c.supplement_note || '';
            const advanced = {};
            for (const k of ['bindings', 'defaults', 'field_maps', 'conflict_selections']) if (c[k]) advanced[k] = c[k];
            get('business-config').value = JSON.stringify(advanced, null, 2);
        }
        await renderPreparation(state.preparation);
        if (!applyConfig) window.dispatchEvent(new CustomEvent('kg-draft-updated', { detail: { draft_id: draftId, revision: state.revision } }));
    }

    async function operate(operation) {
        if (busy) return;
        busy = true;
        const ids = ['business-prepare', 'business-attach', 'business-supplement', 'business-reload', 'business-confirm-nature'];
        for (const id of ids) get(id).disabled = true;
        try {
            await operation();
        } catch (e) {
            status(e.message, true);
        } finally {
            busy = false;
            for (const id of ids) get(id).disabled = false;
        }
    }

    get('business-reload').onclick = () => operate(() => reload());
    get('business-attach').onclick = () => operate(async () => {
        if (!state) await reload();
        if (!state) return;
        const files = [...get('business-files').files];
        if (!files.length) throw new Error('请先选择需要关联的业务文件。');
        const form = new FormData();
        form.append('revision', state.revision);
        files.forEach(file => form.append('files', file));
        const data = await call(base() + '/sources', { method: 'POST', body: form });
        get('business-files').value = '';
        get('business-files-label').textContent = '支持 .xlsx / .docx / .csv / .pdf / .json / 图片';
        await reload(false);
        status(`已关联 ${data.added} 个新文件；同内容文件不会重复加入。`);
    });

    get('business-supplement').onclick = () => operate(async () => {
        if (!state) await reload();
        if (!state) return;
        await call(base() + '/supplement', { method: 'POST', ...json({ revision: state.revision, note: get('business-note').value, collections: JSON.parse(get('business-manual').value) }) });
        await reload(false);
        status('人工补充已保存，请重新执行完整性检查。');
    });

    get('business-prepare').onclick = () => operate(async () => {
        if (!state) await reload();
        if (!state) return;
        const namespace = get('business-context').value;
        const advanced = JSON.parse(get('business-config').value);
        if (!advanced || Array.isArray(advanced) || typeof advanced !== 'object') throw new Error('高级设置需要 JSON 对象。');
        const config = {
            ...advanced,
            namespace,
            external_dataset_id: namespace === 'factor_v1' ? 'factor-demo-v1' : namespace === 'dispatch_v1' ? 'sim-20261208-a593452dac84' : 'uploaded-documents',
            query: {
                profile: get('business-profile').value,
                target_id: get('business-target').value,
                time_start: get('business-start').value,
                time_end: get('business-end').value,
            },
            use_reference_topology: get('business-reference').checked,
            declare_reference_coverage: get('business-coverage').checked,
            static_parameter_scope_confirmed: get('business-parameter-scope').checked,
            ocr_confirmed: get('business-ocr').checked,
            supplement_note: get('business-note').value,
        };
        config.conflict_selections = { ...(advanced.conflict_selections || {}) };
        document.querySelectorAll('[data-business-conflict]').forEach(select => {
            if (select.value) config.conflict_selections[select.dataset.businessConflict] = select.value;
            else delete config.conflict_selections[select.dataset.businessConflict];
        });
        status('正在读取原始业务单元格并校验身份、时段、单位与完整性…');
        const data = await call(base() + '/prepare', { method: 'POST', ...json({ revision: state.revision, config }) });
        await reload(false);
        window.dispatchEvent(new CustomEvent('kg-draft-updated', { detail: { draft_id: draftId, revision: state.revision } }));
        status(data.summary.profile_data_complete ? '✓ 业务数据检查通过；已保存规范快照，可前往对应模块计算。' : '检查完成，请按下方提示补充资料或核对目标配置。');
    });

    get('business-download').onclick = () => operate(async () => {
        const response = await fetch(api + base() + '/result?download=1', { headers: { Authorization: `Bearer ${token}` } });
        if (!response.ok) throw new Error('下载失败或来源文件校验未通过');
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement('a');
        link.href = url;
        link.download = 'unified-business-candidate.json';
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    });

    get('business-confirm-nature').onclick = () => operate(async () => {
        if (!state) await reload();
        if (!state) return;
        const ids = (state.inputs?.sources || []).map(s => s.source_file_id);
        if (!ids.length) throw new Error('请先关联需要确认的业务资料。');
        await call(base() + '/source-nature', { method: 'POST', ...json({ revision: state.revision, source_ids: ids, data_nature: get('business-nature').value, note: get('business-note').value }) });
        await reload(false);
        window.dispatchEvent(new CustomEvent('kg-draft-updated'));
        status('资料性质确认已保存；请重新执行完整性检查。');
    });

    get('business-profile').onchange = () => {
        const profile = get('business-profile').value;
        get('business-context').value = profile === 'dispatch' ? 'dispatch_v1' : 'factor_v1';
        get('business-target').value = profile === 'dispatch' ? 'region-01' : profile === 'average_factor' ? 'area-b' : 'plant-01';
        get('business-start').value = profile === 'dispatch' ? '2026-01-01T10:00:00+08:00' : '2026-01-04T12:00:00+08:00';
        get('business-end').value = profile === 'dispatch' ? '2026-01-01T11:00:00+08:00' : '2026-01-04T13:00:00+08:00';
    };

    const select = get('neo4j-dataset-select');
    let timer;
    if (select) {
        select.addEventListener('change', () => operate(() => reload()));
        new MutationObserver(() => {
            clearTimeout(timer);
            timer = setTimeout(() => { if (selected() !== draftId) operate(() => reload()); }, 300);
        }).observe(select, { childList: true });
    }
    window.addEventListener('kg-auto-checked', event => {
        const item = event.detail.items.find(i => i.draft_id === draftId);
        if (item && state && item.revision !== state.revision && !busy) void operate(() => reload());
    });
    window.addEventListener('kg-graph-updated', () => { if (!busy) void operate(() => reload(false)); });
    void operate(() => reload());
})();
