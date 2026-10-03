# V2 区间守卫实现笔记 (Range Guard Implementation Notes - Fix1 Review)

本文档记录了在分支 `r20/range-guard` 上实现的 V2/V3/V4 链上区间守卫（profit-band on-chain guards）的数学推导、架构设计、实现清单及全量验证结果。已针对审查意见（MAJOR-1/2, MINOR-1..8, INFO）完成全面修复与闭式演进。

---

## 1. 背景与动机

### 1.1 现状与问题
在原有的执行架构中，链上守卫（`kind=1` V2 reserves、`kind=2` V3 sqrtPriceX96、`kind=3` V4 sqrtPriceX96）全部采用精确值校验（`lo == hi == observed`）。
在实盘执行中（如 n=9 DEGENERATE 样本集），9 笔空操作（`ArbSkipped`）中有 6 笔是因为池子价格发生了极微小的正常市场偏移（例如偏移 -0.1 bps vs 该单 excess 14.7 bps，+10.8 bps vs 66.4 bps，+1.3 bps vs 343 bps），导致守卫严格失败而放弃了本具有可观正收益的套利机会。

### 1.2 目标与约束
在不修改链上执行合约 `ArbExecutorV2.sol`（其内部原生支持 `lo <= observed <= hi` 判断）、不放宽 Governor 限额、不改变 minProfit 保底的前提下，将链上守卫从精确点放宽到**有利润区间**：
- **不利方向**：最多消耗该单超额收益 `excess_bps` 的设定比例 $f = \text{adverse\_frac} \in (0, 0.5]$（默认 $f = 0.5$）。
- **有利方向**：设置合理的宽松上限 $b = \text{favorable\_bps} \in (0, 2000]$（默认 500 bps）。
- **大 excess 约束（MAJOR-2）**：新增 `--v2-guard-band-max-excess-bps`（默认 1000，硬校验 $0 < v \le 2000$）。当 `excess_bps` 超过该阈值时自动回退为 exact 守卫，独立计数 `v2_guard_band_fallback_large_excess`；同时在底层计算中施加防御性绝对上限 $a \le 0.10$，保证任何输入下 $\text{lo} > 0$ 且永不触发 DivisionByZero。
- **配置绑定（MINOR-3）**：`--v2-guard-band profit_band` 必须与 `--v2-guard-replaces-gate on` 同时启用，否则配置硬校验直接拒绝退出。
- **默认关闭等价**：默认配置下（`exact` 守卫、未开启替代闸门）与基线（8fa26cc）在 88 个测试场景中 1496 个字段 100% 逐字相同（0 差异）。

---

## 2. 数学推导与设计原理

### 2.1 价格相对偏移与容忍界限
设当前套利单的超额收益为 $\text{excess\_bps}$，不利方向容许折损比例因子为 $f = \text{adverse\_frac} \in (0, 0.5]$，有利方向放宽为 $\text{favorable\_bps} \in (0, 2000]$。
定义无量纲相对偏移界限：
$$a = \min\left(\frac{f \times \text{excess\_bps}}{10000}, 0.10\right), \quad b = \frac{\text{favorable\_bps}}{10000}$$

当且仅当 $\text{excess\_bps}$ 存在、为有限正数（$\text{excess\_bps} > 0$，排除 bool 及字符串）且 $\text{excess\_bps} \le \text{max\_excess\_bps}$ 时采用区间；否则安全降级为精确守卫（fallback exact）并累计对应指标。

---

### 2.2 V3 / V4 腿的价格区间推导
V3 与 V4 腿观察到的链上状态均为 `sqrtPriceX96`，其定义为：
$$\sqrt{P} = \sqrt{\frac{\text{token1}}{\text{token0}}} \times 2^{96}$$

1. **`zeroForOne` 腿（输入 token0，输出 token1）**：
   - 现货价格 $P = \text{token1}/\text{token0}$ 下降意味着卖出 token0 换得的 token1 变少，这是**不利方向**。
   - 容许价格最坏下降到 $P_{\min} = P \times (1 - a)$，对应 $\sqrt{P_{\min}} = \sqrt{P} \times \sqrt{1 - a}$。
   - 有利方向价格上涨到 $P_{\max} = P \times (1 + b)$，对应 $\sqrt{P_{\max}} = \sqrt{P} \times \sqrt{1 + b}$。
   - 链上守卫界限（高精度 Decimal 向内取整，避免精度损失）：
     $$\text{lo} = \lfloor s_0 \cdot \sqrt{1 - a} \rfloor, \quad \text{hi} = \lceil s_0 \cdot \sqrt{1 + b} \rceil$$

2. **`oneForZero` 腿（输入 token1，输出 token0）**：
   - 现货价格 $P$ 上涨意味着卖出 token1 换得的 token0 变少，这是**不利方向**。
   - 容许价格最坏上涨到 $P_{\max} = P \times (1 + a)$，对应 $\sqrt{P_{\max}} = \sqrt{P} \times \sqrt{1 + a}$。
   - 有利方向价格下跌到 $P_{\min} = P \times (1 - b)$，对应 $\sqrt{P_{\min}} = \sqrt{P} \times \sqrt{1 - b}$。
   - 链上守卫界限：
     $$\text{lo} = \lfloor s_0 \cdot \sqrt{1 - b} \rfloor, \quad \text{hi} = \lceil s_0 \cdot \sqrt{1 + a} \rceil$$

---

### 2.3 V2 腿向内取整闭式模型与最坏角点证明 (MINOR-4)
V2 池的链上状态由两个独立的守卫监控：$R_0$ (`which=0`) 与 $R_1$ (`which=1`)。
每个守卫在链上独立检验：
$$\text{lo}_0 \le R_0 \le \text{hi}_0, \quad \text{lo}_1 \le R_1 \le \text{hi}_1$$
链上状态空间形成一个二维矩形盒：$\mathcal{B} = [\text{lo}_0, \text{hi}_0] \times [\text{lo}_1, \text{hi}_1]$。

#### 2.3.1 最坏角点定理 (Worst-Case Corner Theorem)
设有效输入金额为 $\Delta x_{\text{in}} = \Delta x \cdot (10000 - \text{fee\_bps})$。
若输入储备为 $R_{\text{in}}$，输出储备为 $R_{\text{out}}$，则 Uniswap V2 输出金额为：
$$\Delta y(R_{\text{in}}, R_{\text{out}}) = \frac{\Delta x_{\text{in}} \cdot R_{\text{out}}}{R_{\text{in}} \cdot 10000 + \Delta x_{\text{in}}}$$
显然：$\frac{\partial \Delta y}{\partial R_{\text{out}}} > 0$，$\frac{\partial \Delta y}{\partial R_{\text{in}}} < 0$。
因此在二维矩形盒 $[R_{\text{in}}^{\min}, R_{\text{in}}^{\max}] \times [R_{\text{out}}^{\min}, R_{\text{out}}^{\max}]$ 内的最低输出必然落在**最坏角点**：
$$(R_{\text{in}}^*, R_{\text{out}}^*) = (R_{\text{in}}^{\max}, R_{\text{out}}^{\min})$$

#### 2.3.2 向内取整闭式公式 (Inward-Rounding Closed Form)
为了保证最坏角点满足 $\Delta y \ge (1 - a) \cdot \Delta y_0$，定义因子：
$$r_a = \sqrt{1 - a}, \quad r_b = \sqrt{1 + b}$$
1. **若为 `zeroForOne`（token0 in, token1 out）**：
   - 不利方向：$R_0$ 增大，$R_1$ 减小。
     - $R_0^{\text{hi}} = \lfloor R_0 / r_a \rfloor$ (`rounding=ROUND_FLOOR`)
     - $R_1^{\text{lo}} = \lceil R_1 \cdot r_a \rceil$ (`rounding=ROUND_CEILING`)
   - 有利方向：$R_0$ 减小，$R_1$ 增大。
     - $R_0^{\text{lo}} = \lceil R_0 / r_b \rceil$ (`rounding=ROUND_CEILING`)
     - $R_1^{\text{hi}} = \lfloor R_1 \cdot r_b \rfloor$ (`rounding=ROUND_FLOOR`)
2. **若为 `oneForZero`（token1 in, token0 out）**：
   - 对称处理：
     - $R_0^{\text{lo}} = \lceil R_0 \cdot r_a \rceil, \quad R_1^{\text{hi}} = \lfloor R_1 / r_a \rfloor$
     - $R_0^{\text{hi}} = \lfloor R_0 \cdot r_b \rfloor, \quad R_1^{\text{lo}} = \lceil R_1 / r_b \rceil$

向内取整保证了最坏角点处的储备比率严格满足 $\frac{R_{\text{out}}^{\min}}{R_{\text{in}}^{\max}} \ge r_a^2 = 1 - a$。
该闭式完全去除了原有实现中的 while 循环，不再依赖 `amount_in`，且在所有测试随机点及对抗点上 100% 满足 $\text{worst\_out} \ge (1 - a) \cdot \text{out}_0$。

---

## 3. 改动清单与架构集成

| 文件路径 | 行数 | 主要改动点 |
| :--- | :--- | :--- |
| `tools/live/range_guard.py` | 215 行 | 1. `compute_v3_v4_bounds` 与 `compute_v2_reserves_box` 增加防御性绝对上限 $a \le 0.10$；<br>2. `compute_v2_reserves_box` 实现向内取整闭式，彻底移除 while 循环；<br>3. `is_valid_excess_bps` 严格排斥 `bool` 和非数值类型。 |
| `tools/live/arbplan.py` | 859 行 | `build_guards_for_plan` 增加 `max_excess_bps` 参数校验与 $a \le 0.10$ 拦截，超限自动回退 exact 守卫。 |
| `tools/live/live_plan.py` | 575 行 | `LivePlanConfig` 增加 `v2_guard_band_max_excess_bps` 字段与校验；`LivePlanResult` 增加 `v2_guard_band_fallback_large_excess` 标记并在 `build_live_plan` 中识别。 |
| `tools/live/live_runner.py` | 3442 行 | 1. `validate_config` 增加 `--v2-guard-band profit_band` 必须绑定 `--v2-guard-replaces-gate on` 的硬校验；<br>2. 增加 `--v2-guard-band-max-excess-bps` 解析与校验（$0 < v \le 2000$）；<br>3. `_validate_v2_guarded_calldata` 改为按 `(kind, target, pool_id, which)` 键配对，防止跨池同类守卫互换；<br>4. fallback 计数器按订单 ID 去重累计；<br>5. 增加 `band_too_wide` 错误分类并更新 summary。 |
| `tools/live/engine.py` | 384 行 | `Engine.summary` 在 `profit_band` 模式下同步导出 `v2_guard_band_max_excess_bps`。 |
| `tools/live/test_range_guard.py` | 1054 行 | 移植复审的方向 oracle、60 单 S4r 夹具与几何测试，补充大 excess、键配对、fallback 去重、闭式性质测试等共 25 个测试。 |
| `tools/live/mutation_check_range_guard.py` | 277 行 | 纳入复审的 7 个方向类变异及大 excess、键配对等变异，共 23 个变异全部 100% 击杀。 |
| `tools/live/RUNBOOK_MICROLIVE_CN.md` | - | 增加 `band_too_wide` 错误分类说明及双开关启用步骤。 |

---

## 4. 全量验证结果

### 4.1 单元与集成测试 (`tools/live/test_range_guard.py`)
- **执行命令**：`python3 -m pytest -q -p no:cacheprovider tools/live/test_range_guard.py`
- **执行结果**：`25 passed in 2.06s`
- **收集用例列表（25 项全部通过）**：
  1. `test_cli_config_validation`
  2. `test_live_plan_config_validation`
  3. `test_v3_v4_math_independent_comparison`
  4. `test_v3_v4_bounds_rational_exactness`
  5. `test_v3_v4_no_float_precision_loss`
  6. `test_v2_reserves_box_properties_random_trials`
  7. `test_resolve_plan_leg_direction`
  8. `test_direction_matches_contract_semantics_synthetic_matrix`
  9. `test_direction_matches_contract_semantics_real_s4r_fixture_60_orders`
  10. `test_guard_geometry_direction_matrix_v2_v3_v4_both_directions`
  11. `test_guard_geometry_real_s4r_fixture_60_orders`
  12. `test_large_excess_fallback_and_counter`
  13. `test_large_excess_defensive_cap_a_le_0_10`
  14. `test_validator_pairs_guards_by_key_rejects_swapped_bands`
  15. `test_validator_exact_vs_profit_band`
  16. `test_validator_band_tolerance_plus_minus_1_and_boundaries`
  17. `test_validator_rejects_guard_not_containing_observed`
  18. `test_validator_uses_runner_cfg_f_and_favorable`
  19. `test_fallback_counter_deduplicated_per_order`
  20. `test_exact_mode_never_sets_the_fallback_flag`
  21. `test_refuse_v2_exact_pass_column_follows_reserve0_reserve1`
  22. `test_refuse_v3_two_column_counts_adverse_within_and_beyond_band`
  23. `test_signer_allows_valid_profit_bands`
  24. `test_summary_no_new_keys_in_exact_mode`
  25. `test_is_valid_excess_bps_rejects_bool_and_strings`

### 4.2 仓库全量回归测试
- **执行命令**：`python3 -m pytest -q -p no:cacheprovider tools`
- **执行结果**：`3385 passed, 1 xfailed, 2 warnings in 132.94s`

### 4.3 默认关闭等价性比对
- **比对工具**：`/Users/bendu/work/mev-bot-artifacts/ops/review_guardgate/compare_equiv.py`
- **比对结果**：
  ```text
  scenarios: 88; identical in every field: 88; scenarios with a diff: 0; harness errors: 0
  field comparisons: 1496; differing: 0
  differing fields by name: (none)
  VERDICT: IDENTICAL (0 differing field comparisons of 1496, 0 harness errors)
  ```

### 4.4 变异检查全量通过 (100% Mutation Kill Rate)
1. `tools/live/mutation_check_range_guard.py --jobs 6`: **23 / 23 KILLED**
2. `tools/live/mutation_check_guard_gate.py --jobs 6`: **28 / 28 KILLED**
3. `tools/live/mutation_check_live_signer.py --jobs 6`: **207 / 207 KILLED**
4. `tools/live/mutation_check_live_runner.py`: **58 / 58 KILLED**
5. `tools/live/mutation_check_engine.py --jobs 6`: **125 / 125 KILLED**
6. 复审变异 `ops/review_rangeguard/mutation_review_rangeguard.py`: 21 个有效变异全部由 `tools/live/test_range_guard.py` 直接杀死（其余 3 个为旧循环被移除导致的 INVALID）。
