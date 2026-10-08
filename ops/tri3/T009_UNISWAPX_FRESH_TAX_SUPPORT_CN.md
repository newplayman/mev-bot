# T009 UniswapX 新时序队列代币税与回执转账充要边界审计报告 (T009_UNISWAPX_FRESH_TAX_SUPPORT_CN)

> **任务标识**：`T009_uniswapxfreshtaxsupport`  
> **执行约束**：仅前台运行（FOREGROUND ONLY）、离线无网络（OFFLINE ONLY）、严禁私钥/外部RPC/资金/部署/浏览器调用。  
> **核心原则**：
> 1. 脚本禁止预先写死任何结论性句子，所有结论由判据变量拼装并能随数据翻转；明确接受负向结论，绝不粉饰。
> 2. 禁止用形容词替代计算，数值结论紧跟统计值与差值；做不出换算显式报告「无法折算，原因是 X」。
> 3. 判据退化显式报告并隔离，样本量不足显式标注 DEGENERATE 并排除出总判。
> 4. 纯只读源码与回执证明审查，严禁从 Quoter 成功或 Transfer 事件推断无税 (tax-free)、最终输出交付 (final output delivery) 或真实净收益 (net EV)。

---

## 1. 证据源与输入数据凭证 (Input Evidence Provenance)

所有分析与审查均基于本地冻结的实际文件与源码清单，时钟域为 `MAC_CLIENT`。输入数据与合约源码特征值清单如下：

| 文件名称 / 路径 | 字节大小 (Bytes) | SHA-256 校验和 | 属性与状态说明 |
| :--- | :--- | :--- | :--- |
| `T009_primary_actual_quoter_resolved_success_1218Z.json` | 1,920 | `13e78d58f9322dbb07719517cd762adec7b0b20992f6093c479b3c865763fdcd` | 主输入：两笔真实成功 Quoter 且 Nonce 未占用订单 |
| `primary_fill_fresh_snapshot_1220Z/primary_success2_fill_matches.json` | 1,888 | `ea3e19949e789d9164381819cb0c8c89007965b4d58fe80f9a5e359e9e4f0da1` | 链上真实 Fill 事件匹配回执凭据 |
| `primary_fill_fresh_snapshot_1220Z/snapshot_manifest.json` | 599 | `10ff5bfdb0d46032a52cdfa8605ea6101f2e1d4bb11c99f0a88919cc5e6a5196` | 抓取快照元数据（628 片段，无 RPC 报错） |
| `T007b_shadowinputs/tax_cache.json` | 600,536 | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` | 主税费探测持久缓存（443 slots, 1,524 tax_results） |
| `T009_uniswapx_sources/BaseReactor.sol` | 6,024 | `a1a728929b5314526f0049606d2f17e9c8d1e2f19f56ffb8c59d5a68a4758e46` | 官方反应器底层结算与回调逻辑源码 |
| `T009_uniswapx_sources/V3DutchOrderReactor.sol` | 7,095 | `8fd9551212d70f6414df3a059bd4000cbd0a65caa0e34a442e79d278616d2af3` | V3 荷兰式拍卖订单解析与 Permit2 转账接口源码 |
| `T009_uniswapx_sources/CurrencyLibrary.sol` | 2,529 | `a8a5aecdb1e0c16d8ff935fb593608998e62d53431bb2f0287aa2b5823484629` | 原生货币与 ERC20 划转路由库源码 |
| `T009_uniswapx_permit2_sources/SignatureTransfer.sol` | 6,546 | `234effebbe1e7ad7a3c791ea2b411f8e90993b758479817eb32c8767ea62ee8d` | Permit2 签名见证代币转账合约源码 |
| `T009_uniswapx_quoter_sources/OrderQuoter.sol` | 3,223 | `54d90eccf8b5ce434a62db019bb627e77203a810f5b3e592ed34f8103eb2b50a` | 链下只读预检镜头合约源码 |
| `T009_uniswapx_weth_sources/impl_aeWETH.sol` | 2,116 | `b26087e549d2020917195e46ed1ec4e879905bb9b4eab0b7e64855a130e2dfce` | Arbitrum 扩展 WETH 网关代币实现源码 |

---

## 2. 真实样本与退化识别 (Actual Sample & Degeneracy Evaluation)

### 2.1 统计标量与退化判定
在 [tools/chain_census/t009_uniswapx_fresh_tax_support.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxfreshtaxsupport/tools/chain_census/t009_uniswapx_fresh_tax_support.py) 中，对实际 Quoter 成功且 Nonce 未占用订单进行了精确计数与阈值比对：

- **实际评估订单数 (total_orders_evaluated)**：`2` 笔；
- **统计稳健门槛 (sample_size_threshold)**：`5` 笔；
- **样本量差值 (delta_to_sample_threshold)**：`2 - 5 = -3`；
- **样本容量退化标志 (is_sample_size_degenerate)**：`True`；
- **退化原因 (degenerate_reason)**：`SAMPLE_SIZE_BELOW_5`；
- **税费缓存精确命中数 (exact_tax_hits)**：`0` 笔；
- **税费状态判定为 UNKNOWN 数 (cache_unknowns)**：`2` 笔（占比 `100.0%`）；
- **原生货币输出订单数 (native_outputs_count)**：`1` 笔；
- **链上名义 Fill 事件匹配数 (fill_events_matched)**：`2` 笔。

### 2.2 动态拼装裁决 (Rule 1 & Rule 2 验证)
> 样本容量判定为 DEGENERATE: 实际审查订单数量 n=2，较统计稳健门槛 5 差值为 -3；根据退化规则，样本不足已显式标记 DEGENERATE 并排除出全网总体推断；在审查的 2 笔订单中，输入代币税费缓存精确匹配命中数为 0 笔，因转账目标为交易者/填单人而非 AMM 池合约且金额不同，状态判定为 UNKNOWN 数为 2 笔 (占比 100.0%)，严格遵循「缓存缺失/不匹配判定为 UNKNOWN，绝不默认假定 0 税」准则；原生币输出订单数为 1 笔，CurrencyLibrary 以 call{value} 划转，与 WETH/aeWETH 包装合约语义不相等；匹配链上 Fill 名义事件数为 2 笔，标注为 EVENT_LOG_NOMINAL，无底层 storage balance diff 证明；OrderQuoter 仅在回调中接收名义衰减金额并立即 revert，不证明实际到账 (BalanceDiff)、AMM 可用性或最终输出交付；结论为负：当前镜头预检机制无法推导真实代币无税与最终结算交付，此为架构真实边界，客观如实呈现，绝不粉饰。

### 2.3 拒绝虚构每小时预期收益 ($/h)
- **收益估算状态 (hourly_revenue_status)**：`REFUSED_NO_TIMING_BOUNDS`；
- **每小时 EV 裁决 (ev_per_hour)**：`DEGENERATE`；
- **换算说明**：无法折算，原因是样本仅为 2 笔真实成交订单，n=2 < 5，且缺乏微秒级到达时序分布与全网连续未截断深度，严禁虚构预期收益或以形容词替代数值换算。

---

## 3. 两笔真实订单的充要边界逐笔审查 (Two Actual Orders Sufficiency Boundary)

### 3.1 订单 1: `0xae6a0923...` (ERC20 到 ERC20)
- **Order Hash**: `0xae6a09232ea97ae9782ffeb7927b9453c4a71e7c49d3967be8278b666b2d3910`
- **Quoter 锚定块号与哈希**: `83299775` (`0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8`)
- **输入资产**:
  - 代币地址: `0x5fc5360d0400a0fd4f2af552add042d716f1d168`
  - 名义原始金额: `3930330475` (raw units)
  - 精度状态: `UNKNOWN_NO_ONCHAIN_GETTER`（未在元数据或链上 getter 证明，保持原始标量）
- **输出资产**:
  - 代币地址: `0x45242320dbb855eea8fd36804c6487e10e97fcf9`
  - 名义原始金额: `782292361378071747674661` (raw units)
  - 交付接收方: `0x55e1d60c15174e9e06d7e125169933feace1de46` (swapper)
  - 精度状态: `UNKNOWN_NO_ONCHAIN_GETTER`
- **链上成交凭据 (`primary_success2_fill_matches.json`)**:
  - 交易哈希: `0xfc5345c1ff8e8bdfb06931be6868eb17245e0a82230ce43dd841f82c200ab1b3`
  - 成交块号: `83299776` (`0x4f70dc0`，距离 Quoter 观测头 +1 块)
  - 填单人 (Filler): `0xe0763177d7e80e290fc4fea055fae11f5024f687`
  - Nonce: `0xaf72578c56d6a2b48ed6717ee3cca62bb45580540132c8e0d34fc1180df1d70e`
- **税费缓存审查**:
  - 缓存中对 `0x5fc536...` 记录了针对 V3 池与 V4 PoolManager 的探测（sent=1e18，deficit_bps=0.0）；
  - 但订单结算流向为 `swapper -> filler (0xe076...)`，缓存内无 filler 接收方记录，且金额 `3930330475 != 1e18`；
  - 判定结果: `UNKNOWN_NO_EXACT_MATCH`（严格遵循不假设缺失为 0 税规则）。

### 3.2 订单 2: `0x1810589f...` (ERC20 到 Native ETH/BNB)
- **Order Hash**: `0x1810589feea917f07c45c057890937175300a4952fdeec5b46a9b3edfbbab006`
- **Quoter 锚定块号与哈希**: `83299897` (`0xb4134c48a78abed3b0fa57cec73da60e85203a9f8c6a9b3138f4acc1ae111d86`)
- **输入资产**:
  - 代币地址: `0x56910d4409f3a0c78c64dd8d0545ff0705389870`
  - 名义原始金额: `376729490485842360445733` (raw units)
  - 精度状态: `UNKNOWN_NO_ONCHAIN_GETTER`
- **输出资产**:
  - 代币地址: `0x0000000000000000000000000000000000000000` (NATIVE 资产)
  - 名义原始金额: `1839265167468428748` (wei)
  - 交付接收方: `0xa69376f6cc35d911741f7e8c0659480a551cd1bc` (swapper)
  - 精度状态: `NATIVE_18_DECIMALS_WEI`
- **链上成交凭据 (`primary_success2_fill_matches.json`)**:
  - 交易哈希: `0xe47b0ea23494c23f235d5681252c8d798d49e98d306cd9bb0bb1e6a7b148fb1e`
  - 成交块号: `83299903` (`0x4f70e3f`，距离 Quoter 观测头 +6 块)
  - 填单人 (Filler): `0xe0763177d7e80e290fc4fea055fae11f5024f687`
  - Nonce: `0x0468325ab5b7c2cd01abbe3bfa0672c4eff62e62d8bca262439a7536ef58b313`
- **税费缓存与资产边界审查**:
  - 输入代币 `0x5691...` 缓存内仅有池地址探测（1e18），无针对 filler 的转账探测，判定为 `UNKNOWN_NO_EXACT_MATCH`；
  - 输出资产为原生货币 `address(0)`，非 ERC20 代币，无 ERC20 税费；
  - 但原生货币由 `CurrencyLibrary.transferNative` 以 `recipient.call{value}` 交付，与包装代币 `aeWETH` 存在本质边界隔阂（原生币 ≠ 包装币）；
  - 填单人必须在本地持有未包装的原生资金；若只有 WETH，必须额外经过 `aeWETH.withdraw` 解包。

---

## 4. 第一性原理源码边界分析 (First Principles Source Code Boundaries)

通过对 5 个核心智能合约的源代码级审查，确立了以下不可跨越的逻辑充要边界：

```mermaid
sequenceDiagram
    autonumber
    actor Offchain as 离线调用者 (Quoter Lens)
    participant OQ as OrderQuoter.sol
    participant BR as BaseReactor.sol
    participant P2 as Permit2 (SignatureTransfer.sol)
    participant Filler as 填单人 / 交易路由
    participant Swapper as 交易发起人 (Swapper)

    Note over Offchain, OQ: 预检阶段 (quote 调用)
    Offchain->>OQ: quote(order, sig)
    OQ->>BR: executeWithCallback(SignedOrder, "")
    BR->>BR: _prepare(resolvedOrders)
    BR->>P2: permitWitnessTransferFrom(...)
    Note over P2: 仅调用 ERC20.transferFrom<br/>无余额差值对比 (No BalanceDiff)
    BR->>OQ: reactorCallback(resolvedOrders, "")
    Note over OQ: 关键断点: 仅接收名义衰减金额<br/>立即 revert(abi.encode(resolvedOrders[0]))!
    OQ-->>Offchain: 捕获 Revert 并解码 ResolvedOrder
    Note over BR: 状态完全回滚！<br/>_fill 从未执行！

    Note over Filler, Swapper: 真实链上成交阶段 (execute 交易)
    Filler->>BR: executeWithCallback(...)
    BR->>BR: _prepare (实际转移输入代币)
    Filler->>Filler: AMM 路由兑换 (可能遭遇税费滑点)
    Filler->>BR: 准备输出代币
    BR->>BR: _fill (转出代币给 Swapper)
    BR-->>Swapper: transferFill (call value 或 safeTransferFrom)
    BR->>BR: emit Fill(...) [名义事件凭证]
```

### 4.1 OrderQuoter: 回调接收名义申报金额而非实际 BalanceDiff
- **代码位置**: [T009_uniswapx_quoter_sources/OrderQuoter.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_quoter_sources/OrderQuoter.sol#L59-L67)
- **审查事实**:
  ```solidity
  function reactorCallback(ResolvedOrder[] memory resolvedOrders, bytes memory) external pure {
      if (resolvedOrders.length != 1) revert OrdersLengthIncorrect();
      bytes memory order = abi.encode(resolvedOrders[0]);
      assembly { revert(add(32, order), mload(order)) }
  }
  ```
  `OrderQuoter` 作为回调接收方，仅接收 DutchDecay 曲线算出的名义金额，完全没有通过 `balanceOf(address(this))` 计算转入前后的差额 (`actualBalanceDiff`)。
- **充要边界**: **Quoter 成功绝不等于代币无税 (No Quoter result == tax-free)**。对于转账扣税代币 (Fee-on-Transfer)，用户扣除了 100 单位，接收者可能仅收到 90 单位，但 Quoter 依然成功并报告 100 单位。

### 4.2 BaseReactor: 预检成功不等于最终输出交付
- **代码位置**: [T009_uniswapx_sources/BaseReactor.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/BaseReactor.sol#L40-L52)
- **审查事实**:
  `executeWithCallback` 严格在 `IReactorCallback` 之后才执行 `_fill(resolvedOrders)`。而在 `OrderQuoter` 中，代码在 `reactorCallback` 中强制抛出 revert 中断了执行流。
- **充要边界**: **Quoter 成功绝不等于最终输出可交付 (No Quoter result == final output delivery)**。填单人是否有能力交付对应数量的输出代币、是否有足够的授权与余额，预检阶段完全未做验证。

### 4.3 Permit2: 盲目转账与转账税盲区
- **代码位置**: [T009_uniswapx_permit2_sources/SignatureTransfer.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_permit2_sources/SignatureTransfer.sol#L67)
- **审查事实**:
  ```solidity
  ERC20(permit.permitted.token).safeTransferFrom(owner, transferDetails.to, requestedAmount);
  ```
  Permit2 仅负责签名核验与单次 `transferFrom` 调用，不包含对接收方到账余额的断言。
- **充要边界**: 输入资金即使成功扣款，也无法保证能够按名义面额全额注入后续 AMM 池中。

### 4.4 CurrencyLibrary 与 aeWETH: 原生币与包装币绝对隔离
- **代码位置**: [T009_uniswapx_sources/CurrencyLibrary.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/CurrencyLibrary.sol#L36-L52) 与 [T009_uniswapx_weth_sources/impl_aeWETH.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_weth_sources/impl_aeWETH.sol#L50-L66)
- **审查事实**:
  - 原生货币以 `recipient.call{value: amount}("")` 划转；
  - `aeWETH` 是具备 `deposit()` / `withdraw()` 方法的智能合约；
  - 订单 2 的输出代币为 `0x000...000`，填单人必须提供原生 ETH/BNB，任何假设可以直接使用 WETH 进行交付的逻辑均会导致交易失败。
- **充要边界**: **原生币 ≠ 包装币 (native ≠ wrapped)**，无显式解包/包装凭证前严禁等同。

### 4.5 独立代币预算与 Gas 扣减边界
- **审查事实**:
  订单 2 要求的原生货币预算为 `1839265167468428748` wei。这是针对特定接收人 `0xa693...` 的独立代币交付预算。
- **充要边界**:
  交易执行所产生的 Gas 消耗（`gasUsed * effectiveGasPrice`）由发起人（填单人）承担，**严禁从接收者的代币预算中进行扣除**。每个接收人的 Token 交付预算必须独立计算、完整保证。

### 4.6 名义事件凭证 vs 存储/余额证明
- **审查事实**:
  链上捕获的 `Fill` 日志（例如订单 1 的 logIndex `0x43`，订单 2 的 logIndex `0x19`）仅为合约主动抛出的事件。
- **充要边界**:
  - 标记为 `EVENT_LOG_NOMINAL`；
  - 事件的存在证明了代码路径到达，但不能作为证明代币实际到账与无税的 `BALANCE_OR_STORAGE_PROOF`；
  - 3 笔原生内部追踪状态在无完整 debug trace 支持下保持 `UNKNOWN`。

---

## 5. 产物交付与自包含验证清单 (Delivery Manifest)

本审计任务生成了完整的格式化 JSON 产物，存放于指定的 `OUT_DIR` 中：

1. **完整评估报告**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxfreshtaxsupport/t009_uniswapx_fresh_tax_support_evaluation.json`  
   （包含两笔订单的逐项资产输入/输出、税费缓存检索、链上成交凭据及 5 大边界判据详情）
2. **审查摘要**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxfreshtaxsupport/t009_uniswapx_fresh_tax_support_summary.json`  
   （包含退化统计、动态裁决句子、经济性换算说明及全部 10 项输入文件哈希清单）
3. **源码边界专项分析**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxfreshtaxsupport/t009_uniswapx_fresh_tax_support_source_boundary.json`  
   （包含 OrderQuoter, BaseReactor, SignatureTransfer, CurrencyLibrary, aeWETH 的源码级功能断言）
4. **Worker 交付文件**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxfreshtaxsupport/worker_delivery.json`  
   （标准交付元数据，标注 degenerate=true, order_count=2, delta_to_threshold=-3）

---

## 6. 单元测试与边界覆盖汇总 (Unit Tests & Coverage Summary)

通过 [tests/test_t009_uniswapx_fresh_tax_support.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxfreshtaxsupport/tests/test_t009_uniswapx_fresh_tax_support.py) 实现了 15 项具有实质性判决意义的测试用例，覆盖全部边缘场景：

| 测试函数名称 | 覆盖规范场景 | 校验结果 |
| :--- | :--- | :--- |
| `test_missing_cache` | 缓存文件缺失/空时判定为 UNKNOWN，绝不默认假定 0 税 | PASSED |
| `test_expired_cache` | 超过 TTL (86400s) 的缓存条目标记为过期并拒绝使用 | PASSED |
| `test_wrong_key_and_rule_version` | 路由/接收方类型不符或规则版本非 1 判定为不匹配 | PASSED |
| `test_zero_as_actual_different_from_missing` | 显式探测 0 税 (CERTIFIED_ZERO_TAX) 与缺失 (UNKNOWN) 严格区分 | PASSED |
| `test_direction_and_recipient_mismatch` | 缓存中为 AMM 池接收方，订单为填单人/用户，判定为 UNKNOWN | PASSED |
| `test_amount_mismatch` | 探测固定金额 1e18 与订单实际标量不符，判定为 UNKNOWN | PASSED |
| `test_raw_units_and_unknown_decimals` | 原始单位无链上 getter 证明，精度严格标记为 UNKNOWN | PASSED |
| `test_native_wrapper_and_aeWETH` | 原生币 address(0) 经 call{value} 拨付，与 aeWETH 包装合约语义不相等 | PASSED |
| `test_fee_on_transfer_balance_diff_unknown` | Permit2/Quoter 不检测余额差值，转账税无法被 Quoter 察觉 | PASSED |
| `test_nominal_events_vs_storage_proof` | Fill 名义事件标记为 EVENT_LOG_NOMINAL，非存储/余额证明 | PASSED |
| `test_notax_cannot_infer_from_quote` | Quoter 成功不代表无税、资金可用于 AMM 或最终输出交付 | PASSED |
| `test_actual_2sample_degeneracy_and_no_hourly_inference` | 实际 n=2 < 5 触发 DEGENERATE，禁止 $/h 换算并给出原因 | PASSED |
| `test_dataflip_verdict_reversal` | **动态数据翻转测试**：注入 6 笔订单后退化标志翻转为 SUFFICIENT，证明无写死结论 | PASSED |
| `test_source_code_analysis` | 5 个关键合约源码分析断言全面通过 | PASSED |
| `test_e2e_run_and_artifact_generation` | 端到端执行生成完整产物并验证结构合法性 | PASSED |

**测试执行摘要**：
```
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0
collected 15 items

tests/test_t009_uniswapx_fresh_tax_support.py ...............            [100%]

============================== 15 passed in 0.04s ==============================
```

---

## 7. 结论与架构决议 (Final Verdict & Architectural Conclusion)

1. **客观负向事实结论**：
   Quoter 镜头预检（`OrderQuoter.sol`）本质上是在智能合约回调中通过抛出 Revert 窃取名义订单信息的纯链下观察模式。它仅验证了 Nonce、签名和调用时的名义余额，从不验证代币转账税（`actualBalanceDiff`），且因为在回调处主动中断，后续的最终交付（`_fill`）和实际 AMM 路由兑换完全未被触碰。因此，**不能也不应依据 Quoter 成功断言代币无税、资金可用于 AMM 或最终交付保证**。
2. **数据充分性隔离**：
   本次捕获包含 2 笔真实成交且 Nonce 未占用订单，样本规模 `n=2 < 5`（差值 `-3`），正式标记为 `DEGENERATE` 并排除出全网总体收益建模，客观呈现系统的真实边界。
