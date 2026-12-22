# C2统一知识图谱：阶段5与阶段6实现

当前负责来源文件与抽取草稿。integration.py复用宿主JWT及账号状态，repository.py管理唯一SQLite草稿真值、来源摘要及修订，extraction.py复用成员正文/表格规则并执行本地列对MLP。member/保留可定位的成员源码改编，resources/保存原权重及摘要，_deps/是本机缺少的离线依赖；宿主库优先。

所有路径由当前文件和宿主DATA_DIR推导，无运行时staging依赖。不启用Neo4j写入或额外模型端口，不启动远程模型请求，不提供公式抽取、版本发布或专利取数切换。

草稿的ready_for_patents与published保持false。source_blobs不可变，draft_revisions追加记录；原文件损坏即拒绝读取。旧Office转换器和额外模型为可选依赖，缺失时提示或明确回退。

这是第三阶段存储设计的来源/草稿部分，不是完整发布schema；后续迁移需要显式兼容当前authority.sqlite3，不能直接执行第三阶段设计SQL覆盖。

验收与操作说明分别位于integration/reports/融合阶段5_抽取接入及docs/第五阶段_文档知识抽取操作说明.md。

阶段6新增business_inputs.py（原始CSV/XLSX/DOCX单元格）、business_mapping.py（身份、拓扑、单位、时段、去重与冲突）、business_api.py（同一独立页面的数据完善接口）和contract_validation.py（冻结的阶段2契约检查器，仅调整资源路径）。

映射快照存入同一个authority.sqlite3的business_results，只追加、不原位改写，并绑定草稿修订。文档原件、人工说明、内置身份和范围规则的原件均按SHA256保存。旧实体/关系修订会使映射快照过期；重新映射后才能获得当前完整性结论。

内置参考只包含已经核对的版本1身份、拓扑和完整范围，不包含时序数值。选择补充时记录来源，不把调度region-01等同于地理城市。未声明身份、单位、时段或完整范围的数据留在候选区；同值合并，冲突等待有说明的裁决。

本阶段只验证契约与所选用途的数据完整性，runtime_compatible为not_assessed，constraint_feasible为not_evaluated，published和publication_allowed保持false。下一阶段实现发布服务；不能将本阶段data_complete当成模型运行资格。
