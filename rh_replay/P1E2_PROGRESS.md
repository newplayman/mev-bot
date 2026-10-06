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

---

## 阶段 1: 修正 Arbitrum 代币地址常量 (WETH / USDG / USDC)

日期: 2026-10-06  
变更内容: `rh_replay/src/types.rs` 中修正 WETH/USDG/USDC 地址为 Arbitrum 实际地址，解决 WETH/stable 池筛选落空、MarketRefs 无法获取 ETH 价格、tok_quote 倒置导致的伪报错。

### 1. 总体统计

- **Logs Total**: 19,825
- **Logs Compared**: 19,825
- **Applied Matches**: 19,825 / 19,825 (100.0%)
- **Skip Reason Matches**: 8,910 / 8,910 (100.0%)
- **Fee/Liquidity Events**: 2,072
- **Signals Detected**: 18,959
- **Signal Exact Matches**: 16,723 / 19,825 (+174)
- **Tape Miss Count**: 0

### 2. 差异分类 (Mismatch Categories)

- `STATE_FIELD_MISMATCH`: 562
- `SIGNAL_COUNT_MISMATCH`: 2,257
- `GATE_OUTCOME_MISMATCH`: 1,305 (从 2,417 降至 1,305，净减少 1,112 处不匹配)
- `SIGNAL_FIELD_MISMATCH`: 845 (从 1,019 降至 845，净减少 174 处不匹配)

### 3. Gate Outcome 混淆矩阵 (Oracle 行 vs Rust 列)

总评估信号数 (对齐比较): 4,192  
- 匹配数: 2,887 (+1,112)  
- 不匹配数: 1,305 (-1,112)  

| Oracle 判定 \ Rust 判定 | PAIR_PERSISTENCE_LOW | NO_FEASIBLE_SIZE_FOUND:... | below_min_net_profit | signals_skipped_hooked | window_missing | 总计 |
|---|---|---|---|---|---|---|
| **PAIR_PERSISTENCE_LOW** | 1,250 | 0 | 41 | 5 | 95 | 1,391 |
| **PARTIAL_GRID** | 0 | 6 | 0 | 0 | 1 | 7 |
| **below_min_net_profit** | 130 | 0 | 680 | 124 | 651 | 1,585 |
| **order** | 0 | 0 | 0 | 0 | 7 | 7 |
| **signals_skipped_hooked** | 6 | 0 | 102 | 583 | 53 | 744 |
| **window_missing** | 34 | 0 | 20 | 30 | 374 | 458 |
| **总计** | 1,420 | 6 | 843 | 742 | 1,181 | 4,192 |

*注: 伪 `MISSING_ETH_PRICE` (783处) 与伪 `signals_skipped_unpriced` (567处) 完全归零。*

### 4. 字段级匹配统计 (Field-level Matches)

#### 预估字段 (Estimate Fields)
- `ok`: 1,054 / 1,739
- `reason`: 883 / 1,739
- `tax_status`: 1,072 / 1,739
- `tax_cost_usd`: 1,709 / 1,739
- `amount_in`: 672 / 1,345
- `direction`: 680 / 1,345
- `expected_gross_profit`: 409 / 1,345
- `expected_gross_profit_usd`: 409 / 1,345
- `expected_net_profit_usd`: 368 / 1,345
- `partial_grid_reason`: 414 / 1,104
- `effective_excess`: 0 / 7
- `residual_guard_status`: 0 / 7

---

## 阶段 2: 传递 PoolState 至 Liquidity Event 并动态更新状态 Liquidity

日期: 2026-10-06  
变更内容: `rh_replay/src/replay.rs` 中在调用 `try_apply_liquidity_event` 时，根据日志计算 `pool_id` 并传入 `&mut PoolState`，使 Mint/Burn/ModifyLiquidity 流动性事件能实时同步更新状态的 active `liquidity`。

### 1. 总体统计

- **Logs Total**: 19,825
- **Logs Compared**: 19,825
- **Applied Matches**: 19,825 / 19,825 (100.0%)
- **Skip Reason Matches**: 8,910 / 8,910 (100.0%)
- **Fee/Liquidity Events**: 2,072
- **Signals Detected**: 18,959
- **Signal Exact Matches**: 16,723 / 19,825
- **Tape Miss Count**: 0

### 2. 差异分类 (Mismatch Categories)

- `STATE_FIELD_MISMATCH`: 421 (从 562 降至 421，净减少 141 处不匹配)
- `SIGNAL_COUNT_MISMATCH`: 2,257
- `GATE_OUTCOME_MISMATCH`: 1,305
- `SIGNAL_FIELD_MISMATCH`: 845

### 3. 字段级状态改进

- `liquidity` 状态匹配数: 从 9,805 / 10,063 提升至 10,000 / 10,063 (净增加 195 处 bit-exact 匹配)

---

## 阶段 3: 完善 Effective Fee Hurdle 机制与 V3/V4 动态费率覆盖

日期: 2026-10-06  
变更内容: `rh_replay/src/replay.rs` 中完整移植 Python `effective_fee_hurdle == "on"` 逻辑：
1. 普通 V3 池覆盖: 若 local window 存在 `onchain_fee_pips`，以 `onchain_fee_pips / 100.0` 覆盖静态 registry fee，避免 hurdle 虚高阻断合法套利信号。
2. V4 有效费率计算: 调用 `rh_quote::v4_effective_fee_pips`，优先采用 Swap log 动态费率，回退至 slot0 protocolFee 与 lpFee 混合计算。

### 1. 总体统计

- **Logs Total**: 19,825
- **Logs Compared**: 19,825
- **Applied Matches**: 19,825 / 19,825 (100.0%)
- **Skip Reason Matches**: 8,910 / 8,910 (100.0%)
- **Fee/Liquidity Events**: 2,072
- **Signals Detected**: 18,959
- **Signal Exact Matches**: 17,090 / 19,825 (+367)
- **Tape Miss Count**: 0

### 2. 差异分类 (Mismatch Categories)

- `STATE_FIELD_MISMATCH`: 421
- `SIGNAL_COUNT_MISMATCH`: 2,189 (从 2,257 降至 2,189)
- `GATE_OUTCOME_MISMATCH`: 498 (从 1,305 降至 498，净减少 807 处不匹配，匹配率升至 86.2%)
- `SIGNAL_FIELD_MISMATCH`: 546 (从 845 降至 546，净减少 299 处不匹配)

### 3. Gate Outcome 混淆矩阵 (Oracle 行 vs Rust 列)

总评估信号数 (对齐比较): 3,608  
- 匹配数: 3,110 (86.2%)  
- 不匹配数: 498 (13.8%)  

| Oracle 判定 \ Rust 判定 | PAIR_PERSISTENCE_LOW | NO_FEASIBLE_SIZE_FOUND:... | below_min_net_profit | signals_skipped_hooked | window_missing | 总计 |
|---|---|---|---|---|---|---|
| **PAIR_PERSISTENCE_LOW** | 1,396 | 0 | 9 | 6 | 12 | 1,423 |
| **PARTIAL_GRID** | 0 | 6 | 0 | 0 | 1 | 7 |
| **below_min_net_profit** | 11 | 0 | 827 | 10 | 416 | 1,264 |
| **order** | 0 | 0 | 0 | 0 | 7 | 7 |
| **signals_skipped_hooked** | 3 | 0 | 3 | 651 | 11 | 668 |
| **window_missing** | 0 | 0 | 2 | 1 | 236 | 239 |
| **总计** | 1,410 | 6 | 841 | 668 | 683 | 3,608 |

*注: 剩余 498 处不匹配中，有 447 处为 Rust 判定为 `window_missing`（包含全部 7 个待产出的 order），等待运行时 On-Demand Bootstrap 接入。*

### 4. 预估字段匹配统计 (Estimate Fields)

- `ok`: 1,063 / 1,257
- `reason`: 1,002 / 1,257
- `tax_status`: 1,081 / 1,257
- `tax_cost_usd`: 1,465 / 1,257
- `amount_in`: 821 / 1,257
- `direction`: 827 / 1,257
- `expected_gross_profit`: 681 / 1,257
- `expected_gross_profit_usd`: 681 / 1,257
- `expected_net_profit_usd`: 627 / 1,257
- `partial_grid_reason`: 638 / 1,257



