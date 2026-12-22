(() => {
    const PATENTS = [
        {
            id: 'table-relation',
            title: '《一种基于实体增强的表格型电碳文档关系抽取方法》',
            badge: '专利申请受理通知书',
            meta: '申请号：202410292638.0 · 申请人：云南大学 · 申请日：2024-03-13',
            pages: [
                { src: 'assets/patents/patent-table-1.png', label: '受理通知书（第 1 页）' },
            ],
        },
        {
            id: 'formula-relation',
            title: '《一种电力碳排放计算公式中的实体关系抽取方法》',
            badge: '发明专利证书',
            meta: '专利号：ZL 2024 1 0086361.6 · 授权公告号：CN 117609519 B · 专利权人：云南大学',
            pages: [
                { src: 'assets/patents/patent-formula-1.png', label: '证书主页（第 1 页）' },
                { src: 'assets/patents/patent-formula-2.png', label: '证书续页（第 2 页）' },
            ],
        },
        {
            id: 'generation-forecast',
            title: '《一种知识图谱引导的发电量预测方法》',
            badge: '专利申请受理通知书',
            meta: '申请号：202510004734.5 · 申请人：云南大学 · 申请日：2025-01-02',
            pages: [
                { src: 'assets/patents/patent-forecast-1.png', label: '受理通知书（第 1 页）' },
            ],
        },
    ];

    function normalizeTitle(text) {
        return String(text || '').trim().replace(/[《》\s]+/g, '');
    }

    function findPatent(query) {
        const key = normalizeTitle(query);
        if (!key) return null;
        return PATENTS.find(item => (
            item.id === query || normalizeTitle(item.title) === key
        )) || null;
    }

    let modalEl = null;
    let currentPatent = null;
    let currentPage = 0;
    let zoomLevel = 1;
    let fitWidth = 0;
    let lastActiveElement = null;

    function clampZoom(val) {
        return Math.min(4, Math.max(0.5, Math.round(val * 100) / 100));
    }

    function ensureModal() {
        if (modalEl) return modalEl;
        const overlay = document.createElement('div');
        overlay.className = 'patent-modal';
        overlay.setAttribute('role', 'dialog');
        overlay.setAttribute('aria-modal', 'true');
        overlay.setAttribute('aria-labelledby', 'patent-modal-title');
        overlay.hidden = true;
        overlay.innerHTML = `
            <div class="patent-modal-backdrop" data-patent-close></div>
            <div class="patent-modal-dialog" role="document">
                <header class="patent-modal-header">
                    <div class="patent-modal-heading">
                        <div class="patent-modal-title-row">
                            <span class="patent-modal-badge" id="patent-modal-badge"></span>
                            <h3 id="patent-modal-title"></h3>
                        </div>
                        <p class="patent-modal-meta" id="patent-modal-meta"></p>
                    </div>
                    <div class="patent-modal-tools">
                        <div class="patent-modal-pages" id="patent-modal-pages" hidden></div>
                        <div class="patent-modal-zoom" role="group" aria-label="图片缩放">
                            <button type="button" class="patent-tool-btn" data-patent-zoom="out" title="缩小">−</button>
                            <button type="button" class="patent-tool-btn patent-zoom-label" data-patent-zoom="reset" id="patent-zoom-label" title="适应窗口">适应</button>
                            <button type="button" class="patent-tool-btn" data-patent-zoom="in" title="放大">+</button>
                        </div>
                        <button type="button" class="patent-close-btn" data-patent-close aria-label="关闭专利图片">✕</button>
                    </div>
                </header>
                <div class="patent-modal-stage" id="patent-modal-stage">
                    <div class="patent-modal-canvas" id="patent-modal-canvas">
                        <img id="patent-modal-img" alt="" decoding="async" draggable="false" />
                    </div>
                </div>
                <footer class="patent-modal-footer">
                    <span id="patent-modal-caption" class="patent-modal-caption"></span>
                    <span class="patent-modal-hint">滚轮缩放 · 放大后可拖动 · 双击还原 · 按 Esc 关闭</span>
                </footer>
            </div>
        `;
        document.body.appendChild(overlay);

        const stage = overlay.querySelector('#patent-modal-stage');
        const img = overlay.querySelector('#patent-modal-img');

        img.addEventListener('load', () => {
            computeFitWidth();
            applyZoom();
        });

        stage.addEventListener('wheel', event => {
            if (!modalEl || modalEl.hidden) return;
            event.preventDefault();
            if (!fitWidth) computeFitWidth();
            const factor = event.deltaY < 0 ? 1.15 : 1 / 1.15;
            setZoom(zoomLevel * factor, { clientX: event.clientX, clientY: event.clientY });
        }, { passive: false });

        let dragState = null;
        stage.addEventListener('mousedown', event => {
            if (event.button !== 0 || zoomLevel <= 1.01) return;
            dragState = {
                startX: event.clientX,
                startY: event.clientY,
                scrollLeft: stage.scrollLeft,
                scrollTop: stage.scrollTop,
            };
            stage.classList.add('is-dragging');
            event.preventDefault();
        });
        window.addEventListener('mousemove', event => {
            if (!dragState) return;
            stage.scrollLeft = dragState.scrollLeft - (event.clientX - dragState.startX);
            stage.scrollTop = dragState.scrollTop - (event.clientY - dragState.startY);
        });
        window.addEventListener('mouseup', () => {
            if (!dragState) return;
            dragState = null;
            stage.classList.remove('is-dragging');
        });
        window.addEventListener('resize', () => {
            if (!modalEl || modalEl.hidden) return;
            computeFitWidth();
            applyZoom();
        });

        stage.addEventListener('dblclick', event => {
            if (event.target.id !== 'patent-modal-img') return;
            if (Math.abs(zoomLevel - 1) > 0.05) {
                setZoom(1);
            } else {
                setZoom(1.6, { clientX: event.clientX, clientY: event.clientY });
            }
        });

        overlay.addEventListener('click', event => {
            if (event.target.closest('[data-patent-close]')) {
                closeModal();
                return;
            }
            const zoomBtn = event.target.closest('[data-patent-zoom]');
            if (zoomBtn) {
                const action = zoomBtn.dataset.patentZoom;
                if (action === 'in') setZoom(zoomLevel * 1.2);
                else if (action === 'out') setZoom(zoomLevel / 1.2);
                else setZoom(1);
                return;
            }
            const pageBtn = event.target.closest('[data-patent-page]');
            if (pageBtn) {
                const idx = Number(pageBtn.dataset.patentPage);
                if (Number.isInteger(idx)) showPage(idx);
            }
        });

        document.addEventListener('keydown', event => {
            if (!modalEl || modalEl.hidden) return;
            if (event.key === 'Escape') {
                event.preventDefault();
                closeModal();
            } else if (event.key === 'ArrowLeft' && currentPatent && currentPatent.pages.length > 1) {
                event.preventDefault();
                showPage((currentPage - 1 + currentPatent.pages.length) % currentPatent.pages.length);
            } else if (event.key === 'ArrowRight' && currentPatent && currentPatent.pages.length > 1) {
                event.preventDefault();
                showPage((currentPage + 1) % currentPatent.pages.length);
            } else if (event.key === '+' || event.key === '=') {
                event.preventDefault();
                setZoom(zoomLevel + 0.25);
            } else if (event.key === '-') {
                event.preventDefault();
                setZoom(zoomLevel - 0.25);
            } else if (event.key === '0') {
                event.preventDefault();
                setZoom(1);
            }
        });

        modalEl = overlay;
        return modalEl;
    }

    function computeFitWidth() {
        if (!modalEl || modalEl.hidden) return 0;
        const img = modalEl.querySelector('#patent-modal-img');
        const stage = modalEl.querySelector('#patent-modal-stage');
        if (!img || !stage || !img.naturalWidth || !img.naturalHeight) return 0;
        if (stage.clientWidth < 50 || stage.clientHeight < 50) return 0;
        const availW = Math.max(200, stage.clientWidth - 36);
        const availH = Math.max(200, stage.clientHeight - 36);
        const ratio = Math.min(availW / img.naturalWidth, availH / img.naturalHeight, 1);
        fitWidth = Math.max(120, Math.round(img.naturalWidth * ratio));
        return fitWidth;
    }

    function applyZoom(anchor) {
        if (!modalEl) return;
        const img = modalEl.querySelector('#patent-modal-img');
        const label = modalEl.querySelector('#patent-zoom-label');
        const stage = modalEl.querySelector('#patent-modal-stage');
        if (!img || !stage) return;

        let anchorState = null;
        if (anchor && img.offsetWidth > 0 && img.offsetHeight > 0) {
            const imgRect = img.getBoundingClientRect();
            const stageRect = stage.getBoundingClientRect();
            anchorState = {
                relX: (anchor.clientX - imgRect.left) / imgRect.width,
                relY: (anchor.clientY - imgRect.top) / imgRect.height,
                offsetX: anchor.clientX - stageRect.left,
                offsetY: anchor.clientY - stageRect.top,
            };
        }

        if (!fitWidth) computeFitWidth();
        const isDefault = Math.abs(zoomLevel - 1) < 0.01;
        if (isDefault) {
            img.style.width = fitWidth ? `${fitWidth}px` : '';
            img.classList.remove('is-zoomed');
            stage.classList.remove('is-zoomed');
            if (label) label.textContent = '适应';
            stage.scrollTop = 0;
            stage.scrollLeft = 0;
        } else {
            const base = fitWidth || img.offsetWidth || 600;
            img.style.width = `${Math.round(base * zoomLevel)}px`;
            img.classList.toggle('is-zoomed', zoomLevel > 1.01);
            stage.classList.toggle('is-zoomed', zoomLevel > 1.01);
            if (label) label.textContent = `${Math.round(zoomLevel * 100)}%`;
            if (anchorState) {
                const newRect = img.getBoundingClientRect();
                const stageRect = stage.getBoundingClientRect();
                const imgLeftInContent = stage.scrollLeft + (newRect.left - stageRect.left);
                const imgTopInContent = stage.scrollTop + (newRect.top - stageRect.top);
                stage.scrollLeft = Math.max(0, imgLeftInContent + anchorState.relX * newRect.width - anchorState.offsetX);
                stage.scrollTop = Math.max(0, imgTopInContent + anchorState.relY * newRect.height - anchorState.offsetY);
            }
        }
    }

    function setZoom(nextZoom, anchor) {
        zoomLevel = clampZoom(nextZoom);
        applyZoom(anchor);
    }

    function showPage(index) {
        if (!currentPatent || !modalEl) return;
        const pages = currentPatent.pages;
        currentPage = Math.max(0, Math.min(index, pages.length - 1));
        const page = pages[currentPage];
        const img = modalEl.querySelector('#patent-modal-img');
        const caption = modalEl.querySelector('#patent-modal-caption');
        const stage = modalEl.querySelector('#patent-modal-stage');

        fitWidth = 0;
        img.src = page.src;
        img.alt = `${currentPatent.title} - ${page.label}`;
        if (caption) {
            caption.textContent = pages.length > 1
                ? `${page.label}（共 ${pages.length} 页，可用 ← / → 切换）`
                : page.label;
        }
        zoomLevel = 1;
        if (img.complete && img.naturalWidth) computeFitWidth();
        applyZoom();
        if (stage) {
            stage.scrollTop = 0;
            stage.scrollLeft = 0;
        }
        modalEl.querySelectorAll('[data-patent-page]').forEach(btn => {
            const active = Number(btn.dataset.patentPage) === currentPage;
            btn.classList.toggle('is-active', active);
            btn.setAttribute('aria-pressed', String(active));
        });
    }

    function openPatent(query) {
        const patent = typeof query === 'object' && query?.pages ? query : findPatent(query);
        if (!patent) return false;
        const overlay = ensureModal();
        lastActiveElement = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        currentPatent = patent;
        currentPage = 0;

        overlay.querySelector('#patent-modal-badge').textContent = patent.badge;
        overlay.querySelector('#patent-modal-title').textContent = patent.title;
        overlay.querySelector('#patent-modal-meta').textContent = patent.meta;

        const pagesBox = overlay.querySelector('#patent-modal-pages');
        pagesBox.innerHTML = '';
        if (patent.pages.length > 1) {
            pagesBox.hidden = false;
            patent.pages.forEach((p, idx) => {
                const btn = document.createElement('button');
                btn.type = 'button';
                btn.className = 'patent-tool-btn patent-page-btn';
                btn.dataset.patentPage = String(idx);
                btn.textContent = `第 ${idx + 1} 页`;
                btn.title = p.label;
                pagesBox.appendChild(btn);
            });
        } else {
            pagesBox.hidden = true;
        }

        overlay.hidden = false;
        document.body.classList.add('patent-modal-open');
        showPage(0);
        const closeBtn = overlay.querySelector('.patent-close-btn');
        if (closeBtn) closeBtn.focus({ preventScroll: true });
        return true;
    }

    function closeModal() {
        if (!modalEl || modalEl.hidden) return;
        modalEl.hidden = true;
        document.body.classList.remove('patent-modal-open');
        if (lastActiveElement && typeof lastActiveElement.focus === 'function') {
            lastActiveElement.focus({ preventScroll: true });
        }
        lastActiveElement = null;
    }

    function enhanceItem(li) {
        if (!li || li.dataset.patentEnhanced === '1') return;
        const rawText = (li.textContent || '').trim();
        const patent = findPatent(rawText);
        if (!patent) return;

        li.dataset.patentEnhanced = '1';
        li.classList.add('patent-reference-title');
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'patent-reference-link';
        btn.title = `点击查看${patent.badge}`;
        btn.setAttribute('aria-haspopup', 'dialog');
        btn.textContent = rawText;
        btn.addEventListener('click', () => openPatent(patent));
        li.replaceChildren(btn);
    }

    function enhance(root = document) {
        const container = root && typeof root.querySelectorAll === 'function' ? root : document;
        container.querySelectorAll('.patent-references li').forEach(enhanceItem);
    }

    function observePatentFooters() {
        enhance(document);
        document.querySelectorAll('.patent-references').forEach(footer => {
            if (footer.dataset.patentObserved === '1') return;
            footer.dataset.patentObserved = '1';
            const observer = new MutationObserver(() => enhance(footer));
            observer.observe(footer, { childList: true, subtree: true });
        });
    }

    window.PatentViewer = {
        open: openPatent,
        close: closeModal,
        enhance,
        find: findPatent,
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', observePatentFooters);
    } else {
        observePatentFooters();
    }
})();
