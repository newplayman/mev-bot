[DONE] R-010 首版（OP WETH/WETH：分层50/801；完整801详情正在继续采集）
证据：50笔跨区块均匀样本，fee与gas+L1费用50/50核对；TPDA前态价格49/49匹配成交amountIn。
样本口径：34/50笔tx.from直接WETH净流等于pair同币价差；扣API总fee后的WETH-equivalent中位数0.000459982、P90 0.003032966 WETH。该子集毛奖励/API费倍数中位数2690.981x、P90 2,617,309.420x；不是完整净利润或USD。
条件曲线：pair级gross保本余量中位数2184秒/P90 13048秒；仅33笔严格sender匹配行可计算fee调整条件余量（中位2310秒/P90 14690秒）。source余额等历史条件未全核，不能据此认定可达窗口。
下一步：继续其余751笔交易详情，补全执行者份额与全pair统计；批量跨pair状态仍未知。首样本原始数据与请求ID在外置T-003b/OP-r010，analysis脚本在research/base/analyze_op_r010.py。

## R-010 OP WETH/WETH 首版分层样本

### 方法与官方曲线

OP PoolTogether `TpdaLiquidationPair` 仅取既有 pair `0xe288c8a0cebaca52e68b1414b03fe0625af0698c`，原始完整 Swap 历史有801个唯一交易hash，区块149140506–157940999。按升序block/logIndex后用50个等距索引覆盖全区间抽样；定义和实测明细见外置 `OP-r010/sampling_frame.json`、`sample50_economics.json`、`tx_details_sample50.jsonl`。50笔都只请求Blockscout PRO交易详情一次，详情内token transfers未溢出；不为这50笔机械追加transfer页。每笔request/attempt/provider/UTC及credits用canonical ledger `base_rpc_requests_20261008T1820.jsonl`回连，最后成功额度头字段随并行API活动变化，不把差值按请求次数换算为费用。

官方[TPDA合约源码](https://github.com/GenerationSoftware/pt-v5-tpda-liquidator/blob/3ef1738dc1856e93d2f0eda590eb9df90e085bab/src/TpdaLiquidationPair.sol)给出 `P(t)=max(100,floor(T*L/(t-A)))`；`t=A`时价格是`uint192.max`。成功swap后`lastAuctionAt=block.timestamp`，`lastAuctionPrice=amountIn`。官方[合约参考](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpair/)亦列出这两个状态字段及 `computeTimeForPrice`。本pair factory记录的 `T=21600s`、初始价格及创建区块来自既有PairCreated原始页/清单。对所有可检验样本，用上个成功event的timestamp与amountIn重建本笔前态，49/49匹配当前event `amountIn`；首个历史成交因无前序swap需factory创建时间锚点，本样本保留不计时间分布。

同币WETH/WETH的协议pair毛保本边界取固定lot `B=amountOut`，首个整数秒`P(t)<=B`是 `A+floor(T*L/(B+1))+1`；假设交易同一经济主体同时承担API记录的实际ETH fee，且按`1 ETH=1 WETH`换算时用`B=amountOut-fee`。费用调整只是一项单位转换假设。source的`maxAmountOut`随vault可清算余额变化。本pair仅有一条样本在成交前两块具有已存历史`eth_call`证据：block157239017 `maxAmountOut=4268565101411964` raw WETH，超过block157239019的lot `4268367487820323` raw WETH 197613591641 wei；其余样本历史余额没有读取。因此全分布余量仍称“条件曲线余量”，不是全样本实盘报价或已证明可达窗口。无合规历史ETH/WETH USD报价依据，本报告不报USD净利润。

### 50笔首样本可核实结果

| 指标 | 结果 |
|---|---:|
| 交易详情成功 / transfer未溢出 | 50 / 50 |
| `fee.value = gasUsed×gasPrice + l1_fee` | 50 / 50 |
| 前态曲线预测价匹配event `amountIn` | 49 / 49 |
| tx.from直接WETH净流等于 `amountOut−amountIn` | 34 / 50 |
| 8个不同tx.from的top1/top3/top5样本份额 | 42% / 76% / 90% |
| pair级毛保本条件余量中位数 / P90 | 2184秒 / 13048秒（49笔有前态）|
| 严格sender匹配样本中1:1 fee调整条件余量中位数 / P90 | 2310秒 / 14690秒（33笔有前态）|
| 严格sender子集：WETH毛奖励 / API报告总费倍率中位数 / P90 | 2690.981 / 2,617,309.420 倍；0笔fee=0 |
| 严格sender子集：扣fee后净代理 / fee倍率中位数 / P90 | 2689.981 / 2,617,308.420 倍 |
| 34笔严格可见sender流子集：扣总fee后WETH-equivalent中位数 / P90 | 0.000459982 / 0.003032966 WETH |

其中34笔子集只纳入token transfer未溢出、非pending、`tx.value=0`、无其它直接ERC-20净流且tx.from直接WETH净流等于pair spread的记录；再减同笔API实际总fee，并假设ETH/WETH 1:1。毛奖励/fee、净代理/fee倍率都仅在该非零实际fee子集计算。16笔sender直达WETH流与pair价差不同，谁获得剩余受益或其内部native流向未核，不能并入sender净利润分布。该毛奖励/fee倍数说明在该严格子样本里观察到的同币毛奖励远高于交易API总费，并非“净利约等于gas”的证据。即使对34笔，Blockscout transaction detail未提供完整内部native转账与控制关系；数值是同币直接流量代理，不是已验证的全资产净P&L。中位数/P90只对应这个透明子集，不代表50笔全体，更不外推到801笔。

唯一pre-fill库存点：与等距50笔样本相交的交易 `0x1a2b47f4a4122930a8af0939a4fa1b59b15777f2721c818880777bb90d97e960` 在block157239019。T004既有证据通过OP archive `eth_call maxAmountOut()` 在block157239017得到 4268565101411964 raw WETH；该笔固定lot为4268367487820323 raw WETH，提前两块 source cap 高197613591641 wei。调用证据 request `94a12af6c2894f99950d3eb160e9608a` / attempt `8117929ade7d48749d2bb952c33b74a6`，原始摘要在外置 `T-003b/source-availability-r010/probe_summary.json`。这是单笔、单block的已有检查，不属于本轮PRO请求；不得外推其它800笔或据此当成净利润证明。

本pair每个已存event hash唯一，所选交易在这一pair各对应一个Swap；跨pair同一tx是否批量清算未检查，batch share未知。TOP统计只按当前抽样交易的`tx.from`地址计数，不把事件sender / receiver或token收益收款地址称为operator。原始数据不会加入私人URL或key。

### 覆盖、限额与进行中采集

截至2026-10-08 20:40Z，50/801笔交易详情已落盘，已启动另外751笔逐笔详情；R-010这组调用使用共享PRO key与canonical ledger、固定UA及0.1RPS。此速率保持不变：Blockscout公开文档未查到可确认的瞬时RPS上限，且其它agent共享key/额度；余额高于20,000 credits再继续，余额低于阈值或出现连续三次失败即停。报告更新到全量时同时给实际覆盖、request/attempt ID区间、API credit headers；不会将每次请求假设成固定credits。

当前没有用事件`amountOut−amountIn`替代账户流：在50笔里该差额与tx.from直接WETH净流有16笔不一致，受益归属尚未验证。无batch跨pair探查、无内部ETH补查、无USD定价，因此 R-010 本线结论限定为这一个WETH/WETH pair的有限样本观测，不判定全OP PoolTogether是否饱和或有可达套利窗口。

[DONE] T-003b-OP R-008 历史小样本：补完 factory PairCreated 事件页，确认74个唯一pair；两组WETH/OP pair首页各有50笔Swap。
机会证据：所选近期交易sender收到7,229,896,199 wei WETH；实际fee为1,878,818,235 wei（执行费321,945,780 + L1费1,556,872,455）。
若将WETH按1:1 ETH计值，该笔可观测sender WETH奖励减fee为5,351,077,964 wei ETH-equivalent；非native ETH收入，不能据此独立定论净利。
限制：internal-transactions首页50项均value=0，但仍有cursor；下一页返回HTTP 500，故native内部流未完整，净ETH仍unknown。Pair历史仅查每地址首页。
下一步：保留此sender/费用候选，不重试cursor失败；后续需另有成功trace/receipts闭环。7次PRO请求、0公共RPC、0Alchemy；最后一个成功响应credits_remaining 99,060。

## R-008 OP factory / WETH-OP 增量样本

使用同一授权 Blockscout PRO OP(10)来源，所有请求由RpcPool固定 host/resource/hash allowlist发出，并写 canonical ledger。官方 Blockscout OpenAPI 的地址级 `/api/v2/addresses/{address_hash}/logs` 与交易 `/api/v2/transactions/{transaction_hash}`、`/logs`、`/token-transfers`、`/internal-transactions` 是本轮读取范围。无Base PRO、无Alchemy、无新增公共JSON-RPC请求。

### Factory PairCreated coverage

续取原 factory 页 `factory_address_logs_page1.json` 给出的 cursor `{index:50, block_number:120450343, items_count:50}`。第二页 request `a6da26b7661e43db9333ff21087870c4` / attempt `c26110cbd6f04842bccb46ba310ceb40` 成功返回24 logs，`next_page_params=null`，header `credits_remaining=99210`。page1的50条与page2的24条合计74条；离线检查确认 topic0均为 `0x57c71cbcfa37f75c7ca5e8ceac93556a3d5f068376e5257a50127214ea2ed966`（PairCreated），topic1对应74个唯一pair地址。按官方factory事件ABI解码每条data的 `uint64 targetAuctionPeriod` 字段，74条均落在uint64范围内。没有声明此事件之外存在更多历史页；当前factory地址日志该cursor已经自然结束。逐pair明细与页meta保存在外置 `OP-r008-history/factory_paircreated_coverage.json`。

### 两组 WETH/OP pair 首页

从factory事件里选取tokenIn WETH `0x4200000000000000000000000000000000000006`、tokenOut OP `0x4200000000000000000000000000000000000042` 的两个pair，各仅取最新日志首页：

| pair / 创建区块 | 首页请求ID | logs | 当前页区块范围 | cursor |
|---|---|---:|---|---|
| `0x7819d285f096ec6f9598463efbd8297615ead0a3` / 138841694 | `8b5838e114994a2ea246d8cca5ddb25e` | 50 Swap | 139098238–157142018 | 有 |
| `0xbb15bce7e4a076d2606838dcee60de84f06b0611` / 118934069 | `ae635e6bc352428ead51f0d78562ada1` | 50 Swap | 120529793–154127539 | 有 |

这两页都返回活跃 SwappedExactAmountOut 事件，但每个pair均仍有分页cursor，因此只是近端抽样，不是完整历史或全74pair画像。按root要求只对第一个pair最新事件关联的一笔交易 `0x1edb0d055efc4ce2beafd83262de81c95573c4fa47112c6d7424edada19bdb49` 做链上浏览器数据核验。

### 单笔实际资产与费用

Blockscout transaction返回status `ok`、block `157142018`、sender `0x723d2F5cbA5444cC222Ae069e8Cc8544dDC1899d`、top-level `value=0`、gasUsed `561860`、gasPrice `573 wei`。其实际fee `1878818235 wei` 恰等于执行费 `gasUsed × gasPrice = 321945780 wei` 加L1 data fee `1556872455 wei`。接口给出 `l1_gas_used=3400`、`l1_gas_price=49283327 wei`。

Pair日志里的event sender/receiver为执行合约 `0x37425969a191B9bc3baC9e3eD294c71Fe6eAb470`，与tx.from不是同一个身份。该事件记录 `amountOut=240347368564328`、`amountIn=649988116`；这是不同代币的raw数量，不相减作为利润。Token transfers页有6笔转账，其中sender直接获得 `7229896199 wei WETH`；该笔没有sender向外的token transfer记录。WETH从中间合约 `0x443055D94D119c46B6d74CD68a04C933F17B6A78` 向执行合约转入 `11440877965 wei`，再分出 `649988116`、`3560993650`、`7229896199 wei`，三项和精确等于转入量。OP token另有 `240347368564328 wei` 先转入执行合约、同量转出至另一合约。这里只报告可观察的账户与transfer数据，不推断中间合约业务角色。

如按WETH可1:1赎回ETH估值，sender直接取得的WETH减交易实际总fee后留下 `5351077964 wei` ETH-equivalent。该值仍是基于WETH/ETH平价的单笔sender资产增量估算，不是native ETH转账，也不是扣除所有可能内部流后已闭环的最终利润。

### Native trace缺口与本轮请求

`/internal-transactions`首页request `196de71b9b6143e39bf3db2d32124e0a` / attempt `d8a7835f7ec24cff90993d29aa230ef8`返回50 items、page1全部value=0，但next cursor为 `{index:50, block_number:157142018, items_count:50}`。只对这个官方cursor作了一次继续请求，request `8a20b53c34584e26abb7f00edfdd88d7` / attempt `9785593542e04b3383e6016efadca7c0`，canonical ledger安全reason `HTTPError_500`；没有重试。故后续internal calls与可能的native流未核完，净ETH/native reward保持unknown。

本轮7个PRO请求IDs：factory `a6da26b7661e43db9333ff21087870c4`；两个pair logs `8b5838e114994a2ea246d8cca5ddb25e`、`ae635e6bc352428ead51f0d78562ada1`；样本交易详情 `709e186acd034519b368178514803e3`、token transfers `f0db153fd6ed42bc9c087418af91e5d8`、internal page1 `196de71b9b6143e39bf3db2d32124e0a`、internal page2失败 `8a20b53c34584e26abb7f00edfdd88d7`。尝试ID、开始/结果UTC、响应原文及summary保存外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r008-history/`；canonical ledger位于 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`。最后一个成功credits_remaining header为99060，页2失败未返credit header；账号共享与其他agent可能并发，余额差不归因到每次请求。

客户端分页仅增加被安全白名单约束的cursor参数支持；本轮抽跑 `test_blockscout_pro_transaction_resources_are_fixed_and_ledgered` 与 `test_blockscout_pro_transaction_rejects_unlisted_inputs`：2 passed，32 deselected。官方接口定义见[Blockscout v2 OpenAPI](https://github.com/blockscout/blockscout-api-v2-swagger/blob/main/swagger.yaml)。

[DONE] T-003b-OP R-007 收据闭环小样本：Blockscout PRO 补回一笔此前公共 RPC 403 的交易详情、7条日志、3笔WETH转账及费用字段。
机会证据：tx.from `0x97ce…5c1b` 收到 `851780831273` wei WETH；执行费 `21032254945` wei + L1 data fee `90287797127` wei = API报告费用 `111320052072` wei。
若将可赎回WETH按1:1 ETH计值，本交易 sender 的WETH奖励减掉交易总费为 `740460779201` wei（约 `0.000000740460779201` ETH-equivalent）；非native ETH直接收入。
限制：Blockscout internal-transactions 返回空页；没有内部 native 转账证据。结论只限此一笔，不能外推或归因全体事件。
下一步：若T003b继续分布分析，将该样本列为已核验的单笔sender净额样本，其他交易仍须逐笔补费用和转账；本轮0 RPC、0 Alchemy。

## R-007 receipt addendum

针对此前两笔 OP 公共 RPC `HTTPError_403` 的第一笔已知交易 `0xde00ae7d54892e97e29f03216257b41977a43cfee19377e815aacde7007993fa`，改由已授权 Blockscout PRO v2 只读接口检查。Blockscout 官方 OpenAPI 列出 `/transactions/{transaction_hash}`、`/logs`、`/token-transfers` 与 `/internal-transactions`；RpcPool 只提供固定 host `api.blockscout.com`、chain 10、严格 hash/resource allowlist 的最小客户端入口，Bearer key只在内存请求头，统一 ledger 每次一个 request/attempt。

4 次 PRO GET 均成功，调用顺序和 ID：

| 资源 | request_id | attempt_id | credits_remaining |
|---|---|---|---:|
| transaction | `72bb578b82f54a279c5209c47dff91c5` | `c95db02d062446f09fb63ecf05516aac` | 99340 |
| logs | `37470eaa6a6a4333bfa9b0c9e723f222` | `4609eeac5b204722b84ebcde62b0a22f` | 99310 |
| token-transfers | `379d09e25b184ea3bb7843e468046bd6` | `8c1564fb6cc542a2ae07693233ab5b44` | 99280 |
| internal-transactions | `2b06be1a11b74a6d9dc13842eec23e9f` | `113e9546a50147e29bad11cab7d73595` | 99240 |

交易状态 `ok`，区块 157940999，`tx.value=0`，`gas_used=207605`，`gas_price=101309 wei`，`fee.value=111320052072 wei`。执行费乘积 `gas_used × gas_price = 21032254945 wei`；L1 fee `90287797127 wei`；两项相加与Blockscout实际总fee相符。API报告 `l1_gas_used=2597`、`l1_gas_price=3948428094`。

Transfer数据与 logs 响应相互印证：WETH 从 VaultBooster 合约 `0xB233C584CfB92b8C2065e111af2A162ca9042Fd9` 转入执行合约 `0xe3d7…7821` `4268453580209742 wei`；执行合约向订单接收方 `0xF35f…9B55` 转出 `4267601799378469 wei`，向 tx sender `0x97ce…5c1b` 转出 `851780831273 wei`。后两项之和正好等于转入量。Blockscout `/internal-transactions` 返回0条，交易原生 `value=0`，因此本样本没有观察到直接 native ETH 收款；内部 ETH 路径不能由此一般化证明不存在。

严格的不同资产记账：sender获得 `0.000000851780831273 WETH`，支付 `0.000000111320052072 ETH` 总费用。只有按 WETH可1:1赎回ETH的价值假设折成同一单位，单笔费用后净额才是 `0.000000740460779201 ETH-equivalent`；这不是该tx收到的native ETH，也不是全链/协议净利润分布。此前事件 `amountOut−amountIn` 与这笔sender可观测转账净额是不同口径。

完整四份经客户端记账响应保存在外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r007-receipt/`。本轮没有重试 RPC receipt、没有做额外公共 RPC 或Alchemy调用；4次PRO调用均记录在 canonical shared ledger `base_rpc_requests_20261008T1820.jsonl`。Blockscout credits_remaining序列下降120，但PRO账户共享且其他任务可能并发，不能把余额差分归因成本轮4次请求。

API定义：[Blockscout官方v2 Swagger](https://github.com/blockscout/blockscout-api-v2-swagger/blob/main/swagger.yaml)。客户端改动经离线测试 `test_blockscout_pro_transaction_resources_are_fixed_and_ledgered` 与 `test_blockscout_pro_transaction_rejects_unlisted_inputs`，结果2 passed。

[DONE] T-003b-OP / R009 免费地址级历史实测完成；一个活跃pair分页结束，净利仍证据不足。
机会证据：WETH/WETH pair 801日志/801tx，149140506–157940999；3笔tx.from同一EOA，仅样本不外推。
限制：两笔receipt实际HTTP403，统一账本begin/error已核；不能把事件差额当净利润，未做74pair全历史。
下一步：已有历史保留复用，优先补可用费用/资产流来源；暂无新增待批，Base402不付费。

三级交付e158e7c4（含da80c521）已核clean/diff并合并。二级抽核外置OP-r009/pair_weth_weth_pagination_checkpoint.json：801条、16续页成功、最终cursor null；统一新台账精确命中两receipt request IDs ec1852126b5244619ab583f2c8e52b58/c4773eeef7d94c8da238b0e3837f51d9及HTTPError_403。没有代码改动，无新增测试。

完整方法、覆盖范围、原始数据路径与请求证据见 [研究报告](../../../docs/base/T003B_OP_R009_CN.md)。三笔发送者0x97cefd7176c68d2156e2382bf3cc195e1fed5c1b，调用合约0xe3d7b0ce028d502a8af00637244296d29fec7821；topic身份不是tx.from。20次PRO地址日志请求、最终credits_remaining99360，不用请求次数代替credit数。没有Base PRO、Alchemy或交易请求。

二级补核：API未单列operator fee，internal空页不构成完整native trace独立对账；因此收益口径限于可见WETH奖励减API报告费用，保留完整费用/native资产流缺口。两个安全路由mock抽跑2 passed；dfafddbe已合并。
