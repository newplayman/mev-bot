[DONE] T-006 两笔曾从open页消失的订单已获 API `filled` 与 Base 成功receipt/官方 Reactor Fill 事件双证据；唯一采样进程仍按授权运行。
机会证据：两笔已核实异资产Fill；另有USDC→A4A2订单仅在decay前约5秒出现在feed，之后空页，终态unknown。
执行者：Fill事件filler与交易提交者tx.from分开记录；两笔fill均早于各自decayStartBlock一块，exclusiveFiller与Fill.filler相同。
利润：两单异资产结算，未证明实际兑换闭环净收益；仍未知。单池静态mark/深度只作局部筛查。
下一步：PID 81174继续30秒采样至2026-10-09T01:00Z或预算停止；空页/缺失仍不推断取消或成交，暂无待批。


官方依据：Uniswap Filler FAQ说明 `GET https://api.uniswap.org/v2/orders` 开放订单poll无需key、4 RPS以上429并要求遇429停止/退避；Fillers Overview 将 Base 标为 chainId 8453、Dutch_V3，订单服务缓存且最多返回最近50单；OpenAPI明示 `/orders` 无分页，仅限最新一页。见 `docs/base/T006_UNISWAPX_SAMPLING_CN.md`。

代码与模拟测试通过后，T-005固定host/path GET adapter已并入本树，root放行首批采样。所有真实HTTP请求仅经 `RpcPool.from_env` 的该adapter，统一使用snapshot ledger `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json`（由RpcPool派生events `.jsonl`），未使用已有坏段`.jsonl`。

首个匿名真实GET于 `2026-10-08T18:20:06Z` 成功，request `806e2abd73564203bec8a1643f0182da` / attempt `46615623ef024d5fb4b1a77579a8962f`，返回合法JSON `{"orders":[]}`（13 bytes）。本scope首样本为0个开放Dutch_V3订单；这只是单时点缓存响应，不能解释为无市场机会。原始响应按SHA去重保存在 `raw/e031acd7d2a0a13081112896146071e885399a95d98315a55efcd0d0e1817b10.json`，请求/响应meta保存在 `meta/polls.jsonl`；共享events ledger已有同request ID的begin/success。

有界采样后台已启动：PID `81174`（exec session `94881`），30秒间隔，截止 `2026-10-09T01:00:00Z`，最多800个GET（首个单次GET计入预算）、总数据100MB。运行配置记录 `meta/runs.jsonl`，进度记录 `meta/progress.jsonl`，订单响应变化与采样缺口写入 `meta/` 和 `gaps/`。截至 `2026-10-08T18:32:00Z` 累计23个GET、23个有效poll、6个不同orderHash、连续相同缓存payload均按response hash去重、0次GET失败、0个Alchemy兜底；当前页内容以最新raw poll为准。每次响应页内orders总数求和为10，仅作为观察，不按poll数重复计算订单。raw payload按SHA仅保留5份。

数据目录：`/Volumes/My Passport/Local-Migrations/base-research-data/T-006/{raw,meta,gaps}`；首轮已有5份去重raw响应、15条poll记录、订单变化日志与进度checkpoint。停止条件：截止2026-10-09T01:00Z、800 GET、100 MB、公共链核验100次、Alchemy兜底5次、HTTP403/429退避、连续3次失败停止。无cron和无限自愈。


## 首批候选及可达性

首轮截至 `18:27:51Z` 时，开放订单feed的15次轮询返回4个不同orderHash；当时订单均未含 `txHash`、`fillBlock`、`fillTimestamp`，故只标“从open页缺失/终态unknown”。随后仅对BNKR与WETH→EURC两个代表hash做了官方终态GET与receipt抽核，结果见本报告末节；其余订单仍unknown。订单消失本身仍可能来自取消、过期或最新50单页置换。

之后采样出现USDC→`0xA4A2E2ca…`候选，hash `0x91d8d91284…`，首次response observed_at为19:04:26.295839Z；其decayStartBlock 52348462区块时间19:04:31Z（base_public request `e1d3616801aa4992bda05430ce3adba3`），即采样只在decay前约5秒收到open记录。当前head读取到52348680（request `c4029144305641c6a898196cad8b4a46`），但订单后来从单页消失；没有对该hash查终态或receipt，成交/取消/过期/页置换均unknown。此候选不能证明非独占阶段可达或盈利。

| 首次观察UTC | 订单hash（短） | 输入→输出（已知decimals） | decayStartBlock | 观察结果 |
|---|---|---|---:|---|
| 18:22:41 | `0xdffd…7d03d` | 100 USDC（6）→311,112.464995… BNKR（18），min 309,556.902670… | 52347202 | 实际Fill在52347201，exclusiveFiller与Fill.filler均为`0xDeAD…02bf`；首次feed响应约晚12秒。订单已在独占期内成交后才出现在本次采样响应。 |
| 18:23:12 | `0x3428…9677f` | 106,660.642708… TAOLOR（18）→0.07052211655 ETH，min 0.068759063636… ETH | 52347222 | 输入资产定价未知；未见成交字段。 |
| 18:24:45 | `0x0e98…9d8b8` | 2.31416489327 WETH（18）→5,020.467263 EURC（6），min 4,894.955582 EURC | 52347269 | 实际Fill在52347268，exclusiveFiller与Fill.filler均为`0x225a…2dc17`；首次feed响应约晚2秒。订单在独占期内成交后才出现在本次采样响应，不证明非独占竞争窗口可达。 |
| 18:27:20 | `0x1dd3…937e4a` | 85.81 USDC（6）→输出token `0x10c56F…31AC9`（decimals未知），start 139,112.846718… | 52347349 | 输出资产结构与价值未核验，保留unknown。 |

首单的初始推断现已被receipt证据更正：BNKR订单fill发生在52347201，早于 `decayStartBlock=52347202` 一块；区块时间18:22:29Z，首次feed响应18:22:41.175834Z，约晚12.18秒。订单 `createdAt=1791483746`，decay block 52347202时间为1791483751；这不能证明订单在非独占阶段可达。WETH→EURC订单同样在decayStartBlock前一块成交。官方Dutch V3说明在 `decayStartBlock` 前由exclusive filler优先（除soft exclusivity override），在该block及之后所有fillers平等竞争；两笔观察到的Fill.filler均与各自exclusiveFiller相同。来源：[Filling Dutch V3 Auctions](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/dutch-v3-chains/filling-on-dutch-v3-chains)、[Auction Types](https://developers.uniswap.org/docs/liquidity/uniswapx/concepts/auction-types)。

首单output token链上 `symbol=BNKR`、decimals=18。同块/同时间执行quote未取；随后以Uniswap官方Base V3 factory发现BNKR/USDC 3000与10000费率池，`slot0` latest midprice分别约 `0.00053643` / `0.00048704 USDC/BNKR`。按min output的静态spot mark价值约 `166.05` / `150.77 USDC`，高于订单100 USDC输入，表面上需要支出更多资产获得输出，未显示正向gross spread（约-66.05至-50.77 USDC，尚未计gas）。这些是后续latest midprice，不是订单起始块/实际成交流动性报价，不能据此作确定亏损或净利结论。池址、token decimals、头块/起始块读取的公共provider request IDs与数值保存在 `meta/chain_checks.jsonl`，统一events位于本任务snapshot派生 `.jsonl`。来源：[Uniswap Base V3 deployments](https://developers.uniswap.org/docs/protocols/v3/deployments/v3-base-deployments)。

TAOLOR、BNKR、EURC与首单input token decimals/symbol均已由base公共池读取；EURC输出与WETH输入的成交经济比较未按美元/欧元平价折算。未请求交易模拟、无trace、无报价、无填单；除BNKR静态midprice外，其余候选净利仍unknown。
