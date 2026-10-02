# Daily / session report: /home/ubuntu/r18_split/20261002/part1

- shutdown_reason: signal:SIGTERM
- tax_cache_missing_or_empty: False
- **最小净利阈值 (min_net_profit_usd)**: $0.03（来源: run_summary）。阈值 $0.03 为事先登记（run_summary.json 记录的会话运行阈值）。
- 阈值过滤: 仅 est_net >= $0.03 的订单计入"计划执行"；601 单 -> 601 单（排除 0 单）。G2-STRICT / 有效样本定义不变。

## Headline: valid samples (per dispatch §4 -- NOT raw order count)

- **Valid samples (level 0, healthy RU budget -- the GO/NO-GO number): 264 / 601 (ratio 43.93%)**
- **Valid samples (level 0, EXCLUDING hook risk/unknown): 264 / 601 (ratio 43.93%)**
- **Valid samples (level 0, EXCLUDING hook risk and grid saturation): 260 / 595 (ratio 43.70%)**
- HOOK_RISK orders (touching V4 hooks!=0): 0 (level 0 valid: 0)
- HOOK_UNKNOWN orders (touching V4 unknown hooks): 0 (level 0 valid: 0)
- SIZE_GRID_SATURATED orders (chosen size = grid max 10,000 USDG): 6 (level 0 valid: 4, sum profit $4830.3875)
- SIZE_UNKNOWN orders (conversion impossible): 0 (level 0 valid: 0)
- Valid samples (degraded, ru_degrade_level_at_detection > 0 -- kept SEPARATE, never pooled above): 0 / 0 (ratio 0.00%)
- Valid samples (all, pooled -- total visibility only): 264 / 601 (ratio 43.93%)
- Valid samples (warmup -- market refs unknown at detection, EXCLUDED from every ratio above): 0 / 0 (ratio 0.00%)
- raw-lag -1 orders (log arrived before newHeads; treated as lag 0, still eligible): 27 (run_summary lag_clamped_negative measurements: 8315)
- FEED_STALLED_LAG orders (raw lag <= -2, feed stalled; EXCLUDED from valid samples): 2 (run_summary lag_feed_stalled measurements: 441)
- tax_status != KNOWN: 336
- fee_status != VERIFIED (UNVERIFIED bucket): 0
- orders with no matching closing-verdict record: 0
- STILL_OPEN due to a logs-feed DATA_GAP (excluded from valid samples): 0

## Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms)

- **判定结果**: PASS
- **全部簇利润/成本比**: 34.3490x (阈值 >= 3.0x: PASS)
- **去Top5后利润/成本比**: 25.5102x (阈值 >= 3.0x: PASS) [去Top5时分子和分母同时剔除这 5 个簇]
- **WIN 触发簇数量**: 90 / 全部簇 171 (阈值 >= 30: PASS)
- **中位数检查**: WIN 簇净利中位数 $0.1772 vs 2x成本中位数 $0.0821 (PASS)

## Caveats

- tax_model breakdown: {'CONSERVATIVE_BOTH_LEGS': 601}
- CONSERVATIVE_BOTH_LEGS sums BOTH pool legs' measured transfer-tax deficit_bps against tok_base against the trade's own USD notional -- an intentional OVER-count (only ever makes net profit look worse, never better), not a wei-exact simulation. See tools/shadow/pipeline.py's _finalize_quote_result for the full explanation.

## Signals

- signals_detected: 1301274
- signals_skipped_unpriced: 0
- signals_skipped_fee_unresolved: 0
- signals_skipped_excess_threshold_degraded (RU-degradation ladder): 0
- signals_dropped_stale: 544165 (dropped_signals.jsonl count: 896447)
- signals_warmup (market refs unknown at detection -- excluded from valid samples): 784

## Closing verdicts

- per-order counts: {'WIN': 282, 'LOSE': 86, 'TIE': 32, 'STILL_OPEN': 201}
- STILL_OPEN by reason_code: {'NO_CLOSE_WITHIN_HORIZON': 201}

## quote_fail_reasons

{
  "ETH_CALL_FAILED:HTTP_503": 1,
  "ETH_CALL_FAILED:JSONRPC_-32000": 448,
  "MISSING_ETH_PRICE": 7,
  "QUOTER_REVERT_OR_ZERO_SIZE": 31226
}

## RU usage

- cumulative_ru_estimate: 423837
- degradation activation counts: {}
- % session time by degradation level: {'0': 100.0}

## Feed offset check (C6/M4)

{
  "alignment_rate": 1.0,
  "matched": 400570,
  "mismatched": 0,
  "total_checked": 400570
}

## Submit-latency sensitivity -- VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup: the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 154 | 60 | 28 | 22 | 152 | 60 | 27 |
| 30.0 | 151 | 62 | 29 | 22 | 149 | 62 | 28 |
| 60.0 | 146 | 64 | 32 | 22 | 144 | 64 | 31 |
| 100.0 | 140 | 72 | 30 | 22 | 138 | 71 | 30 |
| 250.0 | 130 | 106 | 6 | 22 | 128 | 105 | 6 |

## Submit-latency sensitivity -- ALL level-0 orders (includes tax UNKNOWN / fee UNVERIFIED / negative-lag orders: REFERENCE ONLY, NOT a decision basis)

**12ms->60ms WIN-direction stable (all level-0 orders, reference):** True

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 282 | 86 | 32 | 201 | 277 | 85 | 31 |
| 30.0 | 278 | 88 | 34 | 201 | 273 | 87 | 33 |
| 60.0 | 272 | 91 | 37 | 201 | 267 | 90 | 36 |
| 100.0 | 265 | 100 | 35 | 201 | 260 | 98 | 35 |
| 250.0 | 250 | 139 | 11 | 201 | 245 | 137 | 11 |

### Degraded (ru_degrade_level_at_detection > 0 -- kept separate, never pooled above)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 30.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 60.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 100.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 250.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## 报价调度器 (quote_scheduler, R20-QSCHED)

- 本报告订单的 quote_scheduler: {'priority': 601}（run_summary: priority；缺字段的历史订单按 fifo 计）
- **口径说明：** priority 模式下同键（pool_cheap, pool_expensive, 触发块）信号只保留 excess_bps 最大的一个去报价，订单的 excess 分布因此系统性高于 fifo；两种模式的 WIN 率与利润不能直接比较或合并，本工具从不跨模式合并统计。
- 每个订单的 coalesced_count = 该订单的任务合并了多少个同键信号（fifo 恒为 0）。

## 本地预筛 (local_prescreen, R20-LPON)

- 本报告订单的 local_prescreen: {'audit': 601}（run_summary: audit；缺字段的历史订单按 off 计）
- **口径说明：** on 模式改变了被送去 eth_call 报价的信号总体，on 与其它模式（off, audit）的数据不能直接比较或合并；audit 不改变送 eth_call 的信号，off 与 audit 视为同一信号总体 (R20-LPON-FIX，可合并判定)。本工具从不把 on 与其它模式合并统计。

## 触发簇口径 (R20-QSCHED, 仅参考 -- 不参与任何门槛判定)

本报告有两种统计口径并列：**订单口径**（每个 ShadowOrder 算一次，上文所有表格与门槛判定沿用它）与 **触发簇口径**（同 target_block + 同一触发池 + 同方向 的订单合并为一个簇；同一笔触发日志会对每个对手池各派生一个订单，实为同一个机会）。下表只新增参考，不改变任何既有数字。

| 口径 | level0 订单/簇 | 有效样本(§4) 订单/簇 |
|---|---|---|
| 订单口径 | 601 | 264 |
| 触发簇口径 | 388 | 174 |

- level0 每簇平均订单数: 1.549
- quote_queue_wait_ms (订单自身出队-入队, 有值订单 601): p50=81.85958862304688, p90=212.31794357299805
- 调度器计数: signals_coalesced=363264, queue_evicted_low_priority=9126, signals_dropped_queue_full=14476, signals_dropped_stale=544165
- 合并信号总数 (订单 coalesced_count 之和): 325，涉及订单 220
- 被自己丢弃的大信号 (gap_bps >= --dropped-big-signal-bps) 按原因: {'coalesced': 13581, 'queue_full': 513, 'stale': 12985}；抽样写入 dropped_big_signals.jsonl 行数: 7991
  - 口径：stats 按**信号**计数（每个达标丢弃算一次）；文件按 (pair, 触发块) 去重、每组只写第一条，所以行数 <= 计数。
  - coalesced 另列：同键胜者（excess 更大者）替它报价，**不算信息丢失**；真正的丢失看 stale / queue_full。

| submit_latency_ms | WIN (order) | WIN (cluster) | LOSE (order) | LOSE (cluster) | TIE (order) | TIE (cluster) | trigger_clusters (valid) |
|---|---|---|---|---|---|---|---|
| 12.0 | 154 | 108 | 60 | 29 | 28 | 17 | 174 |
| 30.0 | 151 | 106 | 62 | 31 | 29 | 17 | 174 |
| 60.0 | 146 | 103 | 64 | 32 | 32 | 19 | 174 |
| 100.0 | 140 | 99 | 72 | 37 | 30 | 18 | 174 |
| 250.0 | 130 | 91 | 106 | 59 | 6 | 4 | 174 |

## 丢弃选择偏差

- **最大绝对份额偏差 (orders vs signals): 23.12 pp**

| 类别 (bucket) | 信号 (signals) | 信号份额 | 过期丢弃 (stale) | 过期丢弃份额 | 队列满丢弃 (queue_full) | 队列满丢弃份额 | 订单 (orders) | 订单份额 | 偏差 (pp) |
|---|---|---|---|---|---|---|---|---|---|
| v2/v2 | 751 | 0.06% | 107 | 0.02% | 1 | 0.01% | 0 | 0.00% | 0.06 |
| v2/v3 | 158044 | 12.15% | 35783 | 6.58% | 64 | 0.44% | 101 | 16.81% | 4.66 |
| v2/v4 | 28190 | 2.17% | 9158 | 1.68% | 50 | 0.35% | 152 | 25.29% | 23.12 |
| v3/v3 | 462148 | 35.52% | 209289 | 38.46% | 6552 | 45.26% | 145 | 24.13% | 11.39 |
| v3/v4 | 578253 | 44.44% | 251666 | 46.25% | 6512 | 44.98% | 168 | 27.95% | 16.48 |
| v4/v4 | 73888 | 5.68% | 38162 | 7.01% | 1297 | 8.96% | 35 | 5.82% | 0.15 |

### 按小时丢弃统计

| UTC 小时 | 过期丢弃 (stale) | 队列满丢弃 (queue_full) |
|---|---|---|
| 2026-10-02T13 | 155270 | 3031 |
| 2026-10-02T14 | 257211 | 8180 |
| 2026-10-02T15 | 131684 | 3265 |
