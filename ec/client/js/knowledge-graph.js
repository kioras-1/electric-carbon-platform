// 扩展版电碳知识图谱实现
// 添加全局updateStats函数，防止TypeError
function updateStats() {
    console.log('全局updateStats函数被调用');
}

class KnowledgeGraph {
    // 确保原型上有updateStats方法
    updateStats() {
        console.log('KnowledgeGraph.prototype.updateStats被调用');
    }
    constructor() {
        this.svg = document.querySelector('.knowledge-svg');
        this.nodes = [];
        this.links = [];
        
        // 确保updateStats方法存在
        this.updateStats = function() {
            console.log('updateStats方法被调用');
        };
        
        this.init();
        // 自动加载示例图谱数据
        this.renderInitialGraph();
    }

    // 初始化
    init() {
        // 隐藏加载提示
        this.hideLoadingIndicator();
        
        // 初始化缩放状态
        this.zoomLevel = 1;
        this.panX = 0;
        this.panY = 0;
        
        // 设置事件监听器
        this.setupEventListeners();
        
        // 渲染初始图谱
        this.renderInitialGraph();
        
        // 确保SVG有正确的viewBox初始设置
        if (this.svg) {
            // 设置SVG以充满容器
            this.svg.setAttribute('viewBox', '0 0 1300 1750');
            this.svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
            this.svg.style.width = '100%';
            this.svg.style.height = '100%';
            this.svg.style.display = 'block';
            
            // 应用初始布局
            this.autoFitGraph();
        }
        
        // 添加窗口大小变化监听，但添加节流以防止频繁触发
        let resizeTimeout;
        window.addEventListener('resize', () => {
            clearTimeout(resizeTimeout);
            resizeTimeout = setTimeout(() => this.autoFitGraph(), 200);
        });
    }
    
    // 更新统计信息方法 - 空实现避免TypeError
    updateStats() {
        // 空实现，避免调用不存在方法时的错误
        console.log('updateStats方法被调用');
    }
    
    // 隐藏加载提示
    hideLoadingIndicator() {
        const loadingIndicator = document.getElementById('loadingIndicator');
        if (loadingIndicator) {
            loadingIndicator.style.display = 'none';
        }
    }
    
    // 设置事件监听器
    setupEventListeners() {
        // 绑定缩放按钮事件
        this.setupZoomControls();
        
        // 添加鼠标滚轮缩放支持
        this.setupWheelZoom();
        
        // 添加拖拽支持
        this.setupDragSupport();
    }
    
    // 设置拖拽支持
    setupDragSupport() {
        if (!this.svg) return;
        
        let isDragging = false;
        let lastX, lastY;
        
        // 确保SVG容器有足够的大小来接收点击事件
        this.svg.style.minWidth = '100%';
        this.svg.style.minHeight = '100%';
        this.svg.style.cursor = 'grab';
        
        // 为SVG容器添加全局鼠标事件捕获
        this.svg.style.pointerEvents = 'all';
        
        // 设置初始光标样式
        this.svg.style.cursor = 'grab';
        
        // 鼠标按下事件
        this.svg.addEventListener('mousedown', (event) => {
            // 检查是否点击的是节点组或节点圆圈，如果是则不执行拖拽
            // 否则允许拖拽（包括空白区域、连接线等）
            if (!event.target.classList.contains('kg-node') && 
                !event.target.classList.contains('kg-node-group') && 
                !event.target.classList.contains('kg-node-circle')) {
                isDragging = true;
                lastX = event.clientX;
                lastY = event.clientY;
                
                // 取消节点选中
                this.deselectAllNodes();
                
                // 更新光标样式
                this.svg.style.cursor = 'grabbing';
            }
        });
        
        // 鼠标移动事件
        document.addEventListener('mousemove', (event) => {
            if (!isDragging) return;
            
            const deltaX = event.clientX - lastX;
            const deltaY = event.clientY - lastY;
            
            // 综合考虑当前缩放级别和SVG尺寸比例来计算平移量
            // 这样可以确保在任何缩放级别下拖拽体验一致
            const svgScaleFactor = 1300 / this.svg.clientWidth; // SVG实际宽度与可见区域的比例
            const zoomScaleFactor = 1 / this.zoomLevel; // 缩放级别补偿因子
            
            const effectiveScaleFactor = svgScaleFactor * zoomScaleFactor;
            
            this.panX += deltaX * effectiveScaleFactor;
            this.panY += deltaY * effectiveScaleFactor;
            
            this.applyTransform();
            
            lastX = event.clientX;
            lastY = event.clientY;
        });
        
        // 鼠标释放事件
        document.addEventListener('mouseup', () => {
            isDragging = false;
            this.svg.style.cursor = 'grab';
        });
        
        // 鼠标离开窗口事件
        document.addEventListener('mouseleave', () => {
            isDragging = false;
            this.svg.style.cursor = 'grab';
        });
        
        // 添加鼠标进入事件，确保光标状态正确
        this.svg.addEventListener('mouseenter', () => {
            this.svg.style.cursor = isDragging ? 'grabbing' : 'grab';
        });
    }
    
    // 为节点和连接线添加点击事件
    setupNodeClickEvents() {
        if (!this.svg) return;
        
        // 节点点击事件 - 现在针对节点组（包含圆圈和标签）
        const nodeGroups = this.svg.querySelectorAll('.kg-node-group');
        nodeGroups.forEach(nodeGroup => {
            nodeGroup.addEventListener('click', (event) => {
                event.stopPropagation(); // 防止触发背景点击
                
                // 切换选中状态
                const isSelected = nodeGroup.classList.contains('selected');
                
                // 先取消所有选中
                this.deselectAllNodes();
                
                // 如果不是已选中，则选中当前节点
                if (!isSelected) {
                    this.selectNode(nodeGroup);
                }
            });
        });
        
        // 连接线点击事件
        const links = this.svg.querySelectorAll('.kg-link');
        links.forEach(link => {
            link.addEventListener('click', (event) => {
                event.stopPropagation(); // 防止触发背景点击
                
                // 先取消所有选中
                this.deselectAllNodes();
                
                // 高亮当前连接线
                link.classList.add('selected');
                
                // 获取关系信息
                const sourceId = link.getAttribute('data-source');
                const targetId = link.getAttribute('data-target');
                const relation = link.getAttribute('data-relation') || '关联';
                
                // 显示关系详情
                this.showRelationDetails(sourceId, targetId, relation);
            });
        });
    }
    
    // 选中节点
    selectNode(node) {
        node.classList.add('selected');
        
        // 获取节点ID
        const nodeId = node.getAttribute('data-id');
        
        // 高亮相关的连接线
        const links = this.svg.querySelectorAll('.kg-link');
        links.forEach(link => {
            const source = link.getAttribute('data-source');
            const target = link.getAttribute('data-target');
            
            if (source === nodeId || target === nodeId) {
                link.classList.add('highlighted');
            }
        });
        
        // 显示节点详情，确保不触发图谱移动
        this.showNodeDetails(nodeId);
    }
    
    // 取消所有选中状态
    deselectAllNodes() {
        if (!this.svg) return;
        
        // 取消所有节点选中状态 - 同时检查节点组和单个节点
        const selectedNodes = this.svg.querySelectorAll('.kg-node.selected, .kg-node-group.selected');
        selectedNodes.forEach(node => {
            node.classList.remove('selected');
        });
        
        // 取消所有连接线高亮和选中
        const highlightedLinks = this.svg.querySelectorAll('.kg-link.highlighted, .kg-link.selected');
        highlightedLinks.forEach(link => {
            link.classList.remove('highlighted');
            link.classList.remove('selected');
        });
        
        // 重置节点详情显示
        this.resetNodeDetails();
    }
    
    // 显示节点详情
    showNodeDetails(nodeId) {
        const nodeDetailsElement = document.getElementById('nodeDetails');
        if (!nodeDetailsElement) return;
        
        // 查找节点信息
        const node = this.nodes.find(n => n.id === nodeId);
        if (!node) return;
        
        // 获取相关的关系
        const relatedLinks = this.links.filter(
            link => link.source === nodeId || link.target === nodeId
        );
        
        // 构建三元组列表
        const triples = [];
        relatedLinks.forEach(link => {
            const otherNodeId = link.source === nodeId ? link.target : link.source;
            const otherNode = this.nodes.find(n => n.id === otherNodeId);
            
            if (otherNode) {
                triples.push({
                    subject: link.source === nodeId ? node : otherNode,
                    predicate: link.relation,
                    object: link.source === nodeId ? otherNode : node,
                    isSubject: link.source === nodeId
                });
            }
        });
        
        // 计算高相关性关系（这里简单地将直接关系视为高相关）
        // 在实际应用中，可以基于更多维度计算相关性
        const highRelevanceRelations = triples;
        
        // 构建详情HTML
        let html = `
            <div class="bg-primary/10 p-3 rounded-lg shadow-sm">
                <div class="flex justify-between items-center mb-2">
                    <h6 class="text-primary font-bold text-lg">${node.label}</h6>
                    <span class="px-2 py-1 bg-primary text-white text-xs rounded-full">
                        ${this.getNodeTypeName(node.type)}
                    </span>
                </div>
                
                <div class="text-sm text-gray-600 mb-3">
                    <p>ID: ${node.id}</p>
                    <p class="mt-1">类型: ${node.type}</p>
                </div>
                
                <!-- 三元组详情 -->
                <div class="mt-3">
                    <div class="flex justify-between items-center cursor-pointer" onclick="document.getElementById('triplesSection').classList.toggle('hidden')">
                        <h7 class="font-medium text-gray-800">详细三元组 (${triples.length})</h7>
                        <i class="fas fa-chevron-down text-xs"></i>
                    </div>
                    <div id="triplesSection" class="mt-2 text-sm bg-white p-2 rounded border border-gray-200">
                        <ul class="list-none space-y-2">
        `;
        
        // 添加详细三元组
        triples.forEach((triple, index) => {
            html += `
                            <li class="p-2 bg-gray-50 rounded transition-all hover:bg-gray-100">
                                <div class="font-medium">${triple.subject.label}</div>
                                <div class="text-primary text-xs mt-1">${triple.predicate}</div>
                                <div class="text-sm text-gray-700 mt-1">${triple.object.label}</div>
                                <div class="text-xs text-gray-500 mt-1">
                                    ${triple.subject.type} → ${triple.predicate} → ${triple.object.type}
                                </div>
                            </li>
            `;
        });
        
        html += `
                        </ul>
                    </div>
                </div>
                
                <!-- 高相关性关系 -->
                <div class="mt-4">
                    <div class="flex justify-between items-center cursor-pointer" onclick="document.getElementById('relevanceSection').classList.toggle('hidden')">
                        <h7 class="font-medium text-gray-800">高相关性关系 (${highRelevanceRelations.length})</h7>
                        <i class="fas fa-chevron-down text-xs"></i>
                    </div>
                    <div id="relevanceSection" class="mt-2 text-sm bg-white p-2 rounded border border-gray-200">
                        <ul class="list-none space-y-2">
        `;
        
        // 添加高相关性关系（按关系类型分组）
        const relationsByType = {};
        highRelevanceRelations.forEach(triple => {
            if (!relationsByType[triple.predicate]) {
                relationsByType[triple.predicate] = [];
            }
            relationsByType[triple.predicate].push(triple);
        });
        
        Object.keys(relationsByType).forEach(relationType => {
            const typeTriples = relationsByType[relationType];
            html += `
                            <li>
                                <div class="text-primary font-medium text-xs mb-1">${relationType}</div>
                                <div class="grid grid-cols-1 gap-1">
            `;
            
            typeTriples.forEach(triple => {
                const relatedNode = triple.isSubject ? triple.object : triple.subject;
                html += `
                                    <div class="px-2 py-1 bg-gray-50 rounded text-xs flex justify-between items-center">
                                        <span>${relatedNode.label}</span>
                                        <span class="text-xs text-gray-500">${relatedNode.type}</span>
                                    </div>
                `;
            });
            
            html += `
                                </div>
                            </li>
            `;
        });
        
        html += `
                        </ul>
                    </div>
                </div>
                
                <!-- 关系统计 -->
                <div class="mt-4 p-2 bg-white rounded border border-gray-200">
                    <div class="text-xs font-medium text-gray-700">关系统计</div>
                    <div class="mt-1 grid grid-cols-2 gap-1 text-xs">
                        <div class="bg-gray-50 p-1 rounded">直接连接: ${relatedLinks.length}</div>
                        <div class="bg-gray-50 p-1 rounded">关联实体: ${new Set(relatedLinks.map(l => l.source === nodeId ? l.target : l.source)).size}</div>
                    </div>
                </div>
            </div>
        `;
        
        nodeDetailsElement.innerHTML = html;
        
        // 添加可点击的相关节点链接
        setTimeout(() => {
            const nodeElements = nodeDetailsElement.querySelectorAll('.font-medium:not(.text-primary), .text-sm.text-gray-700');
            nodeElements.forEach(element => {
                element.style.cursor = 'pointer';
                element.addEventListener('click', () => {
                    const relatedNodeLabel = element.textContent;
                    const relatedNode = this.nodes.find(n => n.label === relatedNodeLabel);
                    if (relatedNode) {
                        // 查找并选中对应的节点组
                            const svgNodeGroup = this.svg.querySelector(`.kg-node-group[data-id="${relatedNode.id}"]`);
                            if (svgNodeGroup) {
                                this.deselectAllNodes();
                                this.selectNode(svgNodeGroup);
                                
                                // 完全移除任何可能导致图谱移动的代码
                                // 确保点击相关节点后仅执行选中操作，不进行任何平移或变换
                            }
                    }
                });
            });
        }, 100);
    }
    
    // 重置节点详情
    resetNodeDetails() {
        const nodeDetailsElement = document.getElementById('nodeDetails');
        if (nodeDetailsElement) {
            nodeDetailsElement.innerHTML = `
                <p class="text-muted small mb-0">
                    <i class="fas fa-hand-pointer me-1"></i>
                    点击节点或连接线查看详细信息
                </p>
            `;
        }
    }
    
    // 显示关系详情
    showRelationDetails(sourceId, targetId, relation) {
        const nodeDetailsElement = document.getElementById('nodeDetails');
        if (!nodeDetailsElement) return;
        
        // 查找源节点和目标节点
        const sourceNode = this.nodes.find(n => n.id === sourceId);
        const targetNode = this.nodes.find(n => n.id === targetId);
        
        if (!sourceNode || !targetNode) return;
        
        // 构建三元组信息
        const triple = {
            subject: sourceNode,
            predicate: relation,
            object: targetNode
        };
        
        // 查找与源节点或目标节点相关的其他高相关性关系
        const relatedLinks = this.links.filter(
            link => link.source === sourceId || link.target === sourceId ||
                    link.source === targetId || link.target === targetId
        );
        
        // 构建详情HTML
        let html = `
            <div class="bg-secondary/10 p-3 rounded-lg shadow-sm border-l-4 border-secondary">
                <h6 class="text-secondary font-bold mb-2">关系详情: ${relation}</h6>
                
                <!-- 核心三元组展示 -->
                <div class="p-3 bg-white rounded border border-gray-200 mb-3">
                    <div class="flex flex-col items-center">
                        <div class="text-center mb-2">
                            <div class="font-medium text-primary">${sourceNode.label}</div>
                            <div class="text-xs text-gray-500">${this.getNodeTypeName(sourceNode.type)}</div>
                        </div>
                        
                        <div class="bg-secondary/20 px-3 py-1 rounded-full text-sm font-medium text-secondary mb-2">
                            ${relation}
                        </div>
                        
                        <div class="text-center">
                            <div class="font-medium text-primary">${targetNode.label}</div>
                            <div class="text-xs text-gray-500">${this.getNodeTypeName(targetNode.type)}</div>
                        </div>
                    </div>
                    
                    <div class="mt-3 text-xs text-gray-600 bg-gray-50 p-2 rounded">
                        <p><strong>三元组表示:</strong> (${sourceNode.label}, ${relation}, ${targetNode.label})</p>
                        <p class="mt-1"><strong>节点类型:</strong> ${sourceNode.type} → ${targetNode.type}</p>
                    </div>
                </div>
                
                <!-- 扩展关系分析 -->
                <div class="mt-4">
                    <div class="flex justify-between items-center cursor-pointer" onclick="document.getElementById('extendedRelationsSection').classList.toggle('hidden')">
                        <h7 class="font-medium text-gray-800">扩展关系分析</h7>
                        <i class="fas fa-chevron-down text-xs"></i>
                    </div>
                    <div id="extendedRelationsSection" class="mt-2 text-sm bg-white p-2 rounded border border-gray-200">
                        
                        <!-- 源节点的其他关系 -->
                        <div class="mb-3">
                            <div class="text-xs font-medium text-primary mb-1">${sourceNode.label} 的其他关系</div>
                            <ul class="list-none space-y-1">
        `;
        
        // 源节点的其他关系
        const sourceOtherLinks = relatedLinks.filter(
            link => (link.source === sourceId || link.target === sourceId) && 
                   !(link.source === sourceId && link.target === targetId) && 
                   !(link.source === targetId && link.target === sourceId)
        );
        
        if (sourceOtherLinks.length > 0) {
            sourceOtherLinks.forEach(link => {
                const otherNodeId = link.source === sourceId ? link.target : link.source;
                const otherNode = this.nodes.find(n => n.id === otherNodeId);
                if (otherNode) {
                    html += `
                                <li class="px-2 py-1 bg-gray-50 rounded text-xs">
                                    <span class="text-secondary font-medium">${link.relation}</span> → 
                                    <span class="font-medium">${otherNode.label}</span>
                                    <span class="text-gray-500"> (${this.getNodeTypeName(otherNode.type)})</span>
                                </li>
                    `;
                }
            });
        } else {
            html += `
                                <li class="px-2 py-1 text-xs text-gray-500 italic">暂无其他关系</li>
            `;
        }
        
        html += `
                            </ul>
                        </div>
                        
                        <!-- 目标节点的其他关系 -->
                        <div>
                            <div class="text-xs font-medium text-primary mb-1">${targetNode.label} 的其他关系</div>
                            <ul class="list-none space-y-1">
        `;
        
        // 目标节点的其他关系
        const targetOtherLinks = relatedLinks.filter(
            link => (link.source === targetId || link.target === targetId) && 
                   !(link.source === sourceId && link.target === targetId) && 
                   !(link.source === targetId && link.target === sourceId)
        );
        
        if (targetOtherLinks.length > 0) {
            targetOtherLinks.forEach(link => {
                const otherNodeId = link.source === targetId ? link.target : link.source;
                const otherNode = this.nodes.find(n => n.id === otherNodeId);
                if (otherNode) {
                    html += `
                                <li class="px-2 py-1 bg-gray-50 rounded text-xs">
                                    <span class="text-secondary font-medium">${link.relation}</span> → 
                                    <span class="font-medium">${otherNode.label}</span>
                                    <span class="text-gray-500"> (${this.getNodeTypeName(otherNode.type)})</span>
                                </li>
                    `;
                }
            });
        } else {
            html += `
                                <li class="px-2 py-1 text-xs text-gray-500 italic">暂无其他关系</li>
            `;
        }
        
        html += `
                            </ul>
                        </div>
                    </div>
                </div>
                
                <!-- 关系统计 -->
                <div class="mt-4 p-2 bg-white rounded border border-gray-200">
                    <div class="text-xs font-medium text-gray-700">关系分析</div>
                    <div class="mt-1 grid grid-cols-1 gap-1 text-xs">
                        <div class="bg-gray-50 p-1 rounded">涉及实体: 2</div>
                        <div class="bg-gray-50 p-1 rounded">相关关系总数: ${relatedLinks.length}</div>
                    </div>
                </div>
            </div>
        `;
        
        nodeDetailsElement.innerHTML = html;
        
        // 添加可点击的相关节点链接
        setTimeout(() => {
            const nodeElements = nodeDetailsElement.querySelectorAll('.font-medium:not(.text-secondary)');
            nodeElements.forEach(element => {
                element.style.cursor = 'pointer';
                element.addEventListener('click', () => {
                    const relatedNodeLabel = element.textContent;
                    const relatedNode = this.nodes.find(n => n.label === relatedNodeLabel);
                    if (relatedNode) {
                        // 查找并选中对应的节点组
                            const svgNodeGroup = this.svg.querySelector(`.kg-node-group[data-id="${relatedNode.id}"]`);
                            if (svgNodeGroup) {
                                this.deselectAllNodes();
                                this.selectNode(svgNodeGroup);
                            }
                    }
                });
            });
        }, 100);
    }
    
    // 获取节点类型名称
    getNodeTypeName(type) {
        const typeNames = {
            'node-energy': '能源类型',
            'node-emission': '排放物质',
            'node-process': '处理流程',
            'node-factor': '计算因子',
            'node-technology': '减排技术',
            'node-standard': '行业标准',
            'node-company': '电力公司',
            'node-region': '地区',
            'node-equipment': '设备组件',
            'node-concept': '相关概念'
        };
        
        return typeNames[type] || '未知类型';
    }
    
    // 设置缩放控制按钮
    setupZoomControls() {
        // 放大按钮
        const zoomInBtn = document.getElementById('zoomInBtn');
        if (zoomInBtn) {
            zoomInBtn.addEventListener('click', () => this.zoomIn());
        }
        
        // 缩小按钮
        const zoomOutBtn = document.getElementById('zoomOutBtn');
        if (zoomOutBtn) {
            zoomOutBtn.addEventListener('click', () => this.zoomOut());
        }
        
        // 重置按钮
        const resetZoomBtn = document.getElementById('resetZoomBtn');
        if (resetZoomBtn) {
            resetZoomBtn.addEventListener('click', () => this.resetZoom());
        }
    }
    
    // 设置鼠标滚轮缩放
    setupWheelZoom() {
        if (!this.svg) return;
        
        this.svg.addEventListener('wheel', (event) => {
            event.preventDefault();
            
            // 计算新的缩放级别
            const delta = event.deltaY > 0 ? -0.1 : 0.1;
            const newZoom = this.zoomLevel + delta;
            
            // 限制缩放范围
            if (newZoom >= 0.2 && newZoom <= 3) {
                // 获取SVG的client rect
                const rect = this.svg.getBoundingClientRect();
                
                // 获取鼠标在视口坐标系中的位置
                const mouseX = event.clientX;
                const mouseY = event.clientY;
                
                // 计算鼠标在SVG坐标系中的位置（基于当前viewBox）
                const viewBox = this.svg.getAttribute('viewBox').split(' ').map(Number);
                const svgX = viewBox[0] + (mouseX - rect.left) * viewBox[2] / rect.width;
                const svgY = viewBox[1] + (mouseY - rect.top) * viewBox[3] / rect.height;
                
                // 更新缩放级别
                this.zoomLevel = newZoom;
                
                // 计算缩放后的viewBox
                const newWidth = 1300 / this.zoomLevel;
                const newHeight = 1750 / this.zoomLevel;
                
                // 调整平移，使得鼠标指向的点在缩放后仍保持在同一位置
                this.panX = svgX - newWidth / 2;
                this.panY = svgY - newHeight / 2;
                
                // 应用变换
                this.applyTransform();
            }
        });
    }
    
    // 放大
    zoomIn() {
        if (this.zoomLevel < 3 && this.svg) {
            // 获取SVG的client rect
            const rect = this.svg.getBoundingClientRect();
            
            // 获取SVG容器的中心点（或使用最后一次鼠标位置）
            const centerX = rect.left + rect.width / 2;
            const centerY = rect.top + rect.height / 2;
            
            // 计算中心点在SVG坐标系中的位置（基于当前viewBox）
            const viewBox = this.svg.getAttribute('viewBox').split(' ').map(Number);
            const svgX = viewBox[0] + (centerX - rect.left) * viewBox[2] / rect.width;
            const svgY = viewBox[1] + (centerY - rect.top) * viewBox[3] / rect.height;
            
            // 更新缩放级别
            this.zoomLevel += 0.1;
            
            // 计算缩放后的viewBox
            const newWidth = 1300 / this.zoomLevel;
            const newHeight = 1750 / this.zoomLevel;
            
            // 调整平移，使得中心点在缩放后仍保持在同一位置
            this.panX = svgX - newWidth / 2;
            this.panY = svgY - newHeight / 2;
            
            this.applyTransform();
        }
    }
    
    // 缩小
    zoomOut() {
        if (this.zoomLevel > 0.2 && this.svg) {
            // 获取SVG的client rect
            const rect = this.svg.getBoundingClientRect();
            
            // 获取SVG容器的中心点（或使用最后一次鼠标位置）
            const centerX = rect.left + rect.width / 2;
            const centerY = rect.top + rect.height / 2;
            
            // 计算中心点在SVG坐标系中的位置（基于当前viewBox）
            const viewBox = this.svg.getAttribute('viewBox').split(' ').map(Number);
            const svgX = viewBox[0] + (centerX - rect.left) * viewBox[2] / rect.width;
            const svgY = viewBox[1] + (centerY - rect.top) * viewBox[3] / rect.height;
            
            // 更新缩放级别
            this.zoomLevel -= 0.1;
            
            // 计算缩放后的viewBox
            const newWidth = 1300 / this.zoomLevel;
            const newHeight = 1750 / this.zoomLevel;
            
            // 调整平移，使得中心点在缩放后仍保持在同一位置
            this.panX = svgX - newWidth / 2;
            this.panY = svgY - newHeight / 2;
            
            this.applyTransform();
        }
    }
    
    // 重置缩放
    resetZoom() {
        // 使用自动适应功能代替固定缩放级别
        this.autoFitGraph();
        
        // 取消所有选中
        this.deselectAllNodes();
    }
    
    // 应用变换 - 使用viewBox实现视角调整而非缩放整个SVG
    applyTransform() {
        if (!this.svg) return;
        
        // 移除CSS变换
        this.svg.style.transform = 'none';
        this.svg.style.transformOrigin = '0 0';
        
        // 基于缩放级别计算视图大小
        const baseViewWidth = 1300;
        const baseViewHeight = 1750;
        
        // 缩放级别越低，viewBox越大，视角越广
        const viewWidth = baseViewWidth / this.zoomLevel;
        const viewHeight = baseViewHeight / this.zoomLevel;
        
        // 使用panX和panY直接设置viewBox的起始位置
        // 这样可以更准确地控制视角位置
        const minX = this.panX;
        const minY = this.panY;
        
        // 确保viewBox不会超出图谱边界
        const maxMinX = baseViewWidth - viewWidth;
        const maxMinY = baseViewHeight - viewHeight;
        const boundedMinX = Math.max(0, Math.min(minX, maxMinX));
        const boundedMinY = Math.max(0, Math.min(minY, maxMinY));
        
        // 设置viewBox
        this.svg.setAttribute('viewBox', `${boundedMinX} ${boundedMinY} ${viewWidth} ${viewHeight}`);
    }
    
    // 自动适应图谱到容器大小
    autoFitGraph() {
        if (!this.svg) return;
        
        // 获取容器和SVG尺寸
        const container = this.svg.parentElement;
        if (!container) return;
        
        // 确保容器有适当的尺寸
        const containerRect = container.getBoundingClientRect();
        
        // 计算适应容器的缩放级别
        const graphAspectRatio = 1300 / 1750;
        const containerAspectRatio = containerRect.width / containerRect.height;
        
        // 根据宽高比计算合适的缩放级别，减小边距使图谱更饱满
        let fitZoomLevel;
        if (containerAspectRatio > graphAspectRatio) {
            // 容器较宽，以高度为准
            fitZoomLevel = containerRect.height / 1750 * 0.95; // 0.95减少边距，使图谱更饱满
        } else {
            // 容器较窄，以宽度为准
            fitZoomLevel = containerRect.width / 1300 * 0.95; // 0.95减少边距，使图谱更饱满
        }
        
        // 设置缩放级别和平移位置
        this.zoomLevel = fitZoomLevel;
        this.panX = (1300 - 1300 / this.zoomLevel) / 2;
        this.panY = (1750 - 1750 / this.zoomLevel) / 2;
        
        // 应用变换
        this.applyTransform();
    }

    // 计算图谱布局 - 改进版，解决节点拥挤问题
    calculateLayout(nodes, links) {
        // 确保updateStats方法存在
        if (!this.updateStats) {
            this.updateStats = function() {
                console.log('updateStats方法被动态创建');
            };
        }
        
        // 确保nodes和links参数存在
        nodes = nodes || this.nodes || [];
        links = links || this.links || [];
        
        // 设置图谱尺寸 - 使用更大的尺寸确保节点有足够空间
        const graphWidth = 1800;  // 增大宽度
        const graphHeight = 2200; // 增大高度
        const padding = 150;      // 增加边距
        const nodeRadius = 40;    // 保持节点大小
        const minDistance = 180;  // 大幅增加节点最小距离，解决拥挤问题
        
        // 为所有节点分配唯一的id（如果不存在）
        nodes.forEach((node, index) => {
            if (!node.id) node.id = 'node_' + index;
        });
        
        // 按类型对节点进行分组
        const nodesByType = {};
        nodes.forEach(node => {
            if (!nodesByType[node.type]) {
                nodesByType[node.type] = [];
            }
            nodesByType[node.type].push(node);
        });
        
        // 计算每种类型的区域 - 改进分区逻辑
        const types = Object.keys(nodesByType);
        const columns = Math.min(4, Math.max(2, Math.ceil(Math.sqrt(types.length)))); // 最小2列，最大4列
        const rows = Math.ceil(types.length / columns);
        const cellWidth = (graphWidth - padding * 2) / columns;
        const cellHeight = (graphHeight - padding * 2) / rows;
        
        // 为每种类型分配一个区域
        let typeIndex = 0;
        const typePositions = {};
        
        types.forEach(type => {
            const row = Math.floor(typeIndex / columns);
            const col = typeIndex % columns;
            
            typePositions[type] = {
                x: padding + col * cellWidth + cellWidth / 2,
                y: padding + row * cellHeight + cellHeight / 2,
                width: cellWidth * 0.9,  // 增加区域宽度
                height: cellHeight * 0.9 // 增加区域高度
            };
            
            typeIndex++;
        });
        
        // 用于存储已分配的位置，避免重叠，使用Map提高查找效率
        const occupiedPositions = new Map();
        
        // 辅助函数：检查两个位置是否冲突
        const isPositionConflict = (x1, y1, minDist) => {
            for (const [key, pos] of occupiedPositions.entries()) {
                const dx = x1 - pos.x;
                const dy = y1 - pos.y;
                const distance = Math.sqrt(dx * dx + dy * dy);
                if (distance < minDist) {
                    return true;
                }
            }
            return false;
        };
        
        // 使用之前已经声明的nodesByType变量，不再重复声明
        // 已经在上面按类型对节点进行了分组
        
        // 为每个类型区域生成网格布局
        Object.keys(nodesByType).forEach(type => {
            const typeNodes = nodesByType[type];
            const typePos = typePositions[type];
            
            // 计算网格参数 - 动态调整网格大小
            const nodeCount = typeNodes.length;
            const idealGridSize = Math.ceil(Math.sqrt(nodeCount * 1.5)); // 增加行数/列数以避免拥挤
            const gridRows = Math.min(idealGridSize, Math.ceil(nodeCount / 3)); // 限制每行最大节点数
            const gridCols = Math.ceil(nodeCount / gridRows);
            
            // 计算网格间距
            const gridSpacingX = Math.min(typePos.width / (gridCols + 1), minDistance * 0.8);
            const gridSpacingY = Math.min(typePos.height / (gridRows + 1), minDistance * 0.8);
            
            // 计算网格起始位置
            const startX = typePos.x - (gridCols - 1) * gridSpacingX / 2;
            const startY = typePos.y - (gridRows - 1) * gridSpacingY / 2;
            
            // 为每个节点分配位置
            typeNodes.forEach((node, index) => {
                // 如果节点已经有位置信息，保留它
                if (node.x !== undefined && node.y !== undefined) {
                    // 确保位置有效并记录
                    node.x = Math.max(padding, Math.min(graphWidth - padding, node.x));
                    node.y = Math.max(padding, Math.min(graphHeight - padding, node.y));
                    occupiedPositions.set(node.id, { x: node.x, y: node.y });
                    return;
                }
                
                // 计算网格位置
                const row = Math.floor(index / gridCols);
                const col = index % gridCols;
                
                // 基础网格位置，添加轻微的交错布局
                let x = startX + col * gridSpacingX + (row % 2) * gridSpacingX * 0.2; // 添加交错效果
                let y = startY + row * gridSpacingY;
                
                // 添加随机偏移以避免严格对齐
                x += (Math.random() - 0.5) * gridSpacingX * 0.2;
                y += (Math.random() - 0.5) * gridSpacingY * 0.2;
                
                // 确保在类型区域边界内
                x = Math.max(typePos.x - typePos.width/2, Math.min(typePos.x + typePos.width/2, x));
                y = Math.max(typePos.y - typePos.height/2, Math.min(typePos.y + typePos.height/2, y));
                
                // 检查位置冲突并调整
                let attempts = 0;
                const maxAttempts = 100;
                while (attempts < maxAttempts) {
                    if (!isPositionConflict(x, y, minDistance)) {
                        break;
                    }
                    
                    // 如果有冲突，向远离类型中心的方向移动
                    const angle = Math.random() * Math.PI * 2;
                    const moveDistance = minDistance * 0.2 + Math.random() * minDistance * 0.3;
                    x += Math.cos(angle) * moveDistance;
                    y += Math.sin(angle) * moveDistance;
                    
                    // 确保在整个图谱边界内
                    x = Math.max(padding, Math.min(graphWidth - padding, x));
                    y = Math.max(padding, Math.min(graphHeight - padding, y));
                    
                    attempts++;
                }
                
                // 保存位置
                node.x = x;
                node.y = y;
                occupiedPositions.set(node.id, { x, y });
            });
        });
        
        // 应用优化的力导向布局以进一步改善节点分布
        // 初始化速度
        const velocities = new Map();
        nodes.forEach(node => {
            velocities.set(node.id, { x: 0, y: 0 });
        });
        
        // 力导向布局参数
        const iterations = 150;  // 增加迭代次数以获得更好的收敛
        let forceStrength = 0.06; // 初始力强度
        
        for (let iter = 0; iter < iterations; iter++) {
            // 节点间斥力
            for (let i = 0; i < nodes.length; i++) {
                for (let j = i + 1; j < nodes.length; j++) {
                    const n1 = nodes[i];
                    const n2 = nodes[j];
                    
                    if (n1.x !== undefined && n2.x !== undefined) {
                        const dx = n2.x - n1.x;
                        const dy = n2.y - n1.y;
                        const distance = Math.sqrt(dx * dx + dy * dy);
                        
                        if (distance > 0 && distance < minDistance * 2.5) { // 扩大影响范围
                            // 计算斥力大小 - 非线性斥力
                            const repulsion = (minDistance * minDistance / Math.max(0.1, distance)) * forceStrength;
                            const fx = (dx / distance) * repulsion;
                            const fy = (dy / distance) * repulsion;
                            
                            // 应用斥力
                            const v1 = velocities.get(n1.id);
                            const v2 = velocities.get(n2.id);
                            v1.x -= fx;
                            v1.y -= fy;
                            v2.x += fx;
                            v2.y += fy;
                        }
                    }
                }
            }
            
            // 边引力
            links.forEach(link => {
                const n1 = nodes.find(n => n.id === link.source);
                const n2 = nodes.find(n => n.id === link.target);
                
                if (n1 && n2 && n1.x !== undefined && n2.x !== undefined) {
                    const dx = n2.x - n1.x;
                    const dy = n2.y - n1.y;
                    const distance = Math.sqrt(dx * dx + dy * dy);
                    const idealDistance = minDistance;
                    
                    if (distance > 0) {
                        // 计算引力 - 弱引力以保持节点分散
                        const attraction = (distance - idealDistance) * forceStrength * 0.3;
                        const fx = (dx / distance) * attraction;
                        const fy = (dy / distance) * attraction;
                        
                        // 应用引力
                        const v1 = velocities.get(n1.id);
                        const v2 = velocities.get(n2.id);
                        v1.x += fx;
                        v1.y += fy;
                        v2.x -= fx;
                        v2.y -= fy;
                    }
                }
            });
            
            // 应用速度并更新位置
            nodes.forEach(node => {
                const velocity = velocities.get(node.id);
                
                // 应用阻尼
                velocity.x *= 0.85; // 增加阻尼以加快收敛
                velocity.y *= 0.85;
                
                // 限制最大速度
                const maxSpeed = minDistance * 0.4;
                const speed = Math.sqrt(velocity.x * velocity.x + velocity.y * velocity.y);
                if (speed > maxSpeed) {
                    const scale = maxSpeed / speed;
                    velocity.x *= scale;
                    velocity.y *= scale;
                }
                
                // 更新位置
                node.x += velocity.x;
                node.y += velocity.y;
                
                // 边界检查
                node.x = Math.max(padding, Math.min(graphWidth - padding, node.x));
                node.y = Math.max(padding, Math.min(graphHeight - padding, node.y));
            });
            
            // 逐渐减小力强度，使布局收敛
            forceStrength *= 0.97;
        }
        
        // 更新SVG的viewBox以适应更大的图谱尺寸
        if (this.svg) {
            this.svg.setAttribute('viewBox', `0 0 ${graphWidth} ${graphHeight}`);
        }
        
        return nodes;
    }

    // 初始渲染图谱 - 自动加载大型知识图谱示例
    renderInitialGraph() {
        // 确保updateStats方法存在
        if (!this.updateStats) {
            this.updateStats = function() {
                console.log('updateStats方法在renderInitialGraph中被创建');
            };
        }
        
        try {
            // 直接创建并加载大型示例数据，而不是等待用户点击按钮
            const graphExample = new LargeKnowledgeGraphExample();
            const graphData = graphExample.generateExampleData();
            
            // 设置节点和关系数据
            this.nodes = graphData.nodes;
            this.links = graphData.links;
            
            // 计算布局，然后渲染图谱
            this.calculateLayout(graphData.nodes, graphData.links);
            this.renderGraph(graphData.nodes, graphData.links);
            
            // 隐藏加载提示
            this.hideLoadingIndicator();
            
            console.log('大型知识图谱自动加载成功！');
        } catch (error) {
            console.error('自动加载大型示例失败，回退到基本图谱:', error);
            // 如果加载失败，回退到基本图谱创建
            this.createNodes();
            this.createLinks();
            this.calculateLayout(this.nodes, this.links);
            this.renderGraph(this.nodes, this.links);
            
            // 隐藏加载提示
            this.hideLoadingIndicator();
        }
    }

    // 创建100+节点
    createNodes() {
        // 设置图谱尺寸
        const graphWidth = 1300;
        const graphHeight = 1750;
        const minDistance = 100; // 节点间最小距离
        const nodeRadius = 40; // 节点半径估计值
        
        // 用于存储已分配的节点位置，避免重叠
        const occupiedPositions = [];
        
        // 随机生成节点位置，但确保节点间有足够距离
        const generateNodePosition = (type) => {
            let attempts = 0;
            const maxAttempts = 50;
            
            while (attempts < maxAttempts) {
                attempts++;
                
                // 根据节点类型分配一个基础区域，但允许一定的随机性
                let baseX, baseY, rangeX, rangeY;
                
                switch (type) {
                    case 'node-energy':
                        // 左上区域
                        baseX = graphWidth * 0.2;
                        baseY = graphHeight * 0.2;
                        rangeX = graphWidth * 0.3;
                        rangeY = graphHeight * 0.3;
                        break;
                    case 'node-emission':
                        // 右上区域
                        baseX = graphWidth * 0.6;
                        baseY = graphHeight * 0.2;
                        rangeX = graphWidth * 0.3;
                        rangeY = graphHeight * 0.3;
                        break;
                    case 'node-process':
                        // 左下区域
                        baseX = graphWidth * 0.2;
                        baseY = graphHeight * 0.6;
                        rangeX = graphWidth * 0.3;
                        rangeY = graphHeight * 0.3;
                        break;
                    case 'node-factor':
                        // 右下区域
                        baseX = graphWidth * 0.6;
                        baseY = graphHeight * 0.6;
                        rangeX = graphWidth * 0.3;
                        rangeY = graphHeight * 0.3;
                        break;
                    default:
                        // 其他类型在整个区域随机分布
                        baseX = graphWidth * 0.5;
                        baseY = graphHeight * 0.5;
                        rangeX = graphWidth * 0.4;
                        rangeY = graphHeight * 0.4;
                }
                
                // 生成随机位置
                const x = Math.max(nodeRadius, 
                                  Math.min(graphWidth - nodeRadius, 
                                          baseX + (Math.random() - 0.5) * rangeX));
                const y = Math.max(nodeRadius, 
                                  Math.min(graphHeight - nodeRadius, 
                                          baseY + (Math.random() - 0.5) * rangeY));
                
                // 检查是否与已存在节点距离过近
                let tooClose = false;
                for (const pos of occupiedPositions) {
                    const distance = Math.sqrt(Math.pow(x - pos.x, 2) + Math.pow(y - pos.y, 2));
                    if (distance < minDistance) {
                        tooClose = true;
                        break;
                    }
                }
                
                if (!tooClose) {
                    occupiedPositions.push({ x, y });
                    return { x, y };
                }
            }
            
            // 如果尝试次数过多，返回一个默认位置
            return {
                x: nodeRadius + Math.random() * (graphWidth - 2 * nodeRadius),
                y: nodeRadius + Math.random() * (graphHeight - 2 * nodeRadius)
            };
        };
        
        // 能源类型节点
        const energyTypes = [
            { id: 'coal', type: 'node-energy', label: '煤炭', ...generateNodePosition('node-energy') },
            { id: 'natural_gas', type: 'node-energy', label: '天然气', ...generateNodePosition('node-energy') },
            { id: 'petroleum', type: 'node-energy', label: '石油', ...generateNodePosition('node-energy') },
            { id: 'nuclear', type: 'node-energy', label: '核能', ...generateNodePosition('node-energy') },
            { id: 'hydro', type: 'node-energy', label: '水电', ...generateNodePosition('node-energy') },
            { id: 'wind', type: 'node-energy', label: '风电', ...generateNodePosition('node-energy') },
            { id: 'solar', type: 'node-energy', label: '太阳能', ...generateNodePosition('node-energy') },
            { id: 'biomass', type: 'node-energy', label: '生物质能', ...generateNodePosition('node-energy') },
            { id: 'geothermal', type: 'node-energy', label: '地热能', ...generateNodePosition('node-energy') },
            { id: 'tidal', type: 'node-energy', label: '潮汐能', ...generateNodePosition('node-energy') },
            { id: 'hydrogen', type: 'node-energy', label: '氢能', ...generateNodePosition('node-energy') },
            { id: 'wave', type: 'node-energy', label: '波浪能', ...generateNodePosition('node-energy') }
        ];

        // 排放物质节点
        const emissions = [
            { id: 'co2', type: 'node-emission', label: 'CO2', ...generateNodePosition('node-emission') },
            { id: 'so2', type: 'node-emission', label: 'SO2', ...generateNodePosition('node-emission') },
            { id: 'nox', type: 'node-emission', label: 'NOx', ...generateNodePosition('node-emission') },
            { id: 'pm25', type: 'node-emission', label: 'PM2.5', ...generateNodePosition('node-emission') },
            { id: 'pm10', type: 'node-emission', label: 'PM10', ...generateNodePosition('node-emission') },
            { id: 'ch4', type: 'node-emission', label: 'CH4', ...generateNodePosition('node-emission') },
            { id: 'n2o', type: 'node-emission', label: 'N2O', ...generateNodePosition('node-emission') },
            { id: 'voc', type: 'node-emission', label: 'VOC', ...generateNodePosition('node-emission') },
            { id: 'mercury', type: 'node-emission', label: '汞', ...generateNodePosition('node-emission') },
            { id: 'lead', type: 'node-emission', label: '铅', ...generateNodePosition('node-emission') },
            { id: 'cadmium', type: 'node-emission', label: '镉', ...generateNodePosition('node-emission') },
            { id: 'arsenic', type: 'node-emission', label: '砷', ...generateNodePosition('node-emission') }
        ];

        // 处理流程节点
        const processes = [
            { id: 'combustion', type: 'node-process', label: '燃烧', ...generateNodePosition('node-process') },
            { id: 'generation', type: 'node-process', label: '发电', ...generateNodePosition('node-process') },
            { id: 'transmission', type: 'node-process', label: '输电', ...generateNodePosition('node-process') },
            { id: 'distribution', type: 'node-process', label: '配电', ...generateNodePosition('node-process') },
            { id: 'desulfurization', type: 'node-process', label: '脱硫', ...generateNodePosition('node-process') },
            { id: 'denitration', type: 'node-process', label: '脱硝', ...generateNodePosition('node-process') },
            { id: 'dust_removal', type: 'node-process', label: '除尘', ...generateNodePosition('node-process') },
            { id: 'carbon_capture', type: 'node-process', label: '碳捕获', ...generateNodePosition('node-process') },
            { id: 'carbon_storage', type: 'node-process', label: '碳封存', ...generateNodePosition('node-process') },
            { id: 'energy_conversion', type: 'node-process', label: '能源转换', ...generateNodePosition('node-process') },
            { id: 'heat_transfer', type: 'node-process', label: '传热', ...generateNodePosition('node-process') },
            { id: 'electricity_usage', type: 'node-process', label: '用电', ...generateNodePosition('node-process') }
        ];

        // 计算因子节点
        const factors = [
            { id: 'carbon_factor', type: 'node-factor', label: '碳排放因子', ...generateNodePosition('node-factor') },
            { id: 'emission_intensity', type: 'node-factor', label: '排放强度', ...generateNodePosition('node-factor') },
            { id: 'efficiency', type: 'node-factor', label: '效率', ...generateNodePosition('node-factor') },
            { id: 'heat_value', type: 'node-factor', label: '热值', ...generateNodePosition('node-factor') },
            { id: 'oxidation_rate', type: 'node-factor', label: '氧化率', ...generateNodePosition('node-factor') },
            { id: 'conversion_rate', type: 'node-factor', label: '转化率', ...generateNodePosition('node-factor') },
            { id: 'grid_factor', type: 'node-factor', label: '电网排放因子', ...generateNodePosition('node-factor') },
            { id: 'plant_factor', type: 'node-factor', label: '电厂效率', ...generateNodePosition('node-factor') },
            { id: 'transmission_loss', type: 'node-factor', label: '输电损耗', ...generateNodePosition('node-factor') },
            { id: 'carbon_neutral_rate', type: 'node-factor', label: '碳中和率', ...generateNodePosition('node-factor') },
            { id: 'reduction_ratio', type: 'node-factor', label: '减排比例', ...generateNodePosition('node-factor') },
            { id: 'energy_consumption', type: 'node-factor', label: '能耗', ...generateNodePosition('node-factor') }
        ];

        // 技术节点
        const technologies = [
            { id: 'ccs', type: 'node-technology', label: 'CCS技术', ...generateNodePosition('node-technology') },
            { id: 'smart_grid', type: 'node-technology', label: '智能电网', ...generateNodePosition('node-technology') },
            { id: 'energy_storage', type: 'node-technology', label: '储能技术', ...generateNodePosition('node-technology') },
            { id: 'energy_saving', type: 'node-technology', label: '节能技术', ...generateNodePosition('node-technology') },
            { id: 'flexible_load', type: 'node-technology', label: '柔性负荷', ...generateNodePosition('node-technology') },
            { id: 'demand_response', type: 'node-technology', label: '需求响应', ...generateNodePosition('node-technology') },
            { id: 'digital_twin', type: 'node-technology', label: '数字孪生', ...generateNodePosition('node-technology') },
            { id: 'ai_optimization', type: 'node-technology', label: 'AI优化', ...generateNodePosition('node-technology') },
            { id: 'ultra_supercritical', type: 'node-technology', label: '超超临界', ...generateNodePosition('node-technology') },
            { id: 'cfb', type: 'node-technology', label: '循环流化床', ...generateNodePosition('node-technology') },
            { id: 'igcc', type: 'node-technology', label: 'IGCC', ...generateNodePosition('node-technology') },
            { id: 'flexible_hvd', type: 'node-technology', label: '柔性直流', ...generateNodePosition('node-technology') }
        ];

        // 标准规范节点
        const standards = [
            { id: 'iso14064', type: 'node-standard', label: 'ISO 14064', ...generateNodePosition('node-standard') },
            { id: 'iso14001', type: 'node-standard', label: 'ISO 14001', ...generateNodePosition('node-standard') },
            { id: 'emission_standard', type: 'node-standard', label: '排放标准', ...generateNodePosition('node-standard') },
            { id: 'carbon_neutral', type: 'node-standard', label: '碳中和', ...generateNodePosition('node-standard') },
            { id: 'carbon_peak', type: 'node-standard', label: '碳达峰', ...generateNodePosition('node-standard') },
            { id: 'green_certificate', type: 'node-standard', label: '绿证', ...generateNodePosition('node-standard') },
            { id: 'carbon_quota', type: 'node-standard', label: '碳配额', ...generateNodePosition('node-standard') },
            { id: 'carbon_market', type: 'node-standard', label: '碳市场', ...generateNodePosition('node-standard') },
            { id: 'energy_efficiency_standard', type: 'node-standard', label: '能效标准', ...generateNodePosition('node-standard') },
            { id: 'renewable_quota', type: 'node-standard', label: '可再生能源配额', ...generateNodePosition('node-standard') },
            { id: 'national_policy', type: 'node-standard', label: '国家政策', ...generateNodePosition('node-standard') },
            { id: 'local_regulation', type: 'node-standard', label: '地方法规', ...generateNodePosition('node-standard') }
        ];

        // 企业节点
        const companies = [
            { id: 'cegn', type: 'node-company', label: '国家能源集团', ...generateNodePosition('node-company') },
            { id: 'china_huaneng', type: 'node-company', label: '华能集团', ...generateNodePosition('node-company') },
            { id: 'china_huadian', type: 'node-company', label: '华电集团', ...generateNodePosition('node-company') },
            { id: 'datang', type: 'node-company', label: '大唐集团', ...generateNodePosition('node-company') },
            { id: 'spic', type: 'node-company', label: '国家电投', ...generateNodePosition('node-company') },
            { id: 'sgcc', type: 'node-company', label: '国家电网', ...generateNodePosition('node-company') },
            { id: 'csg', type: 'node-company', label: '南方电网', ...generateNodePosition('node-company') },
            { id: 'three_gorges', type: 'node-company', label: '三峡集团', ...generateNodePosition('node-company') },
            { id: 'china_general_nuclear', type: 'node-company', label: '中广核', ...generateNodePosition('node-company') },
            { id: 'china_nuclear_power', type: 'node-company', label: '中核集团', ...generateNodePosition('node-company') },
            { id: 'china_power_international', type: 'node-company', label: '中电国际', ...generateNodePosition('node-company') },
            { id: 'china_resource_power', type: 'node-company', label: '华润电力', ...generateNodePosition('node-company') }
        ];

        // 地区节点
        const regions = [
            { id: 'north_china', type: 'node-region', label: '华北', ...generateNodePosition('node-region') },
            { id: 'east_china', type: 'node-region', label: '华东', ...generateNodePosition('node-region') },
            { id: 'south_china', type: 'node-region', label: '华南', ...generateNodePosition('node-region') },
            { id: 'central_china', type: 'node-region', label: '华中', ...generateNodePosition('node-region') },
            { id: 'northwest_china', type: 'node-region', label: '西北', ...generateNodePosition('node-region') },
            { id: 'northeast_china', type: 'node-region', label: '东北', ...generateNodePosition('node-region') },
            { id: 'southwest_china', type: 'node-region', label: '西南', ...generateNodePosition('node-region') },
            { id: 'beijing', type: 'node-region', label: '北京', ...generateNodePosition('node-region') },
            { id: 'shanghai', type: 'node-region', label: '上海', ...generateNodePosition('node-region') },
            { id: 'guangdong', type: 'node-region', label: '广东', ...generateNodePosition('node-region') },
            { id: 'jiangsu', type: 'node-region', label: '江苏', ...generateNodePosition('node-region') },
            { id: 'zhejiang', type: 'node-region', label: '浙江', ...generateNodePosition('node-region') }
        ];

        // 设备节点
        const equipment = [
            { id: 'boiler', type: 'node-equipment', label: '锅炉', ...generateNodePosition('node-equipment') },
            { id: 'turbine', type: 'node-equipment', label: '汽轮机', ...generateNodePosition('node-equipment') },
            { id: 'generator', type: 'node-equipment', label: '发电机', ...generateNodePosition('node-equipment') },
            { id: 'transformer', type: 'node-equipment', label: '变压器', ...generateNodePosition('node-equipment') },
            { id: 'scrubber', type: 'node-equipment', label: '脱硫塔', ...generateNodePosition('node-equipment') },
            { id: 'scr', type: 'node-equipment', label: 'SCR装置', ...generateNodePosition('node-equipment') },
            { id: 'esp', type: 'node-equipment', label: '电除尘器', ...generateNodePosition('node-equipment') },
            { id: 'fdg', type: 'node-equipment', label: '烟气脱硫', ...generateNodePosition('node-equipment') },
            { id: 'baghouse', type: 'node-equipment', label: '布袋除尘器', ...generateNodePosition('node-equipment') },
            { id: 'cooling_tower', type: 'node-equipment', label: '冷却塔', ...generateNodePosition('node-equipment') },
            { id: 'pump', type: 'node-equipment', label: '泵', ...generateNodePosition('node-equipment') },
            { id: 'valve', type: 'node-equipment', label: '阀门', ...generateNodePosition('node-equipment') }
        ];

        // 其他概念节点
        const concepts = [
            { id: 'energy_structure', type: 'node-concept', label: '能源结构', ...generateNodePosition('node-concept') },
            { id: 'energy_transition', type: 'node-concept', label: '能源转型', ...generateNodePosition('node-concept') },
            { id: 'power_demand', type: 'node-concept', label: '电力需求', ...generateNodePosition('node-concept') },
            { id: 'peak_load', type: 'node-concept', label: '峰值负荷', ...generateNodePosition('node-concept') },
            { id: 'base_load', type: 'node-concept', label: '基础负荷', ...generateNodePosition('node-concept') },
            { id: 'carbon_trading', type: 'node-concept', label: '碳交易', ...generateNodePosition('node-concept') },
            { id: 'carbon_tax', type: 'node-concept', label: '碳税', ...generateNodePosition('node-concept') },
            { id: 'green_finance', type: 'node-concept', label: '绿色金融', ...generateNodePosition('node-concept') },
            { id: 'esg', type: 'node-concept', label: 'ESG', ...generateNodePosition('node-concept') },
            { id: 'climate_change', type: 'node-concept', label: '气候变化', ...generateNodePosition('node-concept') },
            { id: 'carbon_sink', type: 'node-concept', label: '碳汇', ...generateNodePosition('node-concept') },
            { id: 'life_cycle', type: 'node-concept', label: '生命周期', ...generateNodePosition('node-concept') }
        ];

        // 更多节点 - 扩展到100+节点
        const moreNodes = [
            { id: 'coal_washing', type: 'node-process', label: '洗煤', x: 100, y: 1050 },
            { id: 'gasification', type: 'node-process', label: '气化', x: 200, y: 1050 },
            { id: 'liquefaction', type: 'node-process', label: '液化', x: 300, y: 1050 },
            { id: 'pyrolysis', type: 'node-process', label: '热解', x: 400, y: 1050 },
            { id: 'wastewater_treatment', type: 'node-process', label: '废水处理', x: 500, y: 1050 },
            { id: 'solid_waste_disposal', type: 'node-process', label: '固废处置', x: 600, y: 1050 },
            { id: 'ash_disposal', type: 'node-process', label: '灰渣处置', x: 700, y: 1050 },
            { id: 'coal_transport', type: 'node-process', label: '煤炭运输', x: 800, y: 1050 },
            { id: 'gas_transport', type: 'node-process', label: '天然气运输', x: 900, y: 1050 },
            { id: 'power_market', type: 'node-concept', label: '电力市场', x: 1000, y: 1050 },
            { id: 'spot_market', type: 'node-concept', label: '现货市场', x: 1100, y: 1050 },
            { id: 'long_term_contract', type: 'node-concept', label: '中长期合同', x: 1200, y: 1050 },
            { id: 'electricity_price', type: 'node-factor', label: '电价', x: 100, y: 1150 },
            { id: 'green_power', type: 'node-energy', label: '绿色电力', x: 200, y: 1150 },
            { id: 'clean_coal', type: 'node-energy', label: '清洁煤', x: 300, y: 1150 },
            { id: 'circulating_economy', type: 'node-concept', label: '循环经济', x: 400, y: 1150 },
            { id: 'energy_conservation', type: 'node-concept', label: '节能降耗', x: 500, y: 1150 },
            { id: 'co2_usage', type: 'node-process', label: 'CO2利用', x: 600, y: 1150 },
            { id: 'blue_hydrogen', type: 'node-energy', label: '蓝氢', x: 700, y: 1150 },
            { id: 'green_hydrogen', type: 'node-energy', label: '绿氢', x: 800, y: 1150 },
            { id: 'gray_hydrogen', type: 'node-energy', label: '灰氢', x: 900, y: 1150 },
            { id: 'hydrogen_storage', type: 'node-process', label: '氢气储存', x: 1000, y: 1150 },
            { id: 'hydrogen_transport', type: 'node-process', label: '氢气运输', x: 1100, y: 1150 },
            { id: 'fuel_cell', type: 'node-technology', label: '燃料电池', x: 1200, y: 1150 },
            { id: 'renewable_integration', type: 'node-process', label: '可再生能源并网', x: 100, y: 1250 },
            { id: 'virtual_power_plant', type: 'node-technology', label: '虚拟电厂', x: 200, y: 1250 },
            { id: 'microgrid', type: 'node-concept', label: '微电网', x: 300, y: 1250 },
            { id: 'blockchain', type: 'node-technology', label: '区块链', x: 400, y: 1250 },
            { id: 'iot', type: 'node-technology', label: '物联网', x: 500, y: 1250 },
            { id: 'big_data', type: 'node-technology', label: '大数据', x: 600, y: 1250 },
            { id: 'cloud_computing', type: 'node-technology', label: '云计算', x: 700, y: 1250 },
            { id: 'edge_computing', type: 'node-technology', label: '边缘计算', x: 800, y: 1250 },
            { id: 'cybersecurity', type: 'node-technology', label: '网络安全', x: 900, y: 1250 },
            { id: 'digital_transformation', type: 'node-concept', label: '数字化转型', x: 1000, y: 1250 },
            { id: 'carbon_literacy', type: 'node-concept', label: '碳素养', x: 1100, y: 1250 },
            { id: 'green_building', type: 'node-concept', label: '绿色建筑', x: 1200, y: 1250 },
            { id: 'electrification', type: 'node-concept', label: '电气化', x: 100, y: 1350 },
            { id: 'hydrogen_economy', type: 'node-concept', label: '氢能经济', x: 200, y: 1350 },
            { id: 'carbon_accounting', type: 'node-process', label: '碳核算', x: 300, y: 1350 },
            { id: 'carbon_reporting', type: 'node-process', label: '碳报告', x: 400, y: 1350 },
            { id: 'carbon_audit', type: 'node-process', label: '碳审计', x: 500, y: 1350 },
            { id: 'green_purchasing', type: 'node-concept', label: '绿色采购', x: 600, y: 1350 },
            { id: 'sustainable_development', type: 'node-concept', label: '可持续发展', x: 700, y: 1350 },
            { id: 'circular_carbon_economy', type: 'node-concept', label: '循环碳经济', x: 800, y: 1350 },
            { id: 'low_carbon', type: 'node-concept', label: '低碳', x: 900, y: 1350 },
            { id: 'zero_carbon', type: 'node-concept', label: '零碳', x: 1000, y: 1350 },
            { id: 'negative_emission', type: 'node-concept', label: '负排放', x: 1100, y: 1350 },
            { id: 'climate_action', type: 'node-concept', label: '气候行动', x: 1200, y: 1350 },
            { id: 'climate_finance', type: 'node-concept', label: '气候金融', x: 100, y: 1450 },
            { id: 'green_bond', type: 'node-concept', label: '绿色债券', x: 200, y: 1450 },
            { id: 'sustainability_bond', type: 'node-concept', label: '可持续债券', x: 300, y: 1450 },
            { id: 'green_investment', type: 'node-concept', label: '绿色投资', x: 400, y: 1450 },
            { id: 'climate_risk', type: 'node-concept', label: '气候风险', x: 500, y: 1450 },
            { id: 'transition_risk', type: 'node-concept', label: '转型风险', x: 600, y: 1450 },
            { id: 'physical_risk', type: 'node-concept', label: '物理风险', x: 700, y: 1450 },
            { id: 'climate_governance', type: 'node-concept', label: '气候治理', x: 800, y: 1450 },
            { id: 'carbon_disclosure', type: 'node-process', label: '碳披露', x: 900, y: 1450 },
            { id: 'sustainability_reporting', type: 'node-process', label: '可持续发展报告', x: 1000, y: 1450 },
            { id: 'green_technology', type: 'node-technology', label: '绿色技术', x: 1100, y: 1450 },
            { id: 'clean_technology', type: 'node-technology', label: '清洁技术', x: 1200, y: 1450 },
            { id: 'renewable_technology', type: 'node-technology', label: '可再生能源技术', x: 100, y: 1550 },
            { id: 'carbon_removal', type: 'node-process', label: '碳移除', x: 200, y: 1550 },
            { id: 'direct_air_capture', type: 'node-technology', label: '直接空气捕获', x: 300, y: 1550 },
            { id: 'enhanced_weathering', type: 'node-technology', label: '增强风化', x: 400, y: 1550 },
            { id: 'ocean_alkalinity', type: 'node-technology', label: '海洋碱化', x: 500, y: 1550 },
            { id: 'bioenergy_ccs', type: 'node-technology', label: 'BECCS', x: 600, y: 1550 },
            { id: 'afforestation', type: 'node-process', label: '植树造林', x: 700, y: 1550 },
            { id: 'reforestation', type: 'node-process', label: '退耕还林', x: 800, y: 1550 },
            { id: 'forest_management', type: 'node-process', label: '森林管理', x: 900, y: 1550 },
            { id: 'soil_carbon', type: 'node-concept', label: '土壤碳', x: 1000, y: 1550 },
            { id: 'blue_carbon', type: 'node-concept', label: '蓝碳', x: 1100, y: 1550 },
            { id: 'carbon_credits', type: 'node-concept', label: '碳信用', x: 1200, y: 1550 },
            { id: 'voluntary_market', type: 'node-concept', label: '自愿市场', x: 100, y: 1650 },
            { id: 'compliance_market', type: 'node-concept', label: '合规市场', x: 200, y: 1650 },
            { id: 'baseline', type: 'node-concept', label: '基准线', x: 300, y: 1650 },
            { id: 'additionality', type: 'node-concept', label: '额外性', x: 400, y: 1650 },
            { id: 'leakage', type: 'node-concept', label: '泄漏', x: 500, y: 1650 },
            { id: 'permanence', type: 'node-concept', label: '永久性', x: 600, y: 1650 },
            { id: 'measurement', type: 'node-process', label: '测量', x: 700, y: 1650 },
            { id: 'monitoring', type: 'node-process', label: '监测', x: 800, y: 1650 },
            { id: 'verification', type: 'node-process', label: '验证', x: 900, y: 1650 },
            { id: 'validation', type: 'node-process', label: '审定', x: 1000, y: 1650 },
            { id: 'certification', type: 'node-process', label: '认证', x: 1100, y: 1650 },
            { id: 'registry', type: 'node-process', label: '注册', x: 1200, y: 1650 }
        ];

        // 合并所有节点 (能源类型12 + 排放物质12 + 处理流程12 + 计算因子12 + 技术12 + 标准12 + 企业12 + 地区12 + 设备12 + 概念12 + 更多节点88) = 192个节点
        this.nodes = [...energyTypes, ...emissions, ...processes, ...factors, ...technologies, ...standards, ...companies, ...regions, ...equipment, ...concepts, ...moreNodes];
    }

    // 创建关系数据
    createLinks() {
        this.links = [];

        // 能源与流程关系
        const energyProcessLinks = [
            { source: 'coal', target: 'combustion', relation: '用于' },
            { source: 'natural_gas', target: 'combustion', relation: '用于' },
            { source: 'petroleum', target: 'combustion', relation: '用于' },
            { source: 'combustion', target: 'generation', relation: '产生' },
            { source: 'nuclear', target: 'generation', relation: '用于' },
            { source: 'hydro', target: 'generation', relation: '用于' },
            { source: 'wind', target: 'generation', relation: '用于' },
            { source: 'solar', target: 'generation', relation: '用于' },
            { source: 'biomass', target: 'generation', relation: '用于' },
            { source: 'geothermal', target: 'generation', relation: '用于' },
            { source: 'tidal', target: 'generation', relation: '用于' },
            { source: 'hydrogen', target: 'generation', relation: '用于' },
            { source: 'wave', target: 'generation', relation: '用于' },
            { source: 'green_power', target: 'generation', relation: '产生' },
            { source: 'clean_coal', target: 'combustion', relation: '用于' },
            { source: 'blue_hydrogen', target: 'generation', relation: '用于' },
            { source: 'green_hydrogen', target: 'generation', relation: '用于' },
            { source: 'gray_hydrogen', target: 'generation', relation: '用于' }
        ];

        // 流程与排放关系
        const processEmissionLinks = [
            { source: 'combustion', target: 'co2', relation: '产生' },
            { source: 'combustion', target: 'so2', relation: '产生' },
            { source: 'combustion', target: 'nox', relation: '产生' },
            { source: 'combustion', target: 'pm25', relation: '产生' },
            { source: 'combustion', target: 'pm10', relation: '产生' },
            { source: 'combustion', target: 'ch4', relation: '产生' },
            { source: 'combustion', target: 'n2o', relation: '产生' },
            { source: 'combustion', target: 'mercury', relation: '产生' },
            { source: 'generation', target: 'co2', relation: '关联' },
            { source: 'generation', target: 'so2', relation: '关联' },
            { source: 'generation', target: 'nox', relation: '关联' },
            { source: 'generation', target: 'pm25', relation: '关联' },
            { source: 'desulfurization', target: 'so2', relation: '减少' },
            { source: 'denitration', target: 'nox', relation: '减少' },
            { source: 'dust_removal', target: 'pm25', relation: '减少' },
            { source: 'dust_removal', target: 'pm10', relation: '减少' },
            { source: 'carbon_capture', target: 'co2', relation: '捕获' },
            { source: 'carbon_storage', target: 'co2', relation: '储存' },
            { source: 'co2_usage', target: 'co2', relation: '利用' },
            { source: 'carbon_removal', target: 'co2', relation: '移除' },
            { source: 'direct_air_capture', target: 'co2', relation: '捕获' },
            { source: 'bioenergy_ccs', target: 'co2', relation: '负排放' }
        ];

        // 技术与流程关系
        const technologyProcessLinks = [
            { source: 'ccs', target: 'carbon_capture', relation: '实现' },
            { source: 'ccs', target: 'carbon_storage', relation: '实现' },
            { source: 'smart_grid', target: 'transmission', relation: '优化' },
            { source: 'smart_grid', target: 'distribution', relation: '优化' },
            { source: 'energy_storage', target: 'generation', relation: '支持' },
            { source: 'energy_saving', target: 'energy_consumption', relation: '降低' },
            { source: 'flexible_load', target: 'electricity_usage', relation: '调节' },
            { source: 'demand_response', target: 'power_demand', relation: '管理' },
            { source: 'digital_twin', target: 'energy_conversion', relation: '模拟' },
            { source: 'ai_optimization', target: 'efficiency', relation: '提升' },
            { source: 'ultra_supercritical', target: 'combustion', relation: '高效' },
            { source: 'cfb', target: 'combustion', relation: '清洁' },
            { source: 'igcc', target: 'gasification', relation: '实现' },
            { source: 'flexible_hvd', target: 'transmission', relation: '高效' },
            { source: 'fuel_cell', target: 'generation', relation: '实现' },
            { source: 'virtual_power_plant', target: 'power_market', relation: '参与' },
            { source: 'blockchain', target: 'carbon_trading', relation: '支持' },
            { source: 'iot', target: 'monitoring', relation: '实现' },
            { source: 'big_data', target: 'carbon_accounting', relation: '支持' },
            { source: 'cloud_computing', target: 'digital_transformation', relation: '支持' },
            { source: 'edge_computing', target: 'smart_grid', relation: '支持' },
            { source: 'cybersecurity', target: 'smart_grid', relation: '保障' },
            { source: 'enhanced_weathering', target: 'carbon_removal', relation: '实现' },
            { source: 'ocean_alkalinity', target: 'carbon_removal', relation: '实现' }
        ];

        // 标准与企业关系
        const standardCompanyLinks = [
            { source: 'iso14064', target: 'cegn', relation: '认证' },
            { source: 'iso14064', target: 'china_huaneng', relation: '认证' },
            { source: 'iso14064', target: 'china_huadian', relation: '认证' },
            { source: 'emission_standard', target: 'cegn', relation: '规范' },
            { source: 'emission_standard', target: 'china_huaneng', relation: '规范' },
            { source: 'emission_standard', target: 'china_huadian', relation: '规范' },
            { source: 'carbon_neutral', target: 'cegn', relation: '目标' },
            { source: 'carbon_neutral', target: 'china_huaneng', relation: '目标' },
            { source: 'carbon_peak', target: 'cegn', relation: '目标' },
            { source: 'carbon_peak', target: 'china_huadian', relation: '目标' },
            { source: 'carbon_peak', target: 'sgcc', relation: '目标' },
            { source: 'green_certificate', target: 'sgcc', relation: '交易' },
            { source: 'green_certificate', target: 'csg', relation: '交易' },
            { source: 'carbon_quota', target: 'cegn', relation: '分配' },
            { source: 'carbon_quota', target: 'china_huaneng', relation: '分配' },
            { source: 'carbon_quota', target: 'china_huadian', relation: '分配' },
            { source: 'energy_efficiency_standard', target: 'cegn', relation: '要求' },
            { source: 'energy_efficiency_standard', target: 'china_huaneng', relation: '要求' },
            { source: 'renewable_quota', target: 'sgcc', relation: '要求' },
            { source: 'renewable_quota', target: 'csg', relation: '要求' },
            { source: 'national_policy', target: 'cegn', relation: '指导' },
            { source: 'national_policy', target: 'china_huaneng', relation: '指导' },
            { source: 'national_policy', target: 'sgcc', relation: '指导' },
            { source: 'national_policy', target: 'csg', relation: '指导' }
        ];

        // 地区与企业关系
        const regionCompanyLinks = [
            { source: 'north_china', target: 'cegn', relation: '包含' },
            { source: 'north_china', target: 'sgcc', relation: '包含' },
            { source: 'east_china', target: 'china_huaneng', relation: '包含' },
            { source: 'east_china', target: 'sgcc', relation: '包含' },
            { source: 'south_china', target: 'csg', relation: '包含' },
            { source: 'south_china', target: 'china_huaneng', relation: '包含' },
            { source: 'central_china', target: 'china_huadian', relation: '包含' },
            { source: 'central_china', target: 'sgcc', relation: '包含' },
            { source: 'northwest_china', target: 'cegn', relation: '包含' },
            { source: 'northwest_china', target: 'sgcc', relation: '包含' },
            { source: 'northeast_china', target: 'datang', relation: '包含' },
            { source: 'northeast_china', target: 'sgcc', relation: '包含' },
            { source: 'southwest_china', target: 'three_gorges', relation: '包含' },
            { source: 'southwest_china', target: 'sgcc', relation: '包含' },
            { source: 'beijing', target: 'cegn', relation: '总部' },
            { source: 'beijing', target: 'sgcc', relation: '总部' },
            { source: 'shanghai', target: 'china_huaneng', relation: '总部' },
            { source: 'guangzhou', target: 'csg', relation: '总部' }
        ];

        // 设备与流程关系
        const equipmentProcessLinks = [
            { source: 'boiler', target: 'combustion', relation: '实现' },
            { source: 'turbine', target: 'energy_conversion', relation: '实现' },
            { source: 'generator', target: 'generation', relation: '实现' },
            { source: 'transformer', target: 'transmission', relation: '实现' },
            { source: 'transformer', target: 'distribution', relation: '实现' },
            { source: 'scrubber', target: 'desulfurization', relation: '实现' },
            { source: 'scr', target: 'denitration', relation: '实现' },
            { source: 'esp', target: 'dust_removal', relation: '实现' },
            { source: 'fdg', target: 'desulfurization', relation: '实现' },
            { source: 'baghouse', target: 'dust_removal', relation: '实现' },
            { source: 'cooling_tower', target: 'heat_transfer', relation: '实现' },
            { source: 'pump', target: 'energy_conversion', relation: '辅助' },
            { source: 'valve', target: 'energy_conversion', relation: '控制' }
        ];

        // 概念与其他关系
        const conceptLinks = [
            { source: 'energy_structure', target: 'generation', relation: '影响' },
            { source: 'energy_transition', target: 'energy_structure', relation: '改变' },
            { source: 'power_demand', target: 'generation', relation: '驱动' },
            { source: 'peak_load', target: 'power_demand', relation: '构成' },
            { source: 'base_load', target: 'power_demand', relation: '构成' },
            { source: 'carbon_trading', target: 'carbon_quota', relation: '交易' },
            { source: 'carbon_tax', target: 'co2', relation: '定价' },
            { source: 'green_finance', target: 'green_investment', relation: '支持' },
            { source: 'esg', target: 'sustainability_reporting', relation: '要求' },
            { source: 'climate_change', target: 'carbon_neutral', relation: '应对' },
            { source: 'carbon_sink', target: 'co2', relation: '吸收' },
            { source: 'life_cycle', target: 'carbon_accounting', relation: '评估' },
            { source: 'power_market', target: 'electricity_price', relation: '决定' },
            { source: 'spot_market', target: 'power_market', relation: '构成' },
            { source: 'long_term_contract', target: 'power_market', relation: '构成' },
            { source: 'circulating_economy', target: 'solid_waste_disposal', relation: '指导' },
            { source: 'energy_conservation', target: 'energy_consumption', relation: '降低' },
            { source: 'renewable_integration', target: 'smart_grid', relation: '挑战' },
            { source: 'microgrid', target: 'distribution', relation: '创新' },
            { source: 'digital_transformation', target: 'smart_grid', relation: '驱动' },
            { source: 'carbon_literacy', target: 'carbon_reporting', relation: '提升' },
            { source: 'green_building', target: 'electricity_usage', relation: '优化' },
            { source: 'electrification', target: 'energy_structure', relation: '推动' },
            { source: 'hydrogen_economy', target: 'hydrogen', relation: '发展' },
            { source: 'carbon_accounting', target: 'carbon_reporting', relation: '基础' },
            { source: 'carbon_audit', target: 'carbon_reporting', relation: '验证' },
            { source: 'green_purchasing', target: 'green_power', relation: '促进' },
            { source: 'sustainable_development', target: 'green_building', relation: '包含' },
            { source: 'circular_carbon_economy', target: 'co2_usage', relation: '指导' },
            { source: 'low_carbon', target: 'energy_conservation', relation: '实现' },
            { source: 'zero_carbon', target: 'carbon_neutral', relation: '目标' },
            { source: 'negative_emission', target: 'bioenergy_ccs', relation: '实现' },
            { source: 'climate_action', target: 'carbon_peak', relation: '推进' }
        ];

        // 计算因子关系
        const factorLinks = [
            { source: 'carbon_factor', target: 'carbon_accounting', relation: '使用' },
            { source: 'emission_intensity', target: 'co2', relation: '衡量' },
            { source: 'efficiency', target: 'energy_consumption', relation: '影响' },
            { source: 'heat_value', target: 'carbon_factor', relation: '影响' },
            { source: 'oxidation_rate', target: 'carbon_factor', relation: '影响' },
            { source: 'conversion_rate', target: 'efficiency', relation: '决定' },
            { source: 'grid_factor', target: 'emission_intensity', relation: '计算' },
            { source: 'plant_factor', target: 'efficiency', relation: '衡量' },
            { source: 'transmission_loss', target: 'efficiency', relation: '降低' },
            { source: 'carbon_neutral_rate', target: 'carbon_neutral', relation: '衡量' },
            { source: 'reduction_ratio', target: 'energy_saving', relation: '衡量' },
            { source: 'energy_consumption', target: 'co2', relation: '产生' },
            { source: 'electricity_price', target: 'power_market', relation: '影响' }
        ];

        // 碳市场相关关系
        const carbonMarketLinks = [
            { source: 'carbon_market', target: 'carbon_trading', relation: '平台' },
            { source: 'carbon_market', target: 'carbon_quota', relation: '交易' },
            { source: 'carbon_market', target: 'carbon_credits', relation: '交易' },
            { source: 'voluntary_market', target: 'carbon_market', relation: '类型' },
            { source: 'compliance_market', target: 'carbon_market', relation: '类型' },
            { source: 'baseline', target: 'carbon_credits', relation: '计算' },
            { source: 'additionality', target: 'carbon_credits', relation: '要求' },
            { source: 'leakage', target: 'carbon_credits', relation: '避免' },
            { source: 'permanence', target: 'carbon_credits', relation: '要求' },
            { source: 'measurement', target: 'carbon_accounting', relation: '步骤' },
            { source: 'monitoring', target: 'carbon_accounting', relation: '步骤' },
            { source: 'verification', target: 'carbon_accounting', relation: '步骤' },
            { source: 'validation', target: 'carbon_credits', relation: '步骤' },
            { source: 'certification', target: 'carbon_credits', relation: '步骤' },
            { source: 'registry', target: 'carbon_credits', relation: '管理' }
        ];

        // 气候金融相关关系
        const climateFinanceLinks = [
            { source: 'climate_finance', target: 'green_investment', relation: '包含' },
            { source: 'green_bond', target: 'climate_finance', relation: '工具' },
            { source: 'sustainability_bond', target: 'climate_finance', relation: '工具' },
            { source: 'climate_risk', target: 'climate_governance', relation: '管理' },
            { source: 'transition_risk', target: 'climate_risk', relation: '类型' },
            { source: 'physical_risk', target: 'climate_risk', relation: '类型' },
            { source: 'climate_governance', target: 'esg', relation: '包含' },
            { source: 'carbon_disclosure', target: 'sustainability_reporting', relation: '包含' }
        ];

        // 碳移除相关关系
        const carbonRemovalLinks = [
            { source: 'carbon_removal', target: 'negative_emission', relation: '实现' },
            { source: 'direct_air_capture', target: 'carbon_removal', relation: '技术' },
            { source: 'enhanced_weathering', target: 'carbon_removal', relation: '技术' },
            { source: 'ocean_alkalinity', target: 'carbon_removal', relation: '技术' },
            { source: 'bioenergy_ccs', target: 'carbon_removal', relation: '技术' },
            { source: 'afforestation', target: 'carbon_sink', relation: '增强' },
            { source: 'reforestation', target: 'carbon_sink', relation: '增强' },
            { source: 'forest_management', target: 'carbon_sink', relation: '优化' },
            { source: 'soil_carbon', target: 'carbon_sink', relation: '类型' },
            { source: 'blue_carbon', target: 'carbon_sink', relation: '类型' }
        ];

        // 合并所有关系 (能源-流程18 + 流程-排放22 + 技术-流程24 + 标准-企业24 + 地区-企业18 + 设备-流程13 + 概念29 + 计算因子13 + 碳市场15 + 气候金融8 + 碳移除10) = 204个关系
        this.links = [...energyProcessLinks, ...processEmissionLinks, ...technologyProcessLinks, ...standardCompanyLinks, ...regionCompanyLinks, ...equipmentProcessLinks, ...conceptLinks, ...factorLinks, ...carbonMarketLinks, ...climateFinanceLinks, ...carbonRemovalLinks];
    }

    // 渲染图谱
    renderGraph(nodes, links) {
        if (!this.svg) return;
        
        // 清空现有内容（保留defs元素）
        const defs = this.svg.querySelector('defs');
        while (this.svg.firstChild) {
            if (this.svg.firstChild !== defs) {
                this.svg.removeChild(this.svg.firstChild);
            } else {
                break;
            }
        }
        
        // 确保defs存在
        if (!defs) {
            const newDefs = document.createElementNS('http://www.w3.org/2000/svg', 'defs');
            const marker = document.createElementNS('http://www.w3.org/2000/svg', 'marker');
            marker.setAttribute('id', 'arrowhead');
            marker.setAttribute('markerWidth', '10');
            marker.setAttribute('markerHeight', '7');
            marker.setAttribute('refX', '9');
            marker.setAttribute('refY', '3.5');
            marker.setAttribute('orient', 'auto');
            marker.setAttribute('markerUnits', 'strokeWidth');
            
            const polygon = document.createElementNS('http://www.w3.org/2000/svg', 'polygon');
            polygon.setAttribute('points', '0 0, 10 3.5, 0 7');
            polygon.setAttribute('fill', '#666');
            
            marker.appendChild(polygon);
            newDefs.appendChild(marker);
            this.svg.appendChild(newDefs);
        }
        
        // 添加背景矩形以增强拖拽体验
        const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
        rect.setAttribute('width', '100%');
        rect.setAttribute('height', '100%');
        rect.setAttribute('fill', 'transparent');
        this.svg.appendChild(rect);
        
        // 调整SVG尺寸以容纳所有节点
        this.svg.setAttribute('width', '1300');
        this.svg.setAttribute('height', '1750');
        
        // 重置缩放状态
        this.zoomLevel = 1;
        this.panX = 0;
        this.panY = 0;
        this.applyTransform();
        
        // 为节点添加点击事件
        setTimeout(() => {
            this.setupNodeClickEvents();
        }, 10);
        
        // 绘制连接线
        links.forEach(link => {
            const sourceNode = nodes.find(n => n.id === link.source);
            const targetNode = nodes.find(n => n.id === link.target);
            
            if (sourceNode && targetNode) {
                // 创建连接线
                const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
                line.setAttribute('x1', sourceNode.x);
                line.setAttribute('y1', sourceNode.y);
                line.setAttribute('x2', targetNode.x);
                line.setAttribute('y2', targetNode.y);
                line.setAttribute('stroke', '#999');
                line.setAttribute('stroke-width', '1');
                line.setAttribute('opacity', '0.6');
                line.setAttribute('class', 'kg-link');
                line.setAttribute('data-source', link.source);
                line.setAttribute('data-target', link.target);
                line.setAttribute('data-relation', link.relation || '关联');
                line.setAttribute('cursor', 'pointer');
                
                // 添加鼠标悬停和选中状态支持
                line.setAttribute('style', 'transition: all 0.3s ease;');
                
                // 添加选中状态样式
                line.classList.add('kg-link');
                
                this.svg.appendChild(line);
                
                // 创建关系文本
                const text = document.createElementNS('http://www.w3.org/2000/svg', 'text');
                text.setAttribute('x', (sourceNode.x + targetNode.x) / 2);
                text.setAttribute('y', (sourceNode.y + targetNode.y) / 2 - 5);
                text.setAttribute('text-anchor', 'middle');
                text.setAttribute('font-size', '8');
                text.setAttribute('fill', '#666');
                text.setAttribute('opacity', '0.8');
                text.textContent = link.relation;
                this.svg.appendChild(text);
            }
        });
        
        // 绘制节点
        nodes.forEach(node => {
            // 创建节点组
            const nodeGroup = document.createElementNS('http://www.w3.org/2000/svg', 'g');
            // 为节点组设置主要类和数据属性，确保点击事件正确处理
            nodeGroup.setAttribute('class', 'kg-node kg-node-group');
            nodeGroup.setAttribute('data-id', node.id);
            nodeGroup.setAttribute('data-type', node.type);
            nodeGroup.setAttribute('cursor', 'pointer');
            // 移除过渡效果以避免节点抽搐
            nodeGroup.setAttribute('style', '');
            
            // 避免拖拽冲突
            nodeGroup.addEventListener('mousedown', function(e) {
                e.stopPropagation();
            });
            
            // 创建节点圆圈
                const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
                circle.setAttribute('cx', node.x);
                circle.setAttribute('cy', node.y);
                circle.setAttribute('r', '24'); // 大幅增大节点半径，提高可见性
            
            // 根据节点类型设置颜色
            let fillColor = '#3498db';
            switch (node.type) {
                case 'node-energy': fillColor = '#e74c3c'; break;
                case 'node-emission': fillColor = '#f39c12'; break;
                case 'node-process': fillColor = '#2ecc71'; break;
                case 'node-factor': fillColor = '#9b59b6'; break;
                case 'node-technology': fillColor = '#1abc9c'; break;
                case 'node-standard': fillColor = '#34495e'; break;
                case 'node-company': fillColor = '#3498db'; break;
                case 'node-region': fillColor = '#e67e22'; break;
                case 'node-equipment': fillColor = '#16a085'; break;
                case 'node-concept': fillColor = '#8e44ad'; break;
            }
            
            circle.setAttribute('fill', fillColor);
            circle.setAttribute('stroke', '#2c3e50');
            circle.setAttribute('stroke-width', '1');
            // 节点圆圈保持次要类，主要功能由节点组处理
            circle.setAttribute('class', 'kg-node-circle');
            
            // 添加到组
            nodeGroup.appendChild(circle);
            this.svg.appendChild(nodeGroup);
            
            // 创建节点标签
            const text = document.createElementNS('http://www.w3.org/2000/svg', 'text');
            text.setAttribute('x', node.x);
            text.setAttribute('y', node.y + 6);
            text.setAttribute('text-anchor', 'middle');
            text.setAttribute('font-size', '12'); // 更大字体提高可读性
            text.setAttribute('fill', '#ffffff'); // 白色文字
            text.setAttribute('font-weight', 'bold');
            text.setAttribute('stroke', '#333333'); // 添加深色描边增强对比度
            text.setAttribute('stroke-width', '0.75');
            text.textContent = node.label;
            // 将标签添加到节点组中，而不是直接添加到SVG
            // 这样整个节点（圆圈+标签）作为一个整体处理，避免点击冲突
            nodeGroup.appendChild(text);
        });
    }
}

// 页面加载完成后初始化
window.addEventListener('DOMContentLoaded', function() {
    // 检查是否存在SVG容器
    if (document.querySelector('.knowledge-svg')) {
        const knowledgeGraph = new KnowledgeGraph();
        window.knowledgeGraph = knowledgeGraph;
        
        // 更新统计信息
        const nodeCountElement = document.getElementById('nodeCount');
        const linkCountElement = document.getElementById('linkCount');
        if (nodeCountElement && linkCountElement) {
            nodeCountElement.textContent = knowledgeGraph.nodes.length;
            linkCountElement.textContent = knowledgeGraph.links.length;
        }
    }
});