第二阶段已建立独立的 knowledge.sqlite3，以及 datasets/factor-demo-v1-v1.json 冻结版本。实体、关系、能力、发电、燃料参数、交换、外部因子、情景和来源分别规范化保存，使用实体 ID 和数据集/版本关联。

这是工程自己的 SQLite 文件，不是 VS Code 插件内部数据库。支持 SQLite 的查看工具可直接打开；查看时建议只读。各业务表禁止直接 UPDATE/DELETE，修改需建立新版本，不能覆盖 v1。

所有记录是仿真数据。504 条火电发电记录采用 fuel 模式，对应 504 条燃料参数；SQL 中其 co2_kg 为空并不表示漏数据，排放要到第六阶段由公式计算。1512 条非火电记录采用 record 模式，当前仿真运行 CO2 为零；没有混入原图谱生命周期/CO2e 参数。

运行只读取本目录，不连接 A2 或专利一。4.2模型资源及训练结果另见下文。详细字段和查询方法见 ../docs/stage-2-data-guide.md。

第三阶段已增加 training/query-samples-v1：queries.jsonl（1710 行）、candidates.jsonl（294 行）、labels.jsonl（630 行）、split-manifest.json、manifest.json。表达、图谱特征和离线监督分开保存，详见 ../docs/stage-3-sample-guide.md。它们来自上面的冻结图谱版本，不修改 knowledge.sqlite3。数据构建代码、契约和文件均有 SHA-256；同版本拒绝差异覆盖。此处描述第三阶段冻结版本，模型资源另见下文。

4.2资源：models/bert-base-chinese 保存官方预训练资源，models/bert-source.json 记录仓库、固定revision、许可证与SHA-256；bert-cache 只缓存冻结BERT表示，不含标签或检索答案；training-runs/factor-model-v1 保存实际训练日志、检查点、恢复记录与冻结清单。训练进程中断时保留已有记录，不覆盖冻结版本。正式运行需要BERT、训练检查点、缓存和知识图谱共同存在；不会在服务启动时自动训练。详见 ../docs/stage-4.2-model-card.md。

第五阶段仅只读获取知识图谱快照、审计规范化时序表及数值列、检查对应小时覆盖和单位、汇总变量，不修改本目录任何冻结业务/模型数据。成功预览包含原始记录引用、来源、覆盖状态和变量桶；漏选或缺失直接报错，不用能力上限替代发电、不插值。例子保存在 ../docs/stage-5-example.json，取数说明见 ../docs/stage-5-attribute-guide.md。燃料CO2和最终因子尚未计算，任务持久化留到后续阶段。

第六阶段在上述只读快照上新增同步公式计算，活动公式库为 ../contracts/formulas-v2.json。燃料CO2、来源直接因子、逐笔调入CO2及最终直接/平均因子均按公式树和DAG执行，例子在 ../docs/stage-6-example.json；未写入本目录，不创建持久任务。正式模型、图谱和训练样本保持不变，说明见 ../docs/stage-6-formula-guide.md。

第七阶段新增 jobs.sqlite3，保存后台状态、历史、冻结输入、阶段快照及事件；与只读知识图谱分库。首次启动有数据的独立服务时初始化任务库，绝不重新生成图谱或自动训练。使用和安全备份方式见 ../docs/stage-7-job-guide.md。
