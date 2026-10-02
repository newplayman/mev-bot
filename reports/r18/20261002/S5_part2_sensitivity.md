# Sensitivity report: /home/ubuntu/r18_split/20261002/part2

- **最小净利阈值 (min_net_profit_usd)**: $0.03（来源: run_summary）。阈值 $0.03 为事先登记（run_summary.json 记录的会话运行阈值）。
- 阈值过滤: 仅 est_net >= $0.03 的订单计入"计划执行"；466 单 -> 466 单（排除 0 单）。G2-STRICT / 有效样本定义不变。

- Orders loaded: 466
- Closing-verdict records loaded: 466
- Orders with no matching closing-verdict record (UNMATCHED): 0
- quote_scheduler (orders in this report): {'priority': 466}
- 口径说明: priority 模式下同键（pool_cheap, pool_expensive, 触发块）信号只保留 excess_bps 最大的一个去报价，订单的 excess 分布因此系统性高于 fifo；两种模式的 WIN 率与利润不能直接比较或合并，本工具从不跨模式合并统计。
- local_prescreen (orders in this report): {'audit': 466}
- 口径说明: on 模式改变了被送去 eth_call 报价的信号总体，on 与其它模式（off, audit）的数据不能直接比较或合并；audit 不改变送 eth_call 的信号，off 与 audit 视为同一信号总体 (R20-LPON-FIX，可合并判定)。本工具从不把 on 与其它模式合并统计。

## Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms, 触发簇全成本口径)

- **判定结果**: PASS
- **全部簇利润/成本比**: 6.0612x (阈值 >= 3.0x: PASS)
- **去Top5后利润/成本比**: 4.2351x (阈值 >= 3.0x: PASS) [去Top5时分子和分母同时剔除这 5 个簇]
- **WIN 触发簇数量**: 79 / 全部簇 161 (阈值 >= 30: PASS)
- **中位数检查**: WIN 簇净利中位数 $0.1239 vs 2x成本中位数 $0.0813 (PASS)

## VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup -- the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 134 | 78 | 15 | 36 | 129 | 75 | 14 | 254 |
| 30.0 | 132 | 83 | 12 | 36 | 127 | 80 | 11 | 254 |
| 60.0 | 130 | 84 | 13 | 36 | 125 | 81 | 12 | 254 |
| 100.0 | 125 | 94 | 8 | 36 | 120 | 90 | 8 | 254 |
| 250.0 | 121 | 103 | 3 | 36 | 117 | 99 | 2 | 254 |

## 触发簇口径 (R20-QSCHED, 仅参考 -- NOT a decision basis)

两种口径并列：订单口径 (per-order，每个 ShadowOrder 算一次，原口径、门槛判定仍用它) 与 触发簇口径 (per-trigger-cluster：同 target_block + 同一触发池 + 同方向 的订单合并为一个簇，因为同一笔触发日志会对每个对手池各派生一个订单，实为同一个机会；簇内取 WIN>TIE>LOSE>STILL_OPEN 代表裁决)。下表为 VALID samples (level 0, 非 warmup, is_valid_sample) 的对照。

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | WIN (cluster) | LOSE (cluster) | TIE (cluster) | trigger_clusters |
|---|---|---|---|---|---|---|---|
| 12.0 | 134 | 78 | 15 | 88 | 42 | 13 | 161 |
| 30.0 | 132 | 83 | 12 | 86 | 46 | 11 | 161 |
| 60.0 | 130 | 84 | 13 | 86 | 47 | 10 | 161 |
| 100.0 | 125 | 94 | 8 | 83 | 56 | 4 | 161 |
| 250.0 | 121 | 103 | 3 | 81 | 61 | 1 | 161 |

## Headline, ALL level-0 orders (ru_degrade_level_at_detection == 0; includes tax UNKNOWN -- REFERENCE ONLY, NOT a decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 213 | 113 | 24 | 116 | 198 | 103 | 23 | 430 |
| 30.0 | 207 | 119 | 24 | 116 | 192 | 109 | 23 | 430 |
| 60.0 | 205 | 124 | 21 | 116 | 190 | 114 | 20 | 430 |
| 100.0 | 197 | 139 | 14 | 116 | 182 | 128 | 14 | 430 |
| 250.0 | 191 | 155 | 4 | 116 | 177 | 144 | 3 | 430 |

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
| 12.0 | 213 | 113 | 24 | 116 |
| 30.0 | 207 | 119 | 24 | 116 |
| 60.0 | 205 | 124 | 21 | 116 |
| 100.0 | 197 | 139 | 14 | 116 |
| 250.0 | 191 | 155 | 4 | 116 |

## Buckets (per submit_latency_ms, over ALL orders regardless of ru_degrade_level)

### submit_latency_ms=12.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 150 | 93 | 22 | 82 |
| 1-2 | 63 | 20 | 2 | 34 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 134 | 78 | 15 | 36 |
| UNKNOWN | 79 | 35 | 9 | 80 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 213 | 113 | 24 | 116 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 9 | 3 | 0 | 61 |
| v3-v3 | 73 | 35 | 6 | 20 |
| v3-v4 | 123 | 66 | 17 | 30 |
| v4-v4 | 8 | 9 | 1 | 5 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 213 | 113 | 24 | 116 |

### submit_latency_ms=30.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 144 | 99 | 22 | 82 |
| 1-2 | 63 | 20 | 2 | 34 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 132 | 83 | 12 | 36 |
| UNKNOWN | 75 | 36 | 12 | 80 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 207 | 119 | 24 | 116 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 9 | 3 | 0 | 61 |
| v3-v3 | 72 | 36 | 6 | 20 |
| v3-v4 | 120 | 71 | 15 | 30 |
| v4-v4 | 6 | 9 | 3 | 5 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 207 | 119 | 24 | 116 |

### submit_latency_ms=60.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 142 | 103 | 20 | 82 |
| 1-2 | 63 | 21 | 1 | 34 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 130 | 84 | 13 | 36 |
| UNKNOWN | 75 | 40 | 8 | 80 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 205 | 124 | 21 | 116 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 9 | 3 | 0 | 61 |
| v3-v3 | 70 | 37 | 7 | 20 |
| v3-v4 | 120 | 75 | 11 | 30 |
| v4-v4 | 6 | 9 | 3 | 5 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 205 | 124 | 21 | 116 |

### submit_latency_ms=100.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 136 | 117 | 12 | 82 |
| 1-2 | 61 | 22 | 2 | 34 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 125 | 94 | 8 | 36 |
| UNKNOWN | 72 | 45 | 6 | 80 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 197 | 139 | 14 | 116 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 9 | 3 | 0 | 61 |
| v3-v3 | 65 | 42 | 7 | 20 |
| v3-v4 | 117 | 82 | 7 | 30 |
| v4-v4 | 6 | 12 | 0 | 5 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 197 | 139 | 14 | 116 |

### submit_latency_ms=250.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 130 | 131 | 4 | 82 |
| 1-2 | 61 | 24 | 0 | 34 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 121 | 103 | 3 | 36 |
| UNKNOWN | 70 | 52 | 1 | 80 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 191 | 155 | 4 | 116 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 9 | 3 | 0 | 61 |
| v3-v3 | 65 | 49 | 0 | 20 |
| v3-v4 | 111 | 91 | 4 | 30 |
| v4-v4 | 6 | 12 | 0 | 5 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 191 | 155 | 4 | 116 |
