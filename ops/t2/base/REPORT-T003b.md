[BLOCKED] R-011 四公共端点的单pair+topic 500块首阶probe均未成功；Base近30天补采未启动，span上限未知。
覆盖：复用旧连续341,000块[52003938,52344937]，411 logs/373 tx；估算30天区间[51056163,52352162]尚缺约955,000块，UTC起点仅按2秒/block估算。
竞争证据：24/373 tx（6.43%）多pair、62/411事件；WETH/WETH同币30笔毛差全正，另1笔receipt观察到5.662e12 wei WETH surplus转给tx.from。
费用：该笔扣已知L2/L1费后约4.414e12 wei WETH等值，operator fee未知；非USD净利或总体估计。时间分层n=10 receipts全403。
阶梯结果及请求ID见REPORT-R011.md；无91地址测试/较大span/新采集，遵守403/429冷却，Alchemy不扫历史。

历史cap补核：f472同币pair成交前两块公共RPC已读cap，原lot不可达但更小lot有正毛差；完整窗口仍未知，见REPORT-R010.md。

## R-008之后的低成本执行者画像（离线+有限receipt）

现有91-pair公开RPC成功窗口逐窗无重叠，边界为 `[52003938,52344937]`：341个1,000-block窗口，共411条 `SwappedExactAmountOut` logs、373个distinct txHash。按同一tx出现在不同pair地址的日志计算，24/373 tx（6.43%）涉及多个pair地址，共62/411 logs（15.09%）；这是当前91个pair、该近cutoff块范围的事件级批量比例，不是全历史或全市场总体。最近的两pair日志例之一为 `0xe153f234…dc37ef`（block52331083），此交易本轮未取receipt。事件分组checkpoint及原window IDs见外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/receipt-sample-r008/executor_and_batch_checkpoint.json`。

复用最近10窗已成功取得的3份receipt，未重复查询：3/3 status=1且各含1个pair事件。其 `tx.from` 为 `0xe9ae…0f807b57` 2/3、`0x7be3…ff34ac4f` 1/3；`tx.to` 为 `0xffbb…d9b9634` 2/3、`0x7f33…278fc6dd` 1/3。故该选择性三笔样本中top-1 from与top-1 called-contract各为2/3（66.7%），不能外推总体份额。receipt request IDs 为 `dbf2a4b2681a4e57953a8e3f58cd2570`、`db5efb9b9b924e5a8d15bd090866710f`、`861c11fd83784c45a6f819e4f625c130`；原文来自 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/recent30d-checkpoint-10w/receipt-sample.json`。

三笔L2执行费按 `gasUsed × effectiveGasPrice` 分别为 6,619,638,677,905 / 5,184,694,500,000 / 9,875,256,636,000 wei；receipt `l1Fee` 分别为 50,077,728,514 / 72,576,230,075 / 177,934,419,035 wei。该scope未核历史operator-fee配置，full fee及USD净利保持unknown。一次新的单笔public receipt读取（block52340191，tx `0x9e4c…358ca3`）在 `base_tenderly` 报 `transport_URLError`，request `6c04da7ca5b94240a9b11793b62f2482` / attempt `a515d974c72445869d366e45edf80769`；遵守退避停止，不重试、不用Alchemy。failure meta与执行者汇总均位于外置 `T-003b/receipt-sample-r008/`，RpcPool统一台账保留该attempt。

既有独立known-swap receipt（block51666924，T-003c原文）证明一笔5-pair交易中87,737 raw USDC实际兑换31,793,185,999,432 wei WETH；但native ETH最终受益人未知，实际净利仍unknown。此前约+0.0001636 USDC仅为block-end静态mark，不能当作已实现利润。该交易与上面3笔近期receipt属于不同窗口，分开计数。

## R-008 Blockscout PRO smoke-check

首次Base PRO page失败证据已由T-005记录：地址 `0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9`，request `7bea25f4c0dc490eaecdebf01b90348d` / attempt `1b944fa8086a4cba873dae3b2c7c3438`，错误 `URLError_SSLEOFError`。按一级授权仅补一次OP factory地址页（官方manifest地址 `0x80F86691632d9863E6bCaa472e5c34574F77c7D1`），经 RpcPool PRO方法请求 `0fe1005aae414559a880d6f545729610` / attempt `fb8364babd90440ab38106d57a45fd69`，同样 `URLError_SSLEOFError`。两个scope分别为Base旧pair地址页和OP factory地址页；两次都无HTTP body、分页cursor及credits header。OP失败记录在外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/blockscout_pro/op-smoke/attempt-001.json`。按R-008授权条件停止，不将旧公共RPC样本合并成PRO完整结果，也不作Base/OP coverage混称。

收口补充：T-003c 仅用既有receipt离线确认闪贷本金等额归还，WETH解包额减完整链费为52,332,977,890 wei；native ETH最终归属仍未知。事件 amountIn 解码合计与实际PrizePool WETH转账有3,805,235,801 wei差异，原因未确证，因此下文block-end mark保留为估值对照，实际成本以receipt Transfer为准，不视为已实现净利。另两公共端点有限续跑复测仍为日志429/健康503，当前无法继续覆盖。

## 冻结窗口与实际请求

Base cutoff 为 block `52344937`，hash `0xc8bc5220ca9fa49be2e367dbdee3cb621aefe9d8e631873bb4da53c5ee2d91aa`。高度由 `base_public` 的 `eth_blockNumber` request `ea42c8e8195442a79925fa59119bfe82` 取得；hash 由 `alchemy_base` 兜底 `eth_getBlockByNumber` request `aa57d88b1ac84972b31169fe8aa2bfbb` 取得，ledger 明记 `reason=all_public_failed`。Tenderly head `52345018` request `8a58a944938e4d278e7200283f84ba71`，高于 cutoff。截止块时间戳经 pool request `841ef6c987c64880b0d97ae903350ee3` 复核为 `1791479221`（2026-10-08 17:07:01 UTC）。30天秒数折算 `1,296,000` blocks（按2秒/block近似），估计首块边界 `51048938`；实际按时间戳二分得到的精确起始块尚未核验。

正式请求均由合并后的 T005 `RpcPool.from_env` 发出，实际 request/attempt 事件唯一台账为 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl`。本轮证据如下：

| 请求 | 地址/范围 | 结果 |
|---|---|---|
| `0fddad985675427a9405b13eaa21d297` | pair `0xeba6aa26ea2c51874a467cc310181617b3a4a266`，v2 地址页首游标 | `URLError_SSLEOFError`；attempt `b45ab75de73a4b38a44dde41702d9cf3` |
| `67aefe5d311e434b98ad93d240bed457` | 同 pair，`module=logs&action=getLogs`，`52343938–52344937` | `URLError_SSLEOFError`；attempt `0bd6b4d5e6874272943cd7a8ff2a5185` |
| `f0a5390fd63d4be886b7668a0174743d` | PublicNode，91个pair地址 OR-filter，`52343938–52344937` | HTTP 403；attempt `6316e6d9cfbc4daeb0f57c9fdc9c8421` |
| `61331138ba2c4d8db16610616926040f` | Tenderly，单 pair `0xeba6…a266`，`52343938–52344937` | 成功，0条；attempt `e322ae48ff404a619414519141ca4492` |

单 pair × 1,000 blocks 的成功空结果已落盘：`/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/cutoff-52344937/coverage.json`、`raw_pages.jsonl`。另有新增失败请求记录 `additional_attempts.jsonl`。该局部窗口已完整回答“此pair在这1,000块内没有匹配事件”，不能推广到其他pair或历史总体。目录当前仅约 7 KB，远低于 5 GB任务上限。

## 当前factory近cutoff十窗口样本

在同一冻结cutoff下，使用91个当前pair地址 OR-filter 与 SwappedExactAmountOut topic，Tenderly顺序请求10个不重叠、每个1,000块的窗口 `[52334938,52344937]`。10/10请求成功，共返回11条日志、11个不同txHash、11个不同pair；空窗口和各页request/attempt ID、摘要与raw页保存在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/recent30d-checkpoint-10w/`。断点 `next_block_exclusive=52334937`，无需重取已完成范围。此为91个已知当前pair在近端10,000块的样本，不能外推全历史或旧factory。

对11笔交易中3笔抽样请求receipt，均 `status=1`。3笔中2笔 `tx.from=0xe9ae255753d563ff9090fa3ad4a71be09f807b57`、called contract `0xffbb7b7a097e4e22fd065bb368d495394d9b9634`；第3笔为另一from和called contract。故receipt子样本 `n=3` 的tx.from与called contract样本top-1份额各为2/3；未查询其余8笔meta，不能外推总体。3笔可见的 L2 execution + L1 fee 小计分别为 `6,669,716,406,419`、`5,257,270,730,075`、`10,053,191,055,035` wei；receipt未提供operatorFee，故完整gas费用及net仍null。receipt raw与ID见外置 `receipt-sample.json`。

随后主checkpoint续扫331个连续1,000块窗口 `[52003938,52334937]`，全部成功；与前述独立十窗相邻且不重叠。两段合计覆盖 `[52003938,52344937]` 共341,000 blocks、411 logs、373 distinct tx、38个pair；24笔tx含多条目标pair日志，共62条日志属于这些多事件tx。每窗raw、区间、request/attempt ID和SHA保存在 `recent30d-progress/` 与 `recent30d-checkpoint-10w/`。最后成功窗口为 `[52003938,52004937]`，状态 `next_upper_inclusive=52003937`；待续窗口 `[52002938,52003937]` 未计入成功覆盖。

待续窗口 `[52002938,52003937]` 的Tenderly `eth_chainId` health check因 `URLError` 失败，request IDs `5e027a2418294b909abde6b57b447f18`、`392bd32c4689405096a52e041a2b72a8`、`07327fa788ab4b60859f893a07fc2e60`、`8cb1be14ebc044668b88186f8c710741`、`5de7d4c1f3244f51a26a803b57ae08c1`。最后一次在≥60秒退避后以 `retries=0` 单次恢复，仍在health check阶段失败，没有发出该窗口日志请求；本轮停止请求。该传输错误不能说明窗口为空或公共RPC整体不支持。

跨度能力probe：91地址OR的1,000块known-swap窗口 `[51666408,51667407]` 成功返回6条日志/2笔tx（request `fbeccc376c4c4416b24651da584afe14`）；其中known tx有5个pair事件，另有 block `51667404` 一笔1-pair交易。10,000块probe 返回 JSON-RPC `-32602`（request `e4e68c035273418d8da44d62324d0ddd`），2,000块probe同样 `-32602`；二者均无成功raw。故当前仅将1,000块记为91-address filter的实测有效跨度，不把较大跨度失败解释为整体不可采。

## 已知历史成交与竞争者画像（有限窗口事件级佐证）

T-003c 对 pair `0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9` 的 1,000-block 窗口 `[51666424,51667423]` 保存了1条日志；其中十块子窗 `[51666919,51666928]` 包含 block `51666924` 的已知swap。T-003c 的 Tenderly 原始页位于 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003c/raw-pages/pair_swap_1000/base_tenderly.json`，窗口审计位于 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003c/comparison/live_source_audit.json`。Blockscout TLS EOF、PublicNode 403；该窗口没有第二个成功来源。

旧 T-003 Alchemy 样本 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003/base_pair_swap_sample.json` 中只有 `raw_log`，缺原始响应 envelope、分页/cutoff 元数据和 request ID。T003c 按规范化 `(blockHash, transactionHash, logIndex, address, topics, data)` 字段核对后，两份已取得的 scope 样本各有1条且事件字段相等（canonical event hash `33b98b12…59869b58`）。这只是事件级相等佐证，不是两个完整来源窗口对账完成；其余窗口仍分别列示，不合并计数。

已知交易 `0x401754b59462903c1b2927f10612219a8ff0bbc6e60b2c4032687b63aa5aca2a` 的首轮样本记录 `tx.from=0xe9ae255753d563ff9090fa3ad4a71be09f807b57`、被调用合约 `0x7452b6d152d768e9850fb2799fcf388d23b6ee42`，同一交易包含5个当前factory pair swap事件。原始日志及费用分项在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003/base_pair_swap_sample.json` 与 `base_pair_swap_fee_breakdown.json`；五个pair原始amount如下，所有值均按事件原始单位：

| pair | tokenIn → tokenOut（已证部分） | amountOut | amountInMax | amountIn |
|---|---|---:|---:|---:|
| `0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9` | WETH → `0x5e568e9601b049eda5f3e538ff685e5f30284e38`（6 decimals；asset USDC） | 6,713 | 8,794,866,605 | 8,794,849,885 |
| `0xbbc7d59a92f5641a0b758ef5e98edddf9b41dde3` | WETH → `0xaf2b22b7155da01230d72289dcecb7c41a5a4bd8`（6 decimals；asset USDC） | 9,085 | 100 | 100 |
| `0xfd119d968acbb7e3aba06a9d91d8fbfab4d04287` | WETH → `0xada66220fe59c7374ea6a93bd211829d5d0af75d`（6 decimals；asset USDC） | 56,897 | 14,196,237,394,480 | 14,192,434,491,347 |
| `0xc6d58dbff6b5d2fac5af9d7991db5a689c488719` | WETH → `0x8369591d772d918662907e41a1da93794088f0bb`（6 decimals；asset USDC） | 8,155 | 1,302 | 1,302 |
| `0x1f1ce1cf09862aa4d43650fc4638c54ba810794c` | WETH → `0x52deb14f6f47659ab66ff72deac0d151c75cf1a8`（6 decimals；asset USDC） | 6,887 | 20,468,348,125 | 20,466,032,177 |

同块查询确认五个tokenOut均为6-decimal ERC-4626 vault，`asset()`均是Base USDC，`convertToAssets(amountOut)`逐项返回与raw amount相同的USDC数量；五个pair的tokenIn均为WETH。因而五腿日志流合计输入 `14,221,695,374,811 wei WETH`，输出 `87,737 raw USDC=0.087737 USDC`。fee-500 Uniswap v3 WETH/USDC pool `0xd0b53d9277642d899df5c87a3966a349a798f224` 在block-end的`slot0` midprice约 `2759.34333 USDC/WETH`；据此输入mark约 `0.03924254027 USDC`、gross block-end mark约 `0.04849445973 USDC`。这不是tx内可执行报价。token结构与转换证据/request IDs见外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/knownswap-fivepair-token-mapping-followup.json`、`knownswap-token-metadata.json`、`knownswap-convert-to-assets.json` 与T-005报价artifact。

T003c已取得该交易完整123-log receipt，原始文件 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003c/receipt_401754b59462903c1b2927f10612219a8ff0bbc6e60b2c4032687b63aa5aca2a.json`（base_public request `0fc39198603a4e8485aa7c2a0f96171e`），离线解码在同目录 `receipt_401754b59462903c1b2927f10612219a8ff0bbc6e60b2c4032687b63aa5aca2a_decoded_cashflow.json`。五个ERC-4626 Withdraw事件分别向pair合约发送6,713/9,085/56,897/8,155/6,887 raw USDC，合计87,737 raw；receipt显示同一交易把87,737 USDC实际送入Uniswap V3池 `0xb4cb800910b228ed3d0834cf79d697127bbb00e5`，Swap事件证明收到31,793,185,999,432 wei WETH。这是已执行的兑换量，不是block-end mark。

Morpho Blue向执行合约借入14,225,500,610,612 wei WETH并收到同额归还。含DEX输出的WETH入账总额46,018,686,610,044 wei，WETH转出28,451,001,221,224 wei，另有17,567,685,388,820 wei经WETH Withdrawal解包为native ETH，token账面严格平衡。receipt不显示解包ETH最终接收方；本任务不取trace，因此最终受益地址和整笔实际净利润仍unknown。该block operatorFeeScalar和operatorFeeConstant均实测为0；交易级总gas为17,515,352,410,930 wei（L2 execution 17,510,844,000,000 + L1 fee 4,508,410,930）。五腿block-end净值mark约+0.00016358888 USDC仅作参照，不计为已实现净利。费用参数见 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003c/operator_fee_params_block_51666924.json`。协议来源：[OP Isthmus L1Block](https://github.com/ethereum-optimism/specs/blob/main/specs/protocol/isthmus/predeploys.md)、[Base derivation spec](https://docs.base.org/base-chain/specs/protocol/consensus/derivation)。

竞争者画像按scope分开：known-swap单笔tx样本 `n=1`，批量多pair `1/1`（5个pair事件），样本内tx.from/called contract top-1/3/5为100%，不外推总体；近cutoff 341,000块样本411条logs/373 distinct tx，receipt meta抽样首10窗3笔，2/3来自同一tx.from和called contract。known swap现有完整receipt并证明实际DEX兑换量，但最终ETH受益归属不明，整笔已实现净利样本分母仍为0，median/P90不能计算；block-end mark不视为已实现收益。盈利到成交间隔没有状态性证据，距上次auction的3,156,190秒不等于可盈利持续时间。

## Factory历史与覆盖边界

当前官方Base部署页列factory `0x8557a9a33b573dc4403708c5a8746a52648374ea`；当前factory已有91-pair清单，code首次区块首轮记录为 `14506825`。官方部署材料没有排除旧版 Tpda factory；Blockscout创建记录请求尚未成功，故旧factory仍unknown。全factory PairCreated 与91个pair的部署到cutoff连续扫描未完成。T003c known-swap 对账尝试的 Blockscout request `1b34…` TLS EOF、PublicNode requests `d806…`/`a5a…` 403；成功的 Tenderly 请求 `ab1d…` 保存上述原始页，不能代表全窗口的多源完成对账。

公共 `eth_getLogs` 在有界窗口有成功样本：Tenderly 的91地址OR+topic 1,000块窗口连续210次成功，共260 logs/228 tx；T003c另一个pair的known-swap单pair窗口1,000块返回1条。T003b Blockscout两次TLS EOF、PublicNode 91-address请求403；T003c目标窗口Blockscout TLS EOF、PublicNode 403。Tenderly 2,000与10,000块probe均返回JSON-RPC `-32602`，另有T005的10,000块probe同为`-32602`（request `f432d059693848859a5417f6bc488d3d`）；错误原因未明，不能据此认定跨度上限或历史整体不可采。仅从factory首码区块到cutoff约37.8m blocks；按1000块步长，仅factory日志过滤就约37,837个窗口请求，尚未计入pair swap filters、分页、重试和来源对账；这是规模估算，不是永久任务上限。当前按实测有效的1,000块/次从cutoff向30天估计边界推进；3,000次为初始pilot checkpoint，不是不可继续的硬上限。

## 六问当前回答

1. 为什么有利润：总体证据不足。已有交易证明有人执行了多pair批量清算；未证明扣完整gas、兑换和USD定价后盈利。
2. 何时能看到：链上日志只有成交后的证据；无mempool/订单流/可盈利连续状态证据。
3. 哪个位置还能成交：同一tx的5个pair表明存在批处理执行，但样本过少且无交易前可见性证据。
4. 需要多少资金：首轮该样本使用receiver/callback路径；不能外推所有pair都可零本金闭合。
5. 失败损失：失败交易与完整交易成本样本不足，unknown。
6. 为什么比现有执行者更适合：暂无因果/延迟位置优势证据；当前仅观察到至少一笔多pair调用。

The Graph仅可作辅助计数；如确需API key，用户自行申请免费key。本轮没有注册账号或付费服务。当前续扫state为 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/recent30d-progress/state.json`，`next_upper_inclusive=52003937`，从该高度继续向估计首块 `51048938` 反向；最后成功窗口 `[52003938,52004937]`，待续窗口 `[52002938,52003937]`。每页raw、query边界、request/attempt ID与sha256均落盘。30天首块仍按2秒/block估算，精确边界未通过时间戳二分验证；公共RPC恢复后从待续窗口继续。不同来源日志分别计数，禁止取并集冒充全量。


## R-010 Base历史跨度probe与TPDA结论（2026-10-08/09）

在冻结cutoff `52344937`（hash `0xc8bc5220ca9fa49be2e367dbdee3cb621aefe9d8e631873bb4da53c5ee2d91aa`）下，经RpcPool做4个有界10,000块能力尝试。`base_public` 的91地址OR+Swap topic窗口 `[51993938,52003937]` 返回HTTP429（request `7e68c476c33942db914e56801e28bcef` / attempt `83e2ce10caf2460b9df57d7c693e7b65`）；`base_developer_access` 的同过滤器在 `eth_blockNumber` health 503（`ef00fce00bca4fd8a9f0722801629c68` / `221af03dfa34420fbf3d71eba817aca0`），没有发送日志调用。为隔离span与地址列表规模，`base_publicnode` 对已知pair `0xf5ff…48d9` + canonical Swap topic、含known event的 `[51656925,51666924]` 返回403（`8d641609478a4830a30edc56af4e1f4d` / `4604e8cb711a4445a5570c1d6e29e624`）；`base_tenderly` 在health `eth_chainId` URLError（`33c8045b4f0a4c1c9fac9ff354976082` / `f6dd688cf79e4a1488deecfb390201f9`），未发送日志调用。收到403/429后未重试、未换身份；未用Alchemy。没有一个10k `eth_getLogs` 请求成功，因此不推断span上限，100k层未尝试；失败没有改写任何endpoint能力manifest。原响应错误meta与逐项request IDs汇总在外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/base-public-span-r010/probe_index.json`，每个probe原始meta也在同目录；统一events ledger为 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`。

截至本checkpoint，真实完整连续覆盖仍为 `[52003938,52344937]` 共341,000 blocks、411 logs/373 tx；待续断点 `next_upper_inclusive=52003937`。这不是Base全历史，亦未覆盖factory创建日志/旧版本。当前公开证据仍是24/373 tx（6.43%）涉及多个pair地址、62/411 logs属于这些多pair tx；仅有选择性receipt样本，不能据此声称总体执行者top1/3/5或总体饱和。

离线将两组Base成功窗口341页合并后按 (blockHash,transactionHash,int(logIndex)) 去重，411条事件分布在38个pair上、无重复键，全部带 blockTimestamp。其中20个pair有至少两次样本内成功事件，373/411条（90.75%）可从同pair前一条样本内成功事件恢复成交前 (lastAuctionAt,lastAuctionPrice)；每pair第一条更早state仍未知。按事件数最高选20个pair读取官方pair ABI immutable getter targetAuctionPeriod()（selector 0x653180b2），全部经 base_publicnode latest eth_call 成功，正uint64均有效，period为21600秒13个、43200秒2个、86400秒5个；被查询pair覆盖393/411条事件（95.62%）。全程20个getter请求，统一台账另外记录2个chainId和1个blockNumber health begin，无失败、无Alchemy。逐pair返回、request/attempt IDs及raw结果见外置 /Volumes/My Passport/Local-Migrations/base-research-data/T-003b/tpda_period_getters_r010.json。这些pair来自当前factory已枚举allPairs清单；按官方Pair合约公开ABI读取latest immutable period，历史应用以pair地址对应的当前factory部署实例没有代理/替换为前提。

用上述20个T、完整样本事件中的block timestamp和每pair前一条成功事件的 (A,L=previous amountIn)，按官方整数公式逐条预测当前事件 amountIn：373/373匹配，0 mismatch、0 decode error；每pair首条共38条因样本前驱未知不参与复算。零重复键和逐笔结果索引见外置 /Volumes/My Passport/Local-Migrations/base-research-data/T-003b/tpda_curve_reconstruction_r010.json，结果摘要SHA256 33e4e467190689eebb05c19736a2df317a58f32515dea0ba6e2adc0135b25cba。此结果验证价格曲线状态复原，不是利润或成交前可执行性。仍有18个单事件pair未读period，但这些pair没有样本内第二笔状态转移可复算。Factory唯一已有的Base PairCreated原文属于pair 0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9，其period=21600、initial price=3761789010211696、创建block=18474762，且不在341k范围；对上述multi-event pair的完整历史初态并未取得。

离线搜查命名的Base T-003/T-003b metadata未找到这38个pair任何一组tokenIn/tokenOut映射（0/38）；因此不能断言所有pair均为异币，也没有被证据确认的同币pair可算条件BE。本轮不取token/pool报价。\n\n所以Base曲线状态在样本内已可复原到上述373笔，但TPDA曲线的输入价不等于跨token净利润。

在已读tokenIn/tokenOut的20个高频multi-event pair中，唯一直接同币pair为 `0xf472bbd523fd0ee07f1350748be2a2cdec3e4f0f`，tokenIn=tokenOut=Base WETH，样本31事件/31 tx，范围block `52011773–52335760`；period=21600秒，30笔有样本前驱状态。逐笔 `amountOut−amountIn` 毛差30/30为正，WETH毛差中位数 `4,765,489,330,505 wei`、P90 `5,874,865,127,835 wei`（nearest-rank），min `1,493,436,725,555`、max `6,230,920,794,578`。按固定lot `B=amountOut` 精确整数公式反推，实际成交相对gross break-even秒差中位数41秒、P90 51秒，范围13–54秒；该差只有block timestamp秒精度，不换算区块数。30/30输入额与TPDA公式相符。逐笔计算/raw与IDs见外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/same_asset_weth_curve_r010.json`。

费用抽样在该pair 30笔eligible event中按时间分层取10笔，每笔调用receipt与transaction两种只读方法。固定base_publicnode下transaction metadata 10/10成功且block/timestamp与原Swap事件相符；这10笔receipt 0/10成功、10次HTTP403。独立按授权对其中最近一笔 `tx.value=0` 的交易使用 `base_public` 单独请求receipt成功（不是上述10笔receipt样本的成功项）：tx `0x45b4c65066722b0ff550cc4764aa205f072ce2116479fa619f77c1e656171b6e`，block 52324970，status=1，request `dad6f55ed4204890bf7d54bf985a0ccd` / attempt `82dd34f24be941de9d8633a51aad2b28`。pair事件amountOut为2,474,375,242,226,861 wei WETH、amountIn为2,468,713,048,772,419 wei，差额5,662,193,454,442 wei；receipt的三笔WETH Transfer显示该差额从callback receiver直接转给 `tx.from=0x97ce…5c1b`，amountOut从合约 `0x9c7f…a7e`进入callback receiver，再由receiver支付amountIn至 `0x45b2…32cb`，转账守恒。此为一笔观察到的执行者WETH surplus现金流，不归因source收益，也不代表总体利润。

该笔gasUsed=207,729、effectiveGasPrice=6,000,000 wei，L2费1,246,374,000,000 wei ETH，receipt l1Fee=1,840,905,151 wei ETH，已知费用小计1,248,214,905,151 wei；operator fee及总费用仍unknown。若仅按1 ETH=1 WETH单位比较，surplus减已知费用为4,413,978,549,291 wei WETH等值（未扣未知operator fee），不是USD净利。receipt未见WETH Withdrawal，未取trace，native ETH最终接收方、source/其他参与者完整收益仍unknown。raw及离线解码见外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/same_asset_latest_receipt_r010.json` 与 `same_asset_latest_receipt_decoded_r010.json`；统一ledger关联如上。

成功的eth_getTransactionByHash显示原时间分层十笔tx.from样本中 `0xe9ae…0f807b57` 为6/10、`0x97ce…5c1b` 为4/10；tx.to各为执行合约 `0xffbb…d9b9634` 6/10与 `0x5a4e…a7c8c9a9` 4/10，tx.value均为0。仅是n=10样本，不外推31笔总体或竞争者份额。逐笔tx/10次receipt失败request IDs/attempt IDs/ledger关联与错误阶段记录在外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/same_asset_fee_sample_summary_r010.json`，原始RPC响应记录 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/same_asset_fee_sample_r010.jsonl`。

上述是协议同币毛差和固定lot数学阈值，不是总体费用后净利润，也不证明阈值时source仍有同一可用余额、amountOut可获得、交易可以执行或利润可被及时观察。十笔分层样本的receipt全403；另有一笔独立公共receipt仅能证明指定tx的执行现金流与已知费用分项，operator fee、source余额及总体net仍unknown。不将秒差换算为blocks。首次三笔receipt请求均返回403后，采集循环因紧接的交易对象读取成功而重置连续失败计数，误继续发送了剩余receipt请求；这超出原定“先核3笔再决定是否扩样”的阶段门。该十笔样本共10 receipt与10 transaction调用、3次health begin，无Alchemy；之后仅另取上述单笔receipt，无重复txbyhash及无其他费用请求。缺乏事件对应的token同块价格/完整成本与奖励币种换算，仍不能给净利median/P90或保本秒差。固定lot反推阈值还假设更早时刻amountOut lot仍可用、价值不变，不能单凭公式证明当时可成交。
