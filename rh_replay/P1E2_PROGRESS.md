# P1-E2 Replay 演进与对齐进度记录

## 基线基准 (Baseline - Commit 153eb52)

日期: 2026-10-06  
语料: `f2.corpus.jsonl.gz` (19,825 条日志)  
Tape: `f2.tape.jsonl.gz`  
Oracle: `f2.oracle.jsonl.gz` (commit `a6ba740`)

### 1. 总体统计

- **Logs Total**: 19,825
- **Logs Compared**: 19,825
- **Applied Matches**: 19,825 / 19,825 (100.0%)
- **Skip Reason Matches**: 8,910 / 8,910 (100.0%)
- **Fee/Liquidity Events**: 2,072
- **Signals Detected**: 18,959
- **Signal Exact Matches**: 16,549 / 19,825
- **Tape Miss Count**: 0

### 2. 差异分类 (Mismatch Categories)

- `STATE_FIELD_MISMATCH`: 562
- `SIGNAL_COUNT_MISMATCH`: 2,257
- `GATE_OUTCOME_MISMATCH`: 2,417
- `SIGNAL_FIELD_MISMATCH`: 1,019

### 3. Gate Outcome 混淆矩阵 (Oracle 行 vs Rust 列)

总评估信号数 (对齐比较): 4,192  
- 匹配数: 1,775  
- 不匹配数: 2,417  

| Oracle 判定 \ Rust 判定 | MISSING_ETH_PRICE | PAIR_PERSISTENCE_LOW | signals_skipped_hooked | signals_skipped_unpriced | window_missing | 总计 |
|---|---|---|---|---|---|---|
| **PAIR_PERSISTENCE_LOW** | 41 | 873 | 5 | 377 | 95 | 1,391 |
| **PARTIAL_GRID** | 6 | 0 | 0 | 0 | 1 | 7 |
| **below_min_net_profit** | 614 | 130 | 124 | 135 | 582 | 1,585 |
| **order** | 0 | 0 | 0 | 0 | 7 | 7 |
| **signals_skipped_hooked** | 102 | 6 | 583 | 0 | 53 | 744 |
| **window_missing** | 20 | 34 | 30 | 55 | 319 | 458 |
| **总计** | 783 | 1,043 | 742 | 567 | 1,057 | 4,192 |

### 4. 字段级匹配统计 (Field-level Matches)

#### 预估字段 (Estimate Fields)
- `ok`: 339 / 1,549
- `reason`: 201 / 1,549
- `tax_status`: 368 / 1,549
- `tax_cost_usd`: 1,519 / 1,549
- `amount_in`: 0 / 1,210
- `direction`: 0 / 1,210
- `expected_gross_profit`: 0 / 1,210
- `expected_gross_profit_usd`: 0 / 1,210
- `expected_net_profit_usd`: 0 / 1,210
- `partial_grid_reason`: 0 / 977
- `effective_excess`: 0 / 7
- `residual_guard_status`: 0 / 7

#### 订单字段 (Order Fields)
- `order_exact_matches`: 0 / 7
- `order_mismatches`: 7

#### 状态字段 (State Fields)
- `pool`: 10,063 / 10,063
- `pair`: 10,063 / 10,063
- `venue`: 10,063 / 10,063
- `tx_hash`: 10,063 / 10,063
- `tx_index`: 10,063 / 10,063
- `reserve0`: 10,063 / 10,063
- `reserve1`: 10,063 / 10,063
- `v4_swap_fee_zfo`: 10,063 / 10,063
- `v4_swap_fee_ofz`: 10,063 / 10,063
- `update_count`: 10,063 / 10,063
- `updated_wall_utc`: 10,063 / 10,063
- `updated_local_monotonic_ns`: 10,063 / 10,063
- `reserve_source_block`: 10,063 / 10,063
- `reserve_source_tx`: 10,063 / 10,063
- `reserve_source_log_index`: 10,063 / 10,063
- `block_to_local_latency_ms`: 10,063 / 10,063
- `tick`: 10,057 / 10,063
- `sqrt_price_x96`: 10,056 / 10,063
- `price`: 10,051 / 10,063
- `logs_in_block`: 10,021 / 10,063
- `liquidity`: 9,805 / 10,063
- `log_index`: 9,747 / 10,063
