# 9/29 重算（c5836be 离线工具，裁决 #13 第 1 条）

**结论：有效样本 356/770（46.2%）；门槛 2 只算有效样本时 FAIL（2.85x）；gate NO-GO。**

| | S2 | S2b | 合计 |
|---|---|---|---|
| 有效样本（level 0） | 5/21（23.8%） | 351/749（46.9%） | **356/770（46.2%）** |
| 排除 hook + 尺寸顶格 | 5/21 | 329/727（45.3%） | 334/748 |
| FEED_STALLED_LAG（raw lag ≤ −2，判无效） | 0 | 22 | 22 |

对抗审查估计为 340/787。差异主要在分母：这次去掉了下面说的污染文件，订单数是 770，不是 787。

**gate_check（S2+S2b，只用 §4 有效样本判定）：NO-GO**
- 门槛 1 FAIL。
- **门槛 2 FAIL**：排除 HOOK+SAT 口径下 WIN 事件 108，净利 $14.75，gas $5.18，**2.85x**（阈值 3x）。参考：不排除 SAT 时（VALID ONLY / EX-HOOK-RISK）为 **4.13x**（净利 $21.65，gas $5.24）；旧口径（全部 level0 订单）为 7.42x。→ 有效样本里的利润有相当一部分来自 SIZE_GRID_SATURATED 单。
- 门槛 3 PASS（有效样本口径：12ms 时 109，60ms 时 107）。

## ⚠️ 离线工具 bug（执行端发现，未改代码）
`tools/shadow/sensitivity.py::discover_run_files`（daily_report 与 gate_check 也用它）会把会话目录里**所有未被排除的 `*.jsonl` 都当成订单文件**，但排除列表里没有：
- `stats_snapshots.jsonl`（#70 新增）。9/29 S2b 有 15 行，9/28 S1 有 16 行，被当成 tax_model=UNKNOWN、fee UNVERIFIED 的"订单"。**所以 9/28、9/29 原报告的分母被多算了**：890 实际是 874，764 实际是 749；fee UNVERIFIED 的 15/16 也都来自这里。
- `arbplan_verify.jsonl`（`tools/live/verify_arbplan_calldata.py` 默认写到 `<session-dir>/`）。执行端 9/29 收尾时在 S2b 目录跑过它，第一次重算时 S2b 分母变成 1513。

本次重算的做法：在 U26D 的 `~/r14_artifacts/r18/rerun_c5836be_20260929/clean/<S2|S2b>/` 下，只硬链接 runner 的原始输出（shadow_orders、live_reconcile、block_arrivals、ru_meter、feed_offset_check、dropped_signals、run_summary、nohup.log），然后在这里跑工具。**建议**：在排除列表里补上这两个文件，或者只匹配 `shadow_orders*.jsonl`；并让 verify_arbplan 默认写到会话目录之外。在修好之前，执行端对 S3 一律采用"干净目录"的做法，verify_arbplan 也改写到会话目录之外。
