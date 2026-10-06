# Rust 热路径 P2（计划 + 签名）黄金样本数据集说明

## 1. 概述与目标
本数据集为 Rust 热路径 P2（计划构建 + 守卫推导 + calldata 编码 + EIP-1559 交易签名）的逐字节比对基准，基于现网 Python 引擎（`r20/engine-final12` 提交 `15dbb6e`）确定性生成。

- **确定性与离线**：固定种子离线派生测试私钥（标注 `TEST ONLY`），绝不读取外部私钥文件或环境变量，不发起任何网络连接。
- **现网关键配置覆盖**：
  - 执行器 V2 地址：`0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D`
  - 链 ID：`4663`
  - `--v2-guard-band profit_band` 与 `exact`
  - `--v2-guard-residual-cap on`
  - `--v2-guard-residual-gas once` 与 `double` 对照
  - `--min-effective-excess-bps 3.0`
  - `--v3-onchain-fee-venues ramses_v3,other_v3_factory_0x1ac9db4a`（动态 V3 费率池）
  - V4 protocolFee 与各种 tickSpacing/fee 组合

---

## 2. 生成与验证命令

### 生成命令
```bash
python3 -m tools.live.gen_p2_golden --out /path/to/output_dir
```

### 逐字节防漂移比对（验证命令）
```bash
python3 -m tools.live.gen_p2_golden --out /private/tmp/p2g_check && cmp /private/tmp/p2g_check/p2_golden.jsonl tools/live/golden/p2_golden_15dbb6e.jsonl
```

### 完整端到端复验（现网代码签名与拒绝校验）
```bash
python3 -m pytest -q tools/live/test_p2_golden.py
```

---

## 3. 字段说明规范

文件 `p2_golden_15dbb6e.jsonl` 每行为一个 JSON 对象，分为两类：

### 3.1 成功用例（`expected: "ok"`）
```json
{
  "case_id": "ok_v2_v3_d1_profit_band_once_var1",
  "expected": "ok",
  "inputs": {
    "order": { ... },
    "l2_head_block": 80507010,
    "now_unix": 1791174746,
    "gas_price_wei": 20126000,
    "eth_usd": 2705.0,
    "quote_token_usd": 1.0,
    "gas_limit": 600000,
    "nonce": 0,
    "max_fee_per_gas": 50000000,
    "max_priority_fee_per_gas": 0,
    "config": {
      "executor_version": "v2",
      "v2_guard_band": "profit_band",
      "v2_guard_residual_cap": "on",
      "v2_guard_residual_gas": "once",
      "min_effective_excess_bps": 3.0
    }
  },
  "plan": {
    "legA": "0x0000000000000000000000000000000000000000000000000000000000000002...",
    "legB": "0x3333333333333333333333333333333333333333",
    "tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
    "tokenBase": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
    "direction": 1,
    "amountIn": 100000000,
    "minProfit": 78997,
    "deadline": 1791174749,
    "maxBlockNumber": 80507035
  },
  "guards": [
    {
      "kind": 1,
      "target": "0x1111111111111111111111111111111111111111",
      "poolId": "0x0000000000000000000000000000000000000000000000000000000000000000",
      "lo": 9999000,
      "hi": 10001000,
      "which": 0
    }
  ],
  "calldata_hex": "0x4465b4c4...",
  "raw_tx_hex": "0x02f8...",
  "tx_hash": "0x..."
}
```

### 3.2 拒绝用例（`expected: "refuse"`）
```json
{
  "case_id": "refuse_signer_type_not_2",
  "expected": "refuse",
  "stage": "signer",
  "error": "type must be 2 (EIP-1559)",
  "inputs": {
    "tx": { ... },
    "now": 1791174746.0,
    "current_block": 80507010,
    "sim_calldata": "0x5e24f239..."
  }
}
```

---

## 4. 统计概览

- **总样本数**：438 条
- **成功样本（OK）**：370 条（远超要求 ≥ 300 条）
  - 涵盖 9 种 Venue 组合：(V2, V2), (V2, V3), (V3, V2), (V3, V3), (V2, V4), (V4, V2), (V3, V4), (V4, V3), (V4, V4)
  - 涵盖 2 种方向：direction 1, direction 2
  - 涵盖 2 种守卫模式：exact, profit_band
  - 涵盖 2 种残余 Gas 模式：once, double
  - 涵盖各种交易量级与参数扰动（共 72 组配置 × 5 变体 = 360 条）
  - 涵盖 10 个专属边界用例（minProfit 刚好可达、amountIn 刚好等于 cap、min_effective_excess 刚好达标、once 模式专属拯救、极端高 gas_price 等）
- **拒绝样本（Refuse）**：68 条（覆盖 68 条独立拒绝规则，满足每条拒绝规则 ≥ 1 条）
  - 签名器阶段拒绝（Signer）：55 条
  - 计划阶段拒绝（Plan）：13 条

---

## 5. 规则对照表

### 5.1 签名器阶段拒绝规则（Stage: signer）
| Case ID | 规则描述 | 预期错误信息 (`error`) |
| :--- | :--- | :--- |
| `refuse_signer_type_not_2` | 交易类型非 2 (EIP-1559) | `type must be 2 (EIP-1559)` |
| `refuse_signer_chain_id_mismatch` | chainId 非 4663 | `chainId must be 4663` |
| `refuse_signer_value_nonzero` | value 不为 0 | `value must be 0` |
| `refuse_signer_to_not_executor` | to 非绑定的执行器地址 | `to must be the pinned ArbExecutorV1 address` |
| `refuse_signer_extra_keys` | tx 包含额外字段 (如 accessList) | `tx has unexpected fields (accessList and extra keys are not allowed)` |
| `refuse_signer_gas_zero` | gas limit <= 0 | `gas out of bounds` |
| `refuse_signer_gas_exceeds_max` | gas limit 超过上限 | `gas out of bounds` |
| `refuse_signer_fee_zero` | maxFeePerGas <= 0 | `maxFeePerGas out of bounds` |
| `refuse_signer_fee_exceeds_max` | maxFeePerGas 超过上限 | `maxFeePerGas out of bounds` |
| `refuse_signer_prio_exceeds_fee` | maxPriorityFeePerGas > maxFeePerGas | `maxPriorityFeePerGas out of bounds` |
| `refuse_signer_nonce_negative` | nonce 为负数 | `nonce must be an int in [0, 2**64)` |
| `refuse_signer_nonce_too_large` | nonce 超出 uint64 范围 | `nonce must be an int in [0, 2**64)` |
| `refuse_signer_nonce_bool` | nonce 传入 bool 类型 | `nonce must be an int in [0, 2**64)` |
| `refuse_signer_now_nonpositive` | 当前时间戳 now <= 0 | `now must be a finite positive number` |
| `refuse_signer_min_profit_floor_invalid` | min_profit_floor <= 0 | `min_profit_floor must be a positive int` |
| `refuse_signer_min_profit_below_floor` | minProfit 低于调用的 gas 底线 | `minProfit is below the caller's gas-cost floor` |
| `refuse_signer_calldata_not_hex` | calldata 格式非 0x hex | `data must be a 0x hex string` |
| `refuse_signer_calldata_wrong_selector` | calldata selector 错误 | `calldata selector must be executeArb or executeArbGuarded` |
| `refuse_signer_calldata_truncated` | calldata 截断无法解码 | `calldata does not decode as an executeArbGuarded plan` |
| `refuse_signer_sim_calldata_missing` | v2 缺少 sim_calldata | `sim_calldata is required for guarded calldata in v2` |
| `refuse_signer_sim_calldata_not_hex` | sim_calldata 非 0x hex | `sim_calldata must be a 0x hex string` |
| `refuse_signer_sim_calldata_wrong_selector` | sim_calldata selector 错误 | `sim_calldata selector must be executeArb (0x5e24f239)` |
| `refuse_signer_sim_calldata_truncated` | sim_calldata 截断无法解码 | `sim_calldata does not decode as an executeArb ArbPlan` |
| `refuse_signer_sim_calldata_not_canonical` | sim_calldata 带脏填充字节 | `sim_calldata is not in canonical ABI form` |
| `refuse_signer_sim_plan_mismatch_amount_in` | 模拟计划 amountIn 不一致 | `plan in guarded calldata does not match simulation plan: amountIn` |
| `refuse_signer_guarded_calldata_not_canonical` | calldata 尾部带脏填充字节 | `guarded calldata is not in canonical ABI form` |
| `refuse_signer_guards_count_zero` | 守卫数量为 0 | `guards count must be between 1 and 4` |
| `refuse_signer_guards_count_exceeded` | 守卫数量超过 4 | `guards count must be between 1 and 4` |
| `refuse_signer_guard_lo_gt_hi` | 守卫 lo > hi | `guard lo > hi` |
| `refuse_signer_guard_which_invalid_v2` | V2 守卫 which 既非 0 也非 1 | `guard which invalid for kind 1` |
| `refuse_signer_guard_target_mismatch_v2` | V2 守卫目标池不在计划中 | `guard kind 1 target must be a V2 pair in the plan` |
| `refuse_signer_guard_which_nonzero_v3` | V3 守卫 which != 0 | `guard which must be 0 for kind 2` |
| `refuse_signer_guard_target_mismatch_v3` | V3 守卫目标池不在计划中 | `guard kind 2 target must be a V3 pool in the plan` |
| `refuse_signer_guard_which_nonzero_v4` | V4 守卫 which != 0 | `guard which must be 0 for kind 3` |
| `refuse_signer_guard_v4_target_not_pool_manager` | V4 守卫 target 非 PoolManager | `guard kind 3 target must be PoolManager` |
| `refuse_signer_guard_v4_pool_id_mismatch` | V4 守卫 poolId 不在计划中 | `guard kind 3 poolId not in plan` |
| `refuse_signer_guard_v2_missing_reserve1` | V2 池缺少 reserve1 守卫 | `V2 pool 0x1111... requires both reserve0 and reserve1 guards` |
| `refuse_signer_guard_v3_missing` | V3 池缺少 sqrtPrice 守卫 | `V3 pool 0x3333... requires a sqrtPrice guard` |
| `refuse_signer_guard_v4_missing` | V4 池缺少 sqrtPrice 守卫 | `V4 pool 0x77c2... requires a sqrtPrice guard` |
| `refuse_signer_min_profit_zero` | minProfit <= 0 | `minProfit must be > 0` |
| `refuse_signer_direction_zero` | direction 为 0 | `direction must be 1 or 2` |
| `refuse_signer_direction_three` | direction 为 3 | `direction must be 1 or 2` |
| `refuse_signer_current_block_implausible` | current_block <= 1000 | `current_block must be an L2-scale block number` |
| `refuse_signer_deadline_expired` | deadline <= now | `deadline is not in the future` |
| `refuse_signer_deadline_too_far` | deadline 超过 horizon (120s) | `deadline is too far in the future` |
| `refuse_signer_max_block_expired` | maxBlockNumber <= current_block | `maxBlockNumber is not after the current block` |
| `refuse_signer_max_block_too_far` | maxBlockNumber 超过 horizon (600) | `maxBlockNumber is too far ahead` |
| `refuse_signer_token_quote_equals_base` | tokenQuote 与 tokenBase 相同 | `tokenQuote and tokenBase must differ` |
| `refuse_signer_token_quote_not_whitelisted` | tokenQuote 不在白名单 | `tokenQuote is not whitelisted` |
| `refuse_signer_token_base_not_whitelisted` | tokenBase 不在白名单 | `tokenBase is not whitelisted` |
| `refuse_signer_amount_in_zero` | amountIn <= 0 | `amountIn out of bounds` |
| `refuse_signer_amount_in_exceeds_cap` | amountIn 超过白名单额度上限 | `amountIn out of bounds` |
| `refuse_signer_leg_a_pool_not_whitelisted` | legA 池不在白名单 | `legA pool is not whitelisted` |
| `refuse_signer_leg_b_pool_not_whitelisted` | legB 池不在白名单 | `legB pool is not whitelisted` |
| `refuse_signer_leg_kind_unknown` | leg 字节长度异常无法识别 | `unknown leg kind in plan` |

### 5.2 计划阶段拒绝规则（Stage: plan）
| Case ID | 规则描述 | 拒绝代码 (`reject_code`) |
| :--- | :--- | :--- |
| `refuse_plan_min_profit_unreachable` | 预估毛利无法覆盖 minProfit | `PLAN_MIN_PROFIT_UNREACHABLE` |
| `refuse_plan_amount_exceeds_cap` | amountIn 超过配置上限 | `PLAN_AMOUNT_EXCEEDS_CAP` |
| `refuse_plan_bad_amount` | amountIn <= 0 | `PLAN_BAD_AMOUNT` |
| `refuse_plan_min_effective_excess` | excess_bps < min_effective_excess_bps | `PLAN_MIN_EFFECTIVE_EXCESS` |
| `refuse_plan_guard_residual_nonpositive` | 残余利润 margin <= 0 | `PLAN_GUARD_RESIDUAL_NONPOSITIVE` |
| `refuse_plan_token_not_whitelisted` | tokenQuote 不在白名单 | `PLAN_TOKEN_NOT_WHITELISTED` |
| `refuse_plan_not_two_leg_loop_direction` | direction 非 1 或 2 | `PLAN_NOT_TWO_LEG_LOOP` |
| `refuse_plan_not_two_leg_loop_same_tokens` | tokenQuote == tokenBase | `PLAN_NOT_TWO_LEG_LOOP` |
| `refuse_plan_pool_type_unknown` | 畸形 leg 字节无法分类 | `PLAN_POOL_TYPE_UNKNOWN` |
| `refuse_plan_pool_type_algebra` | 遇到 Algebra 池且未允许 | `PLAN_POOL_TYPE_ALGEBRA` |
| `refuse_plan_l2_block_implausible` | L2 区块号 <= 1000 | `PLAN_L2_BLOCK_IMPLAUSIBLE` |
| `refuse_plan_bad_input_now` | now_unix <= 0 | `PLAN_BAD_INPUT` |
| `refuse_plan_bad_input_gas_price` | gas_price_wei <= 0 | `PLAN_BAD_INPUT` |
