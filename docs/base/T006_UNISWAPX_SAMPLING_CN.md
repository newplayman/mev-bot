# T-006 UniswapX Base 开放 Dutch V3 订单被动采样

## 官方接口与边界

Uniswap 官方 filler FAQ 将 `GET https://api.uniswap.org/v2/orders` 定义为 filler 获取开放订单的接口，并说明 polling 无需 API key；建议不超过 4 RPS，超过限制返回 429，收到 429 应退避且不重试。T-006 采用 30 秒一次（远低于官方限制），仅GET读取，不报价、不填单、不签名或广播交易。

Base 的官方订单类型为 chainId `8453`、`Dutch_V3`。请求过滤条件：`orderStatus=open&chainId=8453&orderType=Dutch_V3&limit=50`。开放订单端点只返回按创建时间倒序的最新单页、最多50条，不能分页读取历史；多次采样用于观察订单首次可见、字段变化和消失。消失可能是成交、取消、过期或缓存/分页置换，须用接口状态字段或后续链上证据分类，不将一次消失当作成交。

官方公开 OpenAPI 的 Dutch V3 响应包含 `orderHash`、`orderStatus`、`createdAt`、`txHash`、`fillBlock`、`fillTimestamp`、`cosignerData.exclusiveFiller`、`cosignerData.decayStartBlock`、输入/输出金额曲线等字段。订单通常先有独占窗口，之后进入非独占 Dutch auction；也可能因未分配独占直接进入衰减。采样仅能记录订单服务公开字段及其观察时刻，订单首次被本采样器看见不是链上创建时间，也不能推导未采样区间中的精确可成交时刻。

## 采样计划

- 任务截止：2026-10-09T01:00:00Z；不设置 cron，不做无限自愈。
- 起始先发1–5个真实 GET 验证 host/path/query、匿名访问、响应schema与ledger落盘。未获 root 明确放行及 T-005 GET guard 可用前，不发请求。
- 确认后每30秒最多一次；全程最多800 GET、外置数据最多100 MB。公共链状态核验最多100次，仅经 RpcPool；Alchemy最多5次末级兜底。
- HTTP 403/429立即退避；连续3次失败停止并封存断点。对未知网络/服务错误按相同失败计数处理，不跳过时间窗伪造完整覆盖。
- 每次保存原始响应到 `base-research-data/T-006/raw/`，并把UTC采样时刻、query、请求结果、request_id/attempt_id、响应hash、订单数、字节数写入 `meta/`。采样开始/结束、轮询间隙、失败和截断记录到 `gaps/`。敏感字段不得打印；URL只记录host/path与已脱敏query。
- 以 `orderHash` 对齐响应，记录订单首次可见、每次参数/状态差分、首次缺失、`exclusiveFiller`、`decayStartBlock`、金额曲线、`txHash`、`fillBlock`、`fillTimestamp`。缺失订单仅在再次查询确认终态或用公共RpcPool核验后归类；不完整响应保持 unknown。
- 只对有限订单用公共链读取校验公开终态/成交交易，限制总计100次并复用已有缓存。若必须调用Alchemy，限5次且仅在公共池不可用时。

## 解释指标

- 订单捕获：不同 `orderHash` 数、跨样本持续可见数、首次/末次观察与样本窗口。
- 独占与开放：有/无 `exclusiveFiller` 的订单数；以 `decayStartBlock`、Base block时间和独占字段观察开放阶段，不把字段缺失按0处理。
- 衰减：按Dutch V3曲线参数和观察到的Base区块/时间重算订单输入/输出边界；分别报告API缓存观察时间与链上估算时间，字段缺失或跨块不确定时标 unknown。
- 成交者与时点：优先使用订单API `txHash`/`fillBlock`/`fillTimestamp`，再经公共RpcPool检查receipt的实际执行者与区块时间；无法核实则unknown。
- 采样缺口：按计划采样点与真实样本时间戳列出中断；本接口单页且最多50条，不能把未见订单当作没有订单。

## 官方来源

- [Filler FAQ：匿名开放订单poll、限速与429处理](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/faq)
- [Fillers Overview：Base chainId/orderType、最新50单、开放阶段](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/overview)
- [UniswapX OpenAPI：GET /orders schema](https://github.com/Uniswap/uniswapx-service/blob/main/swagger.json)
- [Base Dutch V3 reactor deployments](https://github.com/Uniswap/UniswapX/blob/main/deployments.md)

## 链上 Fill 事件有限核验（2026-10-08）

UniswapX 官方 `ReactorEvents.sol` 定义 `Fill(bytes32 indexed orderHash, address indexed filler, address indexed swapper, uint256 nonce)`；Base Dutch V3 reactor 为 `0x000000008a8330B5d1F43A62Bf4C673A49f27ba0`。针对当时观察到的6个 `orderHash`，用 RpcPool 做了窄窗单合约 `eth_getLogs` 尝试。首个实际请求因本地hex范围构造错误落在52301320–52301383且返回403，明确标为无效scope；之后覆盖订单起点的候选范围52347000–52347999在 `base_tenderly` 返回 `transport_URLError`（request `de59dd97afca4a8d93d041f165af09e8` / attempt `c2d6aaa50953459585b53079ccb4c029`），未取得日志。该候选窗的上界没有固定到实测头块（此前观察head为52347315），不得视为有效完整历史窗；后续窗口须用实际头块作上界。该结果不构成“没有成交”的证据。订单从最新open页消失仍只标为终态unknown；本轮停止额外重试。原始尝试、topic、窗口和观察hash列表见外置 `T-006/raw/fill_event_crosscheck_20261008.json`，公共请求均记录在共享RpcPool ledger。


## 官方终态与链上双证据抽核（2026-10-08）

经 RpcPool 固定host终态查询各一次，订单服务对以下精确hash均返回 `filled`，并给出txHash/fillBlock/fillTimestamp/settledAmounts；随后对各tx仅取一次 Base 公共 receipt（retries=0）。API状态可能滞后，故以下以receipt和官方 Base Dutch V3 reactor `Fill(bytes32 indexed orderHash,address indexed filler,address indexed swapper,uint256 nonce)`事件交叉确认。

- BNKR订单 `0xdffd6fffd2a5f60eb1a29e9eb491dc4c7f47b4eca830a5ec2f02a754bb57d03d`：终态请求 `dea851218aad4d51a7b47c60fe56c0b8`；tx `0xfc568125686301dc79b66857fe37b0bc8503527cec6f1b71d63b7e3da91ee5de`，公共receipt请求 `f2083627ed3f4b4bb7c501d536dd23f5`，status=1，block 52347201，11 logs，gasUsed 494,938。reactor Fill事件orderHash匹配，filler topic=`0xdeadc0de0000e54725ad1bf220324717043e02bf`，swapper=`0x8e63c9e335ee77cbedd73771b35a4a77fb950f16`；tx.from=`0x64ddc0430eec16dbf928e985177b5a93f4cb3d27`，to为filler合约。USDC 100转入与订单recipient收到311,442.434153245536926700 BNKR均与API settledAmounts吻合。
- WETH→EURC订单 `0x0e982064830b26ba5dc7424216fe0c69ed8c6b7ef40efb9260d8ff15c649d8b8`：终态请求 `ddf3171c668146cb98c2661371f58d7b`；tx `0x9f32f2caad163fbf23c87844e2bcb80268f8bc69257852dd0abb46fa8c35a129`，公共receipt请求 `0417664f4af74d41ade8e334f3ff7240`，status=1，block 52347268，5 logs，gasUsed 213,728。reactor Fill事件orderHash匹配，filler topic=`0x225a38bc71102999dd13478bfabd7c4d53f2dc17`，swapper=`0xdd584e29db8bdcf76d8129216a66506113dc91d8`；tx.from=`0xd599f9ec369530e48df917a3608aca56fc1f3139`。WETH输入2.314164893271264441与EURC输出5,032.434753均与API settledAmounts吻合。

两笔Base区块头各经 `base_public` 查询一次，header hash与receipt.blockHash一致；链上UTC分别18:22:29和18:24:43，与API fillTimestamp一致。区块头request IDs为 `e678697f50b84775a8930f201ec29929`、`c2881a85530547919c441d67314313b6`。首次feed `observed_at` 分别18:22:41.175834Z和18:24:45.027451Z，约晚于成交12.18秒和2.03秒；采样未记录GET发起时刻，因此该差值不是可成交窗口。两笔fillBlock分别52347201和52347268，均比对应decayStartBlock早一块；Fill事件filler与订单exclusiveFiller相同。故这两笔只证明独占期内成功成交，不证明非独占竞争窗口可达；n=2不能外推所有订单，也纠正了早期“decay后约10秒可见”的可达推断。Fill事件filler与交易提交者from是不同字段，应分别保存。异资产结算本身不能推出净利润；没有同笔完整套利回收闭环及费用归集证据时净收益仍未知。原始终态响应、receipt和header保存在外置 `base-research-data/T-006/terminal-lookups/`，全部RpcPool request IDs见共享snapshot派生events账本。

## 2026-10-08 19:04Z订单离线计数与第三笔Fill更新

截至该checkpoint，从meta/orders.jsonl离线归并得到16个unique orderHash、24条订单观察记录；exclusiveFiller字段16/16非空且非zero（其中包含sentinel地址）。其中三笔已有精确hash终态GET+receipt证实filled，其余13笔terminal unknown。仅三笔终态样本均在decayStartBlock之前成交；这不能解释所有订单，也不能证明非独占阶段机会。

A4A2订单完整首条原始响应为raw/db42df7627da474cfc0acc489eae7b6ec292a14372274d9f945c6a899b006da9.json。API JSON投影的cosignerData包含decayStartBlock=52348462、exclusiveFiller=0x28aCF04FB5bcc5704AA4e2D8533a467a1A54461a、inputOverride=0、outputOverrides数组，未单列exclusivityOverrideBps；但encodedOrder ABI按官方V3DutchOrderLib字段顺序离线解码得该字段=25 bps。官方V3DutchOrderReactor在独占窗口处理此字段；ExclusivityLib规定非exclusive filler在override非零时将各订单输出向上按(10000+bps)/10000缩放，等于0则拒绝该非独占Fill。故该单Fill.filler与exclusiveFiller不同、且发生在decayStart前，与官方25bps soft-exclusivity override机制一致。

open页poll f76923306e704f4181e2fe4e285aa154于19:04:26.295839Z首次返回该hash；poll d9f061744129475e92ecfb025b754a2e于19:04:57.328195Z重复返回。终态API报fillTimestamp=1791486267，receipt block52348460的matching header确认UTC 19:04:27Z；首响应先于成交约0.704秒，第二响应晚约30.328秒且仍报open。Decays block52348462 header timestamp 19:04:31Z，因此实际成交早decay约4秒，open-feed缓存不是成交时状态。

receipt可见USDC 556071448 raw由swapper转入filler后全额进入池；WETH 226765532729607232 raw在两池间流转；A4A2池输出2475425610553160917730 raw。encodedOrder输出override为2468171195283112681527 raw，乘1.0025的分子余数为8175/10000，故向上取整要求2474341623271320463231 raw；recipient实收恰为此数，差0 raw单位，与官方向上取整规则精确吻合。另有1083987281840454499 raw转往0xfed8…，占池输出0.04378993565%；按此交易USDC输入/池输出比例，约相当于0.2435033292 USDC代理值。这是第三方收款的同笔比例估算，不是filler EOA收益或USDC/USD净利。

receipt记录gasUsed 557,487、effectiveGasPrice 5,000,000 wei，故L2 fee=2,787,435,000,000 wei；l1Fee=68,877,837,729 wei；已知费用合计2,856,312,837,729 wei（0.000002856312837729 ETH）。receipt没有operator费字段，本轮未查询该block operatorFee参数；无同笔ETH/USD价，因此不把USDC代理值与ETH费用相减。该token decimals/市场价值、native ETH完整流和operator fee仍未知，真实净收益unknown。该段数据仅支持链上成功执行、软独占溢价支付、交易路径和feed滞后结论。

## AERO→USDC候选终态与Transfer抽核（2026-10-08）

候选订单 `0x5a453480fcb52a23234c583f8f7ff753a8c12ec1f1208ca17e3a8042c75e64bd` 的一次固定hash终态GET返回精确hash、`filled`，request `c4ad2cb9f1774ebba40de59cd7ab6091`；API称tx `0xc6ca54d72561a45dd15d4eaebf26b4c3777624285d8a962b75ee59c703a330e4`、block 52347904、timestamp 18:45:55Z。一次 `base_public` receipt request `7733ac564c804579973f0fe11a15d012` 返回status=1、5 logs、tx.from=`0x2cfa6fc6175657bb00d4496ffa1fdd07d39c8ed0`、to=`0x225a38bc71102999dd13478bfabd7c4d53f2dc17`。matching header request `c766792322634ed0a3d1a2ce2bbb60de` 的number/hash与receipt一致，UTC为18:45:55Z。另一个既有decay header request `278816a884fb4a6ba61f30873c5b1982` 对应52347906、18:45:59Z；所以实际Fill早decay 2块/4秒，两个header不可混用。

用标准ERC-20 Transfer ABI解码receipt的4条token Transfer：6785047660199515521024 raw AERO从swapper `0xed0d4176a58c752bdc01eddd38a82646fbb50b2b`转至Fill.filler `0x225a38bc71102999dd13478bfabd7c4d53f2dc17`，再转至`0x51c72848c68a965f66fa7a88855f9f7784502a7f`；5502039803 raw USDC从该路由地址转回filler，再转给swapper。Fill事件hash匹配，Fill.filler等于订单exclusiveFiller；tx.from是另一个提交者字段，不能将其直接视为经济收益接收者。两种资产的Transfer总额与终态API `settledAmounts`完全一致。订单minimum USDC为5469625395 raw，实际maker收到5502039803 raw，差32414408 raw=32.414408 USDC；这只是高于最低金额的maker结算，不代表filler利润。AERO decimals/来源成本、完整套利回收及operator fee未核，实际净收益unknown。按receipt可见gasUsed 203426、effectiveGasPrice 6000000 wei、l1Fee 96224273415 wei，已知L2+L1费用合计1316780273415 wei；无同笔ETH/USD依据，不换算净USDC。

该orderHash在open页首次观察18:45:53.725903Z，约早于真实Fill 1.274秒；仍在18:46:24.477158Z和18:46:55.130927Z返回open（Fill后29.477秒和60.131秒），18:47:25.992310Z的页中消失。此样本再次显示公开open-feed缓存可在链上Fill后保持可见；空页或消失不构成成交证据。raw/meta及使用 `eth_abi` 解码的抽核投影在外置 `T-006/terminal-lookups/aero_usdc_{terminal,receipt,fill_header,decoded}.json`，共享ledger记录上述三次请求ID。未发任何额外报价或网络请求。

## cbBTC→WETH候选终态与Transfer抽核（2026-10-08）

候选订单 `0xd6d5ee56815fbec0ea6725aef6c8630f6f2359400f8988f666c022891e70fe7a` 在公开open页连续出现10次，20:02:42.358575Z首次采到、20:07:21.381985Z最后一次仍报open。单hash终态GET request `4e203634565f4d18949cdf996a5b7928` 返回精确hash、`filled`，API给出tx `0xb7cf607fa27da5421ac0a32d5f094fb55f3db1f83036f75bf56163a182738b6a`、block52350206、timestamp 20:02:39Z。一次 `base_public` receipt request `30a2949f2f5744bba46ac4c20d5d6f4a` 返回status=1/5 logs；matching header request `6c9df5a375f443a68267d1de613313ba` block number/hash与receipt相同、UTC为20:02:39Z。API订单decayStartBlock为52350208，因此fill在decay前2块；这不能证明非独占阶段成交。

以标准ERC-20 Transfer ABI解码receipt四条Transfer：1900000 raw cbBTC从swapper `0xf593eda608146d600c513e13d815d56bc1858331`转至Fill.filler `0x225a38bc71102999dd13478bfabd7c4d53f2dc17`，再转至路由地址 `0x51c72848c68a965f66fa7a88855f9f7784502a7f`；630069293967463424 raw WETH从路由转回filler，再转给swapper。官方Base Dutch V3 Reactor Fill事件orderHash匹配，Fill.filler等于订单exclusiveFiller；tx.from=`0x6e2df3cd49fdb984f785a7d8ed24c89f9f8e1e02`单独表示提交交易者。terminal `settledAmounts`与事件Transfer一致；成交量高于订单最低WETH输出的差额为17289914956073554 raw，属于maker实际收到的结算差，不是利润证明。decimals和价格未核、金额保持raw；receipt gasUsed=188029、effectiveGasPrice=6000000 wei、l1Fee=28770798659 wei，已知L2+L1费用合计1156944798659 wei，operator fee与完整净收益未知。

首次采样发生在真实Fill后3.358575秒；订单服务仍在Fill后282.381985秒返回open，20:07:52.162466Z首次未见。订单从open页消失不代表成交，Feed延迟缓存亦不能证明其在独占结束后可执行。本单是第二个独立的pre-decay fill，不是非独占机会证据；按预算与指导停止对类似重复缓存hash逐笔追查。外置raw及 `eth_abi` ABI投影为 `T-006/terminal-lookups/cbbtc_weth_{terminal,receipt,fill_header,decoded}.json`，request IDs也记录于RpcPool共享ledger。
