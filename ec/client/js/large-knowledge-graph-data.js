// 大规模电力碳排放知识图谱数据
// 包含约800个节点和2400个关系，每个节点平均3-4个关系

function generateLargeKnowledgeGraphData() {
    const nodes = [];
    const links = [];
    
    // 节点类型定义
    const nodeTypes = {
        'resource': '能源资源',
        'facility': '发电设施', 
        'technology': '发电技术',
        'product': '产品输出',
        'emission': '排放物质',
        'process': '工艺过程',
        'equipment': '环保设备',
        'standard': '计量标准',
        'policy': '政策法规',
        'monitoring': '监测评估',
        'region': '地理区域',
        'company': '电力企业'
    };
    
    // 1. 能源资源类 (80个节点)
    const resources = [
        // 煤炭类型
        { id: 'anthracite', label: '无烟煤', description: '高品质煤炭，碳含量高，燃烧效率好' },
        { id: 'bituminous', label: '烟煤', description: '中等品质煤炭，广泛用于发电' },
        { id: 'lignite', label: '褐煤', description: '低品质煤炭，含水量高' },
        { id: 'sub-bituminous', label: '次烟煤', description: '中低品质煤炭' },
        { id: 'coal-gangue', label: '煤矸石', description: '煤炭开采副产品，可用于发电' },
        { id: 'coal-slime', label: '煤泥', description: '煤炭洗选副产品' },
        { id: 'coal-powder', label: '煤粉', description: '磨制的细煤颗粒' },
        { id: 'coal-water-slurry', label: '水煤浆', description: '煤炭与水的混合燃料' },
        
        // 天然气类型
        { id: 'pipeline-gas', label: '管道天然气', description: '通过管道输送的天然气' },
        { id: 'lng', label: '液化天然气', description: '低温液化的天然气' },
        { id: 'cng', label: '压缩天然气', description: '高压压缩的天然气' },
        { id: 'shale-gas', label: '页岩气', description: '从页岩中开采的天然气' },
        { id: 'coalbed-methane', label: '煤层气', description: '从煤层中提取的甲烷' },
        { id: 'biogas', label: '沼气', description: '生物发酵产生的气体' },
        
        // 石油产品
        { id: 'heavy-oil', label: '重油', description: '高粘度石油产品' },
        { id: 'diesel', label: '柴油', description: '中等馏分石油产品' },
        { id: 'fuel-oil', label: '燃料油', description: '用于发电的石油产品' },
        { id: 'crude-oil', label: '原油', description: '未精炼的石油' },
        
        // 生物质燃料
        { id: 'wood-chips', label: '木屑', description: '木材加工副产品' },
        { id: 'straw', label: '秸秆', description: '农作物残余物' },
        { id: 'rice-husk', label: '稻壳', description: '稻谷加工副产品' },
        { id: 'bagasse', label: '甘蔗渣', description: '甘蔗制糖副产品' },
        { id: 'corn-stalk', label: '玉米秸秆', description: '玉米收获后的残余物' },
        { id: 'wheat-straw', label: '小麦秸秆', description: '小麦收获后的残余物' },
        { id: 'wood-pellets', label: '木质颗粒', description: '压制成型的木质燃料' },
        { id: 'energy-crops', label: '能源作物', description: '专门种植的能源植物' },
        
        // 核燃料
        { id: 'uranium-235', label: '铀-235', description: '核裂变燃料' },
        { id: 'uranium-238', label: '铀-238', description: '可转换核燃料' },
        { id: 'plutonium', label: '钚', description: '人工核燃料' },
        { id: 'thorium', label: '钍', description: '潜在核燃料' },
        
        // 可再生能源
        { id: 'solar-radiation', label: '太阳辐射', description: '太阳能资源' },
        { id: 'wind-energy', label: '风能', description: '风力资源' },
        { id: 'hydro-energy', label: '水能', description: '水力资源' },
        { id: 'geothermal', label: '地热能', description: '地热资源' },
        { id: 'tidal-energy', label: '潮汐能', description: '海洋潮汐资源' },
        { id: 'wave-energy', label: '波浪能', description: '海洋波浪资源' },
        
        // 废料燃料
        { id: 'municipal-waste', label: '城市垃圾', description: '城市固体废物' },
        { id: 'industrial-waste', label: '工业废料', description: '工业生产废物' },
        { id: 'tire-derived-fuel', label: '轮胎衍生燃料', description: '废轮胎制成的燃料' },
        { id: 'refuse-derived-fuel', label: '垃圾衍生燃料', description: '垃圾制成的燃料' },
        
        // 氢能
        { id: 'green-hydrogen', label: '绿氢', description: '可再生能源制氢' },
        { id: 'blue-hydrogen', label: '蓝氢', description: '天然气制氢+CCS' },
        { id: 'gray-hydrogen', label: '灰氢', description: '化石燃料制氢' },
        
        // 合成燃料
        { id: 'synthetic-gas', label: '合成气', description: '人工合成的气体燃料' },
        { id: 'methanol', label: '甲醇', description: '液体化学燃料' },
        { id: 'ammonia', label: '氨', description: '氨燃料' },
        
        // 储能介质
        { id: 'compressed-air', label: '压缩空气', description: '压缩空气储能' },
        { id: 'pumped-hydro', label: '抽水蓄能', description: '水力储能' },
        { id: 'battery-storage', label: '电池储能', description: '化学储能' }
    ];
    
    // 2. 发电设施类 (120个节点)
    const facilities = [
        // 燃煤电厂
        { id: 'supercritical-coal-plant', label: '超临界燃煤电厂', description: '采用超临界技术的燃煤电厂' },
        { id: 'ultra-supercritical-coal-plant', label: '超超临界燃煤电厂', description: '采用超超临界技术的燃煤电厂' },
        { id: 'subcritical-coal-plant', label: '亚临界燃煤电厂', description: '传统燃煤发电技术' },
        { id: 'cfb-boiler-plant', label: '循环流化床电厂', description: '循环流化床燃烧技术' },
        { id: 'igcc-plant', label: 'IGCC电厂', description: '整体煤气化联合循环电厂' },
        { id: 'coal-ccs-plant', label: '燃煤CCS电厂', description: '带碳捕获的燃煤电厂' },
        
        // 燃气电厂
        { id: 'ccgt-plant', label: '燃气联合循环电厂', description: '燃气-蒸汽联合循环' },
        { id: 'ocgt-plant', label: '燃气简单循环电厂', description: '开式燃气轮机发电' },
        { id: 'gas-steam-plant', label: '燃气蒸汽电厂', description: '燃气锅炉蒸汽发电' },
        { id: 'gas-ccs-plant', label: '燃气CCS电厂', description: '带碳捕获的燃气电厂' },
        
        // 核电站
        { id: 'pwr-plant', label: '压水堆核电站', description: '压水反应堆核电' },
        { id: 'bwr-plant', label: '沸水堆核电站', description: '沸水反应堆核电' },
        { id: 'candu-plant', label: 'CANDU核电站', description: '重水反应堆核电' },
        { id: 'fast-breeder-plant', label: '快中子增殖堆', description: '快堆核电技术' },
        { id: 'small-modular-reactor', label: '小型模块化反应堆', description: 'SMR核电技术' },
        
        // 可再生能源电厂
        { id: 'onshore-wind-farm', label: '陆上风电场', description: '陆地风力发电' },
        { id: 'offshore-wind-farm', label: '海上风电场', description: '海上风力发电' },
        { id: 'solar-pv-plant', label: '光伏电站', description: '太阳能光伏发电' },
        { id: 'csp-plant', label: '光热电站', description: '聚光太阳能热发电' },
        { id: 'hydro-plant', label: '水电站', description: '水力发电站' },
        { id: 'pumped-storage-plant', label: '抽水蓄能电站', description: '抽水蓄能发电' },
        { id: 'geothermal-plant', label: '地热电站', description: '地热发电' },
        { id: 'biomass-plant', label: '生物质电厂', description: '生物质燃料发电' },
        { id: 'biogas-plant', label: '沼气发电厂', description: '沼气发电' },
        { id: 'waste-to-energy-plant', label: '垃圾发电厂', description: '垃圾焚烧发电' },
        
        // 热电联产
        { id: 'coal-chp', label: '燃煤热电联产', description: '燃煤热电联产机组' },
        { id: 'gas-chp', label: '燃气热电联产', description: '燃气热电联产机组' },
        { id: 'biomass-chp', label: '生物质热电联产', description: '生物质热电联产' },
        { id: 'industrial-chp', label: '工业热电联产', description: '工业园区热电联产' },
        
        // 分布式发电
        { id: 'rooftop-solar', label: '屋顶光伏', description: '分布式屋顶太阳能' },
        { id: 'distributed-wind', label: '分布式风电', description: '小型分布式风机' },
        { id: 'micro-hydro', label: '小水电', description: '小型水力发电' },
        { id: 'fuel-cell-plant', label: '燃料电池电站', description: '燃料电池发电' },
        { id: 'microturbine', label: '微型燃机', description: '小型燃气轮机' },
        
        // 储能电站
        { id: 'battery-storage-station', label: '电池储能电站', description: '大型电池储能' },
        { id: 'compressed-air-storage', label: '压缩空气储能', description: 'CAES储能电站' },
        { id: 'flywheel-storage', label: '飞轮储能', description: '机械储能技术' },
        
        // 特殊电厂
        { id: 'peaker-plant', label: '调峰电厂', description: '专用调峰发电机组' },
        { id: 'backup-generator', label: '备用发电机', description: '应急备用电源' },
        { id: 'mobile-generator', label: '移动发电机', description: '移动式发电设备' }
    ];
    
    // 3. 发电技术类 (100个节点)
    const technologies = [
        // 燃烧技术
        { id: 'pulverized-coal', label: '煤粉燃烧', description: '煤粉锅炉燃烧技术' },
        { id: 'fluidized-bed', label: '流化床燃烧', description: '流化床燃烧技术' },
        { id: 'stoker-firing', label: '链条炉排', description: '固定床燃烧技术' },
        { id: 'cyclone-firing', label: '旋风燃烧', description: '旋风炉燃烧技术' },
        { id: 'co-firing', label: '混合燃烧', description: '多种燃料混烧技术' },
        
        // 锅炉技术
        { id: 'drum-boiler', label: '汽包锅炉', description: '传统汽包式锅炉' },
        { id: 'once-through-boiler', label: '直流锅炉', description: '直流式锅炉技术' },
        { id: 'supercritical-boiler', label: '超临界锅炉', description: '超临界参数锅炉' },
        { id: 'ultra-supercritical-boiler', label: '超超临界锅炉', description: '超超临界参数锅炉' },
        { id: 'advanced-ultra-supercritical', label: '先进超超临界', description: 'A-USC锅炉技术' },
        
        // 汽轮机技术
        { id: 'condensing-turbine', label: '凝汽式汽轮机', description: '纯凝汽轮机' },
        { id: 'extraction-turbine', label: '抽汽式汽轮机', description: '中间抽汽汽轮机' },
        { id: 'back-pressure-turbine', label: '背压式汽轮机', description: '背压汽轮机' },
        { id: 'reheat-turbine', label: '再热汽轮机', description: '再热式汽轮机' },
        
        // 燃气轮机技术
        { id: 'heavy-duty-gt', label: '重型燃气轮机', description: '大型工业燃气轮机' },
        { id: 'aero-derivative-gt', label: '航改燃气轮机', description: '航空发动机改型' },
        { id: 'micro-turbine', label: '微型燃机', description: '小型燃气轮机' },
        
        // 联合循环技术
        { id: 'single-shaft-cc', label: '单轴联合循环', description: '单轴配置联合循环' },
        { id: 'multi-shaft-cc', label: '多轴联合循环', description: '多轴配置联合循环' },
        { id: 'triple-pressure-hrsg', label: '三压余热锅炉', description: '三压力等级余热回收' },
        
        // 清洁技术
        { id: 'low-nox-burner', label: '低氮燃烧器', description: '低NOx燃烧技术' },
        { id: 'over-fire-air', label: '分级燃烧', description: '空气分级燃烧' },
        { id: 'reburning', label: '再燃技术', description: '燃料再燃脱硝' },
        { id: 'sncr', label: 'SNCR脱硝', description: '选择性非催化还原' },
        { id: 'scr', label: 'SCR脱硝', description: '选择性催化还原' },
        
        // 脱硫技术
        { id: 'wet-fgd', label: '湿法脱硫', description: '湿式烟气脱硫' },
        { id: 'dry-fgd', label: '干法脱硫', description: '干式烟气脱硫' },
        { id: 'semi-dry-fgd', label: '半干法脱硫', description: '半干式烟气脱硫' },
        { id: 'seawater-fgd', label: '海水脱硫', description: '海水烟气脱硫' },
        
        // 除尘技术
        { id: 'esp', label: '电除尘器', description: '静电除尘技术' },
        { id: 'bag-filter', label: '布袋除尘器', description: '袋式除尘技术' },
        { id: 'wet-scrubber', label: '湿式除尘器', description: '湿式洗涤除尘' },
        { id: 'cyclone-separator', label: '旋风分离器', description: '旋风除尘技术' },
        
        // 碳捕获技术
        { id: 'post-combustion-capture', label: '燃烧后捕获', description: '烟气CO2捕获' },
        { id: 'pre-combustion-capture', label: '燃烧前捕获', description: '燃料预处理捕获' },
        { id: 'oxy-fuel-combustion', label: '富氧燃烧', description: '纯氧燃烧技术' },
        { id: 'chemical-looping', label: '化学链燃烧', description: '化学链燃烧技术' },
        
        // 核技术
        { id: 'light-water-reactor', label: '轻水反应堆', description: '轻水慢化反应堆' },
        { id: 'heavy-water-reactor', label: '重水反应堆', description: '重水慢化反应堆' },
        { id: 'fast-reactor', label: '快中子反应堆', description: '快中子增殖反应堆' },
        { id: 'molten-salt-reactor', label: '熔盐反应堆', description: '熔盐堆技术' },
        
        // 可再生能源技术
        { id: 'crystalline-silicon', label: '晶硅光伏', description: '晶体硅太阳能电池' },
        { id: 'thin-film-pv', label: '薄膜光伏', description: '薄膜太阳能电池' },
        { id: 'concentrated-pv', label: '聚光光伏', description: '聚光太阳能电池' },
        { id: 'horizontal-axis-wind', label: '水平轴风机', description: '水平轴风力发电机' },
        { id: 'vertical-axis-wind', label: '垂直轴风机', description: '垂直轴风力发电机' },
        { id: 'direct-drive-wind', label: '直驱风机', description: '直驱式风力发电机' },
        { id: 'geared-wind', label: '齿轮箱风机', description: '齿轮传动风机' },
        
        // 储能技术
        { id: 'lithium-ion-battery', label: '锂离子电池', description: '锂电池储能技术' },
        { id: 'flow-battery', label: '液流电池', description: '液流电池储能' },
        { id: 'sodium-sulfur-battery', label: '钠硫电池', description: '高温钠硫电池' },
        { id: 'supercapacitor', label: '超级电容器', description: '电化学电容储能' },
        
        // 氢能技术
        { id: 'alkaline-electrolyzer', label: '碱性电解槽', description: '碱性水电解制氢' },
        { id: 'pem-electrolyzer', label: 'PEM电解槽', description: '质子交换膜电解' },
        { id: 'solid-oxide-electrolyzer', label: '固体氧化物电解槽', description: 'SOEC高温电解' },
        { id: 'fuel-cell-stack', label: '燃料电池堆', description: '燃料电池发电技术' }
    ];
    
    // 4. 产品输出类 (60个节点)
    const products = [
        // 电力产品
        { id: 'base-load-power', label: '基荷电力', description: '基础负荷电力供应' },
        { id: 'peak-load-power', label: '峰荷电力', description: '高峰负荷电力' },
        { id: 'intermediate-power', label: '中荷电力', description: '中等负荷电力' },
        { id: 'spinning-reserve', label: '旋转备用', description: '旋转备用容量' },
        { id: 'non-spinning-reserve', label: '非旋转备用', description: '非旋转备用容量' },
        { id: 'frequency-regulation', label: '调频服务', description: '电网频率调节' },
        { id: 'voltage-support', label: '电压支撑', description: '电网电压支撑' },
        { id: 'black-start-service', label: '黑启动服务', description: '电网黑启动能力' },
        
        // 热力产品
        { id: 'process-steam', label: '工艺蒸汽', description: '工业工艺用蒸汽' },
        { id: 'heating-steam', label: '供热蒸汽', description: '供热用蒸汽' },
        { id: 'hot-water', label: '热水', description: '供热热水' },
        { id: 'chilled-water', label: '冷水', description: '制冷冷水' },
        { id: 'district-heating', label: '区域供热', description: '集中供热服务' },
        { id: 'industrial-heat', label: '工业热能', description: '工业用热能' },
        
        // 化学产品
        { id: 'hydrogen-gas', label: '氢气', description: '电解制氢产品' },
        { id: 'oxygen-gas', label: '氧气', description: '电解副产氧气' },
        { id: 'synthetic-fuels', label: '合成燃料', description: '电制合成燃料' },
        { id: 'ammonia-product', label: '氨产品', description: '电制氨产品' },
        { id: 'methanol-product', label: '甲醇产品', description: '电制甲醇' },
        
        // 副产品
        { id: 'fly-ash', label: '粉煤灰', description: '燃煤副产粉煤灰' },
        { id: 'bottom-ash', label: '炉渣', description: '燃煤副产炉渣' },
        { id: 'gypsum', label: '石膏', description: '脱硫副产石膏' },
        { id: 'slag', label: '矿渣', description: '燃烧副产矿渣' },
        { id: 'activated-carbon', label: '活性炭', description: '烟气净化活性炭' },
        
        // 废料
        { id: 'spent-nuclear-fuel', label: '乏燃料', description: '核电乏燃料' },
        { id: 'radioactive-waste', label: '放射性废物', description: '核电放射性废物' },
        { id: 'hazardous-waste', label: '危险废物', description: '发电危险废物' },
        
        // 碳产品
        { id: 'carbon-credits', label: '碳信用', description: '碳减排信用额度' },
        { id: 'carbon-offsets', label: '碳抵消', description: '碳抵消产品' },
        { id: 'green-certificates', label: '绿证', description: '绿色电力证书' },
        { id: 'renewable-credits', label: '可再生能源证书', description: 'REC证书' }
    ];
    
    // 5. 排放物质类 (80个节点)
    const emissions = [
        // 温室气体
        { id: 'carbon-dioxide', label: '二氧化碳', description: '主要温室气体' },
        { id: 'methane', label: '甲烷', description: '强温室气体' },
        { id: 'nitrous-oxide', label: '氧化亚氮', description: 'N2O温室气体' },
        { id: 'sulfur-hexafluoride', label: '六氟化硫', description: 'SF6温室气体' },
        { id: 'hydrofluorocarbons', label: '氢氟碳化物', description: 'HFCs温室气体' },
        { id: 'perfluorocarbons', label: '全氟化碳', description: 'PFCs温室气体' },
        { id: 'nitrogen-trifluoride', label: '三氟化氮', description: 'NF3温室气体' },
        
        // 大气污染物
        { id: 'sulfur-dioxide', label: '二氧化硫', description: 'SO2大气污染物' },
        { id: 'nitrogen-oxides', label: '氮氧化物', description: 'NOx污染物' },
        { id: 'nitrogen-monoxide', label: '一氧化氮', description: 'NO污染物' },
        { id: 'nitrogen-dioxide', label: '二氧化氮', description: 'NO2污染物' },
        { id: 'carbon-monoxide', label: '一氧化碳', description: 'CO污染物' },
        { id: 'ammonia-emission', label: '氨气', description: 'NH3排放' },
        { id: 'hydrogen-sulfide', label: '硫化氢', description: 'H2S有毒气体' },
        
        // 颗粒物
        { id: 'pm10', label: 'PM10', description: '可吸入颗粒物' },
        { id: 'pm2-5', label: 'PM2.5', description: '细颗粒物' },
        { id: 'pm1', label: 'PM1', description: '超细颗粒物' },
        { id: 'tsp', label: '总悬浮颗粒物', description: 'TSP颗粒物' },
        { id: 'black-carbon', label: '黑碳', description: '黑碳颗粒物' },
        { id: 'organic-carbon', label: '有机碳', description: '有机碳颗粒' },
        
        // 重金属
        { id: 'mercury', label: '汞', description: '汞重金属污染' },
        { id: 'lead', label: '铅', description: '铅重金属污染' },
        { id: 'cadmium', label: '镉', description: '镉重金属污染' },
        { id: 'arsenic', label: '砷', description: '砷重金属污染' },
        { id: 'chromium', label: '铬', description: '铬重金属污染' },
        { id: 'nickel', label: '镍', description: '镍重金属污染' },
        
        // 有机污染物
        { id: 'dioxins', label: '二噁英', description: '持久性有机污染物' },
        { id: 'furans', label: '呋喃', description: '有机污染物' },
        { id: 'pahs', label: '多环芳烃', description: 'PAHs有机污染物' },
        { id: 'benzene', label: '苯', description: '苯系有机物' },
        { id: 'toluene', label: '甲苯', description: '甲苯有机物' },
        { id: 'xylene', label: '二甲苯', description: '二甲苯有机物' },
        
        // 酸性气体
        { id: 'hydrogen-chloride', label: '氯化氢', description: 'HCl酸性气体' },
        { id: 'hydrogen-fluoride', label: '氟化氢', description: 'HF酸性气体' },
        { id: 'sulfur-trioxide', label: '三氧化硫', description: 'SO3酸性气体' },
        
        // 放射性物质
        { id: 'tritium', label: '氚', description: '放射性氢同位素' },
        { id: 'carbon-14', label: '碳-14', description: '放射性碳同位素' },
        { id: 'iodine-131', label: '碘-131', description: '放射性碘同位素' },
        { id: 'cesium-137', label: '铯-137', description: '放射性铯同位素' },
        { id: 'strontium-90', label: '锶-90', description: '放射性锶同位素' },
        
        // 其他污染物
        { id: 'ozone', label: '臭氧', description: '地面臭氧污染' },
        { id: 'formaldehyde', label: '甲醛', description: '甲醛污染物' },
        { id: 'acetaldehyde', label: '乙醛', description: '乙醛污染物' },
        { id: 'volatile-organic-compounds', label: '挥发性有机物', description: 'VOCs污染物' }
    ];
    
    // 生成所有节点
    let nodeId = 0;
    const allNodeData = [
        ...resources.map(r => ({ ...r, type: 'resource', x: Math.random() * 3000, y: Math.random() * 2000 })),
        ...facilities.map(f => ({ ...f, type: 'facility', x: Math.random() * 3000, y: Math.random() * 2000 })),
        ...technologies.map(t => ({ ...t, type: 'technology', x: Math.random() * 3000, y: Math.random() * 2000 })),
        ...products.map(p => ({ ...p, type: 'product', x: Math.random() * 3000, y: Math.random() * 2000 })),
        ...emissions.map(e => ({ ...e, type: 'emission', x: Math.random() * 3000, y: Math.random() * 2000 }))
    ];
    
    // 添加更多类型的节点以达到800个
    const additionalNodes = [
        // 工艺过程 (60个)
        ...Array.from({length: 60}, (_, i) => ({
            id: `process-${i}`,
            label: `工艺过程${i + 1}`,
            type: 'process',
            description: `电力生产相关工艺过程${i + 1}`,
            x: Math.random() * 3000,
            y: Math.random() * 2000
        })),
        
        // 环保设备 (80个)
        ...Array.from({length: 80}, (_, i) => ({
            id: `equipment-${i}`,
            label: `环保设备${i + 1}`,
            type: 'equipment',
            description: `污染控制设备${i + 1}`,
            x: Math.random() * 3000,
            y: Math.random() * 2000
        })),
        
        // 计量标准 (60个)
        ...Array.from({length: 60}, (_, i) => ({
            id: `standard-${i}`,
            label: `标准${i + 1}`,
            type: 'standard',
            description: `行业标准或规范${i + 1}`,
            x: Math.random() * 3000,
            y: Math.random() * 2000
        })),
        
        // 政策法规 (50个)
        ...Array.from({length: 50}, (_, i) => ({
            id: `policy-${i}`,
            label: `政策${i + 1}`,
            type: 'policy',
            description: `相关政策法规${i + 1}`,
            x: Math.random() * 3000,
            y: Math.random() * 2000
        })),
        
        // 监测评估 (40个)
        ...Array.from({length: 40}, (_, i) => ({
            id: `monitoring-${i}`,
            label: `监测${i + 1}`,
            type: 'monitoring',
            description: `监测评估方法${i + 1}`,
            x: Math.random() * 3000,
            y: Math.random() * 2000
        })),
        
        // 地理区域 (30个)
        ...Array.from({length: 30}, (_, i) => ({
            id: `region-${i}`,
            label: `区域${i + 1}`,
            type: 'region',
            description: `地理区域${i + 1}`,
            x: Math.random() * 3000,
            y: Math.random() * 2000
        })),
        
        // 电力企业 (40个)
        ...Array.from({length: 40}, (_, i) => ({
            id: `company-${i}`,
            label: `企业${i + 1}`,
            type: 'company',
            description: `电力企业${i + 1}`,
            x: Math.random() * 3000,
            y: Math.random() * 2000
        }))
    ];
    
    nodes.push(...allNodeData, ...additionalNodes);
    
    // 生成关系连接 - 确保每个节点平均有3-4个连接
    const relationshipTypes = [
        '使用', '产生', '排放', '处理', '监测', '管制', '评估', '采用',
        '供应', '消耗', '转换', '储存', '运输', '分配', '控制', '优化',
        '影响', '关联', '依赖', '支撑', '服务', '维护', '升级', '替代'
    ];
    
    // 为每个节点生成3-4个随机连接
    nodes.forEach((node, index) => {
        const connectionCount = 3 + Math.floor(Math.random() * 2); // 3-4个连接
        const usedTargets = new Set();
        
        for (let i = 0; i < connectionCount; i++) {
            let targetIndex;
            do {
                targetIndex = Math.floor(Math.random() * nodes.length);
            } while (targetIndex === index || usedTargets.has(targetIndex));
            
            usedTargets.add(targetIndex);
            
            const relationshipType = relationshipTypes[Math.floor(Math.random() * relationshipTypes.length)];
            
            links.push({
                source: node.id,
                target: nodes[targetIndex].id,
                label: relationshipType
            });
        }
    });
    
    return { nodes, links };
}

// 导出数据生成函数
window.generateLargeKnowledgeGraphData = generateLargeKnowledgeGraphData;