"""Generate model card and conventional loss plot from frozen actual run/evaluation artifacts."""
import json
from pathlib import Path
from factor.config import ROOT

def main():
    run=ROOT/'data/training-runs/factor-model-v1';artifact=json.loads((run/'manifest.json').read_text(encoding='utf-8'))
    evaluation=json.loads((ROOT/'docs/stage-4.2-evaluation.json').read_text(encoding='utf-8'))
    verification=json.loads((ROOT/'docs/stage-4.2-verification.json').read_text(encoding='utf-8'))
    history=[json.loads(line) for line in (run/'epochs.jsonl').read_text(encoding='utf-8').splitlines() if line]
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(1,2,figsize=(12,4),dpi=150)
    epochs=[r['epoch'] for r in history]
    axes[0].plot(epochs,[r['train_kl'] for r in history],label='Train KL');axes[0].plot(epochs,[r['validation_kl'] for r in history],label='Validation KL')
    axes[0].set_yscale('log');axes[0].set_xlabel('Epoch');axes[0].set_ylabel('KL divergence');axes[0].legend()
    axes[1].plot(epochs,[r['validation']['exact_set_accuracy'] for r in history],label='Validation exact sets')
    axes[1].set_xlabel('Epoch');axes[1].set_ylabel('Exact-set accuracy');axes[1].set_ylim(0,1.03);axes[1].legend()
    for ax in axes:
        ax.axvline(artifact['selection']['epoch'],color='#21637e',ls=':',label='Selected checkpoint')
        if artifact.get('recovery'):ax.axvline(artifact['recovery']['previous_completed_epoch']+.5,color='#be9342',ls='--')
        ax.grid(alpha=.2)
    fig.tight_layout();fig.savefig(ROOT/'docs/stage-4.2-training-curves.png');plt.close(fig)
    table='\n'.join(f'| {name} | {r["samples"]} | {r["exact_set_accuracy"]:.2%} | {r["micro_f1"]:.4f} | {r["kl"]:.6f} |' for name,r in evaluation['partitions'].items())
    selected=artifact['selection'];cases=verification['required_cases']
    source=json.loads((ROOT/'data/models/bert-source.json').read_text(encoding='utf-8'))
    text=f'''# factor-model-v1 模型说明卡

当前版本：第四阶段4.2，已进行真实参数更新。验收日期：2026-12-11。验收结果：{"通过既定功能标准" if verification["passed"] else "未全部通过"}，不代表所有测试查询完全准确。

## 数据和模型

业务数据来自冻结仿真知识图谱 factor-demo-v1 v1；1,440条训练表达、180条验证表达、90条测试表达，保持第三阶段划分。图谱、样本和训练契约均没有覆盖。

正式编码器为 [google-bert/bert-base-chinese]({source["url"]})，固定revision `{source["revision"]}`，12层、768维、21,128词表，Apache-2.0；权重411,553,788字节，已校验上游SHA-256。编码器始终冻结，不是4.1的临时小BERT。

主干为共享投影128 → 查询条件GAT（1层2头）→ 双向注意力 → 匹配FNN64 → 单层LSTM64 → 最大池化 → 评分FNN → softmax。可训练参数 {artifact["trainable_parameters"]:,}，冻结参数 {artifact["frozen_parameters"]:,}。

## 实际训练

累计完成 {artifact["epochs_completed"]} 轮，完整轮次日志记录 {artifact["optimizer_steps_executed"]:,} 次参数更新。按验证集选中的检查点为第 {selected["epoch"]} 轮，对应全局日志步骤 {selected["optimizer_steps"]:,}；两者不同是因为保留最佳验证权重，而非最后一轮权重。中断时未完成轮次的更新丢弃、不计入该数字。AdamW、初始学习率0.001、批大小8、梯度裁剪1、dropout0.1，主损失为KL。

原100轮为训练上限。为遵循先完成可运行框架的范围，在验证集连续10轮集合完全匹配、最佳验证检查点至少10轮未改善后，按 training-completion-v1.json 提前收束。训练集100%不是本阶段完成条件；该决定在最终测试前作出并记录，没有改写原训练日志或原契约。

训练中所有损失和梯度范数有限；各可训练模块参数实际发生变化。BERT参数前后摘要相同：`{artifact["frozen_encoder_after_sha256"]}`。

上次进程在第34轮中断。本次从原验证集最佳权重恢复并追加日志；因原程序未持久化优化器状态，AdamW明确重新初始化，并非逐步无缝续训。原检查点与原日志保留。训练集诊断后、测试集评估前，阈值校准采用同等验证集集合准确率/F1下的较低候选阈值；变更记录见 training-recovery-v1.json 和 recovery-lock.json。未修改数据划分或主干架构。

## 冻结结果与指标

| 分区 | 表达数 | 实体集合完全匹配率 | micro F1 | KL |
|---|---:|---:|---:|---:|
{table}

固定功能查询通过 {sum(c["passed"] for c in cases)}/{len(cases)}，包括无调入、外部调入、直接因子排除调入、多来源、城市内部交换去重、电厂等。训练检查点和阈值在最终测试前固定；测试指标没有用于模型选择。

测试集90条中78条实体集合完全匹配，12条存在漏选，合计12个漏选实体、0个多选实体。训练集诊断也发现部分城市调入查询漏选外部来源。这是当前模型的真实限制，不能用离线标签或图谱规则补上后冒称模型预测。后续完整流水线必须实施取数覆盖检查，检索不完整时明确失败。

这些结果是固定小图、模板表达和仿真场景下的功能验收，不代表真实电网、跨图或未见实体上的准确率。本阶段不开展过拟合、消融和大规模调参研究。输入文件和A2代码未作改写；对保护快照检查得到687文件一致，另有A2原调度运行库在本次恢复前已经发生的一项差异，已单独记录且未恢复/覆盖。

## 推理如何选择实体

只使用查询、候选路径/邻域的BERT表示、实体类型和跳数，神经网络产生候选分数；选取 `probability >= {selected["alpha"]} × 最大候选概率` 的实体。阈值只依据验证集固定，不按正确答案数量取top-k，也不通过地域/能源规则修改神经命中。

已在禁止读取 labels.jsonl、禁止调用离线 annotate 的独立进程中执行真实检索。缓存只含冻结BERT的token表示，不含标签、检索答案或因子数值；缓存绑定编码器资源和输入token摘要，正式文件有SHA-256。

## 文件与接口

- 官方BERT资源：`data/models/bert-base-chinese/`；出处和文件摘要：`data/models/bert-source.json`。
- 选定权重：`data/training-runs/factor-model-v1/{artifact["checkpoint"]}`。
- 模型版本清单：同目录 `manifest.json`；训练日志：`epochs.jsonl`；恢复说明：`recovery-lock.json`。
- 冻结BERT特征缓存：`data/bert-cache/{artifact["cache"]["file"]}`。
- `POST /api/carbon-factor/retrieval/preview`：查询条件 → 全部23候选神经分数与选中实体；不返回监督标签，不计算因子。
- 页面中“运行固定查询的真实模型检索”可演示。首次点击需要加载正式权重；启动系统不会自动训练或生成业务数据。

检查点SHA-256：`{artifact["checkpoint_sha256"]}`。冻结样本清单SHA-256：`{artifact["manifest_sha256"]}`。后续迁移必须一并携带BERT、训练权重、缓存、冻结知识图谱、契约与源码；本次未迁入A2。

## 后续边界

模型只完成“找出计算所需实体”，没有产出碳排放因子。第五阶段继续实现时序取数与覆盖检查，第六阶段实现公式计算。模型召回不足时应明确报错，不能用规则偷偷补齐后宣称神经检索正确。
'''
    (ROOT/'docs/stage-4.2-model-card.md').write_text(text,encoding='utf-8')
    print('Model card and training curves saved.')

if __name__=='__main__':main()
