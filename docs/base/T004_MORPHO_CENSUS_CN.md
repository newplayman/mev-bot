# T-004 Morpho Blue Base 清算普查（首轮证据）

## 结论

当前普查范围仍是**证据不足**，但样本出现值得继续核验的回调清算候选：一笔成功交易含 3 个同 market 清算；按两笔同交易 WETH/USDC Swap 的净兑换率估值，清算抵押品相对偿还额有约 **139.025 USDC** 的代理毛差，扣整笔链费后约 **138.944 USDC**。这不是已证净利：付款收款关系、独立仓位可达性、前置同额兑换报价与其他成本仍未证；两个小额 borrower 的单笔毛差代理仅约 **2.224 / 0.431 USDC**。不外推到全市场或日收益。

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

同块 `eth_call` 核实 USDC decimals=6、WETH decimals=18，Morpho `idToMarketParams(marketId)` 返回 loanToken=USDC、collateralToken=WETH、oracle=`0xfea2…3afe4`、IRM=`0x4641…2687`、LLTV=0.86。调用遵循官方接口定义 [`IMorpho.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/interfaces/IMorpho.sol)；MarketParams 结果及 request ID 见外置 `meta/market_and_preblock_quote.json`。逐笔 `Liquidate` 的 USDC 偿还额都与 `caller → Morpho` 的 USDC Transfer 相等；WETH seized 额都与 `Morpho → caller` 的 WETH Transfer 相等。

同一成功回执有 40 条日志，`gasUsed=1,489,489`、`effectiveGasPrice=22,436,555 wei`，gas 成本 `33,419,001,870,395 wei`，L1 data fee `322,334,561,761 wei`，合计链费 `33,741,336,432,156 wei = 0.000033741336432156 ETH`。按同笔净兑换均价折算约 0.0812 USDC；USDC 不固定等于 1 USD，未换成美元。

回执中的 route 有两个同一池地址 `0x72ab388e2e2f6facef59e3c3fa2c4e29011c2d38` 的 V3 `Swap` 事件，topic0 与本仓库配置签名 `Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)` 一致：第一笔池收 1.775419388202084512 WETH、付 4,272.710206 USDC；第二笔池收 165.551075 USDC、付 0.068791780486988123 WETH。相邻真实 Transfer 与两笔事件 amounts 完全匹配。根据 WETH token0、USDC token1 和 decimals，将两笔 Swap 的合计净兑换额 `4,107.159131 USDC / 1.706627607715096389 WETH` 换算为约 **2,406.594 USDC/WETH** 的该笔执行均价（并非独立现价或我们可成交报价）。按此比率，合计 seized `1.390763091206640352 WETH` 估值约 3,347.002 USDC，对照偿还 3,207.976138 USDC，代理毛差约 **139.025 USDC**；整笔 L2+L1 链费按同一比率约 0.0812 USDC，剩余代理约 **138.944 USDC**。其中 51.310397 USDC 的小额仓位约有 2.224 USDC 毛差，9.952457 USDC 仓位约 0.431 USDC；两笔与大额仓位在同一交易中批量完成，不能视为独立成交或独立扣费后盈利。

Morpho `liquidate` 在转出抵押品后、收回 loanToken 前调用可选 `onMorphoLiquidate` 回调，见官方 [`Morpho.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol)。因此机制上可先取得 WETH，再在同一交易换 USDC 归还偿还额，候选路径有零自有本金闭合的可能；此交易本身却走了 4,111.266280 USDC flash loan，并净包装消耗 0.315864516508456037 ETH。另有 899.182993 USDC 转至 `0x52aa…e4e497`。在将该收款计为候选产出的假设下，ETH 净投入加整笔 gas 为 0.315898257844888193 ETH；相应盈亏平衡价为 **2,846.432 USDC/WETH**，低于该笔净兑换均价 2,406.594 时代理余额约 138.944 USDC。实际状态读取也只作交叉参照：池 `slot0` 在区块 52346289 为约 2,408.990、区块 52346290 为约 2,407.180 USDC/WETH；这些区块边界状态不是该交易执行前同一时点的可执行报价。现有链上证据不能证明收款人属于 caller/发起者，也不能证明没有其他现金流，所以**净利状态仍为 unknown**。零本金 callback 是基于官方执行顺序与观察到的金额差得到的候选结构，不是已执行验证。

逐地址、逐币核算显示 caller 的 USDC 流入与流出都为 raw `8,383,976,486`，净值为 0：流入由 Morpho FlashLoan `4,111,266,280` 与第一笔 swap `4,272,710,206` 构成；流出由 Morpho liquidation repayment `3,207,976,138`、等额 flash loan 归还 `4,111,266,280`、转给 `0x52aa…e4e497` 的 `899,182,993`、交给 route 的 `165,551,075` 构成。WETH Transfer 收入 `1,459,554,871,693,628,475 wei`（清算所得 `1,390,763,091,206,640,352` 加 route 返回 `68,791,780,486,988,123`），支出 `1,775,419,388,202,084,512 wei`。WETH `Deposit` 为 caller 包装 `384,656,296,995,444,160 wei` 原生 ETH，精确补齐第一笔 swap 输入超过清算所得的部分；`Withdrawal` 解包 route 返回的 `68,791,780,486,988,123 wei`。因此 caller WETH token 净变化为 0，Deposit/Withdrawal 所表示的 native ETH 净变化为 `−315,864,516,508,456,037 wei`。这是可复核的执行现金流，但不是完整交易 PnL：没有证明 `0x52aa…` 与 caller 或最终收款人的关系，也没有取得同块外部可达估值/完整 native value 变化；gas `0.000033741336432156 ETH` 由外层交易 EOA 支付。额外 ETH 资本需求已由 Deposit 事件证实。

Morpho `FlashLoan` 为 4,111,266,280 raw USDC，回执 logIndex `0x566` 的 caller→Morpho USDC Transfer 完全等额归还。Morpho `AccrueInterest` 与同块 IRM `BorrowRateUpdate` 指向同一个 market：旧 borrow rate `1,548,610,355`，应计利息 `1,717,736` raw、fee shares 为 0，更新后的 rate `1,512,068,680`。核心合约在回执中只有这一个 market ID 的 FlashLoan、AccrueInterest 与三条 Liquidate 事件，未见第二个 market 的核心事件。Transfer/Swap/Deposit/Withdrawal 的逐地址有符号 delta 见外置 `meta/receipt_address_deltas.json`。样本中 3 个 `Liquidate` 不是 3 笔独立交易，不能用来推断可靠的执行者份额、规模分布或长尾市场延迟。

## 覆盖范围与数据质量

- 成功的近期日志过滤区间只有 1,000 块。另一次尝试从 `52336896–52337895` 拉取 10,000 块扩展窗口的首个 1,000 块时，`base_publicnode` 返回 HTTP 403，停止继续探测；没有用 Alchemy 历史扫。
- Base head 在本轮取到 `52346895`。它只用于选取近期窗口；没有取交易时间戳，日志的区块号是可核对的时间定位证据。
- 本轮报告的是一个单次窗口、单一来源；没有第二来源完成逐条对账。合计仅一笔独立 tx、一个 caller、一个 market；没有全历史清算人/市场清单，因此低频市场、延迟和无人清算市场均未知。
- 共享账本路径发生调用参数偏差：RpcPool 的参数要求 snapshot `.json` 路径，客户端另派生 `.jsonl` event ledger；本轮误将 `.jsonl` 作为 snapshot 参数，可能覆盖原 event ledger。根指挥与 T005 已获知并在处理；本报告保留外置 raw/meta 与已返回的请求 ID，不把缺失 ledger 行补造为零，也不伪造失败请求 ID。后续请求改用 T005 指定的 snapshot 路径。

## 外置数据与复现记录

数据放在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/`：

- `raw/recent_1000_logs.json`：三条原始 `Liquidate` RPC 日志。
- `raw/receipt_214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1.json`：成功交易 receipt，含完整 Transfer 日志。
- `meta/recent_1000_meta.json`、`meta/recent_10000_meta.json`、`meta/receipt_meta.json`、`meta/receipt_transfer_analysis.json`、`meta/receipt_address_deltas.json`、`meta/head_meta.json`：查询参数、路由、返回 ID、原始回执派生的 signed deltas 和路径偏差记录。
- `meta/same_block_balance_and_decimals.json`、`meta/same_block_pool_quote.json`、`meta/same_block_pool_quote_retry.json`、`meta/market_and_preblock_quote.json`：decimals/balance、首次错误 block tag 与四次拒绝的 request IDs、正确块池读和 market params/preblock slot0。
- `meta/blockscout_probe_01.json`：R-008 adapter 单次 Morpho PRO 地址页失败，含 request/attempt ID 和 credits unknown；无 raw response body。
- `checkpoint/`：为后续续查保留位置；本轮没有完整历史游标可恢复。

本轮顶层 RpcPool 操作 6 次：1 次 head、2 次 logs（第二次在首个 1,000 块失败停止）、3 次 receipt 请求（样本 3 条事件共用同一 tx，重复收据调用已经如实保留）。可回溯的请求 ID 为 head `17bdad9bf0ea4380b992601a94153f22`、成功日志 `1513126faa674d578564f8dabe4334eb`、receipt `f76f407a37c2458dbfaa7330adbd976a` / `a8e2c20aa5b24a27849c28e8eda1c446` / `cb3ebeb842df4504bcddd531818c9734`。失败日志操作的错误没有返回 request ID。首个可确认运行时间下界为 `2026-10-08T18:11:46Z`，最后一次 receipt metadata 时间为 `2026-10-08T18:13:21Z`；精确首请求时刻因 ledger 参数偏差不能复原。

## 下一步

R-008 到达后，近期公共 RPC 轮询已在一级指示下停止并保留首轮 raw/meta/checkpoint；PID `86637` 运行至 `2026-10-08T18:36:36Z` 后以 SIGTERM 退出（状态记录的退出码 143）。首轮 head=52347525，窗口 52346526–52347525，0 条新日志，累计独立 tx 仍为 1，失败 0。随后按一级许可，通过已验收的 RpcPool Blockscout PRO adapter 发出 1 次 Morpho 地址页请求，request=`febe4e4144fd4d0e86c7d6fecb3168af`、attempt=`7b7c907e3a0441a68722840ba2650b9e`，结果 `URLError_SSLEOFError`，无响应 body、credits header unknown；外置 `meta/blockscout_probe_01.json` 记录失败。按一级指示本阶段在该次错误后停止，不重试、不分页、不更换 UA 或认证路径。历史样本目标 20–50 笔独立清算交易未达，原因是当前历史地址页来源传输失败；净利代理与零本金回调候选仍保留前文结果，不对单笔样本外推日收益。
