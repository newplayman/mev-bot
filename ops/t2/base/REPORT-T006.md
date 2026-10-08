[DONE] T-006 首轮匿名采样和有限Fill事件核验完成；唯一有界后台进程仍在运行，净利与订单终态没有正证据。
结论：截至18:32:00Z共23 GET、6个不同orderHash；官方DutchV3 Fill ABI已核，正确1000块链上筛选因公共RPC transport错误未返回日志。
机会证据：1单在decayStartBlock后约10秒仍见于feed；BNKR当前slot0 mark高于100 USDC输入成本，非执行报价且不支持正净利。
下一步：PID 81174每30秒采样至01:00Z或预算停止；open页消失仍标终态unknown，不据缺日志判断未成交。
待批：暂无；非分页单页feed意味着历史与缺口未知。

官方依据：Uniswap Filler FAQ说明 `GET https://api.uniswap.org/v2/orders` 开放订单poll无需key、4 RPS以上429并要求遇429停止/退避；Fillers Overview 将 Base 标为 chainId 8453、Dutch_V3，订单服务缓存且最多返回最近50单；OpenAPI明示 `/orders` 无分页，仅限最新一页。见 `docs/base/T006_UNISWAPX_SAMPLING_CN.md`。

代码与模拟测试通过后，T-005固定host/path GET adapter已并入本树，root放行首批采样。所有真实HTTP请求仅经 `RpcPool.from_env` 的该adapter，统一使用snapshot ledger `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json`（由RpcPool派生events `.jsonl`），未使用已有坏段`.jsonl`。

首个匿名真实GET于 `2026-10-08T18:20:06Z` 成功，request `806e2abd73564203bec8a1643f0182da` / attempt `46615623ef024d5fb4b1a77579a8962f`，返回合法JSON `{"orders":[]}`（13 bytes）。本scope首样本为0个开放Dutch_V3订单；这只是单时点缓存响应，不能解释为无市场机会。原始响应按SHA去重保存在 `raw/e031acd7d2a0a13081112896146071e885399a95d98315a55efcd0d0e1817b10.json`，请求/响应meta保存在 `meta/polls.jsonl`；共享events ledger已有同request ID的begin/success。

有界采样后台已启动：PID `81174`（exec session `94881`），30秒间隔，截止 `2026-10-09T01:00:00Z`，最多800个GET（首个单次GET计入预算）、总数据100MB。运行配置记录 `meta/runs.jsonl`，进度记录 `meta/progress.jsonl`，订单响应变化与采样缺口写入 `meta/` 和 `gaps/`。截至 `2026-10-08T18:32:00Z` 累计23个GET、23个有效poll、6个不同orderHash、连续相同缓存payload均按response hash去重、0次GET失败、0个Alchemy兜底；当前页内容以最新raw poll为准。每次响应页内orders总数求和为10，仅作为观察，不按poll数重复计算订单。raw payload按SHA仅保留5份。

数据目录：`/Volumes/My Passport/Local-Migrations/base-research-data/T-006/{raw,meta,gaps}`；首轮已有5份去重raw响应、15条poll记录、订单变化日志与进度checkpoint。停止条件：截止2026-10-09T01:00Z、800 GET、100 MB、公共链核验100次、Alchemy兜底5次、HTTP403/429退避、连续3次失败停止。无cron和无限自愈。


## 首批候选及可达性

截至 `18:27:51Z`，开放订单feed的15次轮询返回4个不同orderHash（部分旧hash后来不在最新单页，均只标“从open页缺失/终态unknown”）。这些order当前均无 `txHash`、`fillBlock`、`fillTimestamp`。订单消失可能由成交、取消、过期或最新50单页置换造成；本轮没有凭消失判为成交，也没有额外历史枚举。

| 首次观察UTC | 订单hash（短） | 输入→输出（已知decimals） | decayStartBlock | 观察结果 |
|---|---|---|---:|---|
| 18:22:41 | `0xdffd…7d03d` | 100 USDC（6）→311,112.464995… BNKR（18），min 309,556.902670… | 52347202 | `exclusiveFiller` 非空；Base该decay block timestamp为18:22:31，订单约在进入decay后10秒出现在feed；随后API页不再包含该hash，终态未知。 |
| 18:23:12 | `0x3428…9677f` | 106,660.642708… TAOLOR（18）→0.07052211655 ETH，min 0.068759063636… ETH | 52347222 | 输入资产定价未知；未见成交字段。 |
| 18:24:45 | `0x0e98…9d8b8` | 2.31416489327 WETH（18）→5,020.467263 EURC（6），min 4,894.955582 EURC | 52347269 | 后续public head 52347315已高出decay起始46块；API仍曾报open，说明服务状态可能滞后；没有填单证据。 |
| 18:27:20 | `0x1dd3…937e4a` | 85.81 USDC（6）→输出token `0x10c56F…31AC9`（decimals未知），start 139,112.846718… | 52347349 | 输出资产结构与价值未核验，保留unknown。 |

首单样本可用时点证据较清楚：`createdAt=1791483746`，decay block 52347202 的Base区块时间戳 `1791483751`；poll记录 `18:22:41Z`，约在衰减起点后10秒。随后`eth_blockNumber`返回52347227（高出25块），来源为base_public。官方Dutch V3说明在 `decayStartBlock` 前由exclusive filler优先（除soft exclusivity override），在该block及之后所有fillers平等竞争；本API响应未直接给出 `exclusivityOverrideBps`，但首单观察时间已过decay起点。来源：[Filling Dutch V3 Auctions](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/dutch-v3-chains/filling-on-dutch-v3-chains)、[Auction Types](https://developers.uniswap.org/docs/liquidity/uniswapx/concepts/auction-types)。

首单output token链上 `symbol=BNKR`、decimals=18。同块/同时间执行quote未取；随后以Uniswap官方Base V3 factory发现BNKR/USDC 3000与10000费率池，`slot0` latest midprice分别约 `0.00053643` / `0.00048704 USDC/BNKR`。按min output的静态spot mark价值约 `166.05` / `150.77 USDC`，高于订单100 USDC输入，表面上需要支出更多资产获得输出，未显示正向gross spread（约-66.05至-50.77 USDC，尚未计gas）。这些是后续latest midprice，不是订单起始块/实际成交流动性报价，不能据此作确定亏损或净利结论。池址、token decimals、头块/起始块读取的公共provider request IDs与数值保存在 `meta/chain_checks.jsonl`，统一events位于本任务snapshot派生 `.jsonl`。来源：[Uniswap Base V3 deployments](https://developers.uniswap.org/docs/protocols/v3/deployments/v3-base-deployments)。

TAOLOR、BNKR、EURC与首单input token decimals/symbol均已由base公共池读取；EURC输出与WETH输入的成交经济比较未按美元/欧元平价折算。未请求交易模拟、无trace、无报价、无填单；除BNKR静态midprice外，其余候选净利仍unknown。