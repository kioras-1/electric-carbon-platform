(() => {
    const mount = document.getElementById('loginThreeScene');
    if (!mount) return;

    const canvas = document.createElement('canvas');
    mount.appendChild(canvas);
    const ctx = canvas.getContext('2d', { alpha: true });
    if (!ctx) return;

    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const pointer = { x: -9999, y: -9999, tx: -9999, ty: -9999, active: false };
    let width = 0;
    let height = 0;
    let dpr = 1;
    let nodes = [];

    const rand = (min, max) => min + Math.random() * (max - min);

    function resize() {
        const rect = mount.getBoundingClientRect();
        width = Math.max(1, Math.floor(rect.width));
        height = Math.max(1, Math.floor(rect.height));
        dpr = Math.min(2, window.devicePixelRatio || 1);
        canvas.width = Math.floor(width * dpr);
        canvas.height = Math.floor(height * dpr);
        canvas.style.width = `${width}px`;
        canvas.style.height = `${height}px`;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        buildScene();
    }

    function buildScene() {
        const mobile = width < 720;
        const nodeCount = Math.max(mobile ? 125 : 260, Math.min(mobile ? 215 : 520, Math.floor(width * height * (mobile ? 0.00024 : 0.00027))));
        nodes = Array.from({ length: nodeCount }, (_, index) => ({
            x: rand(-40, width + 40),
            y: rand(-40, height + 40),
            vx: rand(-0.22, 0.22),
            vy: rand(-0.18, 0.18),
            size: rand(1.0, mobile ? 2.1 : 2.7),
            phase: rand(0, Math.PI * 2),
            tone: index % 4,
            shape: index % 6
        }));
    }

    function drawBase(now) {
        ctx.globalCompositeOperation = 'source-over';
        ctx.fillStyle = '#c9e3ea';
        ctx.fillRect(0, 0, width, height);

        ctx.fillStyle = 'rgba(255, 255, 255, 0.10)';
        for (let i = 0; i < 180; i++) {
            const x = (i * 97 + Math.sin(now * 0.00022 + i) * 18) % (width + 40) - 20;
            const y = (i * 53 + Math.cos(now * 0.00026 + i) * 18) % (height + 40) - 20;
            ctx.fillRect(x, y, 1.4, 1.4);
        }
    }

    function updateNodes(now) {
        nodes.forEach(node => {
            if (!reducedMotion) {
                node.x += node.vx;
                node.y += node.vy;
            }
            if (node.x < -48) node.x = width + 48;
            if (node.x > width + 48) node.x = -48;
            if (node.y < -48) node.y = height + 48;
            if (node.y > height + 48) node.y = -48;
            node.screenX = node.x + Math.sin(now * 0.001 + node.phase) * 5;
            node.screenY = node.y + Math.cos(now * 0.0011 + node.phase) * 5;
        });
    }

    function colorFor(node, alpha) {
        if (node.tone === 0) return `rgba(15, 76, 129, ${alpha})`;
        if (node.tone === 1) return `rgba(13, 148, 136, ${alpha})`;
        if (node.tone === 2) return `rgba(37, 99, 235, ${alpha})`;
        return `rgba(8, 111, 145, ${alpha})`;
    }

    function drawNodeShape(node, x, y, size, alpha) {
        ctx.beginPath();
        ctx.fillStyle = colorFor(node, alpha);
        ctx.strokeStyle = colorFor(node, alpha * 0.86);
        ctx.lineWidth = Math.max(0.8, size * 0.34);

        if (node.shape === 0 || node.shape === 3) {
            ctx.arc(x, y, size, 0, Math.PI * 2);
            ctx.fill();
            return;
        }

        if (node.shape === 1) {
            ctx.moveTo(x - size * 1.8, y);
            ctx.lineTo(x + size * 1.8, y);
            ctx.stroke();
            return;
        }

        if (node.shape === 2) {
            ctx.moveTo(x, y - size * 1.5);
            ctx.lineTo(x + size * 1.5, y);
            ctx.lineTo(x, y + size * 1.5);
            ctx.lineTo(x - size * 1.5, y);
            ctx.closePath();
            ctx.stroke();
            return;
        }

        if (node.shape === 4) {
            ctx.moveTo(x - size * 1.35, y);
            ctx.lineTo(x + size * 1.35, y);
            ctx.moveTo(x, y - size * 1.35);
            ctx.lineTo(x, y + size * 1.35);
            ctx.stroke();
            return;
        }

        ctx.rect(x - size, y - size, size * 2, size * 2);
        ctx.stroke();
    }

    function drawNetwork(now) {
        ctx.globalCompositeOperation = 'source-over';
        const pointerRadius = Math.max(170, Math.min(360, Math.min(width, height) * 0.36));
        const near = [];

        for (let i = 0; i < nodes.length; i++) {
            const a = nodes[i];
            for (let j = i + 1; j < Math.min(nodes.length, i + 18); j++) {
                const b = nodes[j];
                const distance = Math.hypot(a.screenX - b.screenX, a.screenY - b.screenY);
                if (distance > 128) continue;
                ctx.beginPath();
                ctx.strokeStyle = `rgba(15, 76, 129, ${0.12 * (1 - distance / 128)})`;
                ctx.lineWidth = 0.8;
                ctx.moveTo(a.screenX, a.screenY);
                ctx.lineTo(b.screenX, b.screenY);
                ctx.stroke();
            }
        }

        nodes.forEach(node => {
            const dx = node.screenX - pointer.x;
            const dy = node.screenY - pointer.y;
            const distance = Math.hypot(dx, dy);
            const influence = pointer.active ? Math.max(0, 1 - distance / pointerRadius) : 0;
            const pull = influence * influence;
            const px = node.screenX - dx * pull * 0.18;
            const py = node.screenY - dy * pull * 0.18;
            const breathe = Math.sin(now * 0.0015 + node.phase) * 0.5 + 0.5;
            const alpha = 0.54 + breathe * 0.20 + pull * 0.40;

            if (pull > 0.05) {
                near.push({ x: px, y: py, pull, node });
                ctx.beginPath();
                ctx.strokeStyle = colorFor(node, 0.28 * pull);
                ctx.lineWidth = 1.2;
                ctx.moveTo(px, py);
                ctx.lineTo(pointer.x, pointer.y);
                ctx.stroke();
            }

            ctx.beginPath();
            ctx.shadowColor = colorFor(node, 0.24 + pull * 0.22);
            ctx.shadowBlur = 8 + pull * 28;
            drawNodeShape(node, px, py, node.size + pull * 3.2, alpha);
        });

        ctx.shadowBlur = 0;
        for (let i = 0; i < near.length; i++) {
            for (let j = i + 1; j < near.length; j++) {
                const a = near[i];
                const b = near[j];
                const distance = Math.hypot(a.x - b.x, a.y - b.y);
                if (distance > 148) continue;
                ctx.beginPath();
                ctx.strokeStyle = `rgba(15, 76, 129, ${0.26 * (1 - distance / 148) * Math.min(1, a.pull + b.pull)})`;
                ctx.lineWidth = 1.1;
                ctx.moveTo(a.x, a.y);
                ctx.lineTo(b.x, b.y);
                ctx.stroke();
            }
        }
    }

    function step(now) {
        pointer.x += (pointer.tx - pointer.x) * 0.16;
        pointer.y += (pointer.ty - pointer.y) * 0.16;
        drawBase(now);
        updateNodes(now);
        drawNetwork(now);
        if (!reducedMotion) requestAnimationFrame(step);
    }

    function setupCardFeedback() {
        const card = document.getElementById('authCard');
        if (!card) return;

        card.addEventListener('pointermove', event => {
            const rect = card.getBoundingClientRect();
            const px = (event.clientX - rect.left) / rect.width - 0.5;
            const py = (event.clientY - rect.top) / rect.height - 0.5;
            card.style.setProperty('--tilt-x', `${(-py * 5).toFixed(2)}deg`);
            card.style.setProperty('--tilt-y', `${(px * 6).toFixed(2)}deg`);
            card.style.setProperty('--glow-x', `${((px + 0.5) * 100).toFixed(1)}%`);
            card.style.setProperty('--glow-y', `${((py + 0.5) * 100).toFixed(1)}%`);
        });

        card.addEventListener('pointerleave', () => {
            card.style.setProperty('--tilt-x', '0deg');
            card.style.setProperty('--tilt-y', '0deg');
            card.style.setProperty('--glow-x', '50%');
            card.style.setProperty('--glow-y', '18%');
        });
    }

    window.addEventListener('resize', resize, { passive: true });
    window.addEventListener('pointermove', event => {
        pointer.tx = event.clientX;
        pointer.ty = event.clientY;
        pointer.active = true;
    }, { passive: true });
    window.addEventListener('pointerleave', () => {
        pointer.tx = -9999;
        pointer.ty = -9999;
        pointer.active = false;
    }, { passive: true });

    resize();
    setupCardFeedback();
    requestAnimationFrame(step);
})();
