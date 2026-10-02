# Sensitivity report: /home/ubuntu/r18_split/20261002/part1

- **最小净利阈值 (min_net_profit_usd)**: $0.03（来源: run_summary）。阈值 $0.03 为事先登记（run_summary.json 记录的会话运行阈值）。
- 阈值过滤: 仅 est_net >= $0.03 的订单计入"计划执行"；601 单 -> 601 单（排除 0 单）。G2-STRICT / 有效样本定义不变。

- Orders loaded: 601
- Closing-verdict records loaded: 601
- Orders with no matching closing-verdict record (UNMATCHED): 0
- quote_scheduler (orders in this report): {'priority': 601}
- 口径说明: priority 模式下同键（pool_cheap, pool_expensive, 触发块）信号只保留 excess_bps 最大的一个去报价，订单的 excess 分布因此系统性高于 fifo；两种模式的 WIN 率与利润不能直接比较或合并，本工具从不跨模式合并统计。
- local_prescreen (orders in this report): {'audit': 601}
- 口径说明: on 模式改变了被送去 eth_call 报价的信号总体，on 与其它模式（off, audit）的数据不能直接比较或合并；audit 不改变送 eth_call 的信号，off 与 audit 视为同一信号总体 (R20-LPON-FIX，可合并判定)。本工具从不把 on 与其它模式合并统计。

## Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms, 触发簇全成本口径)

- **判定结果**: PASS
- **全部簇利润/成本比**: 34.3490x (阈值 >= 3.0x: PASS)
- **去Top5后利润/成本比**: 25.5102x (阈值 >= 3.0x: PASS) [去Top5时分子和分母同时剔除这 5 个簇]
- **WIN 触发簇数量**: 90 / 全部簇 171 (阈值 >= 30: PASS)
- **中位数检查**: WIN 簇净利中位数 $0.1772 vs 2x成本中位数 $0.0821 (PASS)

## VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup -- the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 154 | 60 | 28 | 22 | 152 | 60 | 27 | 261 |
| 30.0 | 151 | 62 | 29 | 22 | 149 | 62 | 28 | 261 |
| 60.0 | 146 | 64 | 32 | 22 | 144 | 64 | 31 | 261 |
| 100.0 | 140 | 72 | 30 | 22 | 138 | 71 | 30 | 261 |
| 250.0 | 130 | 106 | 6 | 22 | 128 | 105 | 6 | 261 |

## 触发簇口径 (R20-QSCHED, 仅参考 -- NOT a decision basis)

两种口径并列：订单口径 (per-order，每个 ShadowOrder 算一次，原口径、门槛判定仍用它) 与 触发簇口径 (per-trigger-cluster：同 target_block + 同一触发池 + 同方向 的订单合并为一个簇，因为同一笔触发日志会对每个对手池各派生一个订单，实为同一个机会；簇内取 WIN>TIE>LOSE>STILL_OPEN 代表裁决)。下表为 VALID samples (level 0, 非 warmup, is_valid_sample) 的对照。

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | WIN (cluster) | LOSE (cluster) | TIE (cluster) | trigger_clusters |
|---|---|---|---|---|---|---|---|
| 12.0 | 154 | 60 | 28 | 108 | 29 | 17 | 174 |
| 30.0 | 151 | 62 | 29 | 106 | 31 | 17 | 174 |
| 60.0 | 146 | 64 | 32 | 103 | 32 | 19 | 174 |
| 100.0 | 140 | 72 | 30 | 99 | 37 | 18 | 174 |
| 250.0 | 130 | 106 | 6 | 91 | 59 | 4 | 174 |

## Headline, ALL level-0 orders (ru_degrade_level_at_detection == 0; includes tax UNKNOWN -- REFERENCE ONLY, NOT a decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 282 | 86 | 32 | 201 | 277 | 85 | 31 | 585 |
| 30.0 | 278 | 88 | 34 | 201 | 273 | 87 | 33 | 585 |
| 60.0 | 272 | 91 | 37 | 201 | 267 | 90 | 36 | 585 |
| 100.0 | 265 | 100 | 35 | 201 | 260 | 98 | 35 | 585 |
| 250.0 | 250 | 139 | 11 | 201 | 245 | 137 | 11 | 585 |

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
| 12.0 | 282 | 86 | 32 | 201 |
| 30.0 | 278 | 88 | 34 | 201 |
| 60.0 | 272 | 91 | 37 | 201 |
| 100.0 | 265 | 100 | 35 | 201 |
| 250.0 | 250 | 139 | 11 | 201 |

## Buckets (per submit_latency_ms, over ALL orders regardless of ru_degrade_level)

### submit_latency_ms=12.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 147 | 61 | 21 | 109 |
| 1-2 | 135 | 25 | 11 | 92 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 155 | 60 | 28 | 22 |
| UNKNOWN | 127 | 26 | 4 | 179 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 282 | 86 | 32 | 201 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 24 | 1 | 1 | 75 |
| v2-v4 | 56 | 2 | 0 | 94 |
| v3-v3 | 87 | 33 | 12 | 13 |
| v3-v4 | 92 | 44 | 16 | 16 |
| v4-v4 | 23 | 6 | 3 | 3 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 282 | 86 | 32 | 201 |

### submit_latency_ms=30.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 143 | 62 | 24 | 109 |
| 1-2 | 135 | 26 | 10 | 92 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 152 | 62 | 29 | 22 |
| UNKNOWN | 126 | 26 | 5 | 179 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 278 | 88 | 34 | 201 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 24 | 1 | 1 | 75 |
| v2-v4 | 56 | 2 | 0 | 94 |
| v3-v3 | 86 | 34 | 12 | 13 |
| v3-v4 | 89 | 45 | 18 | 16 |
| v4-v4 | 23 | 6 | 3 | 3 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 278 | 88 | 34 | 201 |

### submit_latency_ms=60.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 138 | 65 | 26 | 109 |
| 1-2 | 134 | 26 | 11 | 92 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 147 | 64 | 32 | 22 |
| UNKNOWN | 125 | 27 | 5 | 179 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 272 | 91 | 37 | 201 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 24 | 1 | 1 | 75 |
| v2-v4 | 55 | 2 | 1 | 94 |
| v3-v3 | 85 | 35 | 12 | 13 |
| v3-v4 | 88 | 47 | 17 | 16 |
| v4-v4 | 20 | 6 | 6 | 3 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 272 | 91 | 37 | 201 |

### submit_latency_ms=100.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 133 | 70 | 26 | 109 |
| 1-2 | 132 | 30 | 9 | 92 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 141 | 72 | 30 | 22 |
| UNKNOWN | 124 | 28 | 5 | 179 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 265 | 100 | 35 | 201 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 24 | 1 | 1 | 75 |
| v2-v4 | 55 | 2 | 1 | 94 |
| v3-v3 | 82 | 39 | 11 | 13 |
| v3-v4 | 85 | 50 | 17 | 16 |
| v4-v4 | 19 | 8 | 5 | 3 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 265 | 100 | 35 | 201 |

### submit_latency_ms=250.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 128 | 95 | 6 | 109 |
| 1-2 | 122 | 44 | 5 | 92 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 131 | 106 | 6 | 22 |
| UNKNOWN | 119 | 33 | 5 | 179 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 250 | 139 | 11 | 201 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 22 | 3 | 1 | 75 |
| v2-v4 | 54 | 3 | 1 | 94 |
| v3-v3 | 76 | 51 | 5 | 13 |
| v3-v4 | 81 | 68 | 3 | 16 |
| v4-v4 | 17 | 14 | 1 | 3 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 250 | 139 | 11 | 201 |
