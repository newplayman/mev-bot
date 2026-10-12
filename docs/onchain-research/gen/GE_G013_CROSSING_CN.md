# GE 窗口 1 观测分析报告（G-013 ynETHx/msETH 条件越线）

1. **HF轨迹**：首次 accurate_accrued.hf<1 发生于区块 #26173605（UTC 2026-10-12T03:09:59Z，HF=0.9999991679，来源：`observations.jsonl` L105，`state.json` L6），较预测越线点（2026-10-12T01:58:35Z）偏差 +4284 秒；onchain_settled.hf 窗口内恒为 1.0001775150，首次<1 为 UNKNOWN/未发生（无链上结算，来源：`observations.jsonl` L1-149）。
2. **清算情况**：窗口内无清算。证据：borrowShares 恒为 663170241850122040486327946，collateral 恒为 700000000000000000000（全程无骤减，来源：`observations.jsonl` L1-149）；raw_responses 中 eth_getLogs 事件为空，越线后经历 538 个块（#26173605 至 #26174143）仍无清算。
3. **补仓/还款**：窗口内无补仓或还款，非清算变动量为 0（borrowShares 与 collateral 全程零变化，来源：`observations.jsonl` L1-149）。
4. **覆盖情况**：记录 3 处网络中断缺口：[26173078, 26173090]（01:27:44Z）、[26173619, 26173631]（03:16:13Z）、[26174117, 26174128]（04:56:03Z）（来源：`coverage_gaps.jsonl` L1-3）；预测与实际越线点均未落在缺口内，覆盖完好；ledger 请求总数 1545，错误数 24，成功数 1521（来源：`ledger.jsonl` L1-1545）。
5. **第二窗口计划**：Base USDe/USDC（2026-10-22T23:58:43Z）仍在计划内。状态为 PENDING，调度器进程 PID 85109 处于休眠待命状态（来源：`state.json` L5，`schedule.stdout.log` L9-10）。
6. **一句话判定**：【放弃】——此类利息倒计时头寸虽链下计息越线达 538 块，但因链上缺乏外部交互计息且抵押品 DEX 流动性匮乏，全网无 bot 发起清算，我方即使闪电贷介入亦无稳定可达净利，无可抓机会。

### c2-gen 验收（2026-10-12，执行器 agy flash-medium，一轮）
- ACCEPT 有界。父复算一致：首个 accrued HF<1 = observations L105 / 块 26173605 / 03:09:59Z；settled HF 全程 ≥1；borrowShares 与 collateral 149 行恒定；getLogs 595 次全空；ledger 1545 = 200×1521 + 传输失败 24；state eth_window COMPLETED、base_window PENDING。
- 更正：第 6 条"抵押品 DEX 流动性匮乏"无本次数据支撑，删去该理由；判定依据仅为"越线 538 块（约 1.8 h）全网无清算、无补仓"——链上 HF 需有人触发 accrue 才 <1，可清算窗口存在但无人抢，单笔规模/净利 UNKNOWN。判定维持 G-015「低成本待命」而非「放弃」：窗口 2（Base USDe/USDC 10/22 23:58Z）照常观察，看 Base 上是否同样无人清算。
