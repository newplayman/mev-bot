# V2 区间守卫实现笔记 (Range Guard Implementation Notes)

本文档记录了在分支 `r20/range-guard` 上实现的 V2/V3/V4 链上区间守卫（profit-band on-chain guards）的数学推导、架构设计、实现清单及全量验证结果。

---

## 1. 背景与动机

### 1.1 现状与问题
在原有的执行架构中，链上守卫（`kind=1` V2 reserves、`kind=2` V3 sqrtPriceX96、`kind=3` V4 sqrtPriceX96）全部采用精确值校验（`lo == hi == observed`）。
在实盘执行中（如 n=9 DEGENERATE 样本集），9 笔空操作（`ArbSkipped`）中有 6 笔是因为池子价格发生了极微小的正常市场偏移（例如偏移 -0.1 bps vs 该单 excess 14.7 bps，+10.8 bps vs 66.4 bps，+1.3 bps vs 343 bps），导致守卫严格失败而放弃了本具有可观正收益的套利机会。

### 1.2 目标
在不修改链上执行合约 `ArbExecutorV2.sol`（其内部已原生支持 `lo <= observed <= hi` 判断）、不放宽 Governor 限额、不改变 minProfit 保底的前提下，将链上守卫从精确点放宽到**有利润区间**：
- 在**不利方向**最多消耗该单超额收益 `excess_bps` 的设定比例 $f \in (0, 0.5]$（默认 $f = 0.5$）。
- 在**有利方向**设置合理的宽松上限 $b$（默认 500 bps，硬封顶 2000 bps）。
- 开关默认保持 `exact`（完全向后兼容），且经过等价性验证（0 差异）；仅在主动配置 `--v2-guard-band profit_band` 时启用。

---

## 2. 数学推导与设计原理

### 2.1 价格相对偏移与容忍界限
设当前套利单的超额收益为 $\text{excess\_bps}$，不利方向容许折损比例因子为 $f = \text{adverse\_frac} \in (0, 0.5]$，有利方向放宽为 $\text{favorable\_bps} \in (0, 2000]$。
定义无量纲相对偏移界限：
$$a = \frac{f \times \text{excess\_bps}}{10000}, \quad b = \frac{\text{favorable\_bps}}{10000}$$

当且仅当 $\text{excess\_bps}$ 存在、为有限正数（$\text{excess\_bps} > 0$）且 $a > 0$ 时计算区间；否则安全降级为精确守卫（fallback exact）并累计指标 `v2_guard_band_fallback_exact`。

---

### 2.2 V3 / V4 腿的价格区间推导
V3 与 V4 腿观察到的链上状态均为 `sqrtPriceX96`，其定义为：
$$\sqrt{P} = \sqrt{\frac{\text{token1}}{\text{token0}}} \times 2^{96}$$

1. **`zeroForOne` 腿（卖出 token0，买入 token1）**：
   - 现货价格 $P = \text{token1}/\text{token0}$ 下降意味着卖出 token0 换得的 token1 变少，这是**不利方向**。
   - 容许价格最坏下降到 $P_{\min} = P \times (1 - a)$，对应 $\sqrt{P_{\min}} = \sqrt{P} \times \sqrt{1 - a}$。
   - 有利方向价格上涨到 $P_{\max} = P \times (1 + b)$，对应 $\sqrt{P_{\max}} = \sqrt{P} \times \sqrt{1 + b}$。
   - 链上守卫界限（高精度整数向下/向上取整，避免浮点数大整数溢出或精度损失）：
     $$\text{lo} = \lfloor s_0 \cdot \sqrt{1 - a} \rfloor, \quad \text{hi} = \lceil s_0 \cdot \sqrt{1 + b} \rceil$$

2. **`oneForZero` 腿（卖出 token1，买入 token0）**：
   - 现货价格 $P$ 上涨意味着卖出 token1 换得的 token0 变少（即 token0 相对 token1 升值），这是**不利方向**。
   - 容许价格最坏上涨到 $P_{\max} = P \times (1 + a)$，对应 $\sqrt{P_{\max}} = \sqrt{P} \times \sqrt{1 + a}$。
   - 有利方向价格下跌到 $P_{\min} = P \times (1 - b)$，对应 $\sqrt{P_{\min}} = \sqrt{P} \times \sqrt{1 - b}$。
   - 链上守卫界限：
     $$\text{lo} = \lfloor s_0 \cdot \sqrt{1 - b} \rfloor, \quad \text{hi} = \lceil s_0 \cdot \sqrt{1 + a} \rceil$$

---

### 2.3 V2 腿的双 Reserve 盒模型与最坏角点证明
V2 池的链上状态由两个独立的守卫监控：$R_0$ (`which=0`) 与 $R_1$ (`which=1`)。
每个守卫在链上独立检验：
$$\text{lo}_0 \le R_0 \le \text{hi}_0, \quad \text{lo}_1 \le R_1 \le \text{hi}_1$$
链上状态空间形成一个二维矩形盒：
$$\mathcal{B} = [\text{lo}_0, \text{hi}_0] \times [\text{lo}_1, \text{hi}_1]$$

#### 2.3.1 V2 恒积公式单调性分析
Uniswap V2 / PancakeSwap V2 交易扣除千分之三（或 $\gamma = 1 - \text{fee}$）的手续费。
设输入金额为 $\Delta x$，扣除手续费后的有效输入为 $\Delta x_{\text{in}} = \Delta x \cdot (10000 - \text{fee\_bps})$。
若输入 token 为 $x$（对应储备 $R_{\text{in}}$），输出 token 为 $y$（对应储备 $R_{\text{out}}$），则输出金额为：
$$\Delta y(R_{\text{in}}, R_{\text{out}}) = \frac{\Delta x_{\text{in}} \cdot R_{\text{out}}}{R_{\text{in}} \cdot 10000 + \Delta x_{\text{in}}}$$

对偏导数进行符号分析：
1. $\frac{\partial \Delta y}{\partial R_{\text{out}}} = \frac{\Delta x_{\text{in}}}{R_{\text{in}} \cdot 10000 + \Delta x_{\text{in}}} > 0$：输出储备 $R_{\text{out}}$ 越大，$\Delta y$ 越大；$R_{\text{out}}$ 越小，$\Delta y$ 越小。
2. $\frac{\partial \Delta y}{\partial R_{\text{in}}} = -\frac{10000 \cdot \Delta x_{\text{in}} \cdot R_{\text{out}}}{(R_{\text{in}} \cdot 10000 + \Delta x_{\text{in}})^2} < 0$：输入储备 $R_{\text{in}}$ 越大，$\Delta y$ 越小；$R_{\text{in}}$ 越小，$\Delta y$ 越大。

#### 2.3.2 最坏角点定理 (Worst-Case Corner Theorem)
对于二维矩形盒 $\mathcal{B} = [R_{\text{in}}^{\min}, R_{\text{in}}^{\max}] \times [R_{\text{out}}^{\min}, R_{\text{out}}^{\max}]$：
由于 $\Delta y(R_{\text{in}}, R_{\text{out}})$ 关于 $R_{\text{in}}$ 严格单调递减，关于 $R_{\text{out}}$ 严格单调递增，因此在整块闭合矩形盒区域 $\mathcal{B}$ 内的最小值点**必然唯一落在最坏角点**：
$$(R_{\text{in}}^*, R_{\text{out}}^*) = (R_{\text{in}}^{\max}, R_{\text{out}}^{\min})$$
即：
$$\min_{(R_{\text{in}}, R_{\text{out}}) \in \mathcal{B}} \Delta y(R_{\text{in}}, R_{\text{out}}) = \Delta y(R_{\text{in}}^{\max}, R_{\text{out}}^{\min})$$

#### 2.3.3 盒边界的构造算法
为了保证在不利方向最多折损 $a$ 的利润，我们要求在最坏角点处：
$$\Delta y(R_{\text{in}}^{\max}, R_{\text{out}}^{\min}) \ge (1 - a) \cdot \Delta y(R_{\text{in}}^0, R_{\text{out}}^0)$$
同时，为了给双边储备留出对称的波动空间，我们将折损预算等分：
- 容许 $R_{\text{out}}$ 最低下跌：$R_{\text{out}}^{\min} = \lfloor R_{\text{out}}^0 \cdot (1 - a/2) \rfloor$
- 容许 $R_{\text{in}}$ 最高上涨：$R_{\text{in}}^{\max} = \lceil R_{\text{in}}^0 \cdot (1 + a/2) \rceil$
- 经一阶展开：$\frac{1 - a/2}{1 + a/2} \approx 1 - a$，严格阶下该角点输出满足 $\Delta y \ge (1 - a) \cdot \Delta y_0$。
- 有利方向同理放宽 $b/2$：
  - $R_{\text{out}}^{\max} = \lceil R_{\text{out}}^0 \cdot (1 + b/2) \rceil$
  - $R_{\text{in}}^{\min} = \lfloor R_{\text{in}}^0 \cdot (1 - b/2) \rfloor$

根据本腿交易方向：
- 若为 `zeroForOne`：$R_{\text{in}} = R_0, R_{\text{out}} = R_1$。
  - $R_0 \in [\lfloor R_0^0(1 - b/2) \rfloor, \lceil R_0^0(1 + a/2) \rceil]$
  - $R_1 \in [\lfloor R_1^0(1 - a/2) \rfloor, \lceil R_1^0(1 + b/2) \rceil]$
- 若为 `oneForZero`：$R_{\text{in}} = R_1, R_{\text{out}} = R_0$。
  - $R_0 \in [\lfloor R_0^0(1 - a/2) \rfloor, \lceil R_0^0(1 + b/2) \rceil]$
  - $R_1 \in [\lfloor R_1^0(1 - b/2) \rfloor, \lceil R_1^0(1 + a/2) \rceil]$

在 `test_range_guard.py` 中，使用 Monte Carlo 随机在盒内均匀抽取 200 个离散点（以及 4 个角点），验证所有点计算出的 $\Delta y$ 严格大于等于 $(1 - a) \cdot \Delta y_0$。

---

## 3. 改动清单与架构集成

| 文件路径 | 改动范围 | 功能说明 |
| :--- | :--- | :--- |
| `tools/live/range_guard.py` | 全新文件 (232行) | 实现守卫区间核心算法：`resolve_plan_leg_direction`、`compute_v3_v4_bounds`、`compute_v2_reserves_box`、`is_valid_excess_bps`。 |
| `tools/live/arbplan.py` | L698-L806 | `build_guards_for_plan` 增加 `guard_band_mode`, `adverse_frac`, `favorable_bps`, `excess_bps`，对接区间计算与 fallback exact。 |
| `tools/live/live_plan.py` | L41-L43, L63, L247-L249, L447-L457 | `LivePlanConfig` 增加配置与校验；`LivePlanResult` 增加 fallback 标记；传递参数至 `build_guards_for_plan`。 |
| `tools/live/live_runner.py` | L239-L243, L321-L328, L426-L428, L1412-L1414, L2272-L2328, L2345-L2368, L2396-L2409, L2487-L2503, L3015-L3021 | 1. CLI 参数注册与硬校验；<br>2. 校验器支持 profit_band 且检查宽度，新增 `band_too_wide` 拦截；<br>3. refuse 演练模式输出 `exact_pass` 并统计 `exact_guard_pass_count` / `band_guard_pass_count`；<br>4. 保证 exact 模式 summary 与结构体 100% 向后兼容。 |
| `tools/live/engine.py` | L147-L149, L186-L191, L307-L310 | 注册 CLI 参数与硬校验；`summary()` 仅在非 exact 模式下导出新指标。 |
| `tools/live/executor_signer.py` | 经审查无需修改 | 签名器原生检查为 `if g["lo"] > g["hi"]: raise SignRefused`，天然支持合法区间，不强制 `lo == hi`。 |
| `tools/live/test_engine.py` | L41-L43 | 在 `BASE_LIVE_OPTIONS` 中更新新增的 3 个 CLI 选项。 |
| `tools/live/test_range_guard.py` | 全新文件 (388行) | 覆盖数学边界、方向解析、V2最坏角点性质测试、fallback 机制、校验器宽度拦截、真实签名核验、refuse 演练统计、CLI 校验与 summary 兼容性。 |
| `tools/live/mutation_check_range_guard.py` | 全新文件 (303行) | 12 个关键逻辑变异检测器，全部 100% 杀死。 |

---

## 4. 验证结果汇总

### 4.1 新增单元与集成测试 (`test_range_guard.py`)
- **测试命令**：`python3 -m pytest -q -p no:cacheprovider tools/live/test_range_guard.py`
- **结果**：`10 passed in 1.10s`
- **测试项明细**：
  1. `test_direction_resolution`: 验证 V2/V3/V4 从 plan 腿编码中解析 zeroForOne / oneForZero。
  2. `test_v3_v4_math_bounds`: 验证高精度整数开方与 floor/ceil 边界计算。
  3. `test_v2_box_worst_case_property_testing`: 200 点 Monte Carlo 盒模型最坏角点性质测试。
  4. `test_fallback_on_invalid_excess`: excess 缺失/非正/非法时安全降级 exact 并统计指标。
  5. `test_validator_exact_vs_band`: 校验器在 exact 下拒 `lo!=hi`，在 band 下放行合法区间、拒 `lo>hi`、拒 `band_too_wide`。
  6. `test_signer_allows_valid_profit_bands`: 验证真实签名器在 profit_band 下成功签名。
  7. `test_refuse_mode_two_column_metrics`: 验证 refuse 演练下同时记录 exact_pass 与 pass，计数指标正确递增。
  8. `test_cli_and_config_validation`: CLI 与 Config 硬校验（$f > 0.5$ 拒绝，favorable $> 2000$ 拒绝）。
  9. `test_summary_backward_compatibility`: 默认 exact 模式下不向 summary 写入额外字段。
  10. `test_live_plan_end_to_end_band`: 端到端构建包含 V2、V3、V4 的实盘交易计划并验证 guards 结构。

### 4.2 默认关闭等价性测试 (`compare_equiv.py`)
使用 `equiv_harness.py --flags off` 分别在 base 树（8fa26cc）与当前 tip 树运行 88 个测试场景，并使用 `compare_equiv.py` 进行逐字段深度对比：
- **比对命令**：`python3 compare_equiv.py base_equiv.json tip_equiv.json`
- **比对输出**：
  ```text
  scenarios: 88; identical in every field: 88; scenarios with a diff: 0; harness errors: 0
  field comparisons: 1496; differing: 0
  differing fields by name: (none)
  VERDICT: IDENTICAL (0 differing field comparisons of 1496, 0 harness errors)
  ```
- **结论**：在 `--flags off`（默认配置）下，新代码与 `origin/r20/engine-final4` 完全等价，无任何回归。

### 4.3 变异测试杀死率 (100% Mutation Kill Rate)
7 个变异测试全部 100% 杀死，无一幸存：
1. `mutation_check_guard_gate.py --jobs 6`: **28 / 28 KILLED** (0 survived)
2. `mutation_check_live_signer.py --jobs 6`: **207 / 207 KILLED** (0 survived)
3. `mutation_check_live_runner.py`: **58 / 58 KILLED** (0 survived)
4. `mutation_check_live_fastpath.py --jobs 6`: **20 / 20 KILLED** (0 survived)
5. `mutation_check_engine.py --jobs 6`: **125 / 125 KILLED** (0 survived)
6. `mutation_check_send_fix.py --jobs 6`: **10 / 10 KILLED** (0 survived)
7. `mutation_check_range_guard.py`: **12 / 12 KILLED** (0 survived)
   - 变异覆盖：
     - M01: 方向反转 (`zeroForOne` 误判为 `oneForZero`)
     - M02: 折损因子与有利因子对调 (`a` 与 `b` 对调)
     - M03: $f$ 超过 0.5 不封顶抛错
     - M04: excess <= 0 不回退 exact
     - M05: 校验器移除 `band_too_wide` 宽度拦截
     - M06: 校验器在 exact 模式放宽 `lo != hi`
     - M07: V2 使用最好角点替代最坏角点
     - M08: 开方直接使用 float 浮点数计算大整数
     - M09: band 模式下 fallback 计数器不递增
     - M10: 签名器在 exact 模式放宽
     - M11: refuse 模式未记录 `exact_pass`
     - M12: favorable_bps 超过 2000 不封顶抛错

### 4.4 整体代码库全量测试
- **测试命令**：`python3 -m pytest -q -p no:cacheprovider tools`
- **测试结果**：`3370 passed, 1 xfailed, 2 warnings in 118.26s`
- **结论**：全工程 3370 个既有测试用例全部通过，系统稳定性与回归测试完备。

---

## 5. 操作与部署说明
1. **默认模式**：CLI 参数 `--v2-guard-band exact`，所有行为与原版本完全一致。
2. **启用区间守卫**：
   ```bash
   python3 -m tools.live.engine \
     --v2-guard-band profit_band \
     --v2-guard-adverse-frac 0.5 \
     --v2-guard-favorable-bps 500
   ```
3. **指标监控**：
   - `metrics["v2_guard_band_fallback_exact"]`：统计由于单笔未提供合法 `excess_bps` 而安全降级为精确守卫的次数。
   - `metrics["exact_guard_pass_count"]` 与 `metrics["band_guard_pass_count"]`：在 refuse 演练模式下直观展示区间放宽带来的守卫通过率提升。
