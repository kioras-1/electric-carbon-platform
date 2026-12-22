// API 基础配置
const API_BASE_URL = window.APP_CONFIG?.coreApiBaseUrl || `${window.location.origin}/api`;

// 通用工具函数
function getToken() {
    return localStorage.getItem('token');
}

function removeToken() {
    localStorage.removeItem('token');
    localStorage.removeItem('userEmail');
    localStorage.removeItem('username');
    localStorage.removeItem('userRole');
    localStorage.removeItem('isSuperAdmin');
}

// API 请求封装
async function apiRequest(endpoint, options = {}) {
    const token = getToken();
    const config = {
        headers: {
            'Content-Type': 'application/json',
            ...(token && { 'Authorization': `Bearer ${token}` })
        },
        ...options
    };
    
    try {
        const response = await fetch(`${API_BASE_URL}${endpoint}`, config);
        const data = await response.json();
        
        if (!response.ok) {
            throw new Error(data.message || '请求失败');
        }
        
        return data;
    } catch (error) {
        console.error('API请求错误:', error);
        throw error;
    }
}

// 检查登录状态
function checkLogin() {
    const token = getToken();
    if (!token) {
        window.location.href = 'index.html';
        return false;
    }
    return true;
}

// 加载用户信息
function loadUserInfo() {
    const email = localStorage.getItem('userEmail');
    const username = localStorage.getItem('username');
    const role = localStorage.getItem('userRole');
    const isSuperAdmin = localStorage.getItem('isSuperAdmin') === 'true';
    
    document.getElementById('userEmail').textContent = email || '-';
    document.getElementById('username').textContent = username || '-';
    
    let roleText = role === 'admin' ? '管理员' : '普通用户';
    if (isSuperAdmin) {
        roleText = '超级管理员';
    }
    document.getElementById('userRole').textContent = roleText;
}

// 计算密码强度
function calculatePasswordStrength(password) {
    let strength = 0;
    
    if (password.length >= 6) strength += 1;
    if (password.length >= 10) strength += 1;
    if (password.length >= 14) strength += 1;
    if (/[a-z]/.test(password)) strength += 1;
    if (/[A-Z]/.test(password)) strength += 1;
    if (/[0-9]/.test(password)) strength += 1;
    if (/[^a-zA-Z0-9]/.test(password)) strength += 1;
    
    return strength;
}

// 更新密码强度显示
function updatePasswordStrength() {
    const password = document.getElementById('newPassword').value;
    const strengthBar = document.getElementById('strengthBar');
    const strengthText = document.getElementById('strengthText');
    
    if (!password) {
        strengthBar.className = 'password-strength-bar';
        strengthBar.style.width = '0';
        strengthText.textContent = '密码强度：-';
        return;
    }
    
    const strength = calculatePasswordStrength(password);
    
    strengthBar.className = 'password-strength-bar';
    
    if (strength <= 3) {
        strengthBar.classList.add('strength-weak');
        strengthText.textContent = '密码强度：弱';
        strengthText.style.color = '#dc3545';
    } else if (strength <= 5) {
        strengthBar.classList.add('strength-medium');
        strengthText.textContent = '密码强度：中等';
        strengthText.style.color = '#ffc107';
    } else {
        strengthBar.classList.add('strength-strong');
        strengthText.textContent = '密码强度：强';
        strengthText.style.color = '#28a745';
    }
}

// 修改密码
document.getElementById('changePasswordForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    
    const oldPassword = document.getElementById('oldPassword').value;
    const newPassword = document.getElementById('newPassword').value;
    const confirmPassword = document.getElementById('confirmPassword').value;
    const submitBtn = document.querySelector('.calculate-btn');
    const submitBtnText = document.getElementById('submitBtnText');
    
    // 验证新密码长度
    if (newPassword.length < 6) {
        showError('新密码至少需要6个字符');
        return;
    }
    
    // 验证两次密码是否一致
    if (newPassword !== confirmPassword) {
        showError('两次输入的新密码不一致');
        return;
    }
    
    // 验证新旧密码不同
    if (oldPassword === newPassword) {
        showError('新密码不能与当前密码相同');
        return;
    }
    
    // 显示加载状态
    submitBtn.disabled = true;
    submitBtnText.textContent = '修改中...';
    
    try {
        const response = await apiRequest('/users/change-password', {
            method: 'POST',
            body: JSON.stringify({
                old_password: oldPassword,
                new_password: newPassword
            })
        });
        
        if (response.success) {
            showSuccess('密码修改成功！请使用新密码重新登录');
            
            // 清空表单
            document.getElementById('changePasswordForm').reset();
            updatePasswordStrength();
            
            // 3秒后退出登录
            setTimeout(() => {
                removeToken();
                window.location.href = 'index.html';
            }, 3000);
        }
    } catch (error) {
        showError(error.message || '修改密码失败');
        submitBtn.disabled = false;
        submitBtnText.textContent = '修改密码';
    }
});

// 监听新密码输入，实时更新强度
document.getElementById('newPassword').addEventListener('input', updatePasswordStrength);

// 监听确认密码输入，检查是否匹配
document.getElementById('confirmPassword').addEventListener('input', function() {
    const newPassword = document.getElementById('newPassword').value;
    const confirmPassword = this.value;
    
    if (confirmPassword && newPassword !== confirmPassword) {
        this.style.borderColor = '#dc3545';
    } else {
        this.style.borderColor = '';
    }
});

// 显示错误消息
function showError(message) {
    const alertDiv = document.createElement('div');
    alertDiv.className = 'alert alert-danger alert-dismissible fade show';
    alertDiv.style.cssText = `
        position: fixed;
        top: 20px;
        right: 20px;
        z-index: 9999;
        min-width: 300px;
        box-shadow: 0 4px 20px rgba(0,0,0,0.15);
    `;
    alertDiv.innerHTML = `
        ${message}
        <button type="button" class="close" data-dismiss="alert">
            <span>&times;</span>
        </button>
    `;
    
    document.body.appendChild(alertDiv);
    
    setTimeout(() => {
        alertDiv.remove();
    }, 5000);
}

// 显示成功消息
function showSuccess(message) {
    const alertDiv = document.createElement('div');
    alertDiv.className = 'alert alert-success alert-dismissible fade show';
    alertDiv.style.cssText = `
        position: fixed;
        top: 20px;
        right: 20px;
        z-index: 9999;
        min-width: 300px;
        box-shadow: 0 4px 20px rgba(0,0,0,0.15);
    `;
    alertDiv.innerHTML = `
        ${message}
        <button type="button" class="close" data-dismiss="alert">
            <span>&times;</span>
        </button>
    `;
    
    document.body.appendChild(alertDiv);
}

// 退出登录
document.getElementById('logoutBtn').addEventListener('click', (e) => {
    e.preventDefault();
    
    if (confirm('确定要退出登录吗？')) {
        removeToken();
        window.location.href = 'index.html';
    }
});

// 页面加载时执行
document.addEventListener('DOMContentLoaded', () => {
    if (!checkLogin()) {
        return;
    }
    
    loadUserInfo();
});
