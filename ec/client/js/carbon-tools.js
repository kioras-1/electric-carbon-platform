// 电碳工具 - 整合计算和知识图谱功能
// API 基础配置
const API_BASE_URL = window.APP_CONFIG?.coreApiBaseUrl || `${window.location.origin}/api`;

// 全局变量
let knowledgeGraph = null;
let calculationResults = {
    transport: null,
    combustion: null,
    ash: null,
    total: null
};

// 通用工具函数
function getToken() {
    return localStorage.getItem('token');
}

function logout() {
    localStorage.removeItem('token');
    localStorage.removeItem('username');
    window.location.href = 'index.html';
}

function backToDashboard() {
    window.location.href = 'dashboard.html';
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

// ==================== 工具标签页切换 ====================
function showToolTab(tabName) {
    // 隐藏所有工具内容
    const toolContents = document.querySelectorAll('.tool-content');
    toolContents.forEach(content => {
        content.classList.remove('active');
    });
    
    // 移除所有工具标签按钮的激活状态
    const toolButtons = document.querySelectorAll('.tool-tab-btn');
    toolButtons.forEach(button => {
        button.classList.remove('active');
    });
    
    // 显示选中的工具内容
    const selectedTool = document.getElementById(tabName + '-tool');
    if (selectedTool) {
        selectedTool.classList.add('active');
    }
    
    // 激活对应的工具标签按钮
    const activeButton = document.querySelector(`[onclick="showToolTab('${tabName}')"]`);
    if (activeButton) {
        activeButton.classList.add('active');
    }
    
    // 如果切换到知识图谱，初始化图谱
    if (tabName === 'knowledge-graph' && !knowledgeGraph) {
        setTimeout(() => {
            initKnowledgeGraph();
        }, 100);
    }
}

function activateInitialToolTab() {
    const params = new URLSearchParams(window.location.search);
    const requestedTab = params.get('tab');
    if(params.get('mode')==='accounting'){document.querySelector("[onclick=\"showToolTab('knowledge-graph')\"]")?.remove();document.getElementById('knowledge-graph-tool').hidden=true;document.querySelector('h1').textContent='碳排放手工核算';document.title='碳排放手工核算 - 电碳系统';showToolTab('calculation');return;}
    if (requestedTab === 'knowledge-graph') {
        document.querySelector("[onclick=\"showToolTab('calculation')\"]")?.remove();document.getElementById('calculation-tool').hidden=true;document.querySelector('h1').textContent='电碳知识图谱';document.title='电碳知识图谱 - 电碳系统';
        showToolTab('knowledge-graph');
    }
}

// ==================== 计算标签页切换 ====================
function showCalcTab(tabName) {
    // 隐藏所有计算内容
    const calcContents = document.querySelectorAll('.calc-content');
    calcContents.forEach(content => {
        content.classList.remove('active');
    });
    
    // 移除所有计算标签按钮的激活状态
    const calcButtons = document.querySelectorAll('.calc-tab-btn');
    calcButtons.forEach(button => {
        button.classList.remove('active');
    });
    
    // 显示选中的计算内容
    const selectedCalc = document.getElementById(tabName);
    if (selectedCalc) {
        selectedCalc.classList.add('active');
        selectedCalc.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    
    // 激活对应的计算标签按钮
    const activeButton = document.querySelector(`[onclick="showCalcTab('${tabName}')"]`);
    if (activeButton) {
        activeButton.classList.add('active');
    }
}

// ==================== 计算功能 ====================

// 显示结果
function displayResult(containerId, title, data, isError = false) {
    const container = document.getElementById(containerId);
    container.innerHTML = '';
    
    const titleElement = document.createElement('h4');
    titleElement.textContent = title;
    titleElement.className = 'mb-3';
    container.appendChild(titleElement);
    
    if (isError) {
        container.className = 'result-section alert alert-danger';
        const errorText = document.createElement('p');
        errorText.textContent = data;
        errorText.className = 'mb-0';
        container.appendChild(errorText);
        return;
    }
    
    container.className = 'result-section alert alert-success';
    
    // 创建结果表格
    const table = document.createElement('table');
    table.className = 'table table-striped mb-0';
    
    const tbody = document.createElement('tbody');
    
    for (const [key, value] of Object.entries(data)) {
        const row = document.createElement('tr');
        
        const keyCell = document.createElement('td');
        keyCell.textContent = getDisplayName(key);
        keyCell.style.fontWeight = 'bold';
        
        const valueCell = document.createElement('td');
        if (typeof value === 'number') {
            valueCell.textContent = `${value.toFixed(6)} ${getDefaultUnit(key)}`;
        } else {
            valueCell.textContent = value;
        }
        
        row.appendChild(keyCell);
        row.appendChild(valueCell);
        tbody.appendChild(row);
    }
    
    table.appendChild(tbody);
    container.appendChild(table);
}

// 获取显示名称
function getDisplayName(key) {
    const displayNames = {
        'coal_transport_amount': '电煤调运量',
        'transport_emission': '运输排放',
        'combustion_emission': '燃烧排放',
        'ash_handling_emission': '灰渣处理排放',
        'total_emission_factor': '总碳排放因子',
        'standard_coal_consumption': '发电厂标准煤耗',
        'conversion_factor': '转换系数',
        'transport_distance': '运输距离',
        'transport_emission_factor': '运输排放因子',
        'carbon_content': '碳含量',
        'oxidation_rate': '氧化率',
        'ash_content': '灰分含量',
        'ash_emission_factor': '处理排放因子'
    };
    return displayNames[key] || key;
}

// 获取默认单位
function getDefaultUnit(key) {
    const units = {
        'coal_transport_amount': 'kg/kWh',
        'transport_emission': 'kg CO₂/kWh',
        'combustion_emission': 'kg CO₂/kWh',
        'ash_handling_emission': 'kg CO₂/kWh',
        'total_emission_factor': 'kg CO₂/kWh',
        'standard_coal_consumption': 'kg/kWh',
        'conversion_factor': '',
        'transport_distance': 'km',
        'transport_emission_factor': 'kg CO₂/t·km',
        'carbon_content': '%',
        'oxidation_rate': '%',
        'ash_content': '%',
        'ash_emission_factor': 'kg CO₂/kg灰'
    };
    return units[key] || '';
}

// 电煤调运量计算
document.addEventListener('DOMContentLoaded', () => {
    // 电煤调运量计算
    document.getElementById('coalTransportForm').addEventListener('submit', async (e) => {
        e.preventDefault();
        
        const formData = new FormData(e.target);
        const data = {
            standard_coal_consumption: parseFloat(formData.get('standardCoalConsumption')),
            conversion_factor: parseFloat(formData.get('conversionFactor'))
        };
        
        try {
            const result = await apiRequest('/calculate/coal-transport', {
                method: 'POST',
                body: JSON.stringify(data)
            });
            
            calculationResults.coalTransport = result.result.coal_transport_amount;
            displayResult('coalTransportResult', '计算结果', result.result);
            
            // 自动填充到其他表单
            document.getElementById('coalTransportAmount').value = result.result.coal_transport_amount;
            document.getElementById('coalAmount').value = result.result.coal_transport_amount;
            document.getElementById('coalAmountAsh').value = result.result.coal_transport_amount;
            
        } catch (error) {
            displayResult('coalTransportResult', '计算错误', error.message, true);
        }
    });
    
    // 运输排放计算
    document.getElementById('transportEmissionForm').addEventListener('submit', async (e) => {
        e.preventDefault();
        
        const formData = new FormData(e.target);
        const data = {
            coal_transport_amount: parseFloat(formData.get('coalTransportAmount')),
            // 铁路运输参数
            railway_ratio: parseFloat(formData.get('railwayRatio')) || 0,
            diesel_ratio: parseFloat(formData.get('dieselRatio')) || 0,
            railway_distance: parseFloat(formData.get('railwayDistance')) || 0,
            railway_fuel_consumption: parseFloat(formData.get('railwayFuelConsumption')) || 0,
            // 公路运输参数
            highway_ratio: parseFloat(formData.get('highwayRatio')) || 0,
            highway_distance: parseFloat(formData.get('highwayDistance')) || 0,
            highway_fuel_consumption: parseFloat(formData.get('highwayFuelConsumption')) || 0,
            // 水路运输参数
            waterway_ratio: parseFloat(formData.get('waterwayRatio')) || 0,
            waterway_distance: parseFloat(formData.get('waterwayDistance')) || 0,
            waterway_fuel_consumption: parseFloat(formData.get('waterwayFuelConsumption')) || 0,
            // 共同参数
            fuel_heating_value: parseFloat(formData.get('fuelHeatingValue')) || 43.0,
            co2_factor: parseFloat(formData.get('co2Factor')) || 74.1
        };
        
        try {
            const result = await apiRequest('/calculate/transport-emission', {
                method: 'POST',
                body: JSON.stringify(data)
            });
            
            calculationResults.transport = result.result.total_transport_emission;
            displayResult('transportEmissionResult', '计算结果', result.result);
            
            // 自动填充到总量计算
            document.getElementById('totalTransport').value = result.result.total_transport_emission;
            
            // 自动计算总量
            calculateTotal();
            
        } catch (error) {
            displayResult('transportEmissionResult', '计算错误', error.message, true);
        }
    });
    
    // 燃烧排放计算
    document.getElementById('combustionEmissionForm').addEventListener('submit', async (e) => {
        e.preventDefault();
        
        const formData = new FormData(e.target);
        const data = {
            coal_amount: parseFloat(formData.get('coalAmount')),
            carbon_content: parseFloat(formData.get('carbonContent')),
            oxidation_rate: parseFloat(formData.get('oxidationRate'))
        };
        
        try {
            const result = await apiRequest('/calculate/combustion-emission', {
                method: 'POST',
                body: JSON.stringify(data)
            });
            
            calculationResults.combustion = result.result.co2_emission;
            displayResult('combustionEmissionResult', '计算结果', result.result);
            
            // 自动填充到总量计算
            document.getElementById('totalCombustion').value = result.result.co2_emission;
            
            // 自动计算总量
            calculateTotal();
            
        } catch (error) {
            displayResult('combustionEmissionResult', '计算错误', error.message, true);
        }
    });
    
    // 灰渣处理排放计算
    document.getElementById('ashHandlingForm').addEventListener('submit', async (e) => {
        e.preventDefault();
        
        const formData = new FormData(e.target);
        const data = {
            coal_amount: parseFloat(formData.get('coalAmountAsh')),
            ash_content: parseFloat(formData.get('ashContent')),
            ash_emission_factor: parseFloat(formData.get('ashEmissionFactor'))
        };
        
        try {
            const result = await apiRequest('/calculate/ash-handling', {
                method: 'POST',
                body: JSON.stringify(data)
            });
            
            calculationResults.ash = result.result.ash_handling_emission;
            displayResult('ashHandlingResult', '计算结果', result.result);
            
            // 自动填充到总量计算
            document.getElementById('totalAsh').value = result.result.ash_handling_emission;
            
            // 自动计算总量
            calculateTotal();
            
        } catch (error) {
            displayResult('ashHandlingResult', '计算错误', error.message, true);
        }
    });
    
    // 铁路运输比例和柴油机车比例自动补全
    const railwayRatioInput = document.getElementById('railwayRatio');
    const dieselRatioInput = document.getElementById('dieselRatio');
    
    // 铁路运输比例变化时，自动计算柴油机车比例
    railwayRatioInput.addEventListener('input', function() {
        const railwayValue = parseFloat(this.value) || 0;
        if (railwayValue >= 0 && railwayValue <= 100) {
            const dieselValue = 100 - railwayValue;
            dieselRatioInput.value = dieselValue.toFixed(4);
        }
    });
    
    // 柴油机车比例变化时，自动计算铁路运输比例
    dieselRatioInput.addEventListener('input', function() {
        const dieselValue = parseFloat(this.value) || 0;
        if (dieselValue >= 0 && dieselValue <= 100) {
            const railwayValue = 100 - dieselValue;
            railwayRatioInput.value = railwayValue.toFixed(4);
        }
    });

    // 检查登录状态
    checkLogin();
    activateInitialToolTab();
});

// 总量计算
function calculateTotal() {
    const transport = parseFloat(document.getElementById('totalTransport').value) || 0;
    const combustion = parseFloat(document.getElementById('totalCombustion').value) || 0;
    const ash = parseFloat(document.getElementById('totalAsh').value) || 0;
    
    const total = transport + combustion + ash;
    document.getElementById('totalEmission').value = total.toFixed(6);
    
    const result = {
        transport_emission: transport,
        combustion_emission: combustion,
        ash_handling_emission: ash,
        total_emission_factor: total
    };
    
    displayResult('totalCalculationResult', '总量计算结果', result);
}

// 清空所有结果
function clearAllResults() {
    // 清空结果显示
    const resultContainers = [
        'coalTransportResult',
        'transportEmissionResult', 
        'combustionEmissionResult',
        'ashHandlingResult',
        'totalCalculationResult'
    ];
    
    resultContainers.forEach(id => {
        const container = document.getElementById(id);
        if (container) {
            container.innerHTML = '';
            container.className = 'result-section';
        }
    });
    
    // 清空总量计算表单
    document.getElementById('totalTransport').value = '';
    document.getElementById('totalCombustion').value = '';
    document.getElementById('totalAsh').value = '';
    document.getElementById('totalEmission').value = '';
    
    // 重置计算结果
    calculationResults = {
        transport: null,
        combustion: null,
        ash: null,
        total: null
    };
}

// ==================== 知识图谱功能 ====================

// 初始化知识图谱
function initKnowledgeGraph() {
    if (knowledgeGraph) {
        return; // 已经初始化过了
    }
    
    try {
        knowledgeGraph = new KnowledgeGraph();
        console.log('知识图谱初始化成功');
    } catch (error) {
        console.error('知识图谱初始化失败:', error);
    }
}

// 知识图谱控制函数
function resetGraph() {
    if (knowledgeGraph) {
        knowledgeGraph.resetZoom();
        knowledgeGraph.autoFitGraph();
    }
}

function zoomIn() {
    if (knowledgeGraph) {
        knowledgeGraph.zoomIn();
    }
}

function zoomOut() {
    if (knowledgeGraph) {
        knowledgeGraph.zoomOut();
    }
}

function changeLayout() {
    const layoutSelect = document.getElementById('layoutSelect');
    const selectedLayout = layoutSelect.value;
    
    if (knowledgeGraph) {
        // 重新计算布局
        knowledgeGraph.calculateLayout(knowledgeGraph.nodes, knowledgeGraph.links, selectedLayout);
        knowledgeGraph.renderGraph(knowledgeGraph.nodes, knowledgeGraph.links);
    }
}

// ==================== 知识图谱类定义 ====================

class KnowledgeGraph {
    constructor() {
        this.svg = document.getElementById('knowledge-graph');
        this.nodes = [];
        this.links = [];
        this.allNodes = [];
        this.allLinks = [];
        this.zoomLevel = 1;
        this.panX = 0;
        this.panY = 0;
        
        this.init();
        this.renderInitialGraph();
    }
    
    init() {
        // 设置SVG属性
        if (this.svg) {
            this.svg.setAttribute('viewBox', '0 0 1200 600');
            this.svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
            this.svg.style.width = '100%';
            this.svg.style.height = '100%';
        }
        
        this.setupEventListeners();
    }
    
    setupEventListeners() {
        // 设置拖拽和缩放事件
        this.setupDragSupport();
        this.setupWheelZoom();
    }
    
    setupDragSupport() {
        if (!this.svg) return;
        
        let isDragging = false;
        let lastX, lastY;
        
        this.svg.addEventListener('mousedown', (e) => {
            if (e.target === this.svg || e.target.tagName === 'g') {
                isDragging = true;
                lastX = e.clientX;
                lastY = e.clientY;
                this.svg.style.cursor = 'grabbing';
            }
        });
        
        this.svg.addEventListener('mousemove', (e) => {
            if (isDragging) {
                const deltaX = e.clientX - lastX;
                const deltaY = e.clientY - lastY;
                
                this.panX += deltaX / this.zoomLevel;
                this.panY += deltaY / this.zoomLevel;
                
                this.applyTransform();
                
                lastX = e.clientX;
                lastY = e.clientY;
            }
        });
        
        this.svg.addEventListener('mouseup', () => {
            isDragging = false;
            this.svg.style.cursor = 'grab';
        });
        
        this.svg.addEventListener('mouseleave', () => {
            isDragging = false;
            this.svg.style.cursor = 'grab';
        });
    }
    
    setupWheelZoom() {
        if (!this.svg) return;
        
        this.svg.addEventListener('wheel', (e) => {
            e.preventDefault();
            
            const rect = this.svg.getBoundingClientRect();
            const centerX = rect.width / 2;
            const centerY = rect.height / 2;
            
            const zoomFactor = e.deltaY > 0 ? 0.9 : 1.1;
            const newZoomLevel = Math.max(0.1, Math.min(5, this.zoomLevel * zoomFactor));
            
            if (newZoomLevel !== this.zoomLevel) {
                this.zoomLevel = newZoomLevel;
                this.applyTransform();
            }
        });
    }
    
    zoomIn() {
        this.zoomLevel = Math.min(5, this.zoomLevel * 1.2);
        this.applyTransform();
    }
    
    zoomOut() {
        this.zoomLevel = Math.max(0.1, this.zoomLevel / 1.2);
        this.applyTransform();
    }
    
    resetZoom() {
        this.zoomLevel = 1;
        this.panX = 0;
        this.panY = 0;
        this.applyTransform();
    }
    
    applyTransform() {
        const mainGroup = this.svg.querySelector('g');
        if (mainGroup) {
            mainGroup.setAttribute('transform', 
                `translate(${this.panX}, ${this.panY}) scale(${this.zoomLevel})`);
        }
    }
    
    autoFitGraph() {
        if (!this.nodes.length) return;
        
        // 计算节点边界
        const margin = 50;
        const minX = Math.min(...this.nodes.map(n => n.x)) - margin;
        const maxX = Math.max(...this.nodes.map(n => n.x)) + margin;
        const minY = Math.min(...this.nodes.map(n => n.y)) - margin;
        const maxY = Math.max(...this.nodes.map(n => n.y)) + margin;
        
        const graphWidth = maxX - minX;
        const graphHeight = maxY - minY;
        
        // 设置viewBox以适应所有节点
        this.svg.setAttribute('viewBox', `${minX} ${minY} ${graphWidth} ${graphHeight}`);
        
        // 重置变换
        this.zoomLevel = 1;
        this.panX = 0;
        this.panY = 0;
    }
    
    renderInitialGraph() {
        // 创建丰富的电碳知识图谱数据
        this.nodes = [
            // 能源资源类
            { id: 'coal', label: '煤炭', type: 'resource', x: 100, y: 200, description: '火力发电的主要燃料' },
            { id: 'natural-gas', label: '天然气', type: 'resource', x: 150, y: 150, description: '清洁化石燃料' },
            { id: 'biomass', label: '生物质', type: 'resource', x: 50, y: 150, description: '可再生能源' },
            { id: 'oil', label: '石油', type: 'resource', x: 100, y: 100, description: '液体化石燃料' },
            
            // 发电设施类
            { id: 'coal-plant', label: '燃煤电厂', type: 'facility', x: 300, y: 200, description: '以煤炭为燃料的火力发电厂' },
            { id: 'gas-plant', label: '燃气电厂', type: 'facility', x: 350, y: 150, description: '以天然气为燃料的发电厂' },
            { id: 'combined-cycle', label: '联合循环电厂', type: 'facility', x: 400, y: 180, description: '高效燃气发电技术' },
            { id: 'cogeneration', label: '热电联产', type: 'facility', x: 250, y: 150, description: '同时产生电力和热能' },
            
            // 发电技术类
            { id: 'supercritical', label: '超临界技术', type: 'technology', x: 450, y: 200, description: '高效燃煤发电技术' },
            { id: 'ultra-supercritical', label: '超超临界技术', type: 'technology', x: 500, y: 180, description: '更高效的燃煤技术' },
            { id: 'igcc', label: 'IGCC技术', type: 'technology', x: 450, y: 250, description: '整体煤气化联合循环' },
            { id: 'ccs', label: 'CCS技术', type: 'technology', x: 550, y: 300, description: '碳捕获与封存技术' },
            
            // 产品输出类
            { id: 'electricity', label: '电力', type: 'product', x: 600, y: 200, description: '电能产品' },
            { id: 'heat', label: '热能', type: 'product', x: 580, y: 150, description: '热能产品' },
            { id: 'steam', label: '蒸汽', type: 'product', x: 620, y: 250, description: '工业蒸汽' },
            
            // 排放物类
            { id: 'co2', label: 'CO₂排放', type: 'emission', x: 400, y: 350, description: '二氧化碳温室气体' },
            { id: 'so2', label: 'SO₂排放', type: 'emission', x: 350, y: 380, description: '二氧化硫污染物' },
            { id: 'nox', label: 'NOₓ排放', type: 'emission', x: 450, y: 380, description: '氮氧化物污染物' },
            { id: 'pm', label: '颗粒物', type: 'emission', x: 300, y: 350, description: '细颗粒物污染' },
            
            // 工艺过程类
            { id: 'mining', label: '煤炭开采', type: 'process', x: 50, y: 250, description: '煤炭资源开采过程' },
            { id: 'transport', label: '燃料运输', type: 'process', x: 200, y: 250, description: '燃料运输过程' },
            { id: 'combustion', label: '燃烧过程', type: 'process', x: 350, y: 280, description: '燃料燃烧发电' },
            { id: 'ash-handling', label: '灰渣处理', type: 'process', x: 300, y: 320, description: '燃烧后灰渣处理' },
            { id: 'flue-gas', label: '烟气处理', type: 'process', x: 400, y: 320, description: '烟气净化处理' },
            
            // 环保设备类
            { id: 'desulfurization', label: '脱硫设备', type: 'equipment', x: 500, y: 350, description: '烟气脱硫装置' },
            { id: 'denitrification', label: '脱硝设备', type: 'equipment', x: 550, y: 380, description: '烟气脱硝装置' },
            { id: 'dust-removal', label: '除尘设备', type: 'equipment', x: 450, y: 420, description: '烟气除尘装置' },
            
            // 计量标准类
            { id: 'emission-factor', label: '碳排放因子', type: 'standard', x: 650, y: 350, description: '单位发电量碳排放' },
            { id: 'efficiency', label: '发电效率', type: 'standard', x: 650, y: 300, description: '能源转换效率' },
            { id: 'heat-rate', label: '供电煤耗', type: 'standard', x: 700, y: 250, description: '单位发电量煤耗' },
            
            // 政策法规类
            { id: 'carbon-tax', label: '碳税政策', type: 'policy', x: 750, y: 350, description: '碳排放税收政策' },
            { id: 'ets', label: '碳交易体系', type: 'policy', x: 750, y: 300, description: '排放权交易制度' },
            { id: 'renewable-quota', label: '可再生能源配额', type: 'policy', x: 700, y: 400, description: '清洁能源发展政策' },
            
            // 监测评估类
            { id: 'monitoring', label: '排放监测', type: 'monitoring', x: 600, y: 400, description: '实时排放监测系统' },
            { id: 'verification', label: '排放核查', type: 'monitoring', x: 650, y: 450, description: '第三方排放核查' },
            { id: 'reporting', label: '排放报告', type: 'monitoring', x: 550, y: 450, description: '排放数据报告' }
        ];
        
        this.links = [
            // 燃料到电厂的关系
            { source: 'coal', target: 'coal-plant', label: '燃料供应' },
            { source: 'natural-gas', target: 'gas-plant', label: '燃料供应' },
            { source: 'natural-gas', target: 'combined-cycle', label: '燃料供应' },
            { source: 'biomass', target: 'cogeneration', label: '燃料供应' },
            
            // 技术应用关系
            { source: 'supercritical', target: 'coal-plant', label: '技术应用' },
            { source: 'ultra-supercritical', target: 'coal-plant', label: '技术升级' },
            { source: 'igcc', target: 'coal-plant', label: '清洁技术' },
            { source: 'ccs', target: 'coal-plant', label: '减排技术' },
            { source: 'ccs', target: 'gas-plant', label: '减排技术' },
            
            // 电厂到产品的关系
            { source: 'coal-plant', target: 'electricity', label: '电力产出' },
            { source: 'gas-plant', target: 'electricity', label: '电力产出' },
            { source: 'combined-cycle', target: 'electricity', label: '电力产出' },
            { source: 'cogeneration', target: 'electricity', label: '电力产出' },
            { source: 'cogeneration', target: 'heat', label: '热能产出' },
            { source: 'cogeneration', target: 'steam', label: '蒸汽产出' },
            
            // 工艺过程关系
            { source: 'coal', target: 'mining', label: '开采过程' },
            { source: 'mining', target: 'transport', label: '运输需求' },
            { source: 'transport', target: 'coal-plant', label: '燃料输送' },
            { source: 'coal-plant', target: 'combustion', label: '燃烧过程' },
            { source: 'combustion', target: 'ash-handling', label: '产生灰渣' },
            { source: 'combustion', target: 'flue-gas', label: '产生烟气' },
            
            // 排放关系
            { source: 'mining', target: 'co2', label: '开采排放' },
            { source: 'transport', target: 'co2', label: '运输排放' },
            { source: 'combustion', target: 'co2', label: '燃烧排放' },
            { source: 'combustion', target: 'so2', label: '硫化物排放' },
            { source: 'combustion', target: 'nox', label: '氮氧化物排放' },
            { source: 'combustion', target: 'pm', label: '颗粒物排放' },
            { source: 'ash-handling', target: 'co2', label: '处理排放' },
            
            // 环保设备关系
            { source: 'flue-gas', target: 'desulfurization', label: '脱硫处理' },
            { source: 'flue-gas', target: 'denitrification', label: '脱硝处理' },
            { source: 'flue-gas', target: 'dust-removal', label: '除尘处理' },
            { source: 'desulfurization', target: 'so2', label: '减少排放' },
            { source: 'denitrification', target: 'nox', label: '减少排放' },
            { source: 'dust-removal', target: 'pm', label: '减少排放' },
            
            // 标准计量关系
            { source: 'electricity', target: 'emission-factor', label: '计算基准' },
            { source: 'co2', target: 'emission-factor', label: '排放量化' },
            { source: 'coal-plant', target: 'efficiency', label: '效率评估' },
            { source: 'coal', target: 'heat-rate', label: '煤耗计算' },
            
            // 政策监管关系
            { source: 'co2', target: 'carbon-tax', label: '税收对象' },
            { source: 'emission-factor', target: 'ets', label: '交易基础' },
            { source: 'coal-plant', target: 'renewable-quota', label: '政策约束' },
            
            // 监测评估关系
            { source: 'co2', target: 'monitoring', label: '实时监测' },
            { source: 'so2', target: 'monitoring', label: '实时监测' },
            { source: 'nox', target: 'monitoring', label: '实时监测' },
            { source: 'monitoring', target: 'reporting', label: '数据报告' },
            { source: 'reporting', target: 'verification', label: '核查验证' },
            { source: 'verification', target: 'ets', label: '交易支撑' },
            
            // CCS技术减排关系
            { source: 'ccs', target: 'co2', label: '捕获封存' },
            
            // 效率提升关系
            { source: 'ultra-supercritical', target: 'efficiency', label: '提升效率' },
            { source: 'combined-cycle', target: 'efficiency', label: '提升效率' },
            { source: 'igcc', target: 'efficiency', label: '提升效率' }
        ];
        
        this.renderGraph(this.nodes, this.links);
        this.allNodes = this.nodes.map(node => ({ ...node }));
        this.allLinks = this.links.map(link => ({ ...link }));
    }
    
    renderGraph(nodes, links) {
        // 清空SVG
        this.svg.innerHTML = '';
        
        // 创建主组
        const mainGroup = document.createElementNS('http://www.w3.org/2000/svg', 'g');
        this.svg.appendChild(mainGroup);
        
        // 渲染连线
        links.forEach(link => {
            const sourceNode = nodes.find(n => n.id === link.source);
            const targetNode = nodes.find(n => n.id === link.target);
            
            if (sourceNode && targetNode) {
                const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
                line.setAttribute('x1', sourceNode.x);
                line.setAttribute('y1', sourceNode.y);
                line.setAttribute('x2', targetNode.x);
                line.setAttribute('y2', targetNode.y);
                line.setAttribute('stroke', '#999');
                line.setAttribute('stroke-width', '2');
                line.setAttribute('marker-end', 'url(#arrowhead)');
                mainGroup.appendChild(line);
                
                // 添加连线标签
                const midX = (sourceNode.x + targetNode.x) / 2;
                const midY = (sourceNode.y + targetNode.y) / 2;
                
                const label = document.createElementNS('http://www.w3.org/2000/svg', 'text');
                label.setAttribute('x', midX);
                label.setAttribute('y', midY - 5);
                label.setAttribute('text-anchor', 'middle');
                label.setAttribute('font-size', '12');
                label.setAttribute('fill', '#666');
                label.textContent = link.label;
                mainGroup.appendChild(label);
            }
        });
        
        // 添加箭头标记
        const defs = document.createElementNS('http://www.w3.org/2000/svg', 'defs');
        const marker = document.createElementNS('http://www.w3.org/2000/svg', 'marker');
        marker.setAttribute('id', 'arrowhead');
        marker.setAttribute('markerWidth', '10');
        marker.setAttribute('markerHeight', '7');
        marker.setAttribute('refX', '9');
        marker.setAttribute('refY', '3.5');
        marker.setAttribute('orient', 'auto');
        
        const polygon = document.createElementNS('http://www.w3.org/2000/svg', 'polygon');
        polygon.setAttribute('points', '0 0, 10 3.5, 0 7');
        polygon.setAttribute('fill', '#999');
        
        marker.appendChild(polygon);
        defs.appendChild(marker);
        this.svg.appendChild(defs);
        
        // 渲染节点
        nodes.forEach(node => {
            const nodeGroup = document.createElementNS('http://www.w3.org/2000/svg', 'g');
            nodeGroup.setAttribute('class', 'kg-node');
            nodeGroup.style.cursor = 'pointer';
            
            // 节点圆圈
            const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
            circle.setAttribute('cx', node.x);
            circle.setAttribute('cy', node.y);
            circle.setAttribute('r', '25');
            circle.setAttribute('fill', this.getNodeColor(node.type));
            circle.setAttribute('stroke', '#fff');
            circle.setAttribute('stroke-width', '2');
            
            // 节点标签
            const text = document.createElementNS('http://www.w3.org/2000/svg', 'text');
            text.setAttribute('x', node.x);
            text.setAttribute('y', node.y + 40);
            text.setAttribute('text-anchor', 'middle');
            text.setAttribute('font-size', '14');
            text.setAttribute('font-weight', 'bold');
            text.setAttribute('fill', '#333');
            text.textContent = node.label;
            
            nodeGroup.appendChild(circle);
            nodeGroup.appendChild(text);
            
            // 添加点击事件
            nodeGroup.addEventListener('click', () => {
                this.showNodeInfo(node);
            });
            
            mainGroup.appendChild(nodeGroup);
        });
        
        // 自动适应图谱
        setTimeout(() => {
            this.autoFitGraph();
        }, 100);
    }
    
    getNodeColor(type) {
        const colors = {
            'resource': '#4CAF50',      // 绿色 - 资源
            'facility': '#2196F3',      // 蓝色 - 设施
            'technology': '#9C27B0',    // 紫色 - 技术
            'product': '#FF9800',       // 橙色 - 产品
            'emission': '#F44336',      // 红色 - 排放
            'process': '#607D8B',       // 蓝灰色 - 过程
            'equipment': '#795548',     // 棕色 - 设备
            'standard': '#3F51B5',      // 靛蓝色 - 标准
            'policy': '#E91E63',        // 粉红色 - 政策
            'monitoring': '#00BCD4'     // 青色 - 监测
        };
        return colors[type] || '#757575';
    }
    
    showNodeInfo(node) {
        const nodeInfo = document.getElementById('node-info');
        const nodeDetails = document.getElementById('node-details');
        
        if (nodeInfo && nodeDetails) {
            nodeDetails.innerHTML = `
                <h6><strong>${node.label}</strong></h6>
                <p><strong>类型:</strong> ${this.getNodeTypeName(node.type)}</p>
                ${node.description ? `<p><strong>描述:</strong> ${node.description}</p>` : ''}
                <p><strong>ID:</strong> ${node.id}</p>
                <p><strong>位置:</strong> (${node.x}, ${node.y})</p>
                <div class="node-connections mb-3">
                    <strong>邻域过滤:</strong>
                    <div style="display:flex;gap:8px;align-items:center;margin-top:8px;">
                        <select id="neighbor-depth" class="form-select form-select-sm" style="max-width:100px;">
                            <option value="1">1</option>
                            <option value="2">2</option>
                            <option value="3">3</option>
                            <option value="4">4</option>
                        </select>
                        <button class="btn btn-sm btn-outline-primary" onclick="knowledgeGraph.filterNeighborhood('${node.id}')">显示</button>
                        <button class="btn btn-sm btn-outline-secondary" onclick="knowledgeGraph.restoreFullGraph()">全图</button>
                    </div>
                </div>
                <div class="node-connections">
                    <strong>相关连接:</strong>
                    <ul>
                        ${this.getNodeConnections(node.id).map(conn => 
                            `<li>${conn.type}: ${conn.target} (${conn.label})</li>`
                        ).join('')}
                    </ul>
                </div>
            `;
            nodeInfo.style.display = 'block';
        }
    }

    filterNeighborhood(nodeId) {
        const depthSelect = document.getElementById('neighbor-depth');
        const maxDepth = Math.max(1, parseInt(depthSelect?.value || '1', 10));
        const adjacency = new Map();
        this.allNodes.forEach(node => adjacency.set(node.id, new Set()));
        this.allLinks.forEach(link => {
            if (adjacency.has(link.source)) adjacency.get(link.source).add(link.target);
            if (adjacency.has(link.target)) adjacency.get(link.target).add(link.source);
        });
        const visible = new Set([nodeId]);
        let frontier = new Set([nodeId]);
        for (let depth = 0; depth < maxDepth; depth++) {
            const next = new Set();
            frontier.forEach(id => {
                (adjacency.get(id) || new Set()).forEach(target => {
                    if (!visible.has(target)) {
                        visible.add(target);
                        next.add(target);
                    }
                });
            });
            frontier = next;
        }
        this.nodes = this.allNodes.filter(node => visible.has(node.id)).map(node => ({ ...node }));
        this.links = this.allLinks.filter(link => visible.has(link.source) && visible.has(link.target)).map(link => ({ ...link }));
        this.renderGraph(this.nodes, this.links);
        const selected = this.nodes.find(node => node.id === nodeId);
        if (selected) this.showNodeInfo(selected);
    }

    restoreFullGraph() {
        this.nodes = this.allNodes.map(node => ({ ...node }));
        this.links = this.allLinks.map(link => ({ ...link }));
        this.renderGraph(this.nodes, this.links);
        const nodeInfo = document.getElementById('node-info');
        if (nodeInfo) nodeInfo.style.display = 'none';
    }
    
    getNodeConnections(nodeId) {
        const connections = [];
        this.links.forEach(link => {
            if (link.source === nodeId) {
                const targetNode = this.nodes.find(n => n.id === link.target);
                if (targetNode) {
                    connections.push({
                        type: '指向',
                        target: targetNode.label,
                        label: link.label
                    });
                }
            }
            if (link.target === nodeId) {
                const sourceNode = this.nodes.find(n => n.id === link.source);
                if (sourceNode) {
                    connections.push({
                        type: '来自',
                        target: sourceNode.label,
                        label: link.label
                    });
                }
            }
        });
        return connections;
    }
    
    getNodeTypeName(type) {
        const typeNames = {
            'resource': '能源资源',
            'facility': '发电设施',
            'technology': '发电技术',
            'product': '产品输出',
            'emission': '排放物质',
            'process': '工艺过程',
            'equipment': '环保设备',
            'standard': '计量标准',
            'policy': '政策法规',
            'monitoring': '监测评估'
        };
        return typeNames[type] || '未知类型';
    }
    
    calculateLayout(nodes, links, layoutType = 'force') {
        // 简化的布局算法
        switch (layoutType) {
            case 'circular':
                this.circularLayout(nodes);
                break;
            case 'hierarchical':
                this.hierarchicalLayout(nodes, links);
                break;
            default:
                this.forceLayout(nodes, links);
        }
    }
    
    circularLayout(nodes) {
        const centerX = 300;
        const centerY = 200;
        const radius = 150;
        
        nodes.forEach((node, index) => {
            const angle = (2 * Math.PI * index) / nodes.length;
            node.x = centerX + radius * Math.cos(angle);
            node.y = centerY + radius * Math.sin(angle);
        });
    }
    
    hierarchicalLayout(nodes, links) {
        // 简单的层次布局
        const levels = {};
        const visited = new Set();
        
        // 找到根节点（没有入边的节点）
        const hasIncoming = new Set();
        links.forEach(link => hasIncoming.add(link.target));
        const roots = nodes.filter(node => !hasIncoming.has(node.id));
        
        // BFS分层
        let currentLevel = 0;
        let queue = [...roots];
        
        while (queue.length > 0) {
            const levelNodes = [...queue];
            queue = [];
            
            levelNodes.forEach(node => {
                if (!visited.has(node.id)) {
                    visited.add(node.id);
                    if (!levels[currentLevel]) levels[currentLevel] = [];
                    levels[currentLevel].push(node);
                    
                    // 添加子节点到下一层
                    links.forEach(link => {
                        if (link.source === node.id) {
                            const targetNode = nodes.find(n => n.id === link.target);
                            if (targetNode && !visited.has(targetNode.id)) {
                                queue.push(targetNode);
                            }
                        }
                    });
                }
            });
            
            currentLevel++;
        }
        
        // 设置位置
        Object.keys(levels).forEach(level => {
            const levelNodes = levels[level];
            const y = 100 + parseInt(level) * 100;
            
            levelNodes.forEach((node, index) => {
                node.x = 100 + (index + 1) * (400 / (levelNodes.length + 1));
                node.y = y;
            });
        });
    }
    
    forceLayout(nodes, links) {
        // 简单的力导向布局
        const iterations = 50;
        const k = 100; // 理想距离
        
        for (let i = 0; i < iterations; i++) {
            // 斥力
            nodes.forEach(node1 => {
                node1.fx = 0;
                node1.fy = 0;
                
                nodes.forEach(node2 => {
                    if (node1 !== node2) {
                        const dx = node1.x - node2.x;
                        const dy = node1.y - node2.y;
                        const distance = Math.sqrt(dx * dx + dy * dy) || 1;
                        
                        const force = k * k / distance;
                        node1.fx += (dx / distance) * force;
                        node1.fy += (dy / distance) * force;
                    }
                });
            });
            
            // 引力
            links.forEach(link => {
                const source = nodes.find(n => n.id === link.source);
                const target = nodes.find(n => n.id === link.target);
                
                if (source && target) {
                    const dx = target.x - source.x;
                    const dy = target.y - source.y;
                    const distance = Math.sqrt(dx * dx + dy * dy) || 1;
                    
                    const force = distance * distance / k;
                    const fx = (dx / distance) * force * 0.1;
                    const fy = (dy / distance) * force * 0.1;
                    
                    source.fx += fx;
                    source.fy += fy;
                    target.fx -= fx;
                    target.fy -= fy;
                }
            });
            
            // 应用力
            nodes.forEach(node => {
                node.x += node.fx * 0.1;
                node.y += node.fy * 0.1;
                
                // 边界约束
                node.x = Math.max(50, Math.min(550, node.x));
                node.y = Math.max(50, Math.min(350, node.y));
            });
        }
    }
    
    // 节点搜索功能
    searchNodes(searchTerm) {
        const results = this.nodes.filter(node => 
            node.label.toLowerCase().includes(searchTerm.toLowerCase()) ||
            (node.description && node.description.toLowerCase().includes(searchTerm.toLowerCase()))
        );
        return results;
    }
    
    // 高亮节点
    highlightNode(nodeId) {
        const svg = this.svg;
        
        // 重置所有节点样式
        const nodes = svg.querySelectorAll('.kg-node');
        nodes.forEach(node => node.classList.remove('selected'));
        
        // 高亮指定节点
        const targetNode = svg.querySelector(`#node-${nodeId}`);
        if (targetNode) {
            targetNode.classList.add('selected');
        }
        
        // 显示节点信息
        const node = this.nodes.find(n => n.id === nodeId);
        if (node) {
            this.showNodeInfo(node);
        }
    }
    
    // 获取节点统计信息
    getGraphStats() {
        const stats = {
            totalNodes: this.nodes.length,
            totalLinks: this.links.length,
            nodeTypes: {}
        };
        
        this.nodes.forEach(node => {
            if (stats.nodeTypes[node.type]) {
                stats.nodeTypes[node.type]++;
            } else {
                stats.nodeTypes[node.type] = 1;
            }
        });
        
        return stats;
    }
    
    // 导出图谱数据
    exportGraphData() {
        return {
            nodes: this.nodes,
            links: this.links,
            stats: this.getGraphStats()
        };
    }
}

// 添加全局搜索功能
function searchKnowledgeGraph() {
    const searchInput = document.getElementById('graph-search');
    if (!searchInput || !knowledgeGraph) return;
    
    const searchTerm = searchInput.value.trim();
    if (searchTerm === '') {
        // 清除高亮
        const nodes = document.querySelectorAll('.kg-node');
        nodes.forEach(node => node.classList.remove('selected'));
        document.getElementById('node-info').style.display = 'none';
        return;
    }
    
    const results = knowledgeGraph.searchNodes(searchTerm);
    if (results.length > 0) {
        knowledgeGraph.highlightNode(results[0].id);
    }
}

// 显示图谱统计信息
function showGraphStats() {
    if (!knowledgeGraph) return;
    
    const stats = knowledgeGraph.getGraphStats();
    const statsHtml = `
        <div class="graph-stats">
            <h6>图谱统计</h6>
            <p>节点总数: ${stats.totalNodes}</p>
            <p>连接总数: ${stats.totalLinks}</p>
            <h6>节点类型分布:</h6>
            <ul>
                ${Object.entries(stats.nodeTypes).map(([type, count]) => 
                    `<li>${knowledgeGraph.getNodeTypeName(type)}: ${count}</li>`
                ).join('')}
            </ul>
        </div>
    `;
    
    const nodeInfo = document.getElementById('node-info');
    const nodeDetails = document.getElementById('node-details');
    if (nodeInfo && nodeDetails) {
        nodeDetails.innerHTML = statsHtml;
        nodeInfo.style.display = 'block';
    }
}

// 打开详细知识图谱页面
function openDetailedGraph() {
    window.location.href = 'detailed-knowledge-graph.html';
}
