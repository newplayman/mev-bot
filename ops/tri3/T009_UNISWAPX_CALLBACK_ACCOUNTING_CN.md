# T009 UniswapX 终端库存与退款核算设计方案 (T009_UNISWAPX_CALLBACK_ACCOUNTING_CN)

> **任务标识**：`T009_uniswapxcallbackaccounting`  
> **执行约束**：仅前台运行（FOREGROUND ONLY）、脱机无网络（OFFLINE ONLY）、严禁资金/私钥/部署/外部RPC调用。  
> **核心原则**：不预设死结论，判据由变量动态拼装；不以形容词代替计算，所有结论紧跟数值与差值；退化指标显式标明 DEGENERATE 并独立排除。  
> **报告作者**：`worker`（严禁伪称 primary，所有数值判定由 Primary 独立复核）。

---

## 1. 原生代币与 ERC20 终端库存及退款核算设计原理

在 UniswapX 回调生命周期中，回调执行器不仅需要满足 Reactor 输出转移要求，更必须在事务终点对自身持有的资产底线进行数学级纯状态核算（Pure State Accounting），确保本金安全与预留收益。

### 1.1 资产边界与货币非同质性
1. **原生 ETH 与包装代币严格隔离**：
   - 原生 ETH 在核算体系中以哨兵地址 `0x0000000000000000000000000000000000000000`（`address(0)`）唯一标识。
   - 包装代币（如 `aeWETH` / `WETH`，合约地址 `0x82af49447d8a07e3bd95bd0d56f35241523fbab1`）为独立 ERC20 合约资产。
   - **红线规则**：二者为不同币种，**严禁自动等价折算**。在缺乏明确解包提案的情况下，持有的 WETH 余额不得自动用于抵扣原生 ETH 支出底线缺口。
2. **显式包装转换提案准入条件 (`SameHashUnwrapProposal`)**：
   仅当外部注入的提案同时满足以下两项严格条件时，方可计入原生兑换流动性：
   - **同哈希校验 (`SAME_HASH`)**：提案绑定的订单/交易哈希必须与当前执行上下文完全一致（`expected_hash == actual_hash != bytes32(0)`）；
   - **储备证明校验 (`BACKING_VERIFIED`)**：前置同区块头储备数据证明其满足 1:1 刚性兑付（如 `primary_independent_proxy_check.json` 中 `backing_minus_supply_wei == 0`，差值严格为 `0` wei）。

### 1.2 Gas 计价隔离与本金安全定义
1. **禁止负 Gas 单位混用 (`GasUnitMixProhibited`)**：
   - 链上交易 Gas 开销统一以原生 ETH（wei）计价并消耗；
   - **严禁将 Gas wei 消耗直接从 ERC20 代币余额中扣减**。若尝试从非原生资产计算中扣减 Gas wei，系统立即抛出 `GAS_UNIT_MIX_PROHIBITED` 违规。
2. **本金消耗严禁计入利润**：
   - 调用方/执行器初始持有的起始库存（`starting_inventory`）为保底资产；
   - 终端余额若低于起始库存（`terminal_balance < starting_inventory`），记为库存消耗亏损（`inventory_depletion = starting_inventory - terminal_balance`）；
   - **退款与利润判定规则**：正向退款（Positive Refund）仅在终端余额高于“预留起始库存 + 最低利润底线”同资产总和时触发：
     $$\text{required\_floor} = \text{starting\_inventory} + \text{min\_profit\_floor}$$
     $$\text{surplus} = \max(0, \text{terminal\_balance} - \text{required\_floor})$$
     $$\text{eligible\_refund} = \min(\text{surplus}, \text{refund\_cap})$$

---

## 2. 多接收者与重复代币聚合、uint256 边界与未知痕迹处理

### 2.1 多输出按唯一代币聚合
UniswapX 荷兰拍订单支持将输出拆分支付给多个不同接收者（或同一接收者的多次转移）。核算引擎必须对离散输出进行单次归并：
1. **聚合算法**：遍历所有输出项，按规范化代币地址归并，累加各接收者所需转移金额；
2. **支出上限比对 (`SpendCap`)**：若配置了该代币的支出上限（`spend_cap`），校验总支出是否超限：
   $$\text{cap\_excess} = \max(0, \text{total\_amount} - \text{spend\_cap})$$
   若 $\text{cap\_excess} > 0$，标记上限违规并抛出 `SpendCapExceeded`。

### 2.2 严格 uint256 算术边界
- 聚合累加过程严格执行溢出防御：
  $$\text{UINT256\_MAX} - \text{current\_sum} < \text{amount} \implies \text{revert Uint256Overflow}$$
- 底线求和过程校验：
  $$\text{UINT256\_MAX} - \text{starting\_inventory} < \text{min\_profit\_floor} \implies \text{revert Uint256Overflow}$$

### 2.3 存储余额真实性 vs 事件差值假象
1. **严禁以 Transfer 事件差值推定实际存储余额**：
   - ERC20 转账事件仅反映日志记录，可能存在转账手续费（Fee-on-Transfer）、重入钩子扣费或通缩燃烧；
   - 若代币未通过零费率验证，其费率状态明确标记为 **`UNKNOWN_FEE_ON_TRANSFER`**；
   - 终端核算必须依赖可信存储注入或状态读取（`VERIFIED_STORAGE`），若缺乏余额证明则直接判定为 **`MISSING_BALANCE_TRACE`**，退款计算强制归零。
2. **链上收据转移表 $\ne$ 完整内部流**：
   - 链上收据的日志表格仅记录触发了事件的转移；
   - 对于原生 ETH 交付（如通过内部 call 或 `aeWETH.withdrawTo`），Receipt 中无 ERC20 Transfer 事件产生；
   - 证据集中 3 笔原生出资订单在收据中其交付痕迹严格保留为 **`UNKNOWN_NO_TRACES`**。

---

## 3. 独立 Solidity 纯状态核算库与抽象 Finalizer 设计

在 [contracts/research/T009CallbackAccounting.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxcallbackaccounting/contracts/research/T009CallbackAccounting.sol) 中实现了纯状态核算原语：

### 3.1 架构与职责隔离
```mermaid
flowchart TD
    subgraph AccountingLib ["T009CallbackAccountingLib (Pure Library)"]
        Agg["aggregateOutputs<br/>(按代币累加 / uint256 溢出防范 / spendCap 校验)"]
        Floor["computeFloor<br/>(startingInventory + minProfitFloor)"]
        Assess["assessTerminalBalance<br/>(核验终端余额 / 判定赤字与退款额)"]
        Isol["validateAssetEquivalence<br/>(原生与包装隔离 / 同哈希储备校验)"]
        GasChk["validateNoGasUnitMix<br/>(禁止 Gas wei 从 ERC20 扣除)"]
    end

    subgraph FinalizerSketch ["T009AccountingFinalizer (Abstract Finalizer)"]
        Auth["onlyOperator 鉴权"]
        VerifyHook["verifyTerminalInventory (pure view)"]
        FinalizeProof["finalizeTerminalAccountingProof (revert on floor violation)"]
        Record["_recordTerminalProof (virtual hook)"]
    end

    AccountingLib --> FinalizerSketch
```

### 3.2 编译器验证与无部署字节码证明
- **本地编译器**: `solc 0.8.26+commit.8a97fa7a.Darwin.appleclang`
- **语法编译状态**: `OFFLINE_SYNTAX_COMPILED_CLEAN`（退出码 0）
- **抽象合约字节码证明**:
  - `T009AccountingFinalizer` 编译输出 `Binary:` 为空（`has_abstract_finalizer_bytecode = False`）；
  - 严格证明该合约为抽象规范框架，无法作为独立合约在链上部署，杜绝部署风险。
- **操作隔离**:
  - 库与抽象合约中包含 **`0` 次** `token.transfer`、**`0` 次** `token.approve`、**`0` 次** 低层 ETH `call`；
  - 实现了操作员/授权/上下文义务与数学核算证明的绝对分离。

---

## 4. 10 笔链上对手成交证据独立复核与 Native 出资动态勾稽

基于以下三份链上第一手凭证展开独立复核：
- `T009_uniswapx_primary_receipt_check.json` (10 笔收据)
- `T009_uniswapxnativefunding/primary_independent_identity_check.json` (身份与 Native 出资)
- `T009_uniswapxwethproxy/primary_independent_proxy_check.json` (aeWETH 代理与储备)

### 4.1 数据属性澄清
- **数据来源属性**: **`COMPETITOR_TRANSACTIONS_NOT_PROTOTYPE_BENCHMARK`**。
- 这 10 笔交易来自链上竞争对手的历史成交记录，其 Gas 消耗与转账行为仅作样本量化参考，绝非本研究原型的基准测试数据。

### 4.2 Native 出资需求动态求和勾稽
从 10 笔收据 outputs 中动态筛选原生资产（`token == address(0)`）并重新计算总额：
1. **Row 0** (`0x11d2aa...8a27`): `8,629,060,375,593,092,413` wei
2. **Row 6** (`0x2cd687...7d37`): `2,327,223,580,346,146,771` wei
3. **Row 7** (`0xeb94cb...704b`): `378,550,810,361,522,050` wei

**动态核算勾稽明细**：
- **重新计算总和 (Recomputed)**: `11,334,834,766,300,761,234` wei
- **身份核查报告总和 (Reported)**: `11,334,834,766,300,761,234` wei
- **勾稽差值 (Difference)**: **`0` wei**（精确吻合，差值为 0）
- **Native 订单数量**: `3 / 10` 笔（占比 30.0%）
- **ERC20 订单数量**: `7 / 10` 笔（占比 70.0%）
- **Native 交付痕迹保留状态**: `3 / 3` 笔均为 **`UNKNOWN_NO_TRACES`**（收据转移表无法体现内部流）。

### 4.3 竞争对手 Gas 开销与极差量化
- **样本总数**: 10 笔
- **最小 Gas 消耗**: `194,115`
- **最大 Gas 消耗**: `1,915,318`
- **Gas 消耗极差 (Spread)**: `1,721,203`（最大/最小倍数：9.87x，差值：`1,721,203`）
- **Gas Product 校验**:
  - 实测乘积和: `521,200,700,000,000` wei
  - 收据记录和: `521,200,700,000,000` wei
  - **勾稽差值**: **`0` wei**。

### 4.4 退化指标独立报告 (DEGENERATE)
1. **Native 订单样本容量退化 (`native_orders_cohort`)**:
   - Native 订单样本仅 $n = 3 < 5$，样本容量过小，统计代表性不足 -> 显式标记为 **`DEGENERATE`**，排除出全局裁决。
2. **直接调用 Reactor 顶层交易退化 (`direct_reactor_top_calls`)**:
   - 10 笔交易中顶层直接调用 Reactor 的笔数为 $n = 0$，比率分母为 0 -> 显式标记为 **`DEGENERATE`**，排除出全局裁决。

---

## 5. 纯脱机单元测试与动态拼装裁决

### 5.1 14 项脱机纯单元测试结果 (`tests/test_t009_uniswapx_callback_accounting.py`)
在本地环境执行 `pytest -v tests/test_t009_uniswapx_callback_accounting.py` 全部一次性通过（耗时 0.09s）：

| 测试项编号 | 测试函数名 | 验证核心内容 | 结果 |
| :--- | :--- | :--- | :--- |
| 1 | `test_terminal_below_floor` | 终端余额低于底线时标记赤字，退款严格归零 | **PASSED** |
| 2 | `test_native_eth_neq_wrapped_without_proposal` | 无显式提案时严格禁止 WETH 自动充抵原生 ETH | **PASSED** |
| 3 | `test_wrapper_conversion_with_samehash_and_unverified_backing` | 同哈希提案需校验 1:1 储备，未验证储备或哈希不符均驳回 | **PASSED** |
| 4 | `test_pretend_tax_fee_unknown` | 疑似转账税代币准确标记为 UNKNOWN_FEE_ON_TRANSFER | **PASSED** |
| 5 | `test_repeated_tokens_aggregation` | 多接收者重复代币单次聚合，核验支出上限超额 | **PASSED** |
| 6 | `test_arithmetic_overflows` | 严格校验 uint256 最大值溢出防御 | **PASSED** |
| 7 | `test_missing_balance_trace` | 终端余额未被观测时报告 MISSING_BALANCE_TRACE | **PASSED** |
| 8 | `test_negative_gas_unit_mix` | 尝试从 ERC20 代币扣减 Gas wei 立即触发单位混用拦截 | **PASSED** |
| 9 | `test_baseline_inventory_loss_no_profit` | 消耗起始库存标记库存亏损，绝不谎报盈利 | **PASSED** |
| 10 | `test_refund_cap_enforcement` | 盈余退款严格受制于配置的最大退款上限 | **PASSED** |
| 11 | `test_actual_10_receipts_native_sum_recomputation` | 动态重算 10 笔收据原生需求总和为 11334834766300761234 wei，差值 0 | **PASSED** |
| 12 | `test_solidity_compiler_clean_and_no_deployable_code` | solc 0.8.26 干净编译，验证抽象合约无部署字节码 | **PASSED** |
| 13 | `test_degenerate_metrics_reported_and_excluded` | 准确识别 n=3 及 n=0 两项退化指标并独立排除 | **PASSED** |
| 14 | `test_dynamic_verdict_flipping_logic` | 裁决语句由变量动态拼装，数据异常时能自动翻转为 FAIL/VIOLATED | **PASSED** |

### 5.2 动态拼装裁决 (Assembled Verdicts)
- **NATIVE_RECONCILIATION_VERDICT**:  
  `NATIVE_RECONCILIATION_VERDICT: status=EXACT_RECONCILED, recomputed_sum_wei=11334834766300761234, target_sum_wei=11334834766300761234, diff_wei=0, native_records=3/10.`
- **CURRENCY_ISOLATION_VERDICT**:  
  `CURRENCY_ISOLATION_VERDICT: status=STRICT_ISOLATION_ENFORCED, total_proposals=3, rejected_proposals=2, valid_proposals=1, unauthorized_cross_conversion_count=0.`
- **COMPOSITE_ACCOUNTING_VERDICT**:  
  `COMPOSITE_ACCOUNTING_VERDICT: verdict=PASS, checks_passed=8, checks_failed=0, degenerate_metrics_excluded=2.`

---

## 6. 交付物清单与哈希记录

所有交付产物已写入目录：  
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxcallbackaccounting/`

1. **`worker_delivery.json`**：包含 `author='worker'`、状态、检查通过计数、重算 Native 总额及动态裁决；
2. **`accounting_manifest.json`**：全量核算清单、底线评估结果、提案处理明细；
3. **`evidence_reconciliation.json`**：10 笔对手收据与身份核查勾稽数据，包含 Gas 极差与退化指标；
4. **`solidity_accounting_audit.json`**：`contracts/research/T009CallbackAccounting.sol` 本地 0.8.26 离线编译与字节码检测审计。
