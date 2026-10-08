# T009 链上普查：UniswapX 纯整数 Gas 盈亏平衡前沿与经济敏感度分析报告

## 1. 执行概述与首要准则

本普查任务（T009 UniswapX Gas Frontier）在完全脱机、只读凭据输入、无网络/RPC/资金注入的受控沙箱环境下执行。核心目标是构建每笔前向订单的**纯整数 Gas 盈亏平衡前沿（Pure Integer Gas Break-Even Frontier）**与经济敏感度评估矩阵，消除对任何 Worker 预先裁决或非实测指标的盲信。

### 1.1 核心准则与边界约束
1. **纯整数算术准则（Pure Integer Arithmetic）**：所有 wei 计价、Gas 单位数、费率乘积与净利润边际计算均采用纯整数（Python `int` 与 `//` 向下取整），杜绝任何浮点数精度截断或舍入误差。
2. **零粉饰与动态装配准则（Zero Hardcoded Sentences）**：严禁在代码或报告中预先写死结论，所有裁决语句均由判定变量实时组装并随数据翻转；明确接受负面结论符合客观物理事实与评估预期。
3. **计算优先与精确差值（No Adjectives Without Values）**：严禁使用形容词替代计算，任何指标比较必须紧跟具体数值与精确差值；无法折算时明确说明技术根因。
4. **判据退化显式剔除（Degeneracy Detection）**：对于除以零、样本容量为 0、量纲不匹配或过小的指标显式标注 `DEGENERATE`，严格排除出综合裁决，不得混入总裁决。
5. **物理量纲保护与代币折算硬约束**：严禁拿普通 ERC-20 代币原币残值与以太坊 Gas wei 直接做差！缺失同 Head 同哈希可执行 Native 兑换报价时，Gas 折算统一标为 `UNKNOWN`，敏感度净边际网格与盈亏平衡 Gas 必须标 `DEGENERATE` 排除，原币残值保持其自身代币单位。
6. **SAMEhead 严格链接与杜绝全局回退**：每笔订单的 `baseFeePerGas` 必须按订单 Head 逐笔从对应的 capture header 提取；缺失时严格标记为 `UNKNOWN_MISSING_HEADER_BASE_FEE`，严禁使用全局默认值 fallback。

---

## 2. 凭据冻结与数据完整性校验 (Evidence Freeze & Integrity)

### 2.1 换行前缀与评估字节双重冻结（主复现字节落盘）
评估引擎优先加载经 Sentinel 修复的真实凭据（patch `d91a3b04`，`T009_uniswapxforwardeval/primary_after_sentinel_fix`），并严格锁定与评估记录数相匹配的完整换行前缀 SHA-256 及评估报告原始字节哈希。原始字节同步写入输出目录以实现比特级复现：
- **前向捕获来源路径**: `census/T009_uniswapxforwardeval/primary_after_sentinel_fix/captures_frozen.jsonl`
- **前向评估报告路径**: `census/T009_uniswapxforwardeval/primary_after_sentinel_fix/forward_evaluation_report.json`
- **竞品回执核验路径**: `census/T009_uniswapx_primary_receipt_check.json`
- **WETH 源码实现路径**: `census/T009_uniswapx_weth_sources/primary_proxy_implementation_capture.json`
- **输出目录冻结字节**:
  - `OUT/eval_frozen_input.json` (SHA-256: `18fbe9057b54a20b7bc196395ec6be1340a6b7bbbbd6d376162391ce42488aa5`)
  - `OUT/captures_prefix_frozen.jsonl` (SHA-256: `99f780398b6eeec87bd7813976d05db7ff37309338157cac90da73aa7f6b15e6`)

### 2.2 冻结对账核验结果
- **捕获前缀总行数**: `33` 行
- **前向评估订单数 $N$**: `33` 笔
- **换行前缀 SHA-256**: `99f780398b6eeec87bd7813976d05db7ff37309338157cac90da73aa7f6b15e6`
- **评估报告记录前缀 SHA**: `99f780398b6eeec87bd7813976d05db7ff37309338157cac90da73aa7f6b15e6`
- **SHA-256 吻合状态**: **`True` (差值 = 0)**
- **逐行订单哈希序列对比**: $33 / 33$ 行完全匹配，不一致数 = `0`。

---

## 3. 竞品实测回执 Gas 场景与结算口径核验 (Competitor Gas Reconciliation)

### 3.1 真实 10 笔竞品交易 Gas 消耗分布 (`OBSERVED_COMPETITOR_SCENARIOS`)
直接提取链上真实成交的 10 笔竞品回执（`T009_uniswapx_primary_receipt_check.json`）作为观测场景：
- **样本数 $N$**: 10 笔
- **排序 Gas 序列**: `[194115, 194125, 425328, 517665, 581180, 788236, 803891, 814976, 969883, 1915318]`
- **最小 Gas (`MIN_OBSERVED`)**: `194,115` gas (tx: `0xf13ae690...`)
- **下中位数 (`LOWER_MEDIAN_OBSERVED`)**: `581,180` gas (序列第 5 项，位置 4)
- **上中位数 (`UPPER_MEDIAN_OBSERVED`)**: `788,236` gas (序列第 6 项，位置 5)
- **精确数学中位数 (`EXACT_MEDIAN_AVERAGE`)**: **`684,708`** gas
  $$\text{Exact Median} = \text{Fraction}(581180 + 788236, 2) = \frac{1369416}{2} = 684708$$
  > [!NOTE]
  > 样本容量 $N=10$ 为偶数，数学中位数定义为下中位数与上中位数的精确算术均值（Fraction average），绝非原始离散观测序列中的实际样本点。
- **最大 Gas (`MAX_OBSERVED`)**: `1,915,318` gas (tx: `0x33f369ed...`)
- **Gas 极差 (Spread)**: `1,721,203` gas

### 3.2 独立重新计算总 Gas 费用乘积
- $\sum (\text{gasUsed} \times \text{effectiveGasPrice})$ 实测重算值: `144,555,121,310,000` wei (~0.00014456 ETH)
- 基准核验报告总值: `144,555,121,310,000` wei
- **对账差值**: **`0` wei**（精确吻合）
- **归属澄清**：该 `144,555,121,310,000` wei 纯属竞品 Filler 的 Gas 支出，绝非自研 Callback 的执行成本。自研原型合约为路由抽象结构，其实测 Gas 为 `None`。

### 3.3 关键澄清：历史 3 笔 Native 交易 11,334,834,766,300,761,234 wei 的真实口径
在 10 笔历史交易中，有 3 笔 Native ETH 输出订单（`0x66cc88cf...`, `0x89c099c3...`, `0x837a4622...`），其 `source_conditional_required` 累计总和精确等于：
$$\sum \text{native\_required} = 8,629,060,375,593,092,413 + 2,327,223,580,346,146,771 + 378,550,810,361,522,050 = 11,334,834,766,300,761,234\text{ wei}$$
- **对账差值**: **`0` wei**
- **性质严正澄清**：该数值是订单发起人要求的**结算交付代币数量（Settlement Amount）**，是 Filler 必须全额支付给 Recipient 的本金交付要求，**绝非 Filler 消耗的 Gas 成本，更不是 Filler 的成交净利润 PNL**。正向 AMM 报价绝对不等于净利润，亦不等于订单可执行成交。

---

## 4. 纯整数 Gas 盈亏平衡模型与代币折算边界

### 4.1 核心数学公式（纯整数算术与量纲隔离）
针对拥有精准支持 AMM 报价（$n_{\text{pools}} > 0, \text{best\_output} > 0, \text{raw\_remaining} \neq \text{None}$）的订单：
1. **逐笔有效 Gas 单价（拒绝全局 Fallback）**:
   $$\text{effective\_gas\_price} = \text{samehead\_base\_fee} + \text{injected\_priority\_fee} \quad (\text{wei})$$
   其中 `samehead_base_fee` 逐笔从对应的 capture header 提取；若 capture 缺失 header，标记为 `UNKNOWN` 并排除；注入 priority fee = 0 标记为敏感度测试情景（`SCENARIO_INJECTED_ZERO_PRIORITY`），非当前交易策略。
2. **纯整数 Gas 费用**:
   $$\text{gas\_fee\_wei} = \text{gas\_units} \times \text{effective\_gas\_price} \quad (\text{wei})$$
3. **净经济边际与盈亏平衡 Gas（仅限经证明的 Native/WETH 资产）**:
   $$\text{net\_margin\_wei} = \text{raw\_amm\_remaining} - \text{gas\_fee\_wei}$$
   $$\text{break\_even\_gas\_units} = \lfloor \text{raw\_amm\_remaining} / \text{effective\_gas\_price} \rfloor$$
   （若残值为负，保留纯整数负值，绝不剪切为 0）
4. **普通 ERC-20 代币禁算规则**:
   若代币无法折算为 Native wei，**严禁将代币原币残值减去 gas_fee_wei！不得计算净收益与盈亏平衡 Gas**，网格标记 `DEGENERATE` 排除，`break_even_gas_units = None`，`claimcurrency_unknown = True`。

### 4.2 代币输出折算与 SAMEhead 严格链接边界
1. **Native 原生代币 (`0x000...`)**:
   仅在具备完整的实际 AMM->native 兑换路径且链上 1:1 背书证明有效时，才允许等价为 Native wei。若标记为 `CONDITIONAL_GEOMETRY_ONLY` 或池子数为 0，严格标记为 `CONDITIONAL_NATIVE_BACKING_UNPROVEN`，无法作为确定性实盘折算依据。
2. **aeWETH 代理代币 (`0x4200...0006`)**:
   必须具备当前同 Head 哈希（SAMEhash）的 implementation capture 及字节码背书证明。若订单 HeadHash 与 WETH 证明 HeadHash（`0x4100496eb...`）不匹配，严格标记为 `UNKNOWN_WETH_PROOF_MISMATCH`，绝不默认为支持。
3. **普通 ERC-20 代币（USDG, USDT, DAI, ...）**:
   与 Native 原生资产在精度、单位与流动性上存在本质区别。由于缺乏同 Head 经证明的可执行 Native 兑换报价，**Gas 折算统一显式标记为 `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE`**。
   严格禁止假设 `USDG = 1 USD`、`USDT = 1 USD`，严禁任何价格快照或别名推断。

---

## 5. 经济敏感度网格与前向样本实测裁决

### 5.1 前向样本分布统计 ($N = 33$)
- **样本总数 $N$**: 33 笔（来自 `primary_after_sentinel_fix`）
- **具备精准有效 AMM 报价订单数 $n_{\text{quote}}$**: 11 笔 (占比 33.33%，差值 = 22 笔无有效报价/为 None 不消费)
- **已认证可折算 Native/WETH 订单数**: **0 笔** (5 笔 Native 均为 CONDITIONAL 且无池子，0 笔 WETH)
- **不可折算普通 ERC-20/未背书输出数**: 33 笔 (`claimcurrency_unknown = True`)
- **正向 AMM 残值订单数 ($raw\_remaining > 0$)**: **0 笔** (11 笔有报价订单全部为负)
- **有效正向 Gas 盈亏平衡候选数 ($n_{\text{viable}}$)**: **0 笔** (差值 = 33)

### 5.2 具备 AMM 报价订单的残值与代币隔离明细 ($n = 11$)
所有 11 笔具备有效池子计算报价的订单，其输出代币全量为普通 ERC-20，其逐笔同 Head `baseFee` 存在真实差异，且其敏感度净边际网格全部按规排除：

| 订单索引 | 订单哈希前缀 | 输出代币 | 逐笔 Head `baseFee` | 原始残值 (保持原币单位) | 折算能力标记 | 净边际网格与盈亏平衡 Gas |
|---|---|---|---|---|---|---|
| **#1** | `0x94bd7a4c` | `0x5fc5360d` | `20,000,000` wei | `-20,365,456` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` | `DEGENERATE (排除)` |
| **#2** | `0x849b068a` | `0x5fc5360d` | `20,000,000` wei | `-22,388,272` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` | `DEGENERATE (排除)` |
| **#3** | `0x4d2ed222` | `0x5fc5360d` | `20,042,000` wei | `-14,646,539` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` | `DEGENERATE (排除)` |
| **#4** | `0xc1abb6f0` | `0x5fc5360d` | `20,000,000` wei | `-13,981,057` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` | `DEGENERATE (排除)` |
| **#7** | `0x79e8c07a` | `0x5fc5360d` | `20,024,000` wei | `-12,947,217` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` | `DEGENERATE (排除)` |
| **#8** | `0x1ab8745c` | `0xdf0992e4` | `20,076,000` wei | `-13,737,610,926,543,052` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` | `DEGENERATE (排除)` |
| **#14** | `0xb74a5541` | `0xec262a75` | `20,120,000` wei | `-205,130,891,740,277,350` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` | `DEGENERATE (排除)` |
| **#28** | `0xd0c2c966` | `0x5fc5360d` | `20,078,000` wei | `-61,053,563` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` | `DEGENERATE (排除)` |
| **#30** | `0x50e845f7` | `0x894e1ec2` | `20,046,000` wei | `-42,570,185,163,132,177` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` | `DEGENERATE (排除)` |
| **#31** | `0xb489f269` | `0x5fc5360d` | `20,024,000` wei | `-47,103,214` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` | `DEGENERATE (排除)` |
| **#32** | `0x551a2813` | `0x39dbed3a` | `20,126,000` wei | `-62,830,068,635,047,042,969` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` | `DEGENERATE (排除)` |

> [!IMPORTANT]
> **计算事实总结**：
> 1. 上述 11 笔订单的残值均为原币单位负数，但严禁将 ERC-20 原币单位当成 wei 直接减去 Gas fee；
> 2. 由于当前 Head 下缺乏经证明的可执行 Native 兑换报价，净边际与盈亏平衡 Gas 必须标为 `DEGENERATE` 排除，不能捏造以 wei 计价的净收益；
> 3. 逐笔订单实际 `baseFeePerGas` 在 `20,000,000` 到 `20,126,000` wei 之间变动，完全拒绝单一全局 fallback。

### 5.3 判据退化（Metric Degeneracy）报告
- `NATIVE_OR_WETH_CONVERSION_ZERO_DEGENERATE_EXCLUDED_FROM_WEI_GRID`: 可认证折算为 Native 的订单数为 0，Wei 计价净利润网格退化并排除；
- `POSITIVE_MARGIN_ORDERS_ZERO_DEGENERATE_EXCLUDED_FROM_PROFIT_RATIO`: 正收益订单数为 0，胜率与正利润率分母退化并排除；
- `DIRECT_REACTOR_CALLS_ZERO_DEGENERATE`: 竞品交易中直接调用 Reactor 交易数为 0，对应分母退化并排除；
- `COMPETITOR_NATIVE_SAMPLE_SMALL_n=3`: 竞品 Native 输出样本数仅为 3 笔（$< 5$），统计意义受限，仅作事实披露。

---

## 6. 纯脱机单元测试套件验证结果

测试套件 [tests/test_t009_uniswapx_gas_frontier.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxgasfrontier/tests/test_t009_uniswapx_gas_frontier.py) 包含 11 项高覆盖变异对抗测试：

```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxgasfrontier
collected 11 items

tests/test_t009_uniswapx_gas_frontier.py::test_evidence_freeze_mismatch_detection PASSED [  9%]
tests/test_t009_uniswapx_gas_frontier.py::test_erc20_scale_cannot_subtract_gas_wei PASSED [ 18%]
tests/test_t009_uniswapx_gas_frontier.py::test_missing_proof_tag_unproven_native PASSED [ 27%]
tests/test_t009_uniswapx_gas_frontier.py::test_weth_head_hash_mismatch_unproven PASSED [ 36%]
tests/test_t009_uniswapx_gas_frontier.py::test_attested_weth_samehead_computes_pure_integer_grid PASSED [ 45%]
tests/test_t009_uniswapx_gas_frontier.py::test_per_order_fees_variation_no_global_fallback PASSED [ 54%]
tests/test_t009_uniswapx_gas_frontier.py::test_missing_fee_header_strictly_unknown PASSED [ 63%]
tests/test_t009_uniswapx_gas_frontier.py::test_none_quote_strictly_not_consumed PASSED [ 72%]
tests/test_t009_uniswapx_gas_frontier.py::test_competitor_even_median_fraction_average PASSED [ 81%]
tests/test_t009_uniswapx_gas_frontier.py::test_independent_reconcile_products_and_settlement_clarification PASSED [ 90%]
tests/test_t009_uniswapx_gas_frontier.py::test_full_pipeline_artifacts_and_dynamic_verdicts PASSED [100%]

============================== 11 passed in 0.04s ==============================
```

---

## 7. 正式交付文件清单与物理 SHA-256

所有产物均已输出至目标目录：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxgasfrontier/`

| 产物文件名 | 文件大小 | 核心内容与复现说明 |
|---|---|---|
| `gas_frontier_report.json` | 65 KB | 全量 33 笔订单前沿评估、凭据冻结、逐笔 baseFee 状态与动态装配裁决 |
| `order_break_even_grid.json` | 40 KB | 逐笔订单敏感度网格（普通 ERC-20 网格标 DEGENERATE，保留原币残值） |
| `competitor_gas_reconcile.json` | 1.8 KB | 竞品 10 笔回执下/上中位数与均值、0 wei 对账、3 笔 Native 结算口径澄清 |
| `worker_delivery.json` | 623 B | 自动化调度器与工作流标准化交付验收摘要 |
| `eval_frozen_input.json` | 99 KB | 前向评估原始输入冻结原字节（供主程序 100% 比特级复现） |
| `captures_prefix_frozen.jsonl` | 1.1 MB | 前向捕获 33 行前缀冻结原字节（供主程序 100% 比特级复现） |

### 7.1 综合经济裁决（动态组装，真实反映链上事实）
> **有效正向 Gas 盈亏平衡候选数 $n_{\text{viable}} = 0$（差值 = 33）。全部前向样本在当前链上几何与费用结构下均处于严重经济亏损、代币无法折算或物理阻断状态，实盘执行可行性为 0。此负面结论完全符合客观链上物理事实与评估预期，不予粉饰。**
