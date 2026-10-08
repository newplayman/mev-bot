# T009 UniswapX Receipt 真实链上收据核算与离线对账报告

## 1. 任务背景与核心准则

本任务面向 **Robinhood Chain (chainId 4663, 0x1237)** 上部署的 UniswapX 协议，基于真实交易原始收据 (`eth_getTransactionReceipt`)、区块元数据 (`eth_getBlockByNumber`) 与前序普查捕获的 Fill 事件，进行严格的第一性原理收据核算（Receipt Accounting），而非仅依赖 Fillledger 或公开 API 报价映射。

### 1.1 核心审计与对账准则
1. **事实为本，结论随判据翻转**：禁止预先写死结论性语句，所有结论必须由判据变量数值动态拼装。结论为负（如参数缺失、样本退化）是客观真实且符合预期的反映，绝不粉饰。
2. **禁止形容词替代计算**：所有比较严格列出实测值、基准值与数值差值（`value`, `base`, `diff = value - base`）。无法换算之处明确标注「无法折算，原因是 X」。
3. **判据退化自检与显式排除**：对分母接近 0、样本数不足等退化场景显式标注 `DEGENERATE`，并排除于总裁决之外。
4. **单笔交易多 Fill 守恒原则**：同一笔交易若包含多个 Fill 事件，整笔交易保留单个 Gas 总开销，单个订单的分摊 Gas 严格判定为 `UNKNOWN`（缺乏执行追踪 trace 分摊语义）。
5. **代币余额变动与角色严格隔离**：基于标准 ERC20 `Transfer` 日志保留整数精度（integer wei / units）余额变动，严格区分 `swapper`、`filler`、`recipient`、`msgsender`，严禁未经证明的实体控制器归属推测（no controller inference）。
6. **转账税与原生流向严禁臆测**：转账税（Fee-on-Transfer）代币的实际到账与现金变动在缺乏执行前后余额快照时判定为 `UNKNOWN`；原生代币（Native ETH）在缺少 `transaction.value` 或 trace 时判定为 `UNKNOWN`，严禁默认当作 0；L1 费用重叠语义未提供判定为 `UNKNOWN`，严禁双重计费或臆测 USD 价格。

---

## 2. 官方合约源码凭据与架构锚点 (Official Sources Verification)

根据官方合约源码（`BaseReactor.sol`、`ResolvedOrderLib.sol`、`CurrencyLibrary.sol`、`ReactorEvents.sol`）的本地字节与哈希比对：

### 2.1 源码 SHA256 确证
- **`BaseReactor.sol`**:
  - SHA256: `a1a728929b5314526f0049606d2f17e9c8d1e2f19f56ffb8c59d5a68a4758e46`
  - 字节大小: 6024 bytes
  - 核心结算锚点:
    - 回调触发 (Line 50): `IReactorCallback(msg.sender).reactorCallback(resolvedOrders, callbackData);`
    - 输出转账 (Line 116): `output.token.transferFill(output.recipient, output.amount);`
    - 成交事件 (Line 119): `emit Fill(orders[i].hash, msg.sender, resolvedOrder.info.swapper, resolvedOrder.info.nonce);`
    - 原生代币退款 (Line 127): `CurrencyLibrary.transferNative(msg.sender, address(this).balance);`
- **`ResolvedOrderLib.sol`**:
  - SHA256: `2cb5e1412e4cf429c29f0f8ad023f1336213c8b3c308c6489b82f692738bb41a`
  - 字节大小: 828 bytes
- **`CurrencyLibrary.sol`**:
  - SHA256: `a8a5aecdb1e0c16d8ff935fb593608998e62d53431bb2f0287aa2b5823484629`
  - 字节大小: 2529 bytes
  - 核心转账锚点:
    - ERC20 转账 (Line 42): `ERC20(currency).safeTransferFrom(msg.sender, recipient, amount);`
    - 原生转账 (Line 50): `(bool success,) = recipient.call{value: amount}("");`
- **`ReactorEvents.sol`**:
  - SHA256: `fceeb1ab696066fd9cec20c996d2d2fe6c9176cf69d60501f3f242db423866f4`
  - 字节大小: 674 bytes
  - 事件声明: `event Fill(bytes32 indexed orderHash, address indexed filler, address indexed swapper, uint256 nonce);`

### 2.2 官方结算流程第一性原理推论
1. 在 `BaseReactor` 架构中，Filler（即 `msg.sender`）通过 `executeWithCallback` 触发回调，并在回调中筹措或闪电兑换 Swapper 所需的 `outputs` 代币；
2. Reactor 合约直接调用 `CurrencyLibrary.transferFill` 将输出代币转移给各 `output.recipient`；
3. 实际链上 `Transfer` 流水可确证输出代币确实已支付给接收方，但**无法由此确认 Filler 的实际 PnL**（在缺乏 Filler 内部执行 trace、初始与终止库存快照、以及链外对冲事实的前提下，利润判定严格为 `UNKNOWN`）。

---

## 3. 收据标识与事件解码数值审计

### 3.1 样本与收据有效性判据
在主捕获数据 `T009_uniswapx_receipt_inputs.json` 中共观测到 10 笔收据记录：
- **总处理收据数**: `10`
- **合规有效收据数**: `10` (合规率: `100.00%`, 异常差值: `0`)
- **失败或被拒收据数**: `0`
- **状态校验**: 所有收据 `status == 1`（`0x1`，未出现状态为 0 的失败交易）。
- **标识全等校验**: 10 笔收据的 `txHash`、`blockNumber`、`blockHash` 与前序捕获的 `expected_fills` 实现 `100.00%` 全等对应（差值: `0`）。
- **事件日志匹配**: 每笔收据的 logs 中均成功解析出对应 `logIndex` 的 `Fill` 事件。

### 3.2 ABI 与脏填充（Dirty Padding）严格校验
- **`Fill` 事件 Topic0**: `0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66`
  - 10 笔 Fill 事件全部满足高 12 字节全零校验（脏填充数: `0`）。
- **`Transfer` 事件 Topic0**: `0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef`
  - 116 笔 Transfer 事件全部满足 3 topics 结构与高 12 字节全零校验（脏填充数: `0`）。
- **重组标志 (Removed)**: 0 笔日志被标记为 removed（重组抛弃数: `0`）。
- **重复冲突 (Duplicate Conflict)**: 0 笔冲突 logIndex（冲突数: `0`）。

---

## 4. 费用核算、Gas 分摊与资金流水账本

### 4.1 L2 执行 Gas 开销
- **累计 L2 Gas 开销**: `144,555,121,310,000` wei
- **单笔交易平均 L2 Gas 开销**: `14,455,512,131,000` wei
- **单笔交易包含多 Fill 数量**: `0` 笔（本样本集中每笔交易恰好包含 1 笔 Fill，各订单 Gas 分摊为 `100.0%` 精确对应）。
- **单笔多 Fill 分摊规则**: 若同一交易出现 >1 笔 Fill，系统严格将整笔交易保留单个 Gas 总开销，而将每笔订单的 Gas 分摊标记为 `UNKNOWN`（由于缺乏内部执行 trace，无法推断各自计算消耗）。

### 4.2 L1 费用重叠与 USD 折算说明
- **L1 Fee 判定**: `UNKNOWN`
  - 原因: 收据中虽包含 `gasUsedForL1` 字段，但未提供官方精确的 L1 gasPrice 与计费标量语义，为避免双重计费或主观公式臆测，严格标记为 `UNKNOWN`。
- **USD 价值折算**: `无法折算，原因是缺少官方权威预言机价格数据与完整时间窗口`。

### 4.3 原生代币（Native ETH）流向判定
- **原生代币流动**: `UNKNOWN`
  - 原因: 原始收据及区块数据未提供完整交易体 `transaction.value`，且缺乏内部调用跟踪（`debug_traceTransaction`），无法仅凭收据日志推断是否存在原生 ETH 内部流转或退款。系统严格拒绝默认设置为 0。

### 4.4 ERC20 整数余额变动与角色分类
系统对 116 笔有效 `Transfer` 事件进行逐地址、逐代币整数累加，严格隔离角色流向：
- **`msgsender` (EOA 触发地址)**: 负责发起调用并支付 L2 Gas。
- **`filler` (执行合约/套利合约)**: 接收 Swapper 的输入代币，向相关 DEX 池转移资产，并将输出代币交割。
- **`swapper` (订单原始发起人)**: 支出输入代币，按整数精确收入目标代币。
- **`recipient` / `liquidity_or_pool`**: 外部流动性池或费用接收地址。
- **实体推断控制**: 严格遵守 `no controller inference`，不将 EOA `msgsender` 与合约 `filler` 主观合并为同一实体。

### 4.5 Fee-on-Transfer (转账税) 判定
- **FoT 现金变动**: `UNKNOWN`
  - 原因: 转账日志中的整数金额反映 transfer 调用参数，但部分代币可能存在燃烧或扣税逻辑，在缺乏合约状态前后快照（actual balance snapshots before/after）的前提下，实际到账现金流无法确认，严格标记为 `UNKNOWN`。

---

## 5. 判据退化（DEGENERATE）自检

根据第一性原理进行指标退化自检：
- `records_degenerate`: **False**（总收据记录数 `10` >= 1）
- `fills_degenerate`: **False**（有效 Fill 事件数 `10` >= 1）
- `transfers_degenerate`: **False**（有效 Transfer 日志数 `116` >= 1）
- `total_degenerate_metrics`: **0**

所有核心判据分母健康，无退化指标混入总裁决。

---

## 6. 最终动态拼装裁决 (Dynamic Verdicts)

以下结论全部由程序判据变量数值动态拼装生成（无任何写死文本）：
1. **官方合约源码SHA凭据判据**: 总计=4, 严格匹配=4 (匹配率=100.00%, 差值=0)。BaseReactor、CurrencyLibrary 与 ResolvedOrderLib 锚点完成对齐。
2. **Receipt与Fill标识核验判据**: 总收据=10, 合规有效=10 (合规率=100.00%, 异常差值=0), 失败/拒绝=0。txHash/blockHash/blockNumber/status 及 logIndex 与 Fill 事件严格全等匹配。
3. **Gas开销与单笔多订单分摊判据**: 累计L2 Gas开销=144555121310000 wei, 有效交易均值=14455512131000 wei; 同笔交易多Fill数=0。单笔多Fill订单Gas分摊严格判定为 UNKNOWN (无内部 trace 分摊语义), 整笔保留单Gas总额。L1 Fee重叠语义未提供，判定为 UNKNOWN，严禁USD臆测与重复计费。
4. **ERC20整数余额变动判据**: 解码有效Transfer=116笔, 脏填充/冲突拒绝=0笔。严格区分 swapper/filler/recipient/msgsender 角色流水，禁止控制器归属推测。Fee-on-Transfer 实际扣除/现金变动因缺乏前后余额快照严格判定为 UNKNOWN。
5. **结算流向与Filler PnL判据**: 确认交付Swapper/Recipient输出代币=True; 原生代币(Native ETH)流向判定为 UNKNOWN (缺少 transaction.value/trace, 严禁默认0)。Filler实际PnL判定为 UNKNOWN (缺少内部trace、做市库存快照及离线对冲事实)。未完成统计窗口与未定价状态下 net/h 无法折算，原因是缺少官方USD定价预言机与完整时间窗口。
6. **判据退化自检判据**: 退化指标总数=0 (records_degen=False, fills_degen=False, transfers_degen=False)。若存在退化已显式排除出总判。
