# T009 UniswapX 原生 ETH 输出注资机制与顶层调用到达证明审计报告

## 1. 任务背景与核心问题定义

在 Robinhood 链（Chain ID: 4663 / 十六进制 `0x1237`）上执行的 UniswapX Dutch V3 订单结算中，存在两种截然不同的资产结算流向：
1. **ERC20 代币输出**：BaseReactor 在 `_fill` 阶段通过 `ERC20.safeTransferFrom(msg.sender, recipient, amount)` 由 filler 直接划转至 recipient，要求 filler 事先授权（Approve）。
2. **原生 ETH 代币输出**（`output.token == 0x0000000000000000000000000000000000000000`）：BaseReactor 在 `_fill` 阶段直接执行 `recipient.call{value: amount}("")`。该操作**必须且只能消耗 BaseReactor 合约自身的原生 ETH 余额**（`address(this).balance`）。

本项目（T009_uniswapxnativefunding）聚焦于第一性原理，对原生 ETH 输出的资金注入（Funding）路径与顶层交易调用的到达证明（Top-Call Reach Proof）进行严格离线审验与算术比对。本审计报告绝不使用收据会计、净收益概算或路由全景图进行替代推断，而是立足于不可篡改的链上交易数据（`getTransactionByHash`）、收据（`getTransactionReceipt`）以及官方合约源码。

---

## 2. 官方源码 SHA256 锚点与代码证据

只读源码目录位于：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources`。所有合约源码的 SHA256 校验与关键代码锚点已 100% 验证通过：

| 合约源文件 | SHA256 校验和 | 验证状态 | 关键代码锚点及行内逻辑 |
| :--- | :--- | :---: | :--- |
| `BaseReactor.sol` | `a1a728929b5314526f0049606d2f17e9c8d1e2f19f56ffb8c59d5a68a4758e46` | **匹配** | 1. `_transferInputTokens(order, msg.sender);`<br>2. `IReactorCallback(msg.sender).reactorCallback(resolvedOrders, callbackData);`<br>3. `output.token.transferFill(output.recipient, output.amount);`<br>4. `emit Fill(orders[i].hash, msg.sender, resolvedOrder.info.swapper, resolvedOrder.info.nonce);`<br>5. `CurrencyLibrary.transferNative(msg.sender, address(this).balance);`<br>6. `receive() external payable {}` |
| `CurrencyLibrary.sol` | `a8a5aecdb1e0c16d8ff935fb593608998e62d53431bb2f0287aa2b5823484629` | **匹配** | 1. `address constant NATIVE = 0x0000000000000000000000000000000000000000;`<br>2. `return currency == NATIVE;`<br>3. `if (isNative(currency)) { transferNative(recipient, amount); } else { ERC20(currency).safeTransferFrom(msg.sender, recipient, amount); }`<br>4. `(bool success,) = recipient.call{value: amount}(""); if (!success) revert NativeTransferFailed();` |
| `IReactor.sol` | `746782529a446f8ee500d763ba93e3bb0dfac93b5cae14f72d7606c29bcc2205` | **匹配** | 1. `function execute(SignedOrder calldata order) external payable;`<br>2. `function executeWithCallback(SignedOrder calldata order, bytes calldata callbackData) external payable;`<br>3. `function executeBatch(SignedOrder[] calldata orders) external payable;`<br>4. `function executeBatchWithCallback(SignedOrder[] calldata orders, bytes calldata callbackData) external payable;` |
| `ReactorStructs.sol` | `21ca774c25cf8e1bcfbe2ba27a652f5e04f36debda6bb8f4f01db7f1da659e2c` | **匹配** | 1. `struct SignedOrder { bytes order; bytes sig; }`<br>2. `struct OutputToken { address token; uint256 amount; address recipient; }` |

---

## 3. 顶层调用到达证明与 Calldata 严格解码

### 3.1 官方 Reactor 接口的精确 Selector 定义
依据 `IReactor.sol` 与 `ReactorStructs.sol`，官方四类直接结算方法的 4 字节函数签名哈希计算如下：
- `execute((bytes,bytes))` $\rightarrow$ `0x3f62192e`
- `executeWithCallback((bytes,bytes),bytes)` $\rightarrow$ `0x0d335884`
- `executeBatch((bytes,bytes)[])` $\rightarrow$ `0x0d7a16c3`
- `executeBatchWithCallback((bytes,bytes)[],bytes)` $\rightarrow$ `0x13fb72c7`

### 3.2 实际交易顶层目标分析
在对捕获的全部 10 笔实际交易（`tx_hash` 前缀覆盖 `0x11d2aa`, `0x33f369`, `0x9c9b73`, `0xf13ae6`, `0x997760`, `0xfe5a84`, `0x2cd687`, `0xeb94cb`, `0xffafdc`, `0x43c729`）进行审查后发现：
- 官方规范 Reactor 地址：`0x000000007a1c8e570011eedf86a2a35593013cba`
- 实际直接调用 Reactor 的交易数：**0 笔**（占比 0/10）
- 实际调用外部路由/执行器合约（Outer Router/Executor）的交易数：**10 笔**（占比 10/10）

### 3.3 顶层外部合约 Entrypoint 标记原则
根据规范要求，当 `top.to != reactor` 时：
1. **严格保持外部合约 Entrypoint 为 `UNKNOWN`**。
2. **严禁仅凭输入 Calldata 中包含某些特定 Selector 或 Order 数据就推断其为 Reactor 回调函数**。外部合约具有私有或专有的调度逻辑（例如本次样本中出现的 `0x674cba91`, `0x9e79d47a`, `0x0000010a`, `0xbc4a02e4`, `0x2f09b372`, `0x4c067550`, `0x6a7d9be5`），其顶层入口语义无法直接映射到开源公开接口。
3. 签名数据（Signature）属于公共透明链上数据，严格作为静态字节处理，不包含私钥且不产生任何安全泄露。

---

## 4. 链上交互五大角色严格分离与拓扑分析

在分析 MEV 与 UniswapX 交互流向时，必须明确区分 5 个不同主体角色，不可相互混淆：

1. **`top.from`（顶层发起方 / EOA）**：签署并广播 L2 交易的外部账户（私钥控制者）。
2. **`top.to`（顶层调用目标）**：交易直接交互的合约地址（本样本中为各 Filler 专属 Router/Executor 合约）。
3. **`filler`（BaseReactor 视角下的调用方）**：直接向 BaseReactor 发起调用的合约（即收据 `Fill` 事件中记录的 `msg.sender`）。
4. **`swapper`（订单签名者 / 交易用户）**：Off-chain 签署 UniswapX 订单的用户地址。
5. **`recipient`（代币接收方）**：订单中明确指定的代币接收地址（通常与 swapper 相同，但亦可由 swapper 指定为第三方）。

在实际捕获的 10 笔交易中，角色拓扑验证如下：
- `top.from == filler` 数量：0/10（EOA 从未直接调用 BaseReactor）
- `top.to == filler` 数量：10/10（顶层目标外部合约即为 BaseReactor 的直接调用方，证明存在中间路由执行器）
- `filler == swapper` 数量：0/10（无自成交虚假交易）
- `swapper == recipient` 数量：10/10（全部为原用户自收，无第三方代收）

---

## 5. 原生 ETH 注资算术比对与到达证明

### 5.1 原生 ETH 输出订单需求与实际 `tx.value` 对比
在处理的 10 笔交易中，共有 3 笔涉及原生 ETH 输出（Row 0, Row 6, Row 7）：

| 序号 | 交易哈希 (tx_hash) | 订单哈希 (order_hash) | 需求原生 ETH (wei) | 实际 `tx.value` (wei) | 算术差值 (wei) | 顶层充值是否充足 | 收据状态 |
| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Row 0 | `0x11d2aa2b...8a27` | `0x66cc88cf...1db3` | 8,629,060,375,593,092,413 | 0 | -8,629,060,375,593,092,413 | **不足** | 1 (成功) |
| Row 6 | `0x2cd68790...185e` | `0xc39f8fba...443e` | 2,327,223,580,346,146,771 | 0 | -2,327,223,580,346,146,771 | **不足** | 1 (成功) |
| Row 7 | `0xeb94cb3e...62c9` | `0x0eb80c86...d8e3` | 378,550,810,361,522,050 | 0 | -378,550,810,361,522,050 | **不足** | 1 (成功) |
| **总计** | **3 笔 Native 订单** | - | **11,334,834,766,300,761,234** | **0** | **-11,334,834,766,300,761,234** | **3/3 不足** | **100% 成功** |

### 5.2 核心判据解析：`top.txvalue` 不足并不蕴含 Fill 失败
在第一性原理视角下，**`top.txvalue < required` 并不意味着订单结算失败（does NOT imply failedFill）**。其理论与合约工程事实如下：
1. **回调注资机制（Callback Funding）**：若通过 `executeWithCallback` / `executeBatchWithCallback` 执行，或由外部中间合约进行编排，外部合约可以在 `_fill` 执行之前，通过调用 `BaseReactor.receive()`（即直接转账 ETH）向 BaseReactor 合约充入足够的原生 ETH。
2. **库存注资机制（Inventory Sourcing）**：外部执行器合约内部可能自备 ETH 资金池，在调用 BaseReactor 之前或执行流程中动态注资。
3. **收据事实证明**：全部 3 笔原生 ETH 订单的收据状态均为 `status = 1`（成功），且均成功触发了包含该订单哈希的 `Fill` 事件。如果 BaseReactor 在 `_fill` 时未持有足够的原生 ETH，`CurrencyLibrary.transferNative` 中的 `(bool success,) = recipient.call{value: amount}("")` 必然失败并抛出 `NativeTransferFailed()`，导致整笔交易 revert。

### 5.3 WETH 与 Native ETH 的严格区分（非别名关系）
- 链上 WETH 地址（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）是 ERC20 合约地址；
- 原生 ETH 在以太坊与 EVM 体系中严格表示为 `0x0000000000000000000000000000000000000000`。
- **严禁假设 WETH 与 Native ETH 存在自动等价或别名关系**。
- 收据日志中即使观察到 WETH 的 `Withdrawal` 事件（或金额匹配的 WETH `Transfer`），也**不能自动证明**原生 ETH 已经转交至 recipient。因为解包出的原生 ETH 仍可能滞留在合约内部、转给第三方或用于支付其它开销。在缺乏内部调用追踪（Internal Call Traces）的情况下，recipient 原生 ETH 到达性证明状态必须严格标为：
  `native_recipient_transfer_proof = "UNKNOWN_NO_TRACE"`。

---

## 6. 最小回调工程实现规范（Minimal Callback Engineering）

基于 `BaseReactor.sol` 和 `CurrencyLibrary.sol` 的源码逻辑，若构建自主 Filler 执行器，必须严格满足以下 5 步最小回调工程要求：

```mermaid
sequenceDiagram
    autonumber
    actor Swapper as 用户 (Swapper)
    participant Permit2 as Permit2
    participant Reactor as BaseReactor
    participant Executor as 自研执行器 (Filler / Callback)
    participant Pool as AMM 池 (Uniswap V3)
    actor Recipient as 接收者 (Recipient)

    Note over Reactor,Executor: 1. _prepare 阶段
    Reactor->>Permit2: transferFrom(swapper, msg.sender, inputAmount)
    Permit2-->>Executor: 划转用户输入资产 (无需预置输入本金)
    
    Note over Executor,Pool: 2. reactorCallback 回调阶段
    Reactor->>Executor: reactorCallback(resolvedOrders, callbackData)
    Executor->>Pool: Swap(inputToken -> WETH / ERC20)
    Pool-->>Executor: 返回输出资产
    opt 若订单输出为原生 ETH
        Executor->>Executor: WETH.withdraw(amount) 解包为原生 ETH
        Executor->>Reactor: low-level call{value: >= amount}("") 充值到 BaseReactor
        Note right of Reactor: 触发 BaseReactor.receive()
    end
    opt 若订单输出为 ERC20
        Executor->>Reactor: ERC20.approve(Reactor, amount)
    end
    Executor-->>Reactor: 回调成功返回

    Note over Reactor,Recipient: 3. _fill 阶段
    alt 原生 ETH
        Reactor->>Recipient: call{value: amount}("")
    else ERC20
        Reactor->>Recipient: safeTransferFrom(msg.sender, recipient, amount)
    end
    Reactor-->>Swapper: emit Fill(...)
    opt 多余原生 ETH 退款
        Reactor->>Executor: transferNative(msg.sender, balance)
    end
```

### 关键工程警示
> **免预置输入资产不等于免 Gas / 免注资成本**：
> 虽然在 `_prepare` 阶段可通过 Permit2 提前获得 swapper 的输入资产（`Input capital not prepositioned needed`），但完成整个闭环依然必须自备用于解包、L2 Gas、AMM 兑换滑点以及可能存在的垫资缓冲资金（`!= gas/native funding free`）。

---

## 7. 判据退化检测与动态拼装结论

### 7.1 指标退化（Degeneracy）判定矩阵
本工具具备自适应退化发现能力，当样本集规模异常时主动隔离，不将无效指标混入总裁决：
- `records_count_degenerate`: False（样本总数 10 >= 1）
- `native_orders_count_degenerate`: False（原生 ETH 订单数 3 >= 1）
- `direct_reactor_count_degenerate`: True（直接调用 Reactor 次数为 0，显式标明并排除出直接解码统计）
- `outer_contract_count_degenerate`: False（外部合约调用数 10 >= 1）
- `shortfall_denominator_degenerate`: False（分母为 3，无除以零退化）

### 7.2 动态拼装裁决输出（无死写结论）
- **身份核验裁决**：
  `PASS_IDENTITY_VERIFIED: Successfully joined and verified 10 transactions against receipts and primary check records on chain 4663 with 0 identity conflicts.`
- **顶层到达裁决**：
  `All 10/10 transactions targeted outer router/executor contracts (direct reactor call count = 0/10). Per specification, outer contract entrypoints are strictly marked UNKNOWN.`
- **原生注资裁决**：
  `Analyzed 3 native ETH output orders requiring 11334834766300761234 wei total. Top tx.value shortfall count: 3/3 (total top tx.value = 0 wei, net difference = -11334834766300761234 wei). Crucially, top.txvalue insufficient does NOT imply failedFill because callback/inventory injection applies; actual receipt success rate is 10/10 (100.0%).`
- **到达证明裁决**：
  `Recipient native ETH delivery proof for all 3 native orders is UNKNOWN_NO_TRACE. Reason: EVM call{value} execution traces are absent from logs; WETH transfer/withdrawal cannot substitute native proof.`

---

## 8. 测试套件验证与验收记录

所有 12 项单元与集成测试均一次性顺利通过：
```
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxnativefunding
collected 12 items

tests/test_t009_uniswapx_native_funding.py::test_sources_sha_and_anchors PASSED [  8%]
tests/test_t009_uniswapx_native_funding.py::test_nondirect_outer_entrypoint_unknown PASSED [ 16%]
tests/test_t009_uniswapx_native_funding.py::test_direct_reactor_calldata_decoding_all_selectors PASSED [ 25%]
tests/test_t009_uniswapx_native_funding.py::test_noncanonical_offset_detection PASSED [ 33%]
tests/test_t009_uniswapx_native_funding.py::test_zero_txvalue_insufficient_does_not_imply_failed_fill PASSED [ 41%]
tests/test_t009_uniswapx_native_funding.py::test_no_assumed_weth_native_alias PASSED [ 50%]
tests/test_t009_uniswapx_native_funding.py::test_metric_degeneracy_detection PASSED [ 58%]
tests/test_t009_uniswapx_native_funding.py::test_identity_conflict_detection PASSED [ 66%]
tests/test_t009_uniswapx_native_funding.py::test_full_real_census_execution PASSED [ 75%]
tests/test_t009_uniswapx_native_funding.py::test_batch_native_multiorder_matching PASSED [ 83%]
tests/test_t009_uniswapx_native_funding.py::test_direct_reactor_msg_value_sufficient_funded PASSED [ 91%]
tests/test_t009_uniswapx_native_funding.py::test_strict_rpc_chain_id_rejection PASSED [100%]

============================== 12 passed in 0.12s ==============================
```

所有交付文件已就绪于 `OUT_DIR`（`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxnativefunding`）：
- `worker_delivery.json`
- `native_funding_analysis.json`
