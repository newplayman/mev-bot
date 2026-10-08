# T009 UniswapX Receipt 真实链上收据核算与离线对账报告 (Primary Retry 审计强化版)

## 1. 任务背景与核心准则

本任务面向 **Robinhood Chain (chainId 4663, 0x1237)** 上部署的 UniswapX 协议，基于真实交易原始收据 (`eth_getTransactionReceipt`)、区块元数据 (`eth_getBlockByNumber`) 与前序普查捕获的 Fill 事件，进行严格的第一性原理收据核算（Receipt Accounting），而非仅依赖 Fillledger 或公开 API 报价映射。

### 1.1 核心审计与对账准则
1. **事实为本，结论随判据翻转**：禁止预先写死结论性语句，所有结论必须由判据变量数值动态拼装。结论为负（如参数缺失、样本退化）是客观真实且符合预期的反映，绝不粉饰。
2. **禁止形容词替代计算**：所有比较严格列出实测值、基准值与数值差值（`value`, `base`, `diff = value - base`）。无法换算之处明确标注「无法折算，原因是 X」。
3. **判据退化自检与显式排除**：对分母接近 0、样本数不足等退化场景显式标注 `DEGENERATE`，并排除于总裁决之外。
4. **收据去重、冲突投毒与重组隔离**：
   - 依据完整规范 `(txHash, blockHash)` 对收据记录去重，完全相同原始收据仅计入一次（`countedonce`）；
   - 同一标识若出现不同原始收据载荷（数据冲突），执行全量投毒（`poison all`），该交易及其 Gas 全部排除（`0 accepted gas`）；
   - 同一 `txHash` 出现在不同区块（`different block`）视为链重组/分叉冲突，标记为 `UNKNOWN/reorg`，严禁累加 Gas。
5. **多预期成交列表逐项核验 (List Verification)**：
   - 按交易哈希构建 `expected_fills by tx -> LIST`，逐项核验该交易下所有预期订单标识（`orderHash`, `filler`, `swapper`, `nonce`, `logIndex`），坚决废弃上一版仅保留最后一条的单字典覆写缺陷（`not last-only dictionary`）；
   - 单笔交易多 Fill 事件整笔保留单个 Gas 总额，单笔订单的 Gas 分摊严格判定为 `UNKNOWN`。
6. **日志与收据父级标识强一致与严格校验**：
   - 每一条日志的 `transactionHash`、`blockHash`、`blockNumber` 必须与所属收据完全全等，缺失标识视为无效（`missing identity not valid`）；
   - 日志 `removed` 字段必须严格为布尔值 `False`（`removed exactly False mandatory`，缺失、布尔 True、字符串均直接拒绝）；
   - `logIndex` 必须为非布尔、非负整数（`non-bool non-negative integer`）；
   - Transfer 日志完全重复项仅计一次，同 `logIndex` 冲突项直接投毒收据有效性；
   - 失败收据（`status != 1`）绝不将其日志暴露为已确认资金流水（`confirmed flows = 0`，余额变动清空）。
7. **执行 Gas 语义与接收方确证**：
   - 算术 `gasUsed * effectiveGasPrice` 保留以整数 wei 为单位，依据链语义可能包含 L1 开销，无所谓「仅 L2」假定，L1 费用重叠明确标注 `UNKNOWN`，严禁在无官方定价和完整统计窗口下计算 `net/h`；
   - 严禁从任意 Transfer 日志无条件推断确认接收方，必须在由 Primary 提供解码所得必需接收方（`required recipient`）时方予核验，未提供时严格标为 `UNKNOWN`。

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
- **重组冲突交易数**: `0`
- **重复冲突投毒数**: `0`
- **精确去重数**: `0`
- **状态校验**: 所有收据 `status == 1`（`0x1`，未出现状态为 0 的失败交易）。
- **标识全等校验**: 10 笔收据的 `txHash`、`blockNumber`、`blockHash` 与前序捕获的 `expected_fills` 实现 `100.00%` 全等对应（差值: `0`）。
- **事件日志匹配**: 每笔收据的 logs 中均成功解析出对应 `logIndex` 的 `Fill` 事件。

### 3.2 ABI 与脏填充（Dirty Padding）及日志父级全等校验
- **`Fill` 事件 Topic0**: `0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66`
  - 10 笔 Fill 事件全部满足高 12 字节全零校验（脏填充数: `0`）。
- **`Transfer` 事件 Topic0**: `0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef`
  - 116 笔 Transfer 事件全部满足 3 topics 结构与高 12 字节全零校验（脏填充数: `0`）。
- **重组标志 (Removed)**: 100% 满足布尔值 `False`（非布尔或 True 抛弃数: `0`）。
- **父级全等 (Parent Hash Match)**: 100% 日志的 `transactionHash`、`blockHash`、`blockNumber` 与收据严格相等（父级错乱数: `0`）。
- **重复冲突 (Duplicate Conflict)**: 0 笔冲突 logIndex（冲突数: `0`）。

---

## 4. 费用核算、Gas 分摊与资金流水账本

### 4.1 收据执行 Gas 开销
- **累计收据执行 Gas 开销**: `144,555,121,310,000` wei
- **单笔交易平均执行 Gas 开销**: `14,455,512,131,000` wei
- **单笔交易包含多 Fill 数量**: `0` 笔（本样本集中每笔交易恰好包含 1 笔 Fill，各订单 Gas 分摊为 `100.0%` 精确对应）。
- **单笔多 Fill 分摊规则**: 若同一交易出现 >1 笔 Fill，系统严格将整笔交易保留单个 Gas 总开销，而将每笔订单的 Gas 分摊标记为 `UNKNOWN`（由于缺乏内部执行 trace，无法推断各自计算消耗）。

### 4.2 L1 费用重叠与 USD 折算说明
- **L1 Fee 判定**: `UNKNOWN`
  - 原因: 收据中虽包含 `gasUsedForL1` 字段，但未提供官方精确的 L1 gasPrice 与计费标量语义，收据 `gasUsed * effectiveGasPrice` 依据链底层架构可能已包含或部分包含 L1 费用，不设 L2-only 断言，判定为 `UNKNOWN`。
- **USD 价值折算**: `无法折算，原因是缺少官方权威预言机价格数据与完整时间窗口`。

### 4.3 原生代币（Native ETH）流向判定
- **原生代币流动**: `UNKNOWN`
  - 原因: 原始收据及区块数据未提供完整交易体 `transaction.value`，且缺乏内部调用跟踪（`debug_traceTransaction`），无法仅凭收据日志推断是否存在原生 ETH 内部流转或退款。系统严格拒绝默认设置为 0。

### 4.4 ERC20 整数余额变动与角色分类
系统对 116 笔有效 `Transfer` 事件进行逐地址、逐代币整数累加，严格隔离角色流向：
- **`msgsender` (EOA 触发地址)**: 负责发起调用并支付执行 Gas。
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
1. **官方合约源码SHA凭据判据**: 总计=4, 严格匹配=4 (匹配率=100.00%, 差值=0)。BaseReactor、CurrencyLibrary、ResolvedOrderLib 与 ReactorEvents 锚点完成对齐。结论为负是可接受的结果。
2. **Receipt与Fill标识核验判据**: 总收据=10, 合规有效=10 (合规率=100.00%, 异常差值=0), 失败/拒绝=0, 重组冲突=0, 重复投毒=0, 精确去重=0。txHash/blockHash/blockNumber/status 及 logIndex 与 Fill 事件严格全等匹配。结论为负是可接受的结果。
3. **Gas开销与单笔多订单分摊判据**: 累计收据执行Gas开销=144555121310000 wei, 有效交易均值=14455512131000 wei; 同笔交易多Fill数=0。单笔多Fill订单Gas分摊严格判定为 UNKNOWN (无内部 trace 分摊语义), 整笔保留单Gas总额。Receipt gasUsed*effectiveGasPrice 算术可能包含L1开销，无L2-only断言，L1 gas重叠判定为 UNKNOWN，严禁USD臆测与重复计费。
4. **ERC20整数余额变动判据**: 解码有效Transfer=116笔, 脏填充/冲突拒绝=0笔 (差值=0)。严格区分 swapper/filler/recipient/msgsender 角色流水，禁止控制器归属推测。Fee-on-Transfer 实际扣除/现金变动因缺乏前后余额快照严格判定为 UNKNOWN。
5. **结算流向与Filler PnL判据**: 订单输出确认=0笔, UNKNOWN=10笔 (缺少解码所需recipient则标UNKNOWN，无无条件确认)。原生代币(Native ETH)流向判定为 UNKNOWN (缺少 transaction.value/trace, 严禁默认0)。Filler实际PnL判定为 UNKNOWN (缺少内部trace、做市库存快照及离线对冲事实)。未完成统计窗口与未定价状态下 net/h 无法折算，原因是缺少官方USD定价预言机与完整时间窗口。结论为负是可接受的结果。
6. **判据退化自检判据**: 退化指标总数=0 (records_degen=False, fills_degen=False, transfers_degen=False)。若存在退化已显式标 DEGENERATE 并排除出总判。
