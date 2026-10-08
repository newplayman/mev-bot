[DONE] T-006 被动采样已于 2026-10-08T22:01:56Z 按 R013 优雅停止；PID 81174 已退出，未重启。
机会证据：已核5笔终态订单；AERO与cbBTC/WETH订单早decay成交，feed缓存滞后；无正净利结论。
采样终点：428份poll响应、429次累计GET计数；1条identical_cached_response观察，HTTP/传输连续失败为0。
数据：目录1,081,842 bytes（raw 232,170 bytes）；最后响应空订单，与前页相同；最近request `33b80e3952614d8b85d0371f6fdda56a`。
净利：token成本/完整回收和operator fee未知；maker结算额不等同filler利润，真实净收益仍unknown。

本次AERO/USDC单hash终态GET request `c4ad2cb9f1774ebba40de59cd7ab6091` 返回filled，tx `0xc6ca54d72561a45dd15d4eaebf26b4c3777624285d8a962b75ee59c703a330e4`。公共receipt request `7733ac564c804579973f0fe11a15d012` 成功、5 logs；matching header request `c766792322634ed0a3d1a2ce2bbb60de` 与receipt block52347904 hash一致，时间18:45:55Z。Decay block52347906的既有header request `278816a884fb4a6ba61f30873c5b1982` 时间18:45:59Z，故Fill早2块/4秒。4条Transfer经ABI解码后与settledAmounts相符；raw文件及decoded projection位于外置 `T-006/terminal-lookups/aero_usdc_*.json`，细节见 `docs/base/T006_UNISWAPX_SAMPLING_CN.md`。无新增报价、trace或其他hash查询。

cbBTC→WETH单hash `0xd6d5ee56815fbec0ea6725aef6c8630f6f2359400f8988f666c022891e70fe7a` 终态GET request `4e203634565f4d18949cdf996a5b7928` 返回filled，tx `0xb7cf607fa27da5421ac0a32d5f094fb55f3db1f83036f75bf56163a182738b6a`、block52350206。receipt request `30a2949f2f5744bba46ac4c20d5d6f4a` status=1/5 logs；Fill.filler `0x225a…2dc17` 等于订单exclusiveFiller。匹配header request `6c9df5a375f443a68267d1de613313ba` hash与receipt相同、UTC 20:02:39Z；成交早decayStartBlock 52350208两块。API结算为1900000 raw cbBTC换630069293967463424 raw WETH；四条ERC-20 Transfer与之相符，超过最低输出的17289914956073554 raw归maker结算、不是已证利润。已知L2+L1费用1156944798659 wei，operator fee及净收益unknown。订单首次在20:02:42.358575Z被采到（成交后3.358575秒），仍于20:07:21.381985Z报open，20:07:52.162466Z首次未见；这再次证明feed缓存滞后，不证明非独占可达。外置raw/decoded投影为 `T-006/terminal-lookups/cbbtc_weth_*.json`。按root指示不再追逐同类重复缓存订单，仅在新可达/闭环证据出现时复核。


官方依据：Uniswap Filler FAQ说明 `GET https://api.uniswap.org/v2/orders` 开放订单poll无需key、4 RPS以上429并要求遇429停止/退避；Fillers Overview 将 Base 标为 chainId 8453、Dutch_V3，订单服务缓存且最多返回最近50单；OpenAPI明示 `/orders` 无分页，仅限最新一页。见 `docs/base/T006_UNISWAPX_SAMPLING_CN.md`。

代码与模拟测试通过后，T-005固定host/path GET adapter已并入本树，root放行首批采样。所有真实HTTP请求仅经 `RpcPool.from_env` 的该adapter，统一使用snapshot ledger `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json`（由RpcPool派生events `.jsonl`），未使用已有坏段`.jsonl`。

首个匿名真实GET于 `2026-10-08T18:20:06Z` 成功，request `806e2abd73564203bec8a1643f0182da` / attempt `46615623ef024d5fb4b1a77579a8962f`，返回合法JSON `{"orders":[]}`（13 bytes）。本scope首样本为0个开放Dutch_V3订单；这只是单时点缓存响应，不能解释为无市场机会。原始响应按SHA去重保存在 `raw/e031acd7d2a0a13081112896146071e885399a95d98315a55efcd0d0e1817b10.json`，请求/响应meta保存在 `meta/polls.jsonl`；共享events ledger已有同request ID的begin/success。

有界采样后台已启动：PID `81174`（exec session `94881`），30秒间隔，截止 `2026-10-09T01:00:00Z`，最多800个GET（首个单次GET计入预算）、总数据100MB。运行配置记录 `meta/runs.jsonl`，进度记录 `meta/progress.jsonl`，订单响应变化与采样缺口写入 `meta/` 和 `gaps/`。截至 `2026-10-08T18:32:00Z` 累计23个GET、23个有效poll、6个不同orderHash、连续相同缓存payload均按response hash去重、0次GET失败、0个Alchemy兜底；当前页内容以最新raw poll为准。每次响应页内orders总数求和为10，仅作为观察，不按poll数重复计算订单。raw payload按SHA仅保留5份。

数据目录：`/Volumes/My Passport/Local-Migrations/base-research-data/T-006/{raw,meta,gaps}`；首轮已有5份去重raw响应、15条poll记录、订单变化日志与进度checkpoint。停止条件：截止2026-10-09T01:00Z、800 GET、100 MB、公共链核验100次、Alchemy兜底5次、HTTP403/429退避、连续3次失败停止。无cron和无限自愈。


## 首批候选及可达性

截至19:04Z的离线去重结果为16个unique orderHash、24条订单观察记录；16/16 `exclusiveFiller`非空且非zero（含sentinel）。其中3笔filled由API+receipt确认，另13笔终态仍unknown。open页消失本身仍可能来自取消、过期或最新50单页置换。

USDC→`0xA4A2E2ca…`订单hash `0x91d8d91284a2e204e95eeed0f60f508879e694016c5745d7730d94f9b5afdbfb`在19:04:26.295839Z与19:04:57.328195Z两次open响应出现；实际Fill区块时间19:04:27Z，早于decayStart block52348462（19:04:31Z）4秒。首次响应早于fill约0.704秒，第二次响应晚约30.328秒；open API有可见状态滞后。之后19:05:28.219Z open页为空。此订单已按批准范围做单hashterminal+receipt/header抽核，详见双证据节。

| 首次观察UTC | 订单hash（短） | 输入→输出（已知decimals） | decayStartBlock | 观察结果 |
|---|---|---|---:|---|
| 18:22:41 | `0xdffd…7d03d` | 100 USDC（6）→311,112.464995… BNKR（18），min 309,556.902670… | 52347202 | 实际Fill在52347201，exclusiveFiller与Fill.filler均为`0xDeAD…02bf`；首次feed响应约晚12秒。订单已在独占期内成交后才出现在本次采样响应。 |
| 18:23:12 | `0x3428…9677f` | 106,660.642708… TAOLOR（18）→0.07052211655 ETH，min 0.068759063636… ETH | 52347222 | 输入资产定价未知；未见成交字段。 |
| 18:24:45 | `0x0e98…9d8b8` | 2.31416489327 WETH（18）→5,020.467263 EURC（6），min 4,894.955582 EURC | 52347269 | 实际Fill在52347268，exclusiveFiller与Fill.filler均为`0x225a…2dc17`；首次feed响应约晚2秒。订单在独占期内成交后才出现在本次采样响应，不证明非独占竞争窗口可达。 |
| 18:27:20 | `0x1dd3…937e4a` | 85.81 USDC（6）→输出token `0x10c56F…31AC9`（decimals未知），start 139,112.846718… | 52347349 | 输出资产结构与价值未核验，保留unknown。 |
| 19:04:26 | `0x91d8…5afdbfb` | 556.071448 USDC（6）→`0xA4A2…C6e00`（decimals未知），min 2,453.075799… raw | 52348462 | 19:04:26.295Z与19:04:57.328Z均见open；实际Fill在19:04:27Z、decay前4秒。首响应先于fill约0.704秒，第二响应晚约30.328秒。 |

三笔实际fill分别在decayStart前1、1、2块；BNKR与WETH→EURC的event filler等于exclusiveFiller。A4A2 encodedOrder ABI解出exclusivityOverrideBps=25，官方ExclusivityLib独占期间按25bps向上增加输出；实付recipient output精确等于ceil(encoded output×1.0025)，与soft override规则吻合。三笔均非decay后的普通竞价成交，但A4A2证明非exclusive filler可以通过软独占溢价在独占期填单。来源：[V3DutchOrderLib](https://github.com/Uniswap/UniswapX/blob/main/src/lib/V3DutchOrderLib.sol)、[V3DutchOrderReactor](https://github.com/Uniswap/UniswapX/blob/main/src/reactors/V3DutchOrderReactor.sol)、[ExclusivityLib](https://github.com/Uniswap/UniswapX/blob/main/src/lib/ExclusivityLib.sol)。

首单output token链上 `symbol=BNKR`、decimals=18。同块/同时间执行quote未取；随后以Uniswap官方Base V3 factory发现BNKR/USDC 3000与10000费率池，`slot0` latest midprice分别约 `0.00053643` / `0.00048704 USDC/BNKR`。按min output的静态spot mark价值约 `166.05` / `150.77 USDC`，高于订单100 USDC输入，表面上需要支出更多资产获得输出，未显示正向gross spread（约-66.05至-50.77 USDC，尚未计gas）。这些是后续latest midprice，不是订单起始块/实际成交流动性报价，不能据此作确定亏损或净利结论。池址、token decimals、头块/起始块读取的公共provider request IDs与数值保存在 `meta/chain_checks.jsonl`，统一events位于本任务snapshot派生 `.jsonl`。来源：[Uniswap Base V3 deployments](https://developers.uniswap.org/docs/protocols/v3/deployments/v3-base-deployments)。

TAOLOR、BNKR、EURC与首单input token decimals/symbol均已由base公共池读取；EURC输出与WETH输入的成交经济比较未按美元/欧元平价折算。未请求交易模拟、无trace、无报价、无填单；除BNKR静态midprice外，其余候选净利仍unknown。

## 有限终态与链上执行证据

三个公开单hash终态GET均返回filled；各1次base_public receipt均status=1且含Base Dutch V3 Reactor Fill事件，匹配orderHash。BNKR与WETH→EURC的Fill.filler分别等于exclusiveFiller，fill均早decayStart一块；A4A2 Fill.filler=0x000000004f03fc10674a8d38564ae44f36048669，与exclusiveFiller不同，fillBlock 52348460早decayStartBlock 52348462两块。A4A2首次open响应早于真实fill约0.704秒，第二次响应在fill后约30.328秒仍报open，直接显示feed状态滞后。离线encodedOrder ABI解得override=25bps，receipt recipient实收精确满足官方soft-exclusivity ceil规则。

A4A2订单terminal settled为556071448 raw USDC换2474341623271320463231 raw输出token；encodedOrder outputOverride为2468171195283112681527，25bps向上取整后的最低实付恰好匹配recipient transfer。池输出token另有1083987281840454499 raw转第三地址，占池输出0.04378993565%，按本笔input/output比例的代理值约0.2435033292 USDC；此金额是第三方转账，不是filler收入。receipt已知L2+L1 fee为2,856,312,837,729 wei（0.000002856312837729 ETH），operator fee和token价值未知，不跨单位相减，真实净收益unknown。全部原始响应与IDs见docs及外置T-006/terminal-lookups/；未增加quote/trace/交易调用。

停止记录（外置checkpoint）：原进程先由 `ps -p 81174 -o pid=,ppid=,stat=,lstart=,command=` 确认为 `tools/t006_uniswapx_sampler.py --resume`，随后在最近一次poll及progress落盘、进程处于30秒间隔期间向该PID发送SIGINT。22:01:56Z再次检查无PID输出；未用SIGKILL，不影响其他进程。最后poll `2026-10-08T22:01:14.622988Z`，request `33b80e3952614d8b85d0371f6fdda56a` / attempt `8bf6eee981f244f1bc694fc445302d89`，orders_count=0、same_as_previous_response=true，引用raw `/Volumes/My Passport/Local-Migrations/base-research-data/T-006/raw/e031acd7d2a0a13081112896146071e885399a95d98315a55efcd0d0e1817b10.json`。最终meta/progress计数为gets=429、consecutive_failures=0；polls.jsonl有428行，gaps中1条为相同payload观察（非HTTP失败）。截止时data目录1,081,842 bytes，raw JSON 232,170 bytes。复核命令 `ps -p 81174 -o pid=,command=` 无输出；没有最终链请求。
