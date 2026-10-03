# Hook Allowlist Implementation Notes (r20/hook-allowlist)

## 1. 概述与核心准则

基于设计报告 `RH_HOOKS_V4_PLAN_20261003_CN.md` 与主脑批准（10/3 0927-4），在分支 `r20/hook-allowlist`（基线 `origin/r20/engine-final3` = `3160bf9`）实现"按 hook 地址白名单放行 hooked V4 池"的能力。

### 核心准则
1. **默认关闭、关闭时逐字节等价**（C1, C2）。
2. **Fail-Closed 强校验**（C3）：加载期严格检查 hook 权限位，bit 3 (BSRD) 与 bit 2 (ASRD) 任一为 1 立即拒绝；T1 要求 bit 7 (BEFORE_SWAP) 与 bit 6 (AFTER_SWAP) 均为 0；extra_gas 必须在 [0, 1_000_000]；表条目最多 8 条；未知字段拒绝。
3. **动态费率永不放行**（C4）：`key.fee == 0x800000` 始终拒绝（`PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE`）。
4. **实盘双重门禁**（C5, C6）：实盘放行 = 影子 allowlist ∩ 签名限额 `[plan.allowed_v4_hooks]`。`allow_hooked_v4` 保持 wildcard 语义。
5. **ETH 价格源严格排除**（C7）：价格参考池严格排除所有原始 hooks≠0 的池，即使已放行。
6. **最终闸门保护**（C9）：`gate=true` 的腿即使在 `--v2-guard-replaces-gate on` 下也必须走原有最终闸门 `_simulate`。

---

## 2. 改动清单

### 配置与夹具
- `config/v4_hook_allowlist.toml` (新增): 第一批放行 5 个 hook（T1 3个，T2 2个），配置 2 个 deny_pools，每条目配置 tier, extra_gas, gate, evidence。
- `config/live_limits.{placeholder,conservative,engine}.toml`: 增加 `[plan.allowed_v4_hooks]` 示例注释（文件实际配置保持未启用）。
- `tools/shadow/testdata/hooked136.json` (新增): 136 个 hooked 池分类小夹具（70KB）。

### 影子侧
- `tools/shadow/hook_policy.py` (新增): 实现 `HookPolicy`, `HookEntry`, `EMPTY`, `load_hook_policy()`；实现 C3 强校验与大小写不敏感 `trusts()`。
- `tools/shadow/pool_watchlist.py`: `prune_watchlist_exclude_hooked_v4` 与 `build_runtime_watchlist` 支持 `policy=EMPTY` 参数并透传；放行池打 `hook_tier`；启用时上报 `hook_allowlist_kept_count`。
- `tools/shadow/local_state.py`: `v4_hooks_nonzero` 对已有 `hook_tier` 返回 `False`。
- `tools/shadow/pipeline.py`: `_hooks_field_is_hook_risk` / `pool_venue_label` 识别 `hook_tier`；`_hooks_field_nonzero` 保持原始 hooks 检查；ETH 价格源严格排除原始 hooks≠0 池；`PipelineStats` 计数 `signals_hooked_allowlisted_by_tier`。
- `tools/shadow/runner.py`: 新增 `--v4-hook-allowlist` CLI 参数；仅启用时在 `run_summary.json` 写入 `hook_allowlist` 段。
- `tools/shadow/estimate_subscription.py`: 透传 `--v4-hook-allowlist`。

### 实盘侧
- `tools/live/live_plan.py`: 新增 `PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE`；`classify_leg` 解析 V4 腿 `fee`；`LivePlanConfig` 新增 `allowed_v4_hooks`；`plan_for` 累加 `extra_gas` 计入 `minProfit`，标记 `needs_gate` 与 `hook_extra_gas`。
- `tools/live/limits.py`: `_parse_allowed_v4_hooks` 实现 C3 强校验；`load_live_limits` 装配。
- `tools/live/plan_health.py`: 透传 `allowed_v4_hooks`。
- `tools/live/live_runner.py`: `RunnerConfig` 增加 `v4_hook_allowlist`；`LiveRunner.__init__` 实现 C6（影子 ∩ 签名，影子多出 hook 记录 WARNING 并排除）；`_process_one_order` 计入 `extra_gas`；`_fast_gas_limit` 计入 `extra_gas`；`_fast_tail` 对 `needs_gate=True` 绕过 fast tail 保持最终闸门 `_simulate`；`summary()` 仅启用时记录 `hook_allowlist_orders` 和 `hook_gate_kept`。
- `tools/live/engine.py`: CLI 继承 shadow parser 的 `--v4-hook-allowlist`；`engine_summary.json` 仅启用时写入 `hook_allowlist`。

---

## 3. C2 关闭时等价性验证证据

在基线 `3160bf9` 与当前 tip 下执行 `tools/shadow/compare_equivalence.py`，比对结果完全一致：

1. **build_runtime_watchlist JSON 等价**：
   - `exclude_hooked_v4=False`: SHA256 `87372a3a4a01f2b92e159944218eb039868182bf9f986a566e6b7eb187c7f35d`（两者完全一致）
   - `exclude_hooked_v4=True`: SHA256 `1bea316c052d33f31b3881ca189f995a15342d1fc631e640bc7ebddb6cbfd3dc`（两者完全一致）
2. **run_summary.json 键集合等价**：
   - 未启用 `--v4-hook-allowlist` 时，`run_summary` 不包含 `hook_allowlist` 键，字段集合与基线一致。
3. **LivePlanConfig 等价**：
   - 从现有 `config/live_limits.conservative.toml` 加载，`LivePlanConfig` 与基线完全相等（`allowed_v4_hooks={}`）。
4. **plan_for 订单输出等价**：
   - 对订单夹具输出 SHA256: `aced7496ca0ed0ba7095d7950f29b9b88ebd976a8be04f973fa4f4c881aeba3f`（两者完全一致）。
5. **引擎 CLI 帮助等价**：
   - `engine.py --help` 仅增加一行 `--v4-hook-allowlist V4_HOOK_ALLOWLIST`。

---

## 4. 测试与验证结果

### 单元测试与设计报告 V2–V8 验证
- `tools/shadow/test_hook_policy.py`: 8 passed in 0.51s
  - V2: `test_v2_classification_and_trusts_17`（trusts 对 136 池放行恰好 17 个，deny_pools 保持 False，大小写不敏感）
  - V3: `test_v3_watchlist_counts`（watchlist 1105→1122, hooked_v4_removed 123→107, pairs_kept 288→291, pricing_ref_hooked_kept 12, hook_allowlist_kept 17）
  - V4: `test_v4_truth_table`（非 V4、零地址、动态费率 0x800000、deny_pools、未放行池均拒绝，EMPTY 策略始终 False）
  - V8: `test_v8_eth_price_source_excludes_hooked_pools`（ETH 价格参考池严格排除放行 hooked 池）
  - M2: ASRD hook 校验拦截
  - M11: SignalPipeline ETH 参考池严格排除放行池
  - M12: 二次剪枝 reprune 必执行
  - M13: 关闭状态下 run_summary 严格无 hook_allowlist 段

- `tools/live/test_hook_plan.py`: 13 passed in 0.36s
  - V5: `test_v5_c3_limits_strong_validation_fail_closed`（BSRD/ASRD、T1 bit7/bit6、extra_gas 越界、未知字段、条目>8 拦截）
  - V6: `test_v6_gas_calculation_with_extra_gas`（extra_gas 计入 gas_limit、minProfit 与 fastpath）
  - V7: `test_v7_needs_gate_kept_in_live_runner`（needs_gate 保留最终闸门）
  - C4: `test_c4_dynamic_fee_always_rejected`（PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE）
  - C5: `test_c5_allow_hooked_v4_semantics_unchanged`（allow_hooked_v4=True 保持全放开）
  - C6 / M15: `test_m15_shadow_and_limits_intersection`（实盘交集生效）
  - M5: LivePlanConfig 默认 allowed_v4_hooks 为空
  - M6: plan_for 严格 AND 判定
  - M7: classify_leg fee 解析切片 [64:96]
  - M8: minProfit 计入 extra_gas
  - M9: fast gas limit 计入 extra_gas
  - M10: needs_gate=True 严格调用 _simulate
  - M14: allow_hooked_v4 与新表并存合法

- 全量回归测试：
  - `python3 -m pytest -q -p no:cacheprovider tools`: **3303 passed, 1 xfailed, 2 warnings**

---

## 5. 变异测试结果（100% 杀灭）

### 新增变异脚本（M1–M15 15/15 KILLED）
1. `tools/shadow/mutation_check_hook_policy.py --jobs 6`:
   - M1: KILLED [trusts() ignores fee == 0x800000]
   - M2: KILLED [load_hook_policy does not check ASRD bit]
   - M3: KILLED [trusts() hook address comparison is case-sensitive]
   - M4: KILLED [trusts() ignores deny_pools]
   - M11: KILLED [ETH price source excludes hooks using policy-aware hook risk]
   - M12: KILLED [secondary prune_watchlist_to_arb_pairs skipped]
   - M13: KILLED [run_summary includes hook_allowlist when closed]
   - **7 mutants, 7 killed; survivors/invalid: none**

2. `tools/live/mutation_check_hook_plan.py --jobs 6`:
   - M5: KILLED [LivePlanConfig.allowed_v4_hooks initialized non-empty]
   - M6: KILLED [live_plan allows unallowlisted hooks]
   - M7: KILLED [classify_leg parses fee from leg[32:64]]
   - M8: KILLED [extra_gas not included in minProfit]
   - M9: KILLED [_fast_gas_limit ignores extra_gas]
   - M10: KILLED [needs_gate=True orders take v2_guard path]
   - M14: KILLED [rejecting allow_hooked_v4=True and allowed_v4_hooks coexistence]
   - M15: KILLED [allowed hooks takes union instead of intersection]
   - **8 mutants, 8 killed; survivors/invalid: none**

### 现有变异脚本回归（100% 杀灭）
1. `tools/live/mutation_check_guard_gate.py --jobs 6`: **17 mutants, 17 killed; survivors/invalid: none**
2. `tools/live/mutation_check_engine.py --jobs 6`: **125 mutants, 125 killed; survivors/invalid: none**
3. `tools/live/mutation_check_live_fastpath.py --jobs 6`: **20 mutants, 20 killed; survivors/invalid: none**
4. `tools/live/mutation_check_live_runner.py`: **90 mutants, 90 killed; survivors/invalid: none**
5. `tools/live/mutation_check_live_review.py --jobs 6`: **90 mutants, 90 killed; survivors/invalid: none**
