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
}

function getUserRole() {
    return localStorage.getItem('userRole');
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
            if (response.status === 401 || response.status === 403) {
                // 未授权或权限不足
                showError(data.message || '权限不足');
                setTimeout(() => {
                    window.location.href = 'index.html';
                }, 2000);
            }
            throw new Error(data.message || '请求失败');
        }
        
        return data;
    } catch (error) {
        console.error('API请求错误:', error);
        throw error;
    }
}

// 检查权限
function checkPermission() {
    const token = getToken();
    const role = getUserRole();
    
    if (!token) {
        window.location.href = 'index.html';
        return false;
    }
    
    if (role !== 'admin') {
        showError('权限不足，只有管理员可以访问此页面');
        setTimeout(() => {
            window.location.href = 'dashboard.html';
        }, 2000);
        return false;
    }
    
    return true;
}

// 页面加载时检查权限并加载数据
document.addEventListener('DOMContentLoaded', async () => {
    if (!checkPermission()) {
        return;
    }
    
    await loadUsers();
});

// 加载用户列表
async function loadUsers() {
    try {
        const response = await apiRequest('/users', {
            method: 'GET'
        });
        
        if (response.success) {
            displayUsers(response.result);
            updateStats(response.result);
        }
    } catch (error) {
        showError('加载用户列表失败: ' + error.message);
        document.getElementById('userTableBody').innerHTML = `
            <tr>
                <td colspan="7" class="text-center py-5 text-danger">
                    加载失败: ${error.message}
                </td>
            </tr>
        `;
    }
}

// 显示用户列表
function displayUsers(users) {
    const tbody = document.getElementById('userTableBody');
    
    if (!users || users.length === 0) {
        tbody.innerHTML = `
            <tr>
                <td colspan="7" class="text-center py-5 text-muted">
                    暂无用户数据
                </td>
            </tr>
        `;
        return;
    }
    
    // 获取当前用户是否为超级管理员
    const isSuperAdmin = localStorage.getItem('isSuperAdmin') === 'true';
    
    // 按创建时间排序（最新的在前）
    users.sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
    
    tbody.innerHTML = users.map(user => {
        const statusClass = {
            'pending': 'status-pending',
            'approved': 'status-approved',
            'rejected': 'status-rejected'
        }[user.status] || '';
        
        const statusText = {
            'pending': '待审核',
            'approved': '已批准',
            'rejected': '已拒绝'
        }[user.status] || user.status;
        
        const roleClass = user.role === 'admin' ? 'role-admin' : 'role-user';
        const roleText = user.role === 'admin' ? '管理员' : '普通用户';
        
        const createdDate = new Date(user.created_at).toLocaleString('zh-CN');
        
        let approvalInfo = '-';
        if (user.approved_at) {
            const approvedDate = new Date(user.approved_at).toLocaleString('zh-CN');
            approvalInfo = `${approvedDate}<br><small class="text-muted">by ${user.approved_by || '系统'}</small>`;
        }
        
        // 根据状态显示不同的操作按钮
        let actionButtons = '';
        if (user.status === 'pending') {
            // 所有管理员都可以批准/拒绝
            actionButtons = `
                <button class="btn-approve" onclick="approveUser('${user.id}')">✓ 批准</button>
                <button class="btn-reject" onclick="rejectUser('${user.id}')">✗ 拒绝</button>
            `;
        } else if (user.status === 'approved' && !user.is_super_admin) {
            // 非超级管理员可以重置密码
            actionButtons = `
                <button class="btn-reject" onclick="resetPassword('${user.id}', '${user.email}')">🔑 重置密码</button>
            `;
            
            // 只有超级管理员可以修改角色
            if (isSuperAdmin) {
                const newRole = user.role === 'admin' ? 'user' : 'admin';
                const roleText = user.role === 'admin' ? '设为普通用户' : '设为管理员';
                actionButtons += `
                    <button class="btn-role" onclick="changeRole('${user.id}', '${newRole}')">
                        ${roleText}
                    </button>
                `;
            }
        } else if (user.is_super_admin) {
            // 超级管理员显示标识
            actionButtons = '<span class="text-muted">超级管理员</span>';
        }

        if (!user.is_super_admin) {
            actionButtons += `
                <button class="btn-delete" onclick="deleteUser('${user.id}', '${user.email}')">删除</button>
            `;
        }
        
        return `
            <tr>
                <td>${user.email}</td>
                <td>${user.username || '-'}</td>
                <td><span class="role-badge ${roleClass}">${roleText}</span></td>
                <td><span class="status-badge ${statusClass}">${statusText}</span></td>
                <td>${createdDate}</td>
                <td>${approvalInfo}</td>
                <td>
                    <div class="action-buttons">
                        ${actionButtons}
                    </div>
                </td>
            </tr>
        `;
    }).join('');
}

// 更新统计数据
function updateStats(users) {
    const total = users.length;
    const pending = users.filter(u => u.status === 'pending').length;
    const approved = users.filter(u => u.status === 'approved').length;
    const rejected = users.filter(u => u.status === 'rejected').length;
    
    document.getElementById('totalUsers').textContent = total;
    document.getElementById('pendingUsers').textContent = pending;
    document.getElementById('approvedUsers').textContent = approved;
    document.getElementById('rejectedUsers').textContent = rejected;
}

// 批准用户
window.approveUser = async function(userId) {
    if (!confirm('确定要批准这个用户吗？')) {
        return;
    }
    
    try {
        const response = await apiRequest(`/users/${userId}/approve`, {
            method: 'POST'
        });
        
        if (response.success) {
            showSuccess('用户已批准');
            await loadUsers();
        }
    } catch (error) {
        showError('批准失败: ' + error.message);
    }
}

// 拒绝用户
window.rejectUser = async function(userId) {
    if (!confirm('确定要拒绝这个用户吗？')) {
        return;
    }
    
    try {
        const response = await apiRequest(`/users/${userId}/reject`, {
            method: 'POST'
        });
        
        if (response.success) {
            showSuccess('用户已拒绝');
            await loadUsers();
        }
    } catch (error) {
        showError('拒绝失败: ' + error.message);
    }
}

// 修改用户角色
window.changeRole = async function(userId, newRole) {
    const roleText = newRole === 'admin' ? '管理员' : '普通用户';
    if (!confirm(`确定要将此用户设为${roleText}吗？`)) {
        return;
    }
    
    try {
        const response = await apiRequest(`/users/${userId}/role`, {
            method: 'PUT',
            body: JSON.stringify({ role: newRole })
        });
        
        if (response.success) {
            showSuccess(response.message || '角色已更新');
            await loadUsers();
        }
    } catch (error) {
        showError('更新失败: ' + error.message);
    }
}

// 重置用户密码
window.resetPassword = async function(userId, userEmail) {
    if (!confirm(`确定要重置用户 ${userEmail} 的密码吗？\n\n将生成一个随机密码，请记录下来并告知用户。`)) {
        return;
    }
    
    try {
        const response = await apiRequest(`/users/${userId}/reset-password`, {
            method: 'POST'
        });
        
        if (response.success && response.new_password) {
            // 显示新密码
            const message = `
                密码已重置！\n
                用户：${userEmail}\n
                新密码：${response.new_password}\n\n
                请立即记录此密码并通知用户。
            `;
            alert(message);
            
            // 复制到剪贴板
            if (navigator.clipboard) {
                try {
                    await navigator.clipboard.writeText(response.new_password);
                    showSuccess('新密码已复制到剪贴板');
                } catch (e) {
                    showSuccess('密码已重置，但无法复制到剪贴板');
                }
            } else {
                showSuccess('密码已重置');
            }
            
            await loadUsers();
        }
    } catch (error) {
        showError('重置密码失败: ' + error.message);
    }
}

window.deleteUser = async function(userId, userEmail) {
    if (!confirm(`确定要删除用户 ${userEmail} 吗？\n\n删除后该用户将无法登录，此操作不可撤销。`)) {
        return;
    }
    try {
        const response = await apiRequest(`/users/${userId}`, { method: 'DELETE' });
        if (response.success) {
            showSuccess(response.message || '用户已删除');
            await loadUsers();
        }
    } catch (error) {
        showError('删除用户失败: ' + error.message);
    }
}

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
    
    setTimeout(() => {
        alertDiv.remove();
    }, 3000);
}

// 退出登录
document.getElementById('logoutBtn').addEventListener('click', (e) => {
    e.preventDefault();
    
    if (confirm('确定要退出登录吗？')) {
        removeToken();
        window.location.href = 'index.html';
    }
});
