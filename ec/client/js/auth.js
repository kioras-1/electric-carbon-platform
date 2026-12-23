const API_BASE_URL = window.APP_CONFIG?.coreApiBaseUrl || `${window.location.origin}/api`;

function getApiBases() {
    const originBase = window.APP_CONFIG?.coreApiBaseUrl || `${window.location.origin}${window.location.pathname.replace(/[^/]*$/, '')}api`;
    return Array.from(new Set([originBase, API_BASE_URL]));
}

function getToken() {
    return localStorage.getItem('token');
}

function setToken(token) {
    localStorage.setItem('token', token);
}

async function apiRequest(endpoint, options = {}, useFallbackBases = true) {
    const token = getToken();
    const config = {
        headers: {
            'Content-Type': 'application/json',
            ...(token && { 'Authorization': `Bearer ${token}` })
        },
        ...options
    };
    const bases = useFallbackBases ? getApiBases() : [API_BASE_URL];
    let lastError = null;

    for (const base of bases) {
        try {
            const controller = new AbortController();
            const timeout = setTimeout(() => controller.abort(), 5000);
            const response = await fetch(`${base}${endpoint}`, { ...config, signal: controller.signal });
            clearTimeout(timeout);
            const data = await response.json().catch(() => ({}));
            if (!response.ok) {
                const error = new Error(data.message || `请求失败 (${response.status})`);
                error.status = response.status;
                error.isHttpError = true;
                throw error;
            }
            return data;
        } catch (error) {
            if (error.isHttpError) {
                throw error;
            }
            lastError = error;
        }
    }

    const isTimeout = lastError && (lastError.name === 'AbortError' || String(lastError.message).includes('abort'));
    throw new Error(isTimeout ? '服务器连接超时，请稍后重试' : '无法连接到服务器，请检查服务是否运行并端口配置正确');
}

function clearMessages() {
    document.querySelectorAll('.auth-alert').forEach(item => item.remove());
}

function showMessage(mode, message, type = 'error') {
    clearMessages();
    const target = document.querySelector(`.auth-message-area[data-message-for="${mode}"]`);
    if (!target) return;
    const item = document.createElement('div');
    item.className = `auth-alert ${type === 'success' ? 'success-message' : 'error-message'}`;
    item.textContent = message;
    target.appendChild(item);
    if (type !== 'success') {
        setTimeout(() => item.remove(), 3600);
    }
}

function setButtonLoading(button, loadingText, defaultText, isLoading) {
    if (!button) return;
    button.innerHTML = isLoading ? `<span class="loading"></span> ${loadingText}` : defaultText;
    button.disabled = isLoading;
}

function setupLogin() {
    const form = document.getElementById('loginForm');
    if (!form) return;

    form.addEventListener('submit', async event => {
        event.preventDefault();
        const email = document.getElementById('loginEmail').value.trim();
        const password = document.getElementById('loginPassword').value;
        const submitBtn = form.querySelector('.login-btn');
        const emailPattern = /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/;

        if (!emailPattern.test(email)) {
            showMessage('login', '请输入正确的邮箱地址');
            return;
        }

        setButtonLoading(submitBtn, '登录中...', '登录', true);
        try {
            const response = await apiRequest('/login', {
                method: 'POST',
                body: JSON.stringify({ email, password })
            });

            if (response.success) {
                setToken(response.token);
                if (response.user) {
                    localStorage.setItem('userEmail', response.user.email);
                    localStorage.setItem('username', response.user.username || response.user.email);
                    localStorage.setItem('userRole', response.user.role);
                    localStorage.setItem('isSuperAdmin', response.user.is_super_admin ? 'true' : 'false');
                }
                window.location.href = 'dashboard.html';
            }
        } catch (error) {
            const em = String(error.message || '');
            const isConnError = em.includes('无法连接') || em.includes('超时') || em.includes('Failed to fetch');
            const msg = isConnError
                ? '连接失败，请确认 Web/API 服务已启动'
                : (error.message || '登录失败，请检查邮箱和密码');
            showMessage('login', msg);
        } finally {
            setButtonLoading(submitBtn, '登录中...', '登录', false);
        }
    });
}

function setupRegister() {
    const form = document.getElementById('registerForm');
    const confirmInput = document.getElementById('confirmPassword');
    if (!form) return;

    form.addEventListener('submit', async event => {
        event.preventDefault();
        const email = document.getElementById('registerEmail').value.trim();
        const username = document.getElementById('registerUsername').value.trim();
        const password = document.getElementById('registerPassword').value;
        const confirmPassword = confirmInput.value;
        const submitBtn = form.querySelector('.login-btn');
        const emailPattern = /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/;

        if (!emailPattern.test(email)) {
            showMessage('register', '请输入正确的邮箱地址');
            return;
        }
        if (password.length < 6) {
            showMessage('register', '密码至少需要 6 个字符');
            return;
        }
        if (password !== confirmPassword) {
            showMessage('register', '两次输入的密码不一致');
            return;
        }

        setButtonLoading(submitBtn, '注册中...', '注册', true);
        try {
            const response = await apiRequest('/register', {
                method: 'POST',
                body: JSON.stringify({
                    email,
                    username: username || undefined,
                    password
                })
            }, false);

            if (response.success) {
                showMessage('register', response.message || '注册成功！请等待管理员审核后登录', 'success');
                form.reset();
                setTimeout(() => {
                    window.location.href = 'index.html?registered=1';
                }, 1800);
            }
        } catch (error) {
            showMessage('register', error.message || '注册失败，请重试');
        } finally {
            setButtonLoading(submitBtn, '注册中...', '注册', false);
        }
    });

    confirmInput?.addEventListener('input', () => {
        const password = document.getElementById('registerPassword').value;
        confirmInput.classList.toggle('input-mismatch', Boolean(confirmInput.value && password !== confirmInput.value));
    });
}

document.addEventListener('DOMContentLoaded', () => {
    const path = window.location.pathname;
    const isLoginEntry = path === '/' || path.endsWith('/') || path.endsWith('/index.html');
    if (getToken() && isLoginEntry) {
        window.location.href = 'dashboard.html';
        return;
    }
    setupLogin();
    setupRegister();
    if (isLoginEntry && new URLSearchParams(window.location.search).get('registered') === '1') {
        showMessage('login', '注册申请已提交，请等待管理员审核后登录', 'success');
    }
});
