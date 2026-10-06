# P4-pre (e) Rust 发送链 Gas / Fee / L1 成本模型对齐报告

## 1. 概述与目标

在 P4-pre (e) 阶段，核心任务是对齐 Rust 热路径发送链（`rh_plan`、`rh_submit`、`rh_signer`）与线上 Python 参考实现（commit `8eef5af`，桥接分支 `origin/r20/hotpath-bridge`）中的 Gas、Fee、L1 数据成本及花费上限（spend cap）结算模型，补齐 Rust 侧缺失的模型与校验逻辑，并通过离线黄金向量（≥200 组）和收据样本实现 bit-exact 的严格对齐。

### 安全约束遵守记录
1. **私钥安全**：测试全流程使用虚拟密钥与确定性签名，无任何真实私钥。
2. **网络隔离**：测试严格限制在 loopback 离线回环，无任何外部公网连接与真实 Sequencer 连接。
3. **架构安全不变式**：严格维持 Gate / Permit / 发送前日记持久化（journal-before-send）/ M4 测试 Mock 隔离（`build.rs` release 编译防护与 `check_no_test_symbols.sh` 符号扫描）/ H1 路径防护；release 构建中不含任何测试后门。

---

## 2. 费用与 Gas 数量对齐表（MATCH / DIFF / MISSING）

下表列出 Rust 与 Python（commit `8eef5af`）两端在每一个 Gas/Fee 关键数量上的具体文件和代码行对照，并标明初始状态与补齐后的对齐状态：

| 费用 / Gas 数量项 | Python 侧基准 (commit 8eef5af) | Rust 侧实现 (rh_plan / rh_submit) | 状态 | 说明与对齐动作 |
| :--- | :--- | :--- | :--- | :--- |
| **gas_limit (评估与定额)** | `tools/live/live_plan.py:100,135,358`<br>`tools/live/live_runner.py:2636,2707-2711` | `rh_plan/src/types.rs:6,132`<br>`rh_plan/src/plan.rs:79-84`<br>`rh_plan/src/math.rs:195-199`<br>`rh_submit/src/gas_model.rs:9,30-34` | **MATCH** | 基准预估值均为 700,000；快路径固定 Gas 算法 `max(1, ceil((gas_limit_est + extra_gas) * multiplier))` 已在 Rust 补齐 `fast_gas_limit`，测试 420 组向量 100% bit-exact。 |
| **gas_limit 签名上限** | `tools/live/executor_signer.py:343,370,721` | `rh_signer/src/signer.rs:13,18,592` | **MATCH** | 默认上限 3,000,000，绝对上限 10,000,000，范围校验 `0 < gas <= max_gas_limit` 完全一致。 |
| **v2_guard_residual_gas 扣除模式** | `tools/live/live_plan.py:152,519-524` | `rh_plan/src/types.rs:146,183`<br>`rh_plan/src/math.rs:170-182` | **MATCH** | 均支持 `"once"` 与 `"double"` 两种模式：once 模式下 residual 不扣除 gas_cost_raw（已含在 min_profit），double 模式扣除。370/370 golden 完全一致。 |
| **max_fee_per_gas** | `tools/live/live_runner.py:121,204,2538`<br>`tools/live/executor_signer.py:344,372,721` | `rh_plan/src/math.rs:205-208`<br>`rh_submit/src/gas_model.rs:12,38-41`<br>`rh_signer/src/signer.rs:14,19,595` | **DIFF -> MATCH** | Python 默认按 `multiplier = 2.0`（允许动态）计算 `max(1, ceil(gas_price * multiplier))`；Rust 原先缺失倍数换算函数，现已补齐 `compute_max_fee_per_gas`；签名上限（默认 1 gwei，绝对上限 5 gwei）两端一致。 |
| **max_priority_fee_per_gas** | `tools/live/live_submit_adapter.py:204`<br>`tools/live/live_submitter.py:1207`<br>`tools/live/executor_signer.py:756` | `rh_submit/src/types.rs:116-128`<br>`rh_signer/src/signer.rs:598-600` | **DIFF -> MATCH** | 在 Arbitrum Nitro 上优先费为 0。Python 显式传 `max_priority_fee_per_gas = 0`；Rust 此前在缺省时错误降级回 `max_fee_per_gas`，现已修正为默认 `0`，满足 `0 <= max_prio <= max_fee` 且与链上模型一致。 |
| **基础费来源 (Base Fee Source & Cache)** | `tools/live/live_runner.py:119,384-389,2153-2188`<br>`tools/live/engine.py:465,569` | `rh_submit/src/gas_model.rs:18,24-34,36-47` | **MISSING -> MATCH** | Python 实现 Gas Price Cache，TTL = 2.0s，`--gas-price-stale-ok-s` 支持 3.0s~15.0s（需 `multiplier >= 1.5`）。Rust 发送链原先缺失缓存过期判据，现已在 `gas_model.rs` 实现 `eval_gas_price_cache` 及参数校验，覆盖 120 组边界向量 bit-exact。 |
| **L1 数据费预估 (Arbitrum Nitro / ArbGasInfo)** | `tools/live/LIVE_CORE_NOTES.md:16`<br>`tools/live/receipt_ledger.py:15,631`<br>`tools/shadow/shadow_order.py:156` | `rh_plan/src/math.rs:104`<br>`rh_submit/src/gas_model.rs:278-300` | **MATCH** | 在 Arbitrum Nitro 架构下，L1 数据费由 Sequencer 直接折算为 L2 燃气消耗量并包含在 `gasUsed` 内（`gasUsedForL1` 仅为子集并在收据中审计记录），**不重复加算**。两端均统一遵循此不变式。 |
| **worst_case_wei 开销上限** | `tools/live/live_runner.py:2640,2906`<br>`tools/live/live_submitter.py:1113` | `rh_plan/src/math.rs:211-213`<br>`rh_submit/src/types.rs:180-183`<br>`rh_submit/src/gas_model.rs:43-45` | **MATCH** | 严格等于 `gas_limit * max_fee_per_gas`。两端公式与数值溢出保护完全一致。 |
| **累计花费上限检查 (max_spend_wei)** | `tools/live/live_submitter.py:396,1124`<br>`origin/r20/hotpath-bridge:tools/live/hotpath_bridge.py:618,1178` | `rh_submit/src/gas_model.rs:20,22,118-128` | **MISSING -> MATCH** | 发送前检查 `spent_upper + worst_wei <= max_spend_wei`，超限则拒发。Rust 补齐 `check_spend_cap` 及 `SpendCapTracker`，测试 75 组向量 bit-exact。 |
| **实际花费结算 (spend_cap_settle_actual)** | `tools/live/live_submitter.py:411,1532-1558`<br>`tools/live/LIVE_CORE_NOTES.md:20-43` | `rh_submit/src/gas_model.rs:55-115,130-185` | **MISSING -> MATCH** | 模式为 `"off"` 时累计 worst 且不回退；模式为 `"on"` 时：必须 `gas_used > 0 && effective_gas_price > 0`（否则报 `malformed_receipt` 停机）；必须 `actual <= worst`（`actual > worst` 报 `malformed_receipt` 停机，不负向退款）；验证 `new_spent = spent_upper - diff >= 0`（否则报 `spend_settle_negative` 停机）；合法时将 `diff = worst - actual` 冲回 `spent_upper`。Rust 完整移植此状态机。 |
| **利润门禁使用的 Gas USD 成本** | `tools/live/live_plan.py:23,233`<br>`tools/live/live_runner.py:2641` | `rh_plan/src/math.rs:104,115`<br>`rh_plan/src/plan.rs:304` | **MATCH** | 成本折算公式 `(gas_limit * gas_price / 1e18) * eth_usd`，并乘以 `gas_buffer` 计算 `min_profit_raw`，两端纯大数有理数精度 bit-exact 对齐。 |
| **收据结算 gas_spent_wei** | `tools/live/receipt_ledger.py:134,162-163`<br>`tools/live/live_submitter.py:1530`<br>`origin/r20/hotpath-bridge:tools/live/hotpath_bridge.py:885,891-898` | `rh_submit/src/gas_model.rs:218-300`<br>`rh_submit/tests/test_receipt_settlement.rs` | **MISSING -> MATCH** | `gas_spent_wei = gas_used * effective_gas_price`。Rust 补齐 `parse_receipt_json` 与收据字段规范化（支持 16 进制与 10 进制），已通过真实链上收据、测试环境收据与 Mock 收据 11 组样本完全一致验证。 |

---

## 3. 移植与补齐内容详细说明

### 3.1 `rh_plan::math` 纯计算函数补齐
在 `rh_plan/src/math.rs` 中增加了以下与 Python 完全等价的计算函数：
- `fast_gas_limit(gas_limit_est: u64, extra_gas: u64, multiplier: f64) -> u64`:
  严格对应 Python `max(1, math.ceil((gas_limit_est + extra_gas) * multiplier))`。
- `compute_max_fee_per_gas(gas_price_wei: u128, multiplier: f64) -> u128`:
  严格对应 Python `max(1, math.ceil(gas_price_wei * multiplier))`。
- `worst_case_wei(gas_limit: u64, max_fee_per_gas: u128) -> u128`:
  饱和乘法计算 `(gas_limit as u128).saturating_mul(max_fee_per_gas)`。

### 3.2 `rh_submit::gas_model` 模块
新增 `rh_submit/src/gas_model.rs`，承载完整的气费、缓存、开销上限与收据结算逻辑：
1. **GasPriceCache 决策器**：
   - `eval_gas_price_cache(age_s: f64, stale_ok_s: f64) -> GasPriceCacheDecision`
   - 当 `age_s < 2.0s` 时返回 `CacheHit`；
   - 当 `2.0s <= age_s <= stale_ok_s` 时返回 `StaleServedAsyncRefresh`；
   - 否则返回 `SyncFallback`。
   - `validate_gas_price_stale_ok(stale_ok_s, max_fee_multiplier)`：校验取值范围（0 或 3.0~15.0）与保护倍数（`max_fee_multiplier >= 1.5`）。
2. **SpendCapTracker 状态机与防越界结算**：
   - 支持 `SpendCapMode::Off` 与 `SpendCapMode::On`。
   - `check_spend_cap`：执行 `spent_upper + worst <= max_spend_wei` 断言。
   - `settle_spend`：
     - 若 `mode == On`，校验 `gas_used > 0 && effective_gas_price > 0`，否则报 `MalformedReceipt`；
     - 若 `actual_cost > worst`，报 `MalformedReceipt` 并停机，不负向退款；
     - 若 `diff > spent_upper`，报 `SpendSettleNegative` 并停机；
     - 正常情况冲减 `spent_upper -= diff`。
3. **ParsedReceipt 与收据反序列化器**：
   - `parse_receipt_json`：兼顾各 RPC 节点返回格式（`0x` 前缀十六进制与十进制字符串、数值类型）；
   - 提取 `gasUsed`, `effectiveGasPrice`, `status`, `gasUsedForL1`, `blockNumber`；
   - 计算 `gas_spent_wei = gas_used * effective_gas_price`；
   - 注意：代码中**没有**对 `gasUsedForL1 <= gasUsed` 的强制断言（`parse_receipt_json` 只解析并保存该字段；仅在测试夹具上观察到该关系成立）。此前版本的本句描述为“强制断言”，与代码不符，已更正。

### 3.3 `rh_submit::types::SubmitInput` 解析修正
在 `rh_submit/src/types.rs` 中：
- `max_priority_fee_per_gas` 默认缺省值由原先错误的 `max_fee_per_gas` 改为 `0`（与 Arbitrum Nitro 规范及 `tools/live/live_submit_adapter.py:204` 严格对齐）。
- 扩展了 `gas_price_wei`、`gas_limit`、`max_fee_per_gas`、`max_priority_fee_per_gas` 对十六进制字符串（如 `"0x3b9aca00"`）的无缝解析能力。

---

## 4. 黄金测试向量（Golden Vectors）生成与验证结果

通过运行 `tools/live/gen_gas_vectors.py` 生成包含 799 组测试用例的黄金文件 `tools/live/golden/gas_vectors_8eef5af.jsonl`。

### 向量来源（provenance，如实说明）
每条向量带 `provenance` 字段。当前生成器（P4e-3 item 6 之后）用 `git archive 8eef5af tools` 解出 8eef5af 的 `tools/` 树并从中 import 真实模块，实际**调用**以下 Python 原版函数（需要实例的方法用最小属性 stub 作为 `self`）：
- `LiveRunner._fast_gas_limit`（live_runner.py:2707-2711）→ fast_gas_limit 420 条
- `LiveRunner._gas_price`（live_runner.py:2153 起）→ gas_price_cache 120 条
- `LiveSubmitter._check_caps_and_charge`（live_submitter.py:1110 起，live 模式、无 Governor）→ spend_cap_check 75 条
- `LiveSubmitter._poll_receipt_locked`（live_submitter.py:1496 起）→ spend_settlement 13 + spend_settlement_parametric 40 条
- `receipt_ledger.normalize_receipt` → receipt_normalization 11 条
以上 executed = 679 条。**仍为手抄公式（transcribed）的只有 `max_fee_per_gas` 120 条**：其公式 `max(1, math.ceil(gas_price * cfg.max_fee_multiplier))`（live_runner.py:2538）是大函数内的内联表达式，无法单独调用。
历史：e0b0f68 / 45ebe66 版本的生成器只有 `normalize_receipt` 这 11 条是真调用，其余 788 条为手抄公式，而本节原文称“抽取 Python 原版实现”，该表述不实，现已更正。
切换为真调用后重新生成：799 条中与旧（手抄）版本不同的向量数 = 0（忽略新增的 provenance 字段），即手抄公式在这 799 条上与真实代码输出一致（差异 0）。
部分字段是对真实输出的算术派生（生成器内标注 DERIVED：`reason`、`actual_cost_wei`、`diff`、halt_reason 的拼接），不是 Python 直接返回。

### 向量覆盖分布
- `fast_gas_limit`: 420 组（覆盖 base gas limit 1 ~ 3,000,000，额外 gas 0 ~ 65,000，倍数 1.0 ~ 2.0）
- `max_fee_per_gas`: 120 组（覆盖 base fee 1 wei ~ 50 gwei 极值峰值，倍数 1.0 ~ 3.0）
- `gas_price_cache`: 120 组（覆盖年龄 0.0s ~ 60.0s，stale_ok 窗口 0.0s ~ 15.0s 及 2.0s 临界边界）
- `spend_cap_check`: 75 组（覆盖空载、顶格等于 cap、超限 1 wei、多档位上限）
- `spend_settlement`: 13 组（覆盖 on/off 模式、相等、溢出停机、0 gas 停机、负向回退停机）
- `spend_settlement_parametric`: 40 组（大范围参数化退款测试）
- `receipt_normalization_synthetic`: 8 组（十六进制与十进制混合收据）
- `receipt_normalization_real`: 3 组（线下真实 Arbitrum 交易收据）

### Rust 端执行测试（`cargo test --test test_gas_vectors`）结果
```
=== TEST GAS VECTORS REPORT ===
Total vector cases evaluated: 799
Passed cases: 799
Failed cases: 0
Degeneracy status (< 200): VALID
Category Breakdown:
  - fast_gas_limit: passed 420 / total 420 (diff = 0)
  - max_fee_per_gas: passed 120 / total 120 (diff = 0)
  - gas_price_cache: passed 120 / total 120 (diff = 0)
  - spend_cap_check: passed 75 / total 75 (diff = 0)
  - spend_settlement: passed 13 / total 13 (diff = 0)
  - spend_settlement_parametric: passed 40 / total 40 (diff = 0)
  - receipt_normalization_synthetic: passed 8 / total 8 (diff = 0)
  - receipt_normalization_real: passed 3 / total 3 (diff = 0)
test test_reconcile_gas_vectors ... ok
```
**结果裁决**：799 / 799 全数通过，所有整数位实现 bit-exact，无任何精度偏差。

---

## 5. 收据与 L1 费用结算对齐测试

针对收据 → `gas_spent_wei` 结算，在 `rh_submit/tests/test_receipt_settlement.rs` 中进行了多源对比：

### 5.1 样本详情与计算对账
1. **Mock Bridge Receipts（源自 `test_mock_receipt_bridge.py`）**：
   - 成功交易：`gasUsed = 21,000`, `effectiveGasPrice = 1,000,000,000` -> `gas_spent_wei = 21,000,000,000,000` (status = 1) -> 差值 = 0
   - 跳过交易：`gasUsed = 21,000`, `effectiveGasPrice = 1,000,000,000` -> `gas_spent_wei = 21,000,000,000,000` (status = 1) -> 差值 = 0
   - 失败交易：`gasUsed = 21,000`, `effectiveGasPrice = 1,000,000,000` -> `gas_spent_wei = 21,000,000,000,000` (status = 0) -> 差值 = 0
2. **真实链上收据（`tests/fixtures/latency_curve/receipts/`）**：
   - `0x38ba6091...json`：`gasUsed = 839,384`, `effectiveGasPrice = 51,650,000` -> `gas_spent_wei = 43,354,183,600,000` (status = 1, L1 = 0) -> 差值 = 0
   - `0x9cdf0d39...json`：`gasUsed = 995,873`, `effectiveGasPrice = 56,206,000` -> `gas_spent_wei = 55,974,037,838,000` (status = 1, L1 = 0) -> 差值 = 0
   - `0xd08bc82f...json`：`gasUsed = 1,185,129`, `effectiveGasPrice = 51,550,000` -> `gas_spent_wei = 61,093,399,950,000` (status = 1, L1 = 0) -> 差值 = 0
3. **历史账本结算收据（`tools/live/testdata/sample_state/ledger/receipt_ledger.jsonl`）**：
   - `0x33461d09...`：`gasUsed = 45,630`, `effectiveGasPrice = 28,254,000` -> `gas_spent_wei = 1,289,230,020,000` (status = 1, L1 = 150) -> 差值 = 0
   - `0xa7b7b8c8...`：`gasUsed = 45,961`, `effectiveGasPrice = 28,220,000` -> `gas_spent_wei = 1,297,019,420,000` (status = 1, L1 = 764) -> 差值 = 0
4. **Arbitrum Nitro L1 子集不变式验证**：
   - 验证了多组 `gasUsedForL1 > 0` 的情况，确认 `gas_spent_wei` 恒等于 `gasUsed * effectiveGasPrice`，且 `gasUsedForL1 <= gasUsed`，L1 费用未被二次叠加。

### 测试执行结果
```
=== RECEIPT GAS SETTLEMENT TEST REPORT ===
Total receipt checks: 11
Passed checks: 11
Failed checks: 0
Degeneracy status (< 8): VALID
test test_receipt_gas_spent_settlement_parity ... ok
```
**结果裁决**：11 / 11 样本通过，无任何字段或数值不匹配。

---

## 6. 防伪造自检报告（Anti-Fabrication Compliance）

严格执行指令规定的三大防伪造原则：
1. **结论由判据变量动态组装**：
   测试用例中的结论字符串由 `passed_cases == total_cases`、`diff == 0` 以及 `is_degenerate` 判定标志拼装生成，脚本与测试代码中无任何硬编码的“无条件通过”伪造字符串。
2. **拒绝形容词替代计算**：
   每一项比较均展示了精确数值、期望值与差值（例如：`diff = act - exp = 0`，差值严格为 0）。
3. **退化条件检测**：
   - 向量测试设置了 `total_cases < 200` 退化熔断，实测 `total_cases = 799`，状态为 `VALID`；
   - 收据对齐测试设置了 `total_checks < 8` 退化熔断，实测 `total_checks = 11`，状态为 `VALID`。
   - 两个测试均非退化样本，判定结果真实有效。

---

## 7. P4e-3 修订：接线、上限强制与更正（本节覆盖前文冲突之处）

### 7.1 常量更正（对照 8eef5af，已核对）
| 常量 | 旧 Rust 值 | Python 8eef5af | 现 Rust |
| :--- | :--- | :--- | :--- |
| `ABSOLUTE_MAX_SPEND_WEI` | 1e18 | `live_submitter.py:118` `ABSOLUTE_MAX_SPEND_WEI = 10**16` | 1e16（`rh_ctl::gas_settle`，`rh_submit::gas_model` 重导出） |
| `DEFAULT_MAX_SPEND_WEI` | 1e15 | `live_submitter.py:117` `DEFAULT_MAX_SPEND_WEI = 5 * 10**15` | 5e15 |
| `DEFAULT_GAS_LIMIT_MULTIPLIER` | 1.0 | `live_runner.py:120` `DEFAULT_GAS_LIMIT_MULTIPLIER = 1.3` | 1.3 |
倍数校验（`live_runner.py:464-467`）已移植为 `gas_model::validate_multipliers`：`max_fee_multiplier` 须为有限数，且两倍数均须 `>= 1.0`；比 Python 更严之处：`gas_limit_multiplier` 也须有限（Python 对 +inf 放行，用到 `math.ceil(inf)` 时才抛 OverflowError）。第 2 节表中对应“MATCH”行的常量与出处以本节为准。

### 7.2 现已在生产路径强制的规则
- 每单 gas 上限：`Gate::check_and_reserve` 对 `worst_case_wei > lease.max_gas_wei_per_order` 拒单（Python `live_submitter.py:1133`）。
- 收据 gas > worst 或 == 0：`OutcomeTracker::report_outcome` 返回错误，Gate 停机（fail-closed）、订单保持在途（Python `:1535-1547`、`in_flight=None` 仅在 `:1559`）。
- lease `max_spend_wei` 须 `0 < x <= 1e16`，`max_gas_wei_per_order` 须 `> 0`（后者为 Rust 额外的 fail-closed 约束，Python 无对应项），否则 `grant_lease` 拒绝且不改变现有 lease 状态。
- 无收据结局（`NotIncluded` / `ExpiredUnknown`）：记账 gas 由 `settle_order_gas` 决定，恒为 worst、退款 0，忽略调用方传入的值。**有意与 Python `receipt_ledger.settle_not_included`（记 0 gas）不同**：rh_ctl 的 `NotIncluded` 也用于发送后失败，无法证明未上链，故保守记满 worst。
- `SubmitInput::from_json`（`rh_ctl_harness` 的生产路径入口）：校验倍数；`gas_limit` 缺省而仅有 `gas_limit_est` 时按 `fast_gas_limit` 乘 1.3；`max_fee_per_gas` 缺省时按 `compute_max_fee_per_gas`（默认 2.0）而不是直接用 gas price；worst case 经 `gas_model::worst_case_wei`。

### 7.3 仍然未接入生产路径 / 未覆盖（open）
- `gas_model::{SpendCapTracker, check_spend_cap, settle_spend, eval_gas_price_cache, parse_receipt_json}` 是对 Python 的并行移植，只被向量/收据测试调用，生产代码零引用；生产执行的是 `rh_ctl::gas_settle` 中的规则（二者的等价性只由各自的测试分别对 Python 向量/规则验证，没有直接互比）。
- 没有 `classify_receipt` 的 executor 地址检查与 Skipped+Executed 冲突规则；没有 `gasUsedForL1 <= gasUsed` 断言。
- `compute_max_fee_per_gas` / `fast_gas_limit` 对 NaN 仍沿用 Rust `as` 转换（NaN→0→max(1)），靠入口的 `validate_multipliers` 阻止 NaN 进入。
