# T009 UniswapX Reactor 回调最小工程设计与原型方案 (T009_UNISWAPX_CALLBACK_PLAN_CN)

> **任务标识**：`T009_uniswapxcallbackplan`  
> **执行约束**：仅前台运行（FOREGROUND ONLY）、脱机无网络（OFFLINE ONLY）、严禁资金/私钥/部署/外部RPC调用。  
> **核心原则**：不预设死结论，判据由变量动态拼装；不以形容词代替计算，所有结论紧跟数值与差值；退化指标显式标明 DEGENERATE 并独立排除。

---

## 1. 现有执行器源码审计与能力缺失证明 (ArbExecutorV1)

### 1.1 源码锚点与哈希证明
对现存主力套利执行器源码 [ArbExecutorV1.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxcallbackplan/contracts/ArbExecutorV1.sol) 进行精确源码锚定分析：
- **Git Blob SHA**: `effdf0c9a26c232ff4e5ca3027b0c5d7ac43998b`
- **SHA-256**: `29dc2da5b346a10e5ad1c28af9a15613596e8959121d9b0a0beb50edcafd97d8`
- **代码总行数**: 728 行
- **代码总字节数**: 37,486 字节
- **源码 vs 部署代码等价性**: 标记为 **`UNKNOWN`**（本地仅持有 git 仓库快照，在缺乏链上部署字节码反编译与逐字节验证凭证的情况下，严禁推断链上运行代码与此源码严格等价）。

### 1.2 函数选择器分析与接口缺失证明
UniswapX 官方 `IReactorCallback` 标准回调定义为：
```solidity
interface IReactorCallback {
    function reactorCallback(ResolvedOrder[] memory resolvedOrders, bytes memory callbackData) external;
}
```
其规范 ABI 签名元组为：
`reactorCallback(((address,address,uint256,uint256,address,bytes),(address,uint256,uint256),(address,uint256,address)[],bytes,bytes32)[],bytes)`  
经 Keccak-256 计算，其方法选择器（Selector）为 **`0x585da628`**。

对 `ArbExecutorV1.sol` 中定义的全部 15 个公开/外部函数选择器进行全量提取：
1. `0xe0232b42` -> `flashLoan(address,uint256,bytes)`
2. `0x31f57072` -> `onMorphoFlashLoan(uint256,bytes)`
3. `0xa3b1b31d` -> `arbBlockNumber()`
4. `0x16c38b3c` -> `setPaused(bool)`
5. `0xf2fde38b` -> `transferOwnership(address)`
6. `0x79ba5097` -> `acceptOwnership()`
7. `0xf3fef3a3` -> `withdraw(address,uint256)`
8. `0x2c54bb21` -> `executeArb(((address,uint256,uint256,uint256,bool,bool,uint8,address),bytes[],address,address))`
9. `0xfa461e33` -> `uniswapV3SwapCallback(int256,int256,bytes)`
10. `0x23a69e75` -> `pancakeV3SwapCallback(int256,int256,bytes)`
11. `0x2c8958f6` -> `algebraSwapCallback(int256,int256,bytes)`
12. `0x4a265f59` -> `ramsesV3SwapCallback(int256,int256,bytes)`
13. `0x126afc1c` -> `ramsesSwapCallback(int256,int256,bytes)`
14. `0xfa483e72` -> `swapCallback(int256,int256,bytes)`
15. `0x91dd7346` -> `unlockCallback(bytes)`

**定量判定结果**：
- `ArbExecutorV1.sol` 包含 `IReactorCallback` 接口数量：**`0 / 1` (0.0%)**；
- `0x585da628` 匹配已知选择器数量：**`0 / 15` (0.0%)**；
- 源码包含 "reactor" 关键词频次：**`0` 次**；
- **裁决事实**：现有 `ArbExecutorV1` 源码中 **完全缺失（ABSENT）** UniswapX 回调入口。若将其作为 filler 传入 Reactor，交易将因无法识别选择器触发 fallback revert 而立即失败。

---

## 2. 新型独立抽象研究原型 (UniswapXCallbackResearchPrototype)

为了支持 UniswapX 离线工程评估，在 [contracts/UniswapXCallbackResearchPrototype.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxcallbackplan/contracts/UniswapXCallbackResearchPrototype.sol) 中实现了独立的抽象接口与状态机原型：
- **文件 SHA-256**: `d58e6557faefb03888b1ca527536e533d29041ab99b0f0839ceb3db1c1be9c45`
- **代码总行数**: 327 行
- **执行安全边界**：脱机研究原型，**严禁部署、严禁 Fork 运行、严禁私钥签名、严禁发起实际交易或授权**。
- **路由实现状态**：保持 **抽象/Revert 状态 (`_executeOnewayAmms` 为 abstract virtual)**，坚决不虚假声称已实现完整路由执行器。

### 2.1 协议全生命周期 7 阶段状态机
原型严密建模了 UniswapX 订单履约全生命周期：
```mermaid
flowchart TD
    Step0["Step 0: Preflight (离线参数核准与 Reactor 白名单检查)"] --> Step1["Step 1: Enter Fill (绑定 activeOrderHash，状态迁至 ENTERED_FILL)"]
    Step1 --> Step2["Step 2: Prepare Input (Reactor 内部 Permit2 将输入 Token 划转至 Filler)"]
    Step2 --> Step3["Step 3: Reactor Callback (Reactor 回调 filler.reactorCallback，状态迁至 IN_CALLBACK)"]
    Step3 --> Step4["Step 4: Oneway AMMs (单向 AMM 兑换获取输出资产，抽象占位)"]
    Step4 --> Step5["Step 5: Satisfy Outputs (ERC20 approve 或 aeWETH.withdrawTo 原生转账)"]
    Step5 --> Step6["Step 6: _fill (Reactor 从 Filler 划转代币给 Recipient，事件 Fill 触发)"]
    Step6 --> Step7["Step 7: Refund & Settle (退还多余 ETH，后置余额校验通过后重置为 IDLE)"]
```

### 2.2 7 大关键安全守卫 (Critical Security Gates)
1. **真实 Reactor 校验 (`authentic msg.sender reactor`)**：
   `msg.sender == trustedReactor`，非信任 Reactor 调用立即抛出 `UnauthorizedReactor`。
2. **主动发起门禁 (`initiated fill state-gate`)**：
   必须处于 `ENTERED_FILL` 且 `activeFill.fillInitiated == true` 才能执行 callback。外部未由本合约主动发起即调用 callback 立即抛出 `NoActiveFillInitiated`（防止恶意伪造 callback 欺骗盗币）。
3. **AMM 目标白名单 (`whitelisted swap targets`)**：
   兑换 Router 必须在 `whitelistedSwapTargets` 映射中，否则抛出 `TargetNotWhitelisted`。
4. **订单 Hash、收款人与金额上限约束 (`orderhash + recipient + amount caps`)**：
   严格核对 `order.hash == activeFill.expectedOrderHash`、`swapper` 及每个 output 的 `recipient` 与 `token`。输出金额不得超过事先锁定的 `maxAmount` 上限（`OutputAmountExceedsCap`），阻断 Recipient 篡改攻击。
5. **后置余额检查 (`return value balance checks`)**：
   在 `finalizeFillAndRefund` 阶段，核算兑换后保留的 Token 余额必须不低于预期下限，否则抛出 `PostBalanceCheckFailed`。
6. **原生代币本地转换 (`withdraw native-local address`)**：
   针对 Native ETH 输出，直接通过 Robinhood 链上的 `aeWETH.withdrawTo(trustedReactor, amount)` 销毁 WETH 并将原生 ETH 直接注入 Reactor 合约本地余额。**严格禁止且不包含任何跨链网关或 Bridge 调用**。
7. **恶意回调载荷过滤 (`filter arbitrary callback calldata`)**：
   限制 `callbackData.length <= 2048` 字节，杜绝内存耗尽或未知恶意 payload 注入。

---

## 3. 链上数据量化与 Gas 不确定性分析

基于真实证据输入文件 `T009_uniswapx_primary_receipt_check.json` 与 `T009_uniswapx_transaction_inputs.json`（10 笔链上成交记录）：

### 3.1 订单与目标合约分布
- **样本总数 $N$**: 10 笔交易
- **Native ETH 输出订单数**: 3 笔（占比 30.0%）
- **ERC-20 输出订单数**: 7 笔（占比 70.0%）
- **直接调用 Reactor 交易数**: 0 笔（0.0%，全部 10 笔均调用外层 Router/执行器机器人）
- **荷兰拍衰减阶段**:
  - `AT_OR_BEFORE_DECAY_START`: 8 笔 (80.0%)
  - `AFTER_DECAY_START`: 2 笔 (20.0%)
- **独占填充者匹配情况**:
  - `FILLER_EQUALS_EXCLUSIVE`: 6 笔 (60.0%)
  - `FILLER_DIFFERS_EXCLUSIVE`: 4 笔 (40.0%)

### 3.2 Gas 消耗与成本量化计算
- **Gas 使用量极值与极差**:
  - 最小 Gas: `194,115` gas（tx 3: 单腿简单兑换）
  - 最大 Gas: `1,915,318` gas（tx 1: 复杂多路径兑换）
  - Gas 极差 (Spread): `1,721,203` gas
  - 最大/最小比率: `9.867` 倍（存在显著的 Gas 不确定性跨度，达 1,721,203 gas）
  - 全样本平均 Gas: `720,471.7` gas
- **Native vs ERC20 差异量化**:
  - Native 输出订单平均 Gas: `784,984.7` gas ($n=3$)
  - ERC-20 输出订单平均 Gas: `692,823.3` gas ($n=7$)
  - 差值: `+92,161.4` gas（Native 订单由于额外触发 aeWETH 提款/原生转账逻辑，平均多消耗 92,161.4 gas，增幅 13.30%）
- **有效 Gas 单价**:
  - 最低单价: `20,000,000` wei (0.0200 gwei)
  - 最高单价: `20,572,000` wei (0.0206 gwei)
  - 单价差值: `572,000` wei (0.000572 gwei)
- **总 Gas 支出对账**:
  - 累加 Gas 支出乘积: `144,555,121,310,000` wei (~0.00014456 ETH)
  - 预期基准 Gas 支出: `144,555,121,310,000` wei
  - **对账差值**: **`0` wei**（精确对账一致）

### 3.3 判据退化（Metric Degeneracy）报告
- `direct_reactor_calls_degenerate`: **DEGENERATE**（样本数为 0，比例作为分母除以 0 退化，已显式标明并排除出综合裁决）；
- `native_sample_small`: 提示样本数 $n=3 < 5$，统计代表性有限，仅作为观测参考。

---

## 4. 最小范围工程差距计划 (Engineering Gap Plan)

| 组件 / 维度 | 现状与断言 | 差距分析与改造要求 | 风险与联动机制 |
|---|---|---|---|
| **合约接口** | `ArbExecutorV1.sol` (728行) 仅支持 Morpho 与 Uniswap V3/V4 回调 | 缺失 `IReactorCallback` (0x585da628)；需引入新原型或外层适配器 | 无法直接升级，改动涉及 15 个现有公开函数布局 |
| **状态机门禁** | 无针对 UniswapX 的状态管理 | 必须实现 `ENTERED_FILL` 门禁与 `activeOrderHash` 绑定 | 严防外部伪造 callback 注入恶意兑换 |
| **原生资产提款** | 无法直接将原生 ETH 划转至指定 Reactor | 接入 Robinhood 专属 `aeWETH.withdrawTo(reactor, amount)` (0x205c2878) | 杜绝调用跨链 Gateway/Bridge，仅限本地本地直接划转 |
| **Gas 不确定性** | 历史范围跨度 `1,721,203` gas (9.867x) | 链下报价预估需将上限设为 ≥ 1,200,000 gas，并加装 1.25x 浮动冗余 | 避免因 AMM 路径跳数或跨池滑点导致 OOG 撤单 |
| **多输出与税费** | 支持单/多 OutputToken 及协议费用注入 | 循环处理 outputs 时须逐个验证 token、recipient 与 cap 上限 | 任意一个 output 违背约束即全部原子回滚 |
| **链上出块特性** | Robinhood 链为按需出块（Idle 时停滞，负载时突发） | 荷兰拍衰减逻辑必须读取 `ArbSys(0x64).arbBlockNumber()` | `block.number` 返回的是 L1 估算高度，存在 ~12s 跳跃偏差 |
| **服务端 P4 联动** | P4 服务器侧缺乏 UniswapX 专属健康指标 | 接入滞后检测（dwell/lag）与硬停机开关（killswitch） | 严禁自动将 live 标志置为 true，参数修改需手动审核 |

---

## 5. 纯单元测试验证套件结果

测试套件 [tests/test_t009_uniswapx_callback_plan.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxcallbackplan/tests/test_t009_uniswapx_callback_plan.py) 包含 11 项纯脱机测试，覆盖全部要求：
1. `test_state_transition_happy_path`: **PASSED** (生命周期全阶段流转正常)
2. `test_fake_callback_reverts_when_not_entered_fill`: **PASSED** (未发起 fill 时调用 callback 被拒)
3. `test_fake_orders_hash_mismatch`: **PASSED** (伪造 orderHash 拦截)
4. `test_recipient_mutation_blocked`: **PASSED** (篡改收款人 recipient 拦截)
5. `test_signed_outputs_cap_exceeded`: **PASSED** (输出超限额拦截)
6. `test_strict_blocked_unauthorized_reactor`: **PASSED** (非信任 Reactor 拦截)
7. `test_invalid_router_target_blocked`: **PASSED** (非白名单 AMM Router 拦截)
8. `test_native_cannot_refund_before_outputs`: **PASSED** (输出未完成前提前 refund 拦截)
9. `test_arb_executor_v1_abi_incompatibility`: **PASSED** (证明 ArbExecutorV1 缺失 0x585da628，兼容性为 0)
10. `test_prototype_solidity_structure_and_offline_solc`: **PASSED** (本地离线 solc 0.8.26 语法编译通过，0 警告 0 错误)
11. `test_receipts_and_gas_uncertainty_reconciliation`: **PASSED** (数据与 Gas 乘积精确对账，差值 0 wei)

---

## 6. 最终交付产物清单

所有数据产物均已输出至目标目录：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxcallbackplan/`
- `callback_plan_manifest.json`: 全量工程清单与动态装配裁决
- `solidity_analysis.json`: ArbExecutorV1 源码审计与原型接口对比
- `gas_uncertainty_analysis.json`: 10 笔链上交易 Gas 统计与退化指标标记
- `worker_delivery.json`: 标准化交付验收摘要文件
