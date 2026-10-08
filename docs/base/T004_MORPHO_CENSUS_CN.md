# T-004 Morpho Blue Base 清算普查（首轮证据）

## 结论

当前只能给出**证据不足**：可复核到一笔成功交易中的 3 个 `Liquidate` 事件，均属于同一 market、同一 caller。它证明小样本中存在可原子执行的市场清算，却不能证明扣除兑换成本和费用后为正；本样本不外推到全市场、日收入或竞争者集中度。

## 合约与事件定义

本轮目标合约为 Base Morpho Blue `0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb`（地址由任务给定）。Morpho 官方仓库的 [`EventsLib.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/libraries/EventsLib.sol) 声明：

```solidity
event Liquidate(
    Id indexed id,
    address indexed caller,
    address indexed borrower,
    uint256 repaidAssets,
    uint256 repaidShares,
    uint256 seizedAssets,
    uint256 badDebtAssets,
    uint256 badDebtShares
);
```

官方 [`Morpho.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol) 在清算执行路径发出该事件，并把抵押品转给 caller，再调用可选清算回调。按事件签名本地计算并与真实日志 topic0 一致的值是 `0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41`。事件中的 market ID 和 caller、borrower 是 indexed 字段；偿还与抵押品金额在 data 中。

## 近期样本与回执

经统一 `RpcPool` 成功读取的完整过滤窗口为区块 `52345896–52346895`（1,000 块），来源 `base_publicnode`，请求 ID `1513126faa674d578564f8dabe4334eb`。结果 3 条 `Liquidate` 都发生在区块 `52346290`、同一交易 `0x214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1`、同一个 market `0x8793cf302b8ffd655ab97bd1c695dbd967807e8367a65cb2f4edaf1380ba1bda`，caller 为执行合约 `0xd12810b19b596347a3afac206d3ca65d08594b3f`。交易发起地址是 `0xacb1aa42c2b87398005f130f110fb4a7d47294e0`，外层目标是 `0x583dcfef0d240dc80753f0f0b26513fee27d9b77`。

| logIndex | borrower | repaid USDC | seized WETH | bad debt |
|---|---|---:|---:|---:|
| `0x54e` | `0xaf59c87dda1566cbfe4b8acc1822ff2f550f4eed` | 3,146.713284 | 1.364203631854285442 | 0 |
| `0x55a` | `0xb788923aed19a3f3e988c530f5001cebab97b31f` | 51.310397 | 0.022244742968327392 | 0 |
| `0x55e` | `0xdf977f65caaabe7da1fb760ef5c5f19c121c81bd` | 9.952457 | 0.004314716384027518 | 0 |
| **合计** | 3 个 | **3,207.976138** | **1.390763091206640352** | **0** |

金额按 Base USDC 常见 6 位与 WETH 18 位小数换算；本轮没有单独调用两 token 的 `decimals()`，原始值及完整 Transfer 日志保存在外置数据目录。此处市场类型只根据实际 Transfer token 地址辨认：WETH `0x4200000000000000000000000000000000000006`、USDC `0x833589fcd6edb6e08f4c7c32d4f71b54bda02913`。逐笔 `Liquidate` 的 USDC 偿还额都与 `caller → Morpho` 的 USDC Transfer 相等；WETH seized 额都与 `Morpho → caller` 的 WETH Transfer 相等，事件字段获真实 Transfer 支持。

同一成功回执有 40 条日志，`gasUsed=1,489,489`、`effectiveGasPrice=22,436,555 wei`，gas 成本 `33,419,001,870,395 wei`，L1 data fee `322,334,561,761 wei`，合计链费 `33,741,336,432,156 wei = 0.000033741336432156 ETH`。换成美元仍需同块 ETH/USD 价格。

将 3 次清算的名义 repayment 与 seized WETH 直接相除，税前、未计滑点的盈亏平衡点约为 **2,306.63 USDC/WETH**。这只是机会阈值，不是利润估值：没有同块可达兑换报价和滑点曲线；也没有把成功回执全部 token 流闭合为执行合约净变化。特别是回执含一笔 Morpho `FlashLoan`：4,111.266280 USDC 给同一 caller；当前可见的 `Transfer` 中没有相同数额的 caller→Morpho 返还，因此需要完整资金流证据（例如 trace 或可对账的完整余额变化）才能判定净额。该回执显示有多合约交换路径，但不能据此确认套利净利。

交易 gas fee 为 0.000033741336432156 ETH，折算美元未定价。本样本中 3 个 `Liquidate` 不是 3 笔独立成交，不能拿来计算可靠的执行者份额、单笔规模分布或长尾市场延迟。

## 覆盖范围与数据质量

- 成功的近期日志过滤区间只有 1,000 块。另一次尝试从 `52336896–52337895` 拉取 10,000 块扩展窗口的首个 1,000 块时，`base_publicnode` 返回 HTTP 403，停止继续探测；没有用 Alchemy 历史扫。
- Base head 在本轮取到 `52346895`。它只用于选取近期窗口；没有取交易时间戳，日志的区块号是可核对的时间定位证据。
- 本轮报告的是一个单次窗口、单一来源；没有第二来源完成逐条对账。没有全历史地址/市场清单、资产价格、执行者整体去重，因此低频市场及无人清算市场仍未知。
- 共享账本路径发生调用参数偏差：RpcPool 的参数要求 snapshot `.json` 路径，客户端另派生 `.jsonl` event ledger；本轮误将 `.jsonl` 作为 snapshot 参数，可能覆盖原 event ledger。根指挥与 T005 已获知并在处理；本报告保留外置 raw/meta 与已返回的请求 ID，不把缺失 ledger 行补造为零，也不伪造失败请求 ID。后续请求改用 T005 指定的 snapshot 路径。

## 外置数据与复现记录

数据放在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/`：

- `raw/recent_1000_logs.json`：三条原始 `Liquidate` RPC 日志。
- `raw/receipt_214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1.json`：成功交易 receipt，含完整 Transfer 日志。
- `meta/recent_1000_meta.json`、`meta/recent_10000_meta.json`、`meta/receipt_meta.json`、`meta/receipt_transfer_analysis.json`、`meta/head_meta.json`：查询参数、路由、返回 ID、分析和路径偏差记录。
- `checkpoint/`：为后续续查保留位置；本轮没有完整历史游标可恢复。

本轮顶层 RpcPool 操作 6 次：1 次 head、2 次 logs（第二次在首个 1,000 块失败停止）、3 次 receipt 请求（样本 3 条事件共用同一 tx，重复收据调用已经如实保留）。可回溯的请求 ID 为 head `17bdad9bf0ea4380b992601a94153f22`、成功日志 `1513126faa674d578564f8dabe4334eb`、receipt `f76f407a37c2458dbfaa7330adbd976a` / `a8e2c20aa5b24a27849c28e8eda1c446` / `cb3ebeb842df4504bcddd531818c9734`。失败日志操作的错误没有返回 request ID。首个可确认运行时间下界为 `2026-10-08T18:11:46Z`，最后一次 receipt metadata 时间为 `2026-10-08T18:13:21Z`；精确首请求时刻因 ledger 参数偏差不能复原。

## 下一步

若要回答长尾、集中度和扣费后正利润，至少需获得可用的免费地址级历史索引源或补齐可用的公共历史日志端点，再扩展至 20–50 笔独立清算交易；之后对关键交易核对同块 collateral/loan 价格、真实 swap 收支与链费。短样本不外推。
