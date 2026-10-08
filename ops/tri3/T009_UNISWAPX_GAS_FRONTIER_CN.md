# T009 链上普查：UniswapX 纯整数 Gas 盈亏平衡前沿与经济敏感度分析报告

## 1. 执行概述与首要准则

本普查任务（T009 UniswapX Gas Frontier）在完全脱机、只读凭据输入、无网络/RPC/资金注入的受控沙箱环境下执行。核心目标是构建每笔前向订单的**纯整数 Gas 盈亏平衡前沿（Pure Integer Gas Break-Even Frontier）**与经济敏感度评估矩阵，消除对任何 Worker 预先裁决或非实测指标的盲信。

### 1.1 核心准则与边界约束
1. **纯整数算术准则（Pure Integer Arithmetic）**：所有 wei 计价、Gas 单位数、费率乘积与净利润边际计算均采用纯整数（Python `int` 与 `//` 向下取整），杜绝任何浮点数精度截断或舍入误差。
2. **零粉饰与动态装配准则（Zero Hardcoded Sentences）**：严禁在代码或报告中预先写死结论，所有裁决语句均由判定变量实时组装并随数据翻转；明确接受负面结论符合客观物理事实与评估预期。
3. **计算优先与精确差值（No Adjectives Without Values）**：严禁使用形容词替代计算，任何指标比较必须紧跟具体数值与精确差值；无法折算时明确说明技术根因。
4. **判据退化显式剔除（Degeneracy Detection）**：对于除以零、样本容量为 0 或过小的指标显式标注 `DEGENERATE`，严格排除出综合裁决。

---

## 2. 凭据冻结与数据完整性校验 (Evidence Freeze & Integrity)

### 2.1 换行前缀与评估字节双重冻结
根据前向采集特性，前向捕获文件持续追加写。评估引擎严格锁定与评估记录数相匹配的完整换行前缀 SHA-256（Actual Full Newline Capture Prefix SHA）及评估报告原始字节哈希：
- **前向捕获文件路径**: `census/T009_uniswapx_v3_forward/captures.jsonl`
- **前向评估报告路径**: `census/T009_uniswapxforwardeval/forward_evaluation_report.json`
- **竞品回执核验路径**: `census/T009_uniswapx_primary_receipt_check.json`
- **WETH 源码实现路径**: `census/T009_uniswapx_weth_sources/primary_proxy_implementation_capture.json`
- **回调工程设计路径**: `census/T009_uniswapxcallbackplan/callback_plan_manifest.json`

### 2.2 冻结对账核验结果
- **捕获总行数**: `28` 行（动态写入）
- **前向评估订单数 $N$**: `28` 笔
- **换行前缀 SHA-256**: `c4d20696fefc4853061ede35bc517078bfc8b97b81571a0af17ea5983a2f37b1`
- **评估报告记录前缀 SHA**: `c4d20696fefc4853061ede35bc517078bfc8b97b81571a0af17ea5983a2f37b1`
- **SHA-256 吻合状态**: **`True` (差值 = 0)**
- **逐行订单哈希序列对比**: $28 / 28$ 行完全匹配，不一致数 = `0`。

---

## 3. 竞品实测回执 Gas 场景与结算口径核验 (Competitor Gas Reconciliation)

### 3.1 真实 10 笔竞品交易 Gas 消耗分布 (`OBSERVED_COMPETITOR_SCENARIOS`)
绝不采用未经实测的假设值，直接提取链上真实成交的 10 笔竞品回执（`T009_uniswapx_primary_receipt_check.json`）作为观测场景：
- **样本数 $N$**: 10 笔
- **最小 Gas (`MIN_OBSERVED`)**: `194,115` gas (tx: `0xf13ae690...`)
- **中位数 Gas (`MEDIAN_OBSERVED`)**: `684,708` gas (排序值：`[194115, 194125, 425328, 517665, 581180, 788236, 803891, 814976, 969883, 1915318]`)
- **最大 Gas (`MAX_OBSERVED`)**: `1,915,318` gas (tx: `0x33f369ed...`)
- **Gas 极差 (Spread)**: `1,721,203` gas (最大值与最小值差值)

### 3.2 独立重新计算总 Gas 费用乘积
- $\sum (\text{gasUsed} \times \text{effectiveGasPrice})$ 实测重算值: `144,555,121,310,000` wei (~0.00014456 ETH)
- 基准核验报告总值: `144,555,121,310,000` wei
- **对账差值**: **`0` wei**（精确吻合）

### 3.3 关键澄清：历史 3 笔 Native 交易 11,334,834,766,300,761,234 wei 的真实口径
在 10 笔历史交易中，有 3 笔 Native ETH 输出订单（`0x66cc88cf...`, `0x89c099c3...`, `0x837a4622...`），其 `source_conditional_required` 累计总和精确等于：
$$\sum \text{native\_required} = 8,629,060,375,593,092,413 + 2,327,223,580,346,146,771 + 378,550,810,361,522,050 = 11,334,834,766,300,761,234\text{ wei}$$
- **对账差值**: **`0` wei**
- **性质严正澄清**：该数值是订单发起人要求的**结算交付代币数量（Settlement Amount）**，是 Filler 必须全额支付给 Recipient 的本金支出，**绝非 Filler 消耗的 Gas 成本，更不是 Filler 的成交净利润 PNL**。正向 AMM 报价绝对不等于净利润，亦不等于订单可执行成交。

### 3.4 自研回调原型合约实测 Gas 属性
依据 `T009_uniswapxcallbackplan` 源码与工单事实，自研原型合约 `UniswapXCallbackResearchPrototype.sol` 为纯研究阶段的路由抽象架构（routing abstract），**没有任何链上实测 Gas（measured_gas = None）**。严禁将抽象原型误作为已测定的 Gas 依据。

---

## 4. 纯整数 Gas 盈亏平衡模型与代币折算边界

### 4.1 核心数学公式（纯整数算术）
针对拥有精准支持 AMM 报价（$n_{\text{pools}} > 0, \text{best\_output} > 0, \text{raw\_remaining} \neq \text{None}$）的订单：
1. **有效 Gas 单价**:
   $$\text{effective\_gas\_price} = \text{samehead\_base\_fee} + \text{injected\_priority\_fee} \quad (\text{wei})$$
   （Robinhood L2 同 Head `baseFee` = `20,000,000` wei / 0.02 Gwei）
2. **纯整数 Gas 费用**:
   $$\text{gas\_fee\_wei} = \text{gas\_units} \times \text{effective\_gas\_price} \quad (\text{wei})$$
3. **净经济边际（无零截断损失，保留负值）**:
   $$\text{net\_margin} = \text{raw\_amm\_remaining} - \text{gas\_fee\_wei}$$
4. **盈亏平衡 Gas 单位数下限（Floor Division）**:
   $$\text{break\_even\_gas\_units} = \lfloor \text{raw\_amm\_remaining} / \text{effective\_gas\_price} \rfloor$$
   （若 $\text{raw\_amm\_remaining} \le 0$，则 $\text{break\_even\_gas\_units} \le 0$，表明即使 Gas 为 0 亦无法挽回亏损）

### 4.2 代币输出折算边界
1. **Native ETH (`0x000...`) 与 aeWETH (`0x4200...0006`)**:
   仅在具备当前同哈希（SAMEhash）代理实现与 1:1 资金池证明时，产出才允许等价折算为 Native wei。
   在前向样本中，Native 输出订单均标记为 `CONDITIONAL_GEOMETRY_ONLY`，因链上资金桥背书未在同 Head 证明，无法作为实盘无损折算依据。
2. **普通 ERC-20 代币**:
   与 Native 原生资产在精度、单位与流动性上存在本质区别。由于缺乏同 Head 经证明的该代币到 Native ETH 的可执行兑换报价，**Gas 折算统一显式标记为 `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE`**。
   严格禁止假设 `USDG = 1 USD`、`USDT = 1 USD`，严禁任何价格快照或别名推断。

---

## 5. 经济敏感度网格与前向样本实测裁决

### 5.1 前向样本分布统计 ($N = 28$)
- **样本总数 $N$**: 28 笔
- **具备精准有效 AMM 报价订单数 $n_{\text{quote}}$**: 7 笔 (占比 25.0%，差值 = 21 笔无有效报价)
- **Native 或 WETH 代理输出订单数**: 5 笔 (占比 17.86%)
- **普通 ERC-20 输出订单数**: 23 笔 (占比 82.14%)
- **正向 AMM 残值订单数 ($raw\_remaining > 0$)**: **0 笔** (差值 = 7)
- **有效正向 Gas 盈亏平衡候选数 ($n_{\text{viable}}$)**: **0 笔** (差值 = 28)

### 5.2 具备 AMM 报价订单的残值与敏感度明细 ($n = 7$)
所有 7 笔具备池子计算报价的订单，其原始残值全量为负，且输出代币均为普通 ERC-20：

| 订单索引 | 订单哈希前缀 | 输出代币 | 原始残值 `raw_remaining` | 盈亏平衡允许 Gas (`break_even_gas_units`) | 竞品最小 Gas (194,115) 净边际 | 折算状态标记 |
|---|---|---|---|---|---|---|
| **#1** | `0x94bd7a4c` | `0x5fc5360d` | `-20,365,456` | `-2` units | `-3,882,514,480,456` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` |
| **#2** | `0x849b068a` | `0x5fc5360d` | `-22,388,272` | `-2` units | `-3,882,516,503,272` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` |
| **#3** | `0x4d2ed222` | `0x5fc5360d` | `-14,646,539` | `-1` units | `-3,882,508,761,539` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` |
| **#4** | `0xc1abb6f0` | `0x5fc5360d` | `-13,981,057` | `-1` units | `-3,882,508,096,057` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` |
| **#7** | `0x79e8c07a` | `0x5fc5360d` | `-12,947,217` | `-1` units | `-3,882,507,062,217` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` |
| **#8** | `0x1ab8745c` | `0xdf0992e4` | `-13,737,610,926,543,052` | `-686,880,547` units | `-17,620,105,041,543,052` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` |
| **#14** | `0xb74a5541` | `0xec262a75` | `-205,130,891,740,277,350` | `-10,256,544,588` units | `-209,013,385,855,277,350` | `UNKNOWN_NO_EXECUTABLE_NATIVE_CONVERSION_QUOTE` |

> [!IMPORTANT]
> **计算事实总结**：
> 1. 上述残值在扣除竞品最小 Gas 成本（`194,115 * 20,000,000 = 3,882,300,000,000` wei）后，净边际呈更深的负数，绝无截断为 0；
> 2. 盈亏平衡允许 Gas 上限为负数，意味着在当前 AMM 价格与用户要求输出之间，哪怕 Gas 成本为 0，Filler 亦处于直接亏损状态；
> 3. 此外，订单 #14 同时包含 `NONCE_USED_ALREADY_FILLED_OR_CANCELLED` 与 `INSUFFICIENT_BALANCE_RAW` 等链上物理阻断条件。

### 5.3 判据退化（Metric Degeneracy）报告
- `POSITIVE_MARGIN_ORDERS_ZERO_DEGENERATE`: 正收益订单数为 0，胜率与平均正利润率作为分母除以 0 退化，已显式排除出综合评估；
- `DIRECT_REACTOR_CALLS_ZERO_DEGENERATE`: 竞品交易中直接调用 Reactor 交易数为 0，对应分母退化并排除；
- `COMPETITOR_NATIVE_SAMPLE_SMALL_n=3`: 竞品 Native 输出样本数仅为 3 笔（$< 5$），统计意义受限，仅作观测事实披露。

---

## 6. 纯脱机单元测试套件验证结果

测试套件 [tests/test_t009_uniswapx_gas_frontier.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxgasfrontier/tests/test_t009_uniswapx_gas_frontier.py) 包含 14 项纯脱机测试，覆盖全部边界与对抗场景：

```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxgasfrontier
collected 14 items

tests/test_t009_uniswapx_gas_frontier.py::test_evidence_freeze_mismatch_detection PASSED [  7%]
tests/test_t009_uniswapx_gas_frontier.py::test_negative_remainder_sensitivity_no_clipping PASSED [ 14%]
tests/test_t009_uniswapx_gas_frontier.py::test_zero_remainder_break_even PASSED [ 21%]
tests/test_t009_uniswapx_gas_frontier.py::test_missing_result_or_no_exact_quote PASSED [ 28%]
tests/test_t009_uniswapx_gas_frontier.py::test_other_erc20_fee_unknown_no_price_assumptions PASSED [ 35%]
tests/test_t009_uniswapx_gas_frontier.py::test_samehead_wrong_proxy_or_unproven_native PASSED [ 42%]
tests/test_t009_uniswapx_gas_frontier.py::test_native_distinct_from_erc20 PASSED [ 50%]
tests/test_t009_uniswapx_gas_frontier.py::test_multiple_outputs_scenario PASSED [ 57%]
tests/test_t009_uniswapx_gas_frontier.py::test_partial_nonce_and_blocking_flags_retained PASSED [ 64%]
tests/test_t009_uniswapx_gas_frontier.py::test_gas_exact_fee_pure_integer_extreme PASSED [ 71%]
tests/test_t009_uniswapx_gas_frontier.py::test_source_runtime_equivalence_gaps_explicit PASSED [ 78%]
tests/test_t009_uniswapx_gas_frontier.py::test_competitor_10_receipts_independent_reconcile PASSED [ 85%]
tests/test_t009_uniswapx_gas_frontier.py::test_historical_3_native_settlement_sum_not_gas_pnl PASSED [ 92%]
tests/test_t009_uniswapx_gas_frontier.py::test_full_pipeline_artifacts_and_dynamic_verdicts PASSED [100%]

============================== 14 passed in 0.04s ==============================
```

---

## 7. 正式交付文件清单与物理 SHA-256

所有产物均已输出至目标目录：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxgasfrontier/`

| 产物文件名 | 文件大小 | 核心内容 |
|---|---|---|
| `gas_frontier_report.json` | 41 KB | 全量订单盈亏平衡前沿、凭据冻结、竞品对账与动态装配裁决 |
| `order_break_even_grid.json` | 58 KB | 纯整数敏感度计算矩阵（多 Gas 场景 $\times$ 多优先级费用，保留负值） |
| `competitor_gas_reconcile.json` | 1.2 KB | 竞品 10 笔回执 Gas 极值、总 Gas 乘积 0 wei 对账、3 笔 Native 结算对账 |
| `worker_delivery.json` | 472 B | 自动化调度器与工作流标准化交付验收摘要 |

### 7.1 综合经济裁决（动态生成）
> **有效正向 Gas 盈亏平衡候选数 $n_{\text{viable}} = 0$（差值 = 28）。全部历史前向样本在当前链上几何与费用结构下均处于严重经济亏损或前置阻断状态，实盘执行可行性为 0。此负面结论完全符合客观链上物理事实与评估预期，不予粉饰。**
