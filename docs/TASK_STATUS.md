# T-007 Netmetrics 任务状态清单 (TASK_STATUS.md)

- **分支**: `r20/census-t007-netmetrics`
- **提交基线**: `9c6884f0f1c923ffa84c197da8913b9856125939`
- **当前状态**: 已完成实测与验证，所有 17 项单元与集成测试全量 PASS。

---

## 任务执行状态与判据验证

| Scope 项 | 内容描述 | 状态 | 核心实现与判据依据 |
|---|---|---|---|
| **Scope 1** | Schema 兼容诊断与可注入采集器适配器 | **DONE** | 实现 `t007_netmetrics_collector_adapter.py`；成功对 T018 实际原件（`fillsim.jsonl`）诊断并证实 216/218 行丢失 root gasUsed；严格提取 root gasUsed，拒绝累加子调用，拒绝 receiptgas 命名，无 gasPrice 时保持 UNKNOWN，规范 18600 研究端口白名单。 |
| **Scope 2** | 每组指标聚合器 (Reducer) | **DONE** | 实现 `t007_netmetrics_reducer.py`；qb+1 与 qb+2 互斥独立核算；尝试 gas 成本累计包含 ArbSkipped；去重键 `(sameplan, route, persistenceepisode)` 及保守上下界；跨币无 price 标 UNKNOWN；额外 L1 费用未知时仅标 `execution_only_net`，`total_net` 标 UNKNOWN；样本不足标 DEGENERATE。 |
| **Scope 3** | 基线与扩展差值观察性报告器与 CLI | **DONE** | 实现 `t007_netmetrics_observability.py` 与 `t007_netmetrics_cli.py`；单列补集路由净增与共用路由；有效时长 >= 3600s 判据（不足则返回 INSUFFICIENT_DURATION）；缺 preplan 终态时整体标 UNKNOWN；所有结论句由判据变量动态组装；负增量诚实呈现；缺输入明确返回 NOT_RUN。 |
| **Scope 4** | 完备测试套件与真实 CLI 执行 | **DONE** | 17 项测试全量覆盖：root gas vs cumulative 混淆防护、负 gas 拒绝、无价格跨币不混加、缺 fee None、去重上下界、互斥情景独立、3599s 拒绝通过、增量数值翻转验证等。使用 `-p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all` 执行，无 TemporaryDirectory 或 delete。17/17 PASS。 |
| **Scope 5** | 交付物生成与归档 | **DONE** | 产物包含 `integration.md`、`TASK_STATUS.md`，并在 `B/ops/t2/census/T007_shadow_expansion/netmetrics/` 归档 `delivery.json` 与 `report.md`。工作区 clean，准备 STOP。 |
