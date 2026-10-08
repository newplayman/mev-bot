# T007s Gas 预算校准与分布诊断报告

## 1. 诊断背景与测量范围

本诊断针对当前套利计划器（Planner）参数与真实执行模拟中的 Gas 消耗分布进行独立离线严格校验。

- **源版本锚定**：Commit `9c6884f0f1c923ffa84c197da8913b9856125939`
  - `rh_plan/src/abi.rs` SHA256: `8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344`
  - `rh_plan/src/math.rs` SHA256: `8ffebc14b2917bc16961afb5af5d1dcc4ae7df30f89a389dd4e2de2f5933cf7a`
  - `rh_engine/src/order_adapter.rs` SHA256: `bbc50809ac9dea95eed184f13c8a4dc1d11bb9a5179a2d70459075626fed0a41`
- **测量基线事实**：
  - 输入源：`baseline_p4_stopped`（P4 进程已处于停止状态 `STOPPED`，进程停止时间戳为 `1791427354.8268785`，实测有效推进时间 `engine_valid_progress_seconds = 1434.6721148439974`，不可采用快照就绪时刻 `1492.282s` 作为存活窗口；因缺失 inner final / fillsim footer，标明 `formal_complete = False`）。
  - 所有 52 个已构建计划（`plan_built`）在运行时均因 `Gate GovernorNotOk` 未发起链上真实广播。
  - **样本范围限定**：所选 52 个计划范围来自检测到的 78 个候选，排除了 26 个在 pre-plan 过滤阶段被拒绝的候选；本诊断不进行反事实重构，绝不声称 closed all gas risks。

---

## 2. 独立严格 104 次调用 RawJoin 与完整性核验

对 52 个已构建计划在 Offset 1 与 Offset 2 下的共 104 次 fillsim 模拟调用，与 tracegas sidecar 事件进行逐条独立匹配：

- **6 项全等匹配键**：
  1. `call_data_sha256`: `SHA256(calldata.encode("utf-8"))` 全等
  2. `block_hash`: `fillsim.target_block_hash` == `tracegas.block_hash` 全等
  3. `from`: `fillsim.from` == `tracegas.from` 全等
  4. `to`: `fillsim.to` == `tracegas.to` 全等
  5. `gas_limit_raw`: `fillsim.gas` == `tracegas.gas_limit_raw` 全等
  6. `value`: `fillsim.value` == `tracegas.value` 全等
- **严格判据与校验结果**：
  - `rawrootgasHEX == typedINT <= requestgas <= 2,000,000`: 104/104 笔严格通过校验，未出现越界或类型异常。
  - `RPC canonical exact True`: 104/104 笔包含 `require_canonical = True`、`rpc_ok = True`、`gas_status = VALID`，无顶层错误或 trace 异常。
  - 重复键/歧义检查：未发现重复冲突键（`UNKNOWN = 0`）。
  - **总连接判定**：总调用数=104/104, 严格匹配=104/104, UNKNOWN计数=0, RPC真值=True，判据判定为【完整通过】。

---

## 3. Gas 参数对比与分布核算（Offset 独立核算，严禁相加）

### 3.1 参数基准定义
- **Request Gas Cap**：`910,000`（即签署交易上限 `fast_gas_limit(700000, 0, 1.3) = 910,000`，仅作为交易 Cap，非执行消耗预估）。
- **Planner 参数**：`gas_limit_est = 700,000`，`gas_buffer = 1.5`（由 `order_adapter` 传入 `rh_plan` 计算未乘倍率的 `minProfit` 底限）。
- **Pipeline 历史经验值**：`gas_estimate = 474,834`（Lane-E 历史套利回执中位值）。

### 3.2 Offset 1 独立核算结果（E=40, S=12, UNKNOWN=0）
- **ArbExecuted 消耗分布 (n=40, 策略认证=True)**：
  - 最小值：`286,232` gas
  - 最大值：`540,405` gas
  - 中位数：`389,152` gas
  - Nearest-Rank p95：`535,003` gas
  - Nearest-Rank p99：`540,405` gas
- **与计划器参数 700,000 对比**：
  - 差值：`700,000 - 389,152 = +310,848` gas（高估 +44.41%）
  - 盈余中位费用（以 declared gas_price_wei 与 ETH/USD 计算）：中位正向盈余达 `310,848` gas，判据判定为【计划器参数显著保守】。
- **与流水线经验值 474,834 对比**：
  - 差值：`474,834 - 389,152 = +85,682` gas（高估 +18.04%）
  - 风险提示：虽中位数为盈余，但 p95 (`535,003`) 与最大值 (`540,405`) 超过流水线经验估计 `474,834`，超出差值最高达 `65,571` gas。
- **ArbSkipped 消耗分布 (n=12, 策略认证=True)**：
  - 最小值：`44,753` gas，最大值：`50,947` gas，中位数：`45,206` gas，p95：`50,947` gas。

### 3.3 Offset 2 独立核算结果（E=31, S=21, UNKNOWN=0）
- **ArbExecuted 消耗分布 (n=31, 策略认证=True)**：
  - 最小值：`286,290` gas
  - 最大值：`540,405` gas
  - 中位数：`454,555` gas
  - Nearest-Rank p95：`540,405` gas
  - Nearest-Rank p99：`540,405` gas
- **与计划器参数 700,000 对比**：
  - 差值：`700,000 - 454,555 = +245,445` gas（高估 +35.06%）
  - 判据判定为【计划器参数显著保守】。
- **与流水线经验值 474,834 对比**：
  - 差值：`474,834 - 454,555 = +20,279` gas（高估 +4.27%）
  - 风险提示：Offset 2 下 p95 与最大值均达到 `540,405` gas，超出经验估计 `474,834` 达 `65,571` gas (+13.81%)。
- **ArbSkipped 消耗分布 (n=21, 策略认证=True)**：
  - 最小值：`44,753` gas，最大值：`54,366` gas，中位数：`45,720` gas，p95：`54,366` gas。

---

## 4. 诊断公式与当前最低地板（Min Profit Floor）对比

依据 9c `rh_plan/src/math.rs`：
$$\text{required\_usd} = \left(\frac{\text{estimate} \times \text{gas\_price\_wei}}{10^{18}} \times \text{eth\_usd}\right) \times \text{gas\_buffer} + \text{tax\_cost\_usd} + \text{target\_net\_usd}$$
$$\text{raw\_min\_profit} = \left\lceil \frac{\text{required\_usd}}{\text{quote\_token\_usd}} \times 10^{\text{decimals}} \right\rceil$$

对于 71 笔已知 `rawExecuted` 事件，将事件中实际观测到的原始毛利 `rawobservedgross`（`realized_profit_quote_raw`）与以下三类门槛进行逐笔对比：
1. **当前声明底限（`declaredcurrentminfloor`）**：采用计划器参数 `estimate = 700,000`，`gas_buffer = 1.5`，`target_net_usd = 0.03` 计算。所有 71 笔执行样本的 `rawobservedgross` 均大于等于该门槛，差值在 `+3,117,257,864,759,027` 至 `+130,223,116,808,900,228` quote 原始单位之间。
2. **假想当笔实际消耗地板（`floor_actual_rootgas`）**：将 `estimate` 替换为当笔调用的真实 `root_gas_used`。由于实际消耗中位数低于 700k，此假想地板平均下降约 35%~44%，但仅为诊断折算，不代表调整后可增加净利。
3. **假想 p95 样本分位数地板（`floor_p95_rootgas`）**：将 `estimate` 替换为样本 p95 消耗（Offset 1 为 `535,003`，Offset 2 为 `540,405`）。此地板相比 700k 地板下降约 23%，但覆盖了 95% 的样本峰值。

> [!CAUTION]
> **严格边界声明**：
> 1. **严禁修改冻结配置**：不得据此改动任何部署、运行配置或代码常数；
> 2. **严禁假设挽回缺失候选**：不得假设改小 gas estimate 或降低 minProfit 地板就能捕获 pre-plan 中排除的 26 个候选或 22 个未命中机会；
> 3. **统计性质局限**：所选的分位数阈值（p95/p99）严格限定于当前 52 个计划样本，非未来链上执行的确定性上界或保证；
> 4. **未包含链上真实成本**：真实 L1 Data Fee、实际执行 EV、真实链上支付保持 UNKNOWN；模拟 root gas 绝非真实交易回执（receipt）消耗。

---

## 5. 判据退化（DEGENERATE）报告

在样本量细分切片中，严格执行判据退化熔断：
- **退化判定标准**：样本量 $n < 5$ 的切片保留统计数字，但显式标记为 `DEGENERATE`，且其 `policy_certified = False`，完全排除出策略认证与总判决。
- **实测退化切片统计**：
  - 在 Offset 1 中：Route `0x5fc5360d...->0x39dbed3a...` 样本数 $n=2 < 5$（标为 DEGENERATE）；Size 档 `10000_usd` 样本数 $n=1 < 5$（标为 DEGENERATE）。
  - 在 Offset 2 中：Route `0x5fc5360d...->0x39dbed3a...` 样本数 $n=1 < 5$（标为 DEGENERATE）。
  - 所有退化分层均已在 summary 字典中隔离，未混入大样本裁决。

---

## 6. 单元测试与回归套件交付证明

在 `test_t007_gas_budget.py` 中实现了 10 组完整严格测试，包含：
1. `test_float_bool_gas_rejection`: 浮点数与布尔值注入严格拦截
2. `test_gas_above_gas_limit_and_cap`: 超过 request cap 或 2M 上限拦截
3. `test_typed_rpc_canonical_validation`: RPC 规范真值验证
4. `test_reordered_sidecar_join`: 乱序输入 100% 正确连接验证
5. `test_full_identity_mismatch`: 扰动 6 项全等键严格拒绝并判定 UNKNOWN
6. `test_duplicate_conflict_rejection`: 重复冲突键严格标记 UNKNOWN
7. `test_missing_price_and_units_no_default`: 缺少价格/精度绝不默认 1/0/18
8. `test_singleton_and_small_sample_degenerate`: $n=1$ 与 $n=4$ 样本显式标记 DEGENERATE
9. `test_compute_gross_min_profit_math`: source9c 整数与 ceil 精度完全对齐
10. `test_end_to_end_real_baseline_execution`: 真实 104 次调用端到端回归测试

**测试结果**：`10 passed in 0.05s`（全部通过）。
