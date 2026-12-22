# 数据契约 v1.0

本契约供独立工程与最终 A2 模块共同使用。第二阶段已实现结构校验和仿真数据生成；字段示例仍不是完整数据集。全部数据为仿真，不对应真实电厂。

## 单位与标识

- 时段使用带 `+08:00` 偏移的 ISO 8601 时间，首版每段 1 小时，开始包含、结束不包含。
- 发电量、需求和能力统一 kWh；排放 kgCO2e；功率若来自 kW/MW，先乘时长换算，不直接混用。
- 实体 ID 为稳定字符串，不使用显示名充当 ID。全部关系必须引用已存在实体。
- 每个数据集含 `contract_version,dataset_id,version,source_type,generator_version,seed`；source_type 首版固定 `simulation`。
- 每个场景含 `scenario_id,region_id,time_start,time_end,demand_kwh`，通过区域查厂、通过厂查机组。

## 实体、关系及属性

| 集合 | 必需字段 | 说明 |
|---|---|---|
| regions | id,name | 区域 |
| plants | id,name,region_id | 发电厂，可拥有多种能源机组 |
| units | id,name,plant_id,energy_type,emission | energy_type 为 thermal/hydro/wind/solar |
| scenarios | scenario_id,region_id,time_start,time_end,demand_kwh | 一个场景代表一个独立调度时段 |
| unit_periods | scenario_id,unit_id,min_energy_kwh,max_energy_kwh | 可选 baseline_energy_kwh；缺失不能当成 0 |
| plant_periods | scenario_id,plant_id,min_energy_kwh,max_energy_kwh | 电厂总能力 |
| relations | source_id,type,target_id | CONTAINS_PLANT、HAS_UNIT、USES_ENERGY；与外键关系一致 |

能源实体为 thermal/hydro/wind/solar，图谱可视化从统一存储导出节点和关系，模型从相同存储查询属性。禁止前端再维护独立机组参数。时段数值作为关联记录，避免把每个数字都画成节点。

## 排放参数

- 火电：`emission={model:thermal_nonlinear,alpha,beta,gamma,delta,epsilon,boundary,parameter_source}`。
- 公式：E(p)=alpha*p²+beta*p+gamma+delta*exp(epsilon*p)。
- 系数单位分别为 kgCO2e/kWh²、kgCO2e/kWh、kgCO2e、kgCO2e、1/kWh。
- 其他能源：`emission={model:linear,factor_kg_per_kwh,boundary,parameter_source}`，E(p)=factor*p。
- boundary 首版统一 `simulation_comparable`，只用于同口径仿真比较，不宣称真实生命周期或实际直接排放。parameter_source 标注仿真设定及生成版本。
- 首版不引入启停变量；火电公式常数项的适用假设要写入数据说明，不能把 p=0 自动解释为真实停机。

## 校验与模型输入规则

数值有限，不允许 NaN/Infinity；需求及能力非负；下限不大于上限；记录不重复；区域、机组、电厂、时段引用完整；夜间光伏能力按仿真规则为零。

可行性需结合单机、电厂及总需求检查，不能仅比较机组最大值总和；不可行场景可以保留作测试，不能误入可行训练集。

固定 12 台机组及顺序、3 座厂。每个时段独立求解；完整上下限下约束数量 m=2n+2r+1=31。GAT 使用变量—约束二部图；LSTM 输入目标＋约束序列，不是历史负荷序列。完整非线性参数单独保留，不能仅用系数求和代替。

训练/验证/测试按场景组或时间划分并冻结 split_id；缩放参数只由训练集确定。图边由原始非零系数建立；输出回到物理单位独立评价。模型记录 unit_order、constraint_signature 和数据编码版本。

## 结果契约

run 保存：run_id、owner_id（集成后）、dataset_id/version、scenario_id、完整 input_snapshot、overrides、model_id/version、状态、时间和错误。

每种方案记录 `plan_source`（baseline/reference/model_raw/model_repaired）、按 unit_id 的 energy_kwh、逐机组及总排放、逐条约束残差（≤0 满足）、容差、最大违反量、可行标志、耗时。基准与模型使用相同快照。参考求解保存求解状态及证明信息，不默认宣称全局最优。

运行记录不可因图谱后来修改而变化；raw 和 repaired 方案分开存储，界面及导出明确 simulation。
