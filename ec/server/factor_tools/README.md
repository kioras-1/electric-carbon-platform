# 专利二离线工具

工具及原数据准备、BERT准备、正式训练、权重冻结和报告代码均随A2保存，不依赖原独立目录。网页服务不会调用这里，不会自动训练或下载。

在system_A2目录使用本地.venv解释器：

```powershell
.venv\Scripts\python.exe -B -X utf8 ec/server/factor_tools/run.py check-model
.venv\Scripts\python.exe -B -X utf8 ec/server/factor_tools/run.py check-samples
```

以上仅检查现有模型/样本，不修改线上数据。source目录保留原工具完整实现，不能直接在活动资源目录上重新执行写入脚本。未来需要开展数据扩展或重训时，先用prepare-workspace --destination指定新的空目录，导出A2自身代码、全部模型和数据及约定。导出目录中的config/data/contracts布局与原离线工具一致，之后可独立研究，无需读取旧独立工程。

当前已冻结factor-demo-v1和factor-model-v1。原工具会拒绝覆盖冻结版本；扩展训练需按新的明确开发任务建立新数据/训练版本，不通过删除冻结标记强行覆盖。BERT准备工具可能访问官方仓库，普通启动和推理不会访问外网。本次迁移只校验模型与样本，未重新训练、下载或导出额外研究工作区。
