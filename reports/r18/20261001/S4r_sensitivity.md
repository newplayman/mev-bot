# Sensitivity report: /home/ubuntu/shadow_runs/20261001_S4r

- Orders loaded: 978
- Closing-verdict records loaded: 978
- Orders with no matching closing-verdict record (UNMATCHED): 0
- quote_scheduler (orders in this report): {'priority': 978}
- 口径说明: priority 模式下同键（pool_cheap, pool_expensive, 触发块）信号只保留 excess_bps 最大的一个去报价，订单的 excess 分布因此系统性高于 fifo；两种模式的 WIN 率与利润不能直接比较或合并，本工具从不跨模式合并统计。
- Skipped non-order files: feed_frames.jsonl, stats_snapshots.jsonl

## Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms, 触发簇全成本口径)

- **判定结果**: FAIL
- **全部簇利润/成本比**: 1.3686x (阈值 >= 3.0x: FAIL)
- **去Top5后利润/成本比**: 0.7532x (阈值 >= 3.0x: FAIL) [去Top5时分子和分母同时剔除这 5 个簇]
- **WIN 触发簇数量**: 442 / 全部簇 655 (阈值 >= 30: PASS)
- **中位数检查**: WIN 簇净利中位数 $0.0165 vs 2x成本中位数 $0.0523 (FAIL)

## VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup -- the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 502 | 34 | 14 | 193 | 494 | 33 | 14 | 732 |
| 30.0 | 501 | 34 | 15 | 193 | 493 | 33 | 15 | 732 |
| 60.0 | 498 | 40 | 12 | 193 | 490 | 39 | 12 | 732 |
| 100.0 | 495 | 44 | 11 | 193 | 487 | 43 | 11 | 732 |
| 250.0 | 479 | 59 | 12 | 193 | 471 | 58 | 12 | 732 |

## 触发簇口径 (R20-QSCHED, 仅参考 -- NOT a decision basis)

两种口径并列：订单口径 (per-order，每个 ShadowOrder 算一次，原口径、门槛判定仍用它) 与 触发簇口径 (per-trigger-cluster：同 target_block + 同一触发池 + 同方向 的订单合并为一个簇，因为同一笔触发日志会对每个对手池各派生一个订单，实为同一个机会；簇内取 WIN>TIE>LOSE>STILL_OPEN 代表裁决)。下表为 VALID samples (level 0, 非 warmup, is_valid_sample) 的对照。

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | WIN (cluster) | LOSE (cluster) | TIE (cluster) | trigger_clusters |
|---|---|---|---|---|---|---|---|
| 12.0 | 502 | 34 | 14 | 454 | 11 | 5 | 655 |
| 30.0 | 501 | 34 | 15 | 453 | 11 | 6 | 655 |
| 60.0 | 498 | 40 | 12 | 452 | 12 | 6 | 655 |
| 100.0 | 495 | 44 | 11 | 449 | 14 | 7 | 655 |
| 250.0 | 479 | 59 | 12 | 443 | 24 | 3 | 655 |

## Headline, ALL level-0 orders (ru_degrade_level_at_detection == 0; includes tax UNKNOWN -- REFERENCE ONLY, NOT a decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 627 | 95 | 28 | 228 | 619 | 91 | 28 | 963 |
| 30.0 | 625 | 95 | 30 | 228 | 617 | 91 | 30 | 963 |
| 60.0 | 616 | 103 | 31 | 228 | 608 | 99 | 31 | 963 |
| 100.0 | 609 | 113 | 28 | 228 | 601 | 109 | 28 | 963 |
| 250.0 | 583 | 145 | 22 | 228 | 575 | 141 | 22 | 963 |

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
| 12.0 | 627 | 95 | 28 | 228 |
| 30.0 | 625 | 95 | 30 | 228 |
| 60.0 | 616 | 103 | 31 | 228 |
| 100.0 | 609 | 113 | 28 | 228 |
| 250.0 | 583 | 145 | 22 | 228 |

## Buckets (per submit_latency_ms, over ALL orders regardless of ru_degrade_level)

### submit_latency_ms=12.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 328 | 75 | 18 | 84 |
| 1-2 | 299 | 20 | 10 | 144 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 502 | 34 | 14 | 193 |
| UNKNOWN | 125 | 61 | 14 | 35 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 627 | 95 | 28 | 228 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 0 | 1 | 0 | 0 |
| v3-v3 | 111 | 47 | 16 | 10 |
| v3-v4 | 468 | 43 | 10 | 196 |
| v4-v4 | 48 | 4 | 2 | 22 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 627 | 95 | 28 | 228 |

### submit_latency_ms=30.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 326 | 75 | 20 | 84 |
| 1-2 | 299 | 20 | 10 | 144 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 501 | 34 | 15 | 193 |
| UNKNOWN | 124 | 61 | 15 | 35 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 625 | 95 | 30 | 228 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 0 | 1 | 0 | 0 |
| v3-v3 | 111 | 47 | 16 | 10 |
| v3-v4 | 467 | 43 | 11 | 196 |
| v4-v4 | 47 | 4 | 3 | 22 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 625 | 95 | 30 | 228 |

### submit_latency_ms=60.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 318 | 81 | 22 | 84 |
| 1-2 | 298 | 22 | 9 | 144 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 498 | 40 | 12 | 193 |
| UNKNOWN | 118 | 63 | 19 | 35 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 616 | 103 | 31 | 228 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 0 | 1 | 0 | 0 |
| v3-v3 | 107 | 53 | 14 | 10 |
| v3-v4 | 463 | 45 | 13 | 196 |
| v4-v4 | 46 | 4 | 4 | 22 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 616 | 103 | 31 | 228 |

### submit_latency_ms=100.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 315 | 88 | 18 | 84 |
| 1-2 | 294 | 25 | 10 | 144 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 495 | 44 | 11 | 193 |
| UNKNOWN | 114 | 69 | 17 | 35 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 609 | 113 | 28 | 228 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 0 | 1 | 0 | 0 |
| v3-v3 | 106 | 57 | 11 | 10 |
| v3-v4 | 459 | 49 | 13 | 196 |
| v4-v4 | 44 | 6 | 4 | 22 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 609 | 113 | 28 | 228 |

### submit_latency_ms=250.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 305 | 108 | 8 | 84 |
| 1-2 | 278 | 37 | 14 | 144 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 479 | 59 | 12 | 193 |
| UNKNOWN | 104 | 86 | 10 | 35 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 583 | 145 | 22 | 228 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v2-v3 | 0 | 1 | 0 | 0 |
| v3-v3 | 89 | 70 | 15 | 10 |
| v3-v4 | 451 | 64 | 6 | 196 |
| v4-v4 | 43 | 10 | 1 | 22 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 583 | 145 | 22 | 228 |
