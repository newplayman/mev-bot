# Sensitivity report: /home/ubuntu/shadow_runs/20261002_S5

- **最小净利阈值 (min_net_profit_usd)**: $0.03（来源: run_summary）。阈值 $0.03 为事先登记（run_summary.json 记录的会话运行阈值）。
- 阈值过滤: 仅 est_net >= $0.03 的订单计入"计划执行"；1067 单 -> 1067 单（排除 0 单）。G2-STRICT / 有效样本定义不变。

- Orders loaded: 1067
- Closing-verdict records loaded: 1067
- Orders with no matching closing-verdict record (UNMATCHED): 0
- quote_scheduler (orders in this report): {'priority': 1067}
- 口径说明: priority 模式下同键（pool_cheap, pool_expensive, 触发块）信号只保留 excess_bps 最大的一个去报价，订单的 excess 分布因此系统性高于 fifo；两种模式的 WIN 率与利润不能直接比较或合并，本工具从不跨模式合并统计。
- local_prescreen (orders in this report): {'audit': 1067}
- 口径说明: on 模式改变了被送去 eth_call 报价的信号总体，on 与其它模式（off, audit）的数据不能直接比较或合并；audit 不改变送 eth_call 的信号，off 与 audit 视为同一信号总体 (R20-LPON-FIX，可合并判定)。本工具从不把 on 与其它模式合并统计。
- Skipped non-order files: local_audit.jsonl, ru_meter.part1.jsonl, stats_snapshots.jsonl

## Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms, 触发簇全成本口径)

- **判定结果**: PASS
- **全部簇利润/成本比**: 21.4785x (阈值 >= 3.0x: PASS)
- **去Top5后利润/成本比**: 16.5292x (阈值 >= 3.0x: PASS) [去Top5时分子和分母同时剔除这 5 个簇]
- **WIN 触发簇数量**: 169 / 全部簇 332 (阈值 >= 30: PASS)
- **中位数检查**: WIN 簇净利中位数 $0.1525 vs 2x成本中位数 $0.0816 (PASS)

## VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup -- the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 288 | 138 | 43 | 58 | 281 | 135 | 41 | 515 |
| 30.0 | 283 | 145 | 41 | 58 | 276 | 142 | 39 | 515 |
| 60.0 | 276 | 148 | 45 | 58 | 269 | 145 | 43 | 515 |
| 100.0 | 265 | 166 | 38 | 58 | 258 | 161 | 38 | 515 |
| 250.0 | 251 | 209 | 9 | 58 | 245 | 204 | 8 | 515 |

## 触发簇口径 (R20-QSCHED, 仅参考 -- NOT a decision basis)

两种口径并列：订单口径 (per-order，每个 ShadowOrder 算一次，原口径、门槛判定仍用它) 与 触发簇口径 (per-trigger-cluster：同 target_block + 同一触发池 + 同方向 的订单合并为一个簇，因为同一笔触发日志会对每个对手池各派生一个订单，实为同一个机会；簇内取 WIN>TIE>LOSE>STILL_OPEN 代表裁决)。下表为 VALID samples (level 0, 非 warmup, is_valid_sample) 的对照。

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | WIN (cluster) | LOSE (cluster) | TIE (cluster) | trigger_clusters |
|---|---|---|---|---|---|---|---|
| 12.0 | 288 | 138 | 43 | 196 | 71 | 30 | 335 |
| 30.0 | 283 | 145 | 41 | 192 | 77 | 28 | 335 |
| 60.0 | 276 | 148 | 45 | 189 | 79 | 29 | 335 |
| 100.0 | 265 | 166 | 38 | 182 | 93 | 22 | 335 |
| 250.0 | 251 | 209 | 9 | 172 | 120 | 5 | 335 |

## Headline, ALL level-0 orders (ru_degrade_level_at_detection == 0; includes tax UNKNOWN -- REFERENCE ONLY, NOT a decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 495 | 199 | 56 | 317 | 475 | 188 | 54 | 1015 |
| 30.0 | 485 | 207 | 58 | 317 | 465 | 196 | 56 | 1015 |
| 60.0 | 477 | 215 | 58 | 317 | 457 | 204 | 56 | 1015 |
| 100.0 | 462 | 239 | 49 | 317 | 442 | 226 | 49 | 1015 |
| 250.0 | 441 | 294 | 15 | 317 | 422 | 281 | 14 | 1015 |

**12ms->60ms WIN-direction stable (headline, level 0 only):** True

## Degraded (ru_degrade_level_at_detection > 0 -- kept separate, NEVER pooled into the headline above)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 30.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 60.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 100.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 250.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## All (headline + degraded pooled -- total visibility only, NOT a GO/NO-GO input)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN |
|---|---|---|---|---|
| 12.0 | 495 | 199 | 56 | 317 |
| 30.0 | 485 | 207 | 58 | 317 |
| 60.0 | 477 | 215 | 58 | 317 |
| 100.0 | 462 | 239 | 49 | 317 |
| 250.0 | 441 | 294 | 15 | 317 |

## Buckets (per submit_latency_ms, over ALL orders regardless of ru_degrade_level)

### submit_latency_ms=12.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 297 | 154 | 43 | 191 |
| 1-2 | 198 | 45 | 13 | 126 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 289 | 138 | 43 | 58 |
| UNKNOWN | 206 | 61 | 13 | 259 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 495 | 199 | 56 | 317 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 33 | 4 | 1 | 136 |
| v2-v4 | 56 | 2 | 0 | 94 |
| v3-v3 | 160 | 68 | 18 | 33 |
| v3-v4 | 215 | 110 | 33 | 46 |
| v4-v4 | 31 | 15 | 4 | 8 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 495 | 199 | 56 | 317 |

### submit_latency_ms=30.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 287 | 161 | 46 | 191 |
| 1-2 | 198 | 46 | 12 | 126 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 284 | 145 | 41 | 58 |
| UNKNOWN | 201 | 62 | 17 | 259 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 485 | 207 | 58 | 317 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 33 | 4 | 1 | 136 |
| v2-v4 | 56 | 2 | 0 | 94 |
| v3-v3 | 158 | 70 | 18 | 33 |
| v3-v4 | 209 | 116 | 33 | 46 |
| v4-v4 | 29 | 15 | 6 | 8 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 485 | 207 | 58 | 317 |

### submit_latency_ms=60.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 280 | 168 | 46 | 191 |
| 1-2 | 197 | 47 | 12 | 126 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 277 | 148 | 45 | 58 |
| UNKNOWN | 200 | 67 | 13 | 259 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 477 | 215 | 58 | 317 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 33 | 4 | 1 | 136 |
| v2-v4 | 55 | 2 | 1 | 94 |
| v3-v3 | 155 | 72 | 19 | 33 |
| v3-v4 | 208 | 122 | 28 | 46 |
| v4-v4 | 26 | 15 | 9 | 8 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 477 | 215 | 58 | 317 |

### submit_latency_ms=100.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 269 | 187 | 38 | 191 |
| 1-2 | 193 | 52 | 11 | 126 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 266 | 166 | 38 | 58 |
| UNKNOWN | 196 | 73 | 11 | 259 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 462 | 239 | 49 | 317 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 33 | 4 | 1 | 136 |
| v2-v4 | 55 | 2 | 1 | 94 |
| v3-v3 | 147 | 81 | 18 | 33 |
| v3-v4 | 202 | 132 | 24 | 46 |
| v4-v4 | 25 | 20 | 5 | 8 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 462 | 239 | 49 | 317 |

### submit_latency_ms=250.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 258 | 226 | 10 | 191 |
| 1-2 | 183 | 68 | 5 | 126 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 252 | 209 | 9 | 58 |
| UNKNOWN | 189 | 85 | 6 | 259 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 441 | 294 | 15 | 317 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 31 | 6 | 1 | 136 |
| v2-v4 | 54 | 3 | 1 | 94 |
| v3-v3 | 141 | 100 | 5 | 33 |
| v3-v4 | 192 | 159 | 7 | 46 |
| v4-v4 | 23 | 26 | 1 | 8 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 441 | 294 | 15 | 317 |
