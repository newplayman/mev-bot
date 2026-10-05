# rh_signer 安全规则与复审闭环对照表 (SAFETY_TABLE.md)

> 本表依据 live-engine owner 对抗式安全复审（APPROVE_WITH_MINORS）要求动态生成。
> 所有代码行号均基于当前工作区真实源码通过 grep 检索提取，严禁人工臆测或虚构。

---

## 1. 签名器 55 条拒绝规则实现行号对照表 (Stage: signer)

| # | Case ID | 规则描述 | 预期错误信息 | Rust 函数 | 文件与行号 |
|---|---|---|---|---|---|
| 1 | `refuse_signer_type_not_2` | 交易类型非 2 (EIP-1559) | `type must be 2 (EIP-1559)` | `assert_tx_json_impl` | [`src/signer.rs:649`](src/signer.rs#L649) |
| 2 | `refuse_signer_chain_id_mismatch` | chainId 非 4663 | `chainId must be 4663` | `assert_tx_json_impl` | [`src/signer.rs:645`](src/signer.rs#L645) |
| 3 | `refuse_signer_value_nonzero` | value 不为 0 | `value must be 0` | `assert_tx_json_impl` | [`src/signer.rs:641`](src/signer.rs#L641) |
| 4 | `refuse_signer_to_not_executor` | to 非绑定的执行器地址 | `to must be the pinned ArbExecutorV1 address` | `assert_tx_json_impl` | [`src/signer.rs:633`](src/signer.rs#L633) |
| 5 | `refuse_signer_extra_keys` | tx 包含额外字段 (如 accessList) | `tx has unexpected fields (accessList and extra keys are not allowed)` | `assert_tx_json_impl` | [`src/signer.rs:608`](src/signer.rs#L608) |
| 6 | `refuse_signer_gas_zero` | gas limit <= 0 | `gas out of bounds` | `new` | [`src/signer.rs:149`](src/signer.rs#L149) |
| 7 | `refuse_signer_gas_exceeds_max` | gas limit 超过上限 | `gas out of bounds` | `new` | [`src/signer.rs:149`](src/signer.rs#L149) |
| 8 | `refuse_signer_fee_zero` | maxFeePerGas <= 0 | `maxFeePerGas out of bounds` | `validate_gas_fee_prio` | [`src/signer.rs:589`](src/signer.rs#L589) |
| 9 | `refuse_signer_fee_exceeds_max` | maxFeePerGas 超过上限 | `maxFeePerGas out of bounds` | `validate_gas_fee_prio` | [`src/signer.rs:589`](src/signer.rs#L589) |
| 10 | `refuse_signer_prio_exceeds_fee` | maxPriorityFeePerGas > maxFeePerGas | `maxPriorityFeePerGas out of bounds` | `validate_gas_fee_prio` | [`src/signer.rs:592`](src/signer.rs#L592) |
| 11 | `refuse_signer_nonce_negative` | nonce 为负数 | `nonce must be an int in [0, 2**64)` | `assert_tx_json_impl` | [`src/signer.rs:673`](src/signer.rs#L673) |
| 12 | `refuse_signer_nonce_too_large` | nonce 超出 uint64 范围 | `nonce must be an int in [0, 2**64)` | `assert_tx_json_impl` | [`src/signer.rs:673`](src/signer.rs#L673) |
| 13 | `refuse_signer_nonce_bool` | nonce 传入 bool 类型 | `nonce must be an int in [0, 2**64)` | `assert_tx_json_impl` | [`src/signer.rs:673`](src/signer.rs#L673) |
| 14 | `refuse_signer_now_nonpositive` | 当前时间戳 now <= 0 | `now must be a finite positive number` | `validate_plan_calldata_impl` | [`src/signer.rs:255`](src/signer.rs#L255) |
| 15 | `refuse_signer_min_profit_floor_invalid` | min_profit_floor <= 0 | `min_profit_floor must be a positive int` | `sign_execute_arb_guarded` | [`src/signer.rs:701`](src/signer.rs#L701) |
| 16 | `refuse_signer_min_profit_below_floor` | minProfit 低于调用的 gas 底线 | `minProfit is below the caller's gas-cost floor` | `validate_plan_calldata_impl` | [`src/signer.rs:492`](src/signer.rs#L492) |
| 17 | `refuse_signer_calldata_not_hex` | calldata 格式非 0x hex | `data must be a 0x hex string` | `validate_plan_calldata_impl` | [`src/signer.rs:259`](src/signer.rs#L259) |
| 18 | `refuse_signer_calldata_wrong_selector` | calldata selector 错误 | `calldata selector must be executeArb or executeArbGuarded` | `validate_plan_calldata_impl` | [`src/signer.rs:266`](src/signer.rs#L266) |
| 19 | `refuse_signer_calldata_truncated` | calldata 截断无法解码 | `calldata does not decode as an executeArbGuarded plan` | `validate_plan_calldata_impl` | [`src/signer.rs:271`](src/signer.rs#L271) |
| 20 | `refuse_signer_sim_calldata_missing` | v2 缺少 sim_calldata | `sim_calldata is required for guarded calldata in v2` | `validate_plan_calldata_impl` | [`src/signer.rs:280`](src/signer.rs#L280) |
| 21 | `refuse_signer_sim_calldata_not_hex` | sim_calldata 非 0x hex | `sim_calldata must be a 0x hex string` | `validate_plan_calldata_impl` | [`src/signer.rs:286`](src/signer.rs#L286) |
| 22 | `refuse_signer_sim_calldata_wrong_selector` | sim_calldata selector 错误 | `sim_calldata selector must be executeArb (0x5e24f239)` | `validate_plan_calldata_impl` | [`src/signer.rs:292`](src/signer.rs#L292) |
| 23 | `refuse_signer_sim_calldata_truncated` | sim_calldata 截断无法解码 | `sim_calldata does not decode as an executeArb ArbPlan` | `validate_plan_calldata_impl` | [`src/signer.rs:297`](src/signer.rs#L297) |
| 24 | `refuse_signer_sim_calldata_not_canonical` | sim_calldata 带脏填充字节 | `sim_calldata is not in canonical ABI form` | `validate_plan_calldata_impl` | [`src/signer.rs:305`](src/signer.rs#L305) |
| 25 | `refuse_signer_sim_plan_mismatch_amount_in` | 模拟计划 amountIn 不一致 | `plan in guarded calldata does not match simulation plan: amountIn` | `validate_plan_calldata_impl` | [`src/signer.rs:337`](src/signer.rs#L337) |
| 26 | `refuse_signer_guarded_calldata_not_canonical` | calldata 尾部带脏填充字节 | `guarded calldata is not in canonical ABI form` | `validate_plan_calldata_impl` | [`src/signer.rs:481`](src/signer.rs#L481) |
| 27 | `refuse_signer_guards_count_zero` | 守卫数量为 0 | `guards count must be between 1 and 4` | `validate_plan_calldata_impl` | [`src/signer.rs:358`](src/signer.rs#L358) |
| 28 | `refuse_signer_guards_count_exceeded` | 守卫数量超过 4 | `guards count must be between 1 and 4` | `validate_plan_calldata_impl` | [`src/signer.rs:358`](src/signer.rs#L358) |
| 29 | `refuse_signer_guard_lo_gt_hi` | 守卫 lo > hi | `guard lo > hi` | `validate_plan_calldata_impl` | [`src/signer.rs:395`](src/signer.rs#L395) |
| 30 | `refuse_signer_guard_which_invalid_v2` | V2 守卫 which 既非 0 也非 1 | `guard which invalid for kind 1` | `validate_plan_calldata_impl` | [`src/signer.rs:404`](src/signer.rs#L404) |
| 31 | `refuse_signer_guard_target_mismatch_v2` | V2 守卫目标池不在计划中 | `guard kind 1 target must be a V2 pair in the plan` | `validate_plan_calldata_impl` | [`src/signer.rs:408`](src/signer.rs#L408) |
| 32 | `refuse_signer_guard_which_nonzero_v3` | V3 守卫 which != 0 | `guard which must be 0 for kind 2` | `validate_plan_calldata_impl` | [`src/signer.rs:415`](src/signer.rs#L415) |
| 33 | `refuse_signer_guard_target_mismatch_v3` | V3 守卫目标池不在计划中 | `guard kind 2 target must be a V3 pool in the plan` | `validate_plan_calldata_impl` | [`src/signer.rs:419`](src/signer.rs#L419) |
| 34 | `refuse_signer_guard_which_nonzero_v4` | V4 守卫 which != 0 | `guard which must be 0 for kind 3` | `validate_plan_calldata_impl` | [`src/signer.rs:426`](src/signer.rs#L426) |
| 35 | `refuse_signer_guard_v4_target_not_pool_manager` | V4 守卫 target 非 PoolManager | `guard kind 3 target must be PoolManager` | `validate_plan_calldata_impl` | [`src/signer.rs:429`](src/signer.rs#L429) |
| 36 | `refuse_signer_guard_v4_pool_id_mismatch` | V4 守卫 poolId 不在计划中 | `guard kind 3 poolId not in plan` | `validate_plan_calldata_impl` | [`src/signer.rs:432`](src/signer.rs#L432) |
| 37 | `refuse_signer_guard_v2_missing_reserve1` | V2 池缺少 reserve1 守卫 | `requires both reserve0 and reserve1 guards` | `validate_plan_calldata_impl` | [`src/signer.rs:448`](src/signer.rs#L448) |
| 38 | `refuse_signer_guard_v3_missing` | V3 池缺少 sqrtPrice 守卫 | `requires a sqrtPrice guard` | `validate_plan_calldata_impl` | [`src/signer.rs:457`](src/signer.rs#L457) |
| 39 | `refuse_signer_guard_v4_missing` | V4 池缺少 sqrtPrice 守卫 | `requires a sqrtPrice guard` | `validate_plan_calldata_impl` | [`src/signer.rs:457`](src/signer.rs#L457) |
| 40 | `refuse_signer_min_profit_zero` | minProfit <= 0 | `minProfit must be > 0` | `validate_plan_calldata_impl` | [`src/signer.rs:487`](src/signer.rs#L487) |
| 41 | `refuse_signer_direction_zero` | direction 为 0 | `direction must be 1 or 2` | `validate_plan_calldata_impl` | [`src/signer.rs:497`](src/signer.rs#L497) |
| 42 | `refuse_signer_direction_three` | direction 为 3 | `direction must be 1 or 2` | `validate_plan_calldata_impl` | [`src/signer.rs:497`](src/signer.rs#L497) |
| 43 | `refuse_signer_current_block_implausible` | current_block <= 1000 | `current_block must be an L2-scale block number` | `validate_plan_calldata_impl` | [`src/signer.rs:501`](src/signer.rs#L501) |
| 44 | `refuse_signer_deadline_expired` | deadline <= now | `deadline is not in the future` | `validate_plan_calldata_impl` | [`src/signer.rs:506`](src/signer.rs#L506) |
| 45 | `refuse_signer_deadline_too_far` | deadline 超过 horizon (120s) | `deadline is too far in the future` | `validate_plan_calldata_impl` | [`src/signer.rs:509`](src/signer.rs#L509) |
| 46 | `refuse_signer_max_block_expired` | maxBlockNumber <= current_block | `maxBlockNumber is not after the current block` | `validate_plan_calldata_impl` | [`src/signer.rs:515`](src/signer.rs#L515) |
| 47 | `refuse_signer_max_block_too_far` | maxBlockNumber 超过 horizon (600) | `maxBlockNumber is too far ahead` | `validate_plan_calldata_impl` | [`src/signer.rs:519`](src/signer.rs#L519) |
| 48 | `refuse_signer_token_quote_equals_base` | tokenQuote 与 tokenBase 相同 | `tokenQuote and tokenBase must differ` | `validate_plan_calldata_impl` | [`src/signer.rs:523`](src/signer.rs#L523) |
| 49 | `refuse_signer_token_quote_not_whitelisted` | tokenQuote 不在白名单 | `tokenQuote is not whitelisted` | `validate_plan_calldata_impl` | [`src/signer.rs:526`](src/signer.rs#L526) |
| 50 | `refuse_signer_token_base_not_whitelisted` | tokenBase 不在白名单 | `tokenBase is not whitelisted` | `validate_plan_calldata_impl` | [`src/signer.rs:529`](src/signer.rs#L529) |
| 51 | `refuse_signer_amount_in_zero` | amountIn <= 0 | `amountIn out of bounds` | `validate_plan_calldata_impl` | [`src/signer.rs:539`](src/signer.rs#L539) |
| 52 | `refuse_signer_amount_in_exceeds_cap` | amountIn 超过白名单额度上限 | `amountIn out of bounds` | `validate_plan_calldata_impl` | [`src/signer.rs:539`](src/signer.rs#L539) |
| 53 | `refuse_signer_leg_a_pool_not_whitelisted` | legA 池不在白名单 | `legA pool is not whitelisted` | `validate_plan_calldata_impl` | [`src/signer.rs:544`](src/signer.rs#L544) |
| 54 | `refuse_signer_leg_b_pool_not_whitelisted` | legB 池不在白名单 | `legB pool is not whitelisted` | `validate_plan_calldata_impl` | [`src/signer.rs:548`](src/signer.rs#L548) |
| 55 | `refuse_signer_leg_kind_unknown` | leg 字节长度异常无法识别 | `unknown leg kind in plan` | `validate_plan_calldata_impl` | [`src/signer.rs:364`](src/signer.rs#L364) |

---

## 2. 安全复审缺陷项 F1–F8 闭环与回归测试对照表

| 项 | 严重级别 | 缺陷内容与修复方案 | 核心实现位置 | 专用回归测试名称 |
|---|---|---|---|---|
| **F1** | MAJOR (实盘闸门) | per-token cap map 与白名单地址键大小写规范化，拒绝重复键（禁止静默覆盖） | [`src/signer.rs:137`](src/signer.rs#L137) (`new`) | `test_regressions::test_f1_duplicate_keys_in_cap_map_rejected`<br>`test_regressions::test_f1_duplicate_keys_in_whitelist_rejected`<br>`test_regressions::test_f1_normalized_token_caps_lookup` |
| **F2** | MINOR | 无 panic 字节输入：.get(..)、checked_* 溢出防护、is_ascii 前置校验，所有 panic 转为错误 | [`src/abi.rs:203`](src/abi.rs#L203) (`decode_dynamic_bytes_slice`) | `test_fuzz::proptest_calldata_never_panics (10,000 cases)`<br>`test_regressions::test_f2_no_panic_on_malformed_calldata_slices`<br>`test_regressions::test_f2_checked_arithmetic_overflow_safety` |
| **F3** | MINOR | 拦截 non-finite now (NaN/±inf) 防范穿透；收敛内部验证函数可见性为 pub(crate) | [`src/signer.rs:254`](src/signer.rs#L254) (`validate_plan_calldata_impl`) | `test_regressions::test_f3_validate_plan_calldata_rejects_nan_and_inf_now`<br>`test_regressions::test_f3_signer_rejects_nan_and_inf_now`<br>`test_golden_refuse_records_error_exact (refuse_signer_now_nonpositive)` |
| **F4** | MINOR | 签名后必须通过 ecrecover 从 (prehash, sig, recid) 恢复地址并严格比对 self.address；提供 cfg(test) 专用的注入点模拟地址不符与签名篡改，闭环拒绝分支并击杀删除校验的变异体 | [`src/signer.rs:747`](src/signer.rs#L747) (`sign_execute_arb_guarded`) | `signer::tests::test_f4_negative_recovered_address_mismatch_refused`<br>`signer::tests::test_f4_negative_signature_tamper_refused`<br>`test_regressions::test_f4_signature_recovery_verifies_signer_address`<br>`test_regressions::test_f4_release_artifact_absence_of_test_hooks`<br>`test_golden_ok_records_byte_exact (370/370 passes recover check)` |
| **F5** | MINOR | 执行器地址构造时强制要求 EIP-55 校验和格式与非零，与 Python 完全一致 | [`src/signer.rs:71`](src/signer.rs#L71) (`new`) | `test_regressions::test_f5_executor_checksum_address_required`<br>`test_regressions::test_f5_checksum_helpers` |
| **F6** | MINOR | key.rs 加载过程中所有临时密钥缓冲与错误路径全部用 zeroize::Zeroizing 包装清零 | [`src/key.rs:211`](src/key.rs#L211) (`load_key_file`) | `test_regressions::test_f6_key_zeroize_on_error_path` |
| **F7** | MINOR | 关键规则变异测试 (≥20 变异，实测 30/30 KILLED 100%) 与全量边界比较符专项测试 | [`tools/run_mutations.py:1`](tools/run_mutations.py#L1) (`mutation_harness`) | `tools/run_mutations.py (30/30 KILLED, 100.0%)`<br>`test_boundaries::test_gas_bounds`<br>`test_boundaries::test_fee_bounds`<br>`test_boundaries::test_priority_fee_bounds`<br>`test_boundaries::test_deadline_bounds`<br>`test_boundaries::test_block_bounds`<br>`test_boundaries::test_amount_in_bounds`<br>`test_boundaries::test_min_profit_bounds`<br>`test_boundaries::test_guard_count_bounds`<br>`test_boundaries::test_direction_bounds`<br>`test_boundaries::test_json_tx_fields_boundaries` |
| **F8** | MINOR | 合并 gas/fee/prio 上限及下限检查为单一实现 validate_gas_fee_prio，签名与 assert 路径共用 | [`src/signer.rs:579`](src/signer.rs#L579) (`validate_gas_fee_prio`) | `test_regressions::test_f8_merged_gas_fee_prio_checks_consistency`<br>`test_boundaries::test_gas_bounds`<br>`test_boundaries::test_fee_bounds`<br>`test_boundaries::test_priority_fee_bounds` |

---

## 3. 关键规则变异测试表 (F7 Mutation Testing)

变异测试执行器：`rh_signer/tools/run_mutations.py`
测试范围：涵盖 gas、fee、priority fee、nonce 范围、deadline、horizon、区块高度、amountIn 上限、minProfit、guard 数量/区间/类型、交易方向、chainId、value、selector、白名单、规范 ABI 及签名恢复校验共 30 组关键规则变异。

### 变异击杀结果：**30/30 KILLED (击杀率 100.0%, 0 存活)**

| 变异 ID | 分类 | 变异目标规则 | 变异代码 | 状态 | 击杀测试用例 |
|---|---|---|---|---|---|
| MUT-01 | gas limit upper bound | `gas > self.max_gas_limit` | `gas >= self.max_gas_limit` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-02 | gas limit lower bound | `gas == 0` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-03 | max fee upper bound | `max_fee > self.max_fee_per_gas` | `max_fee >= self.max_fee_per_gas` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-04 | max fee lower bound | `max_fee == 0` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-05 | priority fee vs fee bound | `max_prio > max_fee` | `max_prio >= max_fee` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-06 | priority fee vs fee check | `max_prio > max_fee` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-07 | nonce range bound | `obj["nonce"].as_u64().is_none()` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-08 | deadline expired bound | `dl <= now` | `dl < now` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-09 | deadline horizon bound | `dl > now + self.max_deadline_horizon_s as f64` | `dl >= now + self.max_deadline_horizon_s as f64` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-10 | current block sanity | `current_block <= L2_BLOCK_SANITY_MIN as i64` | `current_block < L2_BLOCK_SANITY_MIN as i64` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-11 | maxBlockNumber expired bound | `mb <= current_block` | `mb < current_block` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-12 | maxBlockNumber horizon bound | `mb > current_block + self.max_block_horizon as i64` | `mb >= current_block + self.max_block_horizon as i64` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-13 | amountIn lower bound | `plan.amount_in == 0` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-14 | amountIn cap upper bound | `plan.amount_in > cap` | `plan.amount_in >= cap` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-15 | minProfit lower bound | `plan.min_profit == 0` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-16 | guards count empty bound | `guards.is_empty()` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-17 | guards count upper bound | `guards.len() > 4` | `guards.len() > 5` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-18 | guard lo/hi bound | `g.lo > g.hi` | `g.lo >= g.hi` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-19 | guard which kind 1 bound | `g.which != 0 && g.which != 1` | `g.which > 2` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-20 | guard which kind 2 bound | `g.which != 0` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-21 | direction allowed values | `plan.direction != 1 && plan.direction != 2` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-22 | chainId check | `obj["chainId"].as_u64() != Some(CHAIN_ID)` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-23 | value == 0 check | `obj["value"].as_i64() != Some(0) && obj["value"].as_u64() != Some(0)` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-24 | selector validation | `!sel.eq_ignore_ascii_case("0x5e24f239") && !sel.eq_ignore_ascii_case("0x38c73b70")` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-25 | token quote whitelist | `!self.allowed_tokens.contains(&plan.token_quote)` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-26 | pool whitelist | `!self.allowed_pools.contains(&pool_a.to_lowercase())` | `false` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-27 | recovered signer address check | `recovered_addr != self.key.ethereum_address()` | `recovered_addr == self.key.ethereum_address()` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-28 | canonical form check | `format!("0x{}", hex::encode(&canon_guarded)).to_lowercase()             != calldata_hex.to_lowercase()` | `format!("0x{}", hex::encode(&canon_guarded)).to_lowercase()             == calldata_hex.to_lowercase()` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-29 | recovered signer address check deleted | `if recovered_addr != self.key.ethereum_address() {             return Err(SignRefused("recovered signer address does not match expected address".into()));         }` | `// check deleted` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |
| MUT-30 | recovered signer address block deleted | `let recovered_vk = k256::ecdsa::VerifyingKey::recover_from_prehash(&sighash, &sig, recid)             .map_err(|_| SignRefused("recovered signer address does not match expected address".into()))?;         let encoded_point = recovered_vk.to_encoded_point(false);         let pub_bytes = encoded_point.as_bytes().get(1..).ok_or_else(|| {             SignRefused("recovered signer address does not match expected address".into())         })?;         let pub_hash = keccak256(pub_bytes);         let recovered_addr: [u8; 20] = pub_hash.get(12..32)             .and_then(|s| s.try_into().ok())             .ok_or_else(|| SignRefused("recovered signer address does not match expected address".into()))?;         if recovered_addr != self.key.ethereum_address() {             return Err(SignRefused("recovered signer address does not match expected address".into()));         }` | `// entire recovery block deleted` | **KILLED** | `test_boundaries` / `test_regressions` / `test_signer` / `rh_signer::signer::tests` |

---

## 4. 黄金数据集复验结论 (Golden Dataset)

- 样本源：`tools/live/golden/p2_golden_15dbb6e.jsonl` (HEAD `15dbb6e`)
- 成功样本签名：**370 / 370 raw_tx 逐字节一致**（通过）
- 签名器拒绝用例：**55 / 55 错误信息逐字精确匹配**（通过）
- Fuzz/属性测试：**10,000 / 10,000 随机变异 calldata/tx-json 零 panic**（通过）
