/* Automatic checks are server-owned; never mark a graph runnable in the browser. */
(() => {
    const params = new URLSearchParams(location.search);
    let inflight = null, pendingDraft = null;
    const box = document.createElement('section');
    box.id = 'kg-automatic-status';
    box.className = 'panel';
    const isCalculationModule = /\/(low-carbon-dispatch|spatiotemporal-carbon-factor)\.html$/.test(location.pathname);
    if (!isCalculationModule && params.get('mode') !== 'accounting') (document.querySelector('main') || document.body).prepend(box);

    function display(items) {
        box.replaceChildren();
        const head = document.createElement('div');
        head.className = 'auto-sync-head';
        const title = document.createElement('span');
        title.className = 'auto-sync-title';
        const dot = document.createElement('i');
        dot.className = 'auto-sync-dot';
        title.append(dot, document.createTextNode('资料自动检查与计算就绪状态'));
        head.append(title);
        box.append(head);

        if (!items.length) {
            const empty = document.createElement('p');
            empty.className = 'bw-step-desc';
            empty.textContent = '尚无综合图，请先上传资料并生成综合图。';
            box.append(empty);
            return;
        }

        const list = document.createElement('div');
        list.className = 'auto-sync-list';
        for (const item of items) {
            const row = document.createElement('div');
            row.className = `auto-sync-item${item.state === 'ready' ? ' is-ready' : ''}`;

            const textWrap = document.createElement('div');
            textWrap.className = 'auto-sync-text';
            const badge = document.createElement('span');
            badge.className = 'auto-sync-badge';
            badge.textContent = item.state === 'ready' ? '已就绪' : '仅图谱 / 待补资料';
            const nameEl = document.createElement('strong');
            nameEl.textContent = item.name;
            const msgEl = document.createElement('span');
            msgEl.textContent = item.message;
            textWrap.append(badge, nameEl, msgEl);

            const links = document.createElement('div');
            links.className = 'auto-sync-links';
            for (const [consumer, label] of [['dispatch', '打开低碳调度'], ['factor', '打开碳因子核算']]) {
                const a = document.createElement('a');
                a.href = item.links[consumer];
                a.className = `auto-sync-link${item.ready?.[consumer] ? ' primary' : ''}`;
                a.textContent = label;
                links.append(a);
            }
            if (item.state !== 'ready') {
                const a = document.createElement('a');
                a.href = item.builder_url + '#kg-business';
                a.className = 'auto-sync-link';
                a.textContent = '补充业务资料';
                if (location.pathname.endsWith('kg-builder.html')) {
                    a.addEventListener('click', event => {
                        event.preventDefault();
                        window.dispatchEvent(new CustomEvent('kg-open-business-workbench'));
                    });
                }
                links.append(a);
            }
            row.append(textWrap, links);
            list.append(row);
        }
        box.append(list);
    }

    async function sync(draft) {
        if (inflight) {
            if (draft) pendingDraft = draft;
            return inflight;
        }
        box.textContent = '正在自动检查业务数据并同步计算快照，请稍候…';
        inflight = (async () => {
            const r = await fetch(location.pathname.replace(/[^/]*$/, '') + 'api/knowledge-graph/automatic/sync', {
                method: 'POST',
                headers: { Authorization: 'Bearer ' + localStorage.getItem('token'), 'Content-Type': 'application/json' },
                body: JSON.stringify(draft ? { draft_id: draft } : {}),
            });
            const b = await r.json();
            if (!r.ok || !b.success) throw Error(b.error?.message || '自动检查失败');
            display(b.data.items);
            window.dispatchEvent(new CustomEvent('kg-auto-checked', { detail: { items: b.data.items } }));
            return b.data.items;
        })().finally(() => {
            inflight = null;
            if (pendingDraft) {
                const id = pendingDraft;
                pendingDraft = null;
                void sync(id).catch(e => { box.textContent = e.message; });
            }
        });
        return inflight;
    }

    async function forModule(consumer) {
        if (params.has('release_id')) return {};
        try {
            const items = await sync(params.get('draft_id'));
            const relevant = i => consumer === 'dispatch' ? i.profile === 'dispatch' : ['direct_factor', 'average_factor'].includes(i.profile);
            const item = params.get('draft_id')
                ? items.find(i => i.draft_id === params.get('draft_id') && (!i.profile || relevant(i)))
                : items.find(relevant) || items.find(i => !i.profile);
            if (!item) return { blocked: true, message: '尚无此用途的综合图资料，请先生成或补充对应资料。' };
            if (!item.ready[consumer]) {
                void window.KGSourceGraph?.showDraft(item.draft_id);
                return { blocked: true, message: item.message };
            }
            return { release_id: item.release_id };
        } catch (e) {
            box.textContent = '自动检查暂未完成：' + e.message;
            return { blocked: true, message: box.textContent };
        }
    }

    window.KGAutomatic = { sync, forModule };
    if (location.pathname.endsWith('kg-builder.html') && (!params.get('type') || params.get('type') === 'all')) {
        let timer;
        const run = () => {
            clearTimeout(timer);
            timer = setTimeout(() => {
                const id = document.getElementById('neo4j-dataset-select')?.value || params.get('dataset');
                if (id) void sync(id).catch(e => { box.textContent = e.message; });
            }, 400);
        };
        window.addEventListener('kg-graph-updated', run);
        window.addEventListener('kg-draft-updated', run);
        run();
    }
})();
