[ESCALATE] R-018：市场分层与当前仓位快照已交；未找到联合条件齐备的已证实机会，精确清算偿还额子项二次验收失败。
78个历史市场中52个清算者地址≤2、其中26个近期活跃；多数仅1–3次事件，不足以认定低竞争。
当前API源内183个不健康仓位/37市场；与历史表重叠10市场，近期低地址数交集仅USDS与sAMM且均为极小仓位。
PT/RLP存在待核变现线索，净额和日均可得净利未知；不把数据/实现缺口写成全Morpho证伪，也不进入影子。
清算cap两次交付未符合官方整数计算，相关奖励全部撤回；不升级模型、不再派修该子项，交一级裁决。

## T008 市场分层

复用R016官方90天3224个唯一清算事件、17页、78市场；事件/交易、API清算者执行地址与最终受益人分开。47市场近30天有事件，52市场历史清算者地址≤2，其中26近期活跃。该近期窗按最后事件时间向前30天，不将稀疏频次视为竞争者普查。

| 近期低地址数市场 | 90天/30天事件 | 清算者地址 | 已有延迟样本 |
|---|---:|---:|---:|
| WMTX/USDC | 4/3 | 2 | 0 |
| WETH/WETH | 3/3 | 2 | 0 |
| mwUSDC/USDA | 2/2 | 1 | 0 |
| sAMM-USDC/cUSDO / USDC | 2/2 | 1 | 0 |
| cbHYPE/USDC | 2/2 | 2 | 0 |

完整每市场资产地址/符号、LLTV、oracle可得字段、90/30天频次、独立地址/top份额及延迟n见[T008报告](REPORT-T008.md)及外置`T-008/R018/offline/market_matrix.json`。PT/LP/vault/rebasing等标签只在官方或链上证据支持时确认，名称线索与即时解包能力分开。

R017最终30笔延迟/53个完整快照中，仅一笔为N−7健康→N−6不健康，局部观察区间6–7块，所在市场`0x3b3769…eabb5`有57/10事件、15清算者地址，并非低地址市场；当前快照该市场无不健康仓位。该个例不证明市场普遍延迟≥3块、首次跨线或期间连续不健康。

## T009 当前不健康仓位

官方GraphQL筛选`chainId_in:[8453], healthFactor_lte:1`，最终183行全部严格HF<1；两页100+83，pageInfo countTotal一致、skip/count与行数匹配、ID无重复，37市场。采集时段2026-10-09T02:09:30–02:09:35Z；动态分页不是同块原子全集，不能排除分页间变化漏项。全部position/market `listed=false`，仍在查询范围内，不将unlisted默认排除。

183行raw抵押/借款均非零，但美元抵押缺49、借款缺13，非零raw不代表可盈利规模。市场级badDebt有10个非零，不能归给任一账户，也不能把总债务当清算必须偿还本金。仓位已不健康多久均unknown，没有连续观测或历史首次跨线证据。

链上4个完整核对固定块52361315（02:12:57Z），header与head一致、market.lastUpdate不晚于header；PT/RLP/sAMM/AFAKE仍不健康。API market state块52361077–52361106，比该核对块落后209–238块/418–476秒；position state时间也不是position块号。USR参数调用在本地选路失败，没有provider请求，不重复取数。

| 当前与历史交集线索 | 当前不健康仓位 | 90天/30天事件 | 可判定范围 |
|---|---:|---:|---|
| PT-USR/USDC | 20 | 2/0 | 低地址数、当前不健康；已到期接口线索，完整变现与净额未知 |
| RLP/USDC | 8 | 1/0 | 低地址数、当前不健康；Base同链即时兑现未知 |
| USR/USDC | 79 | 3/0 | API不健康；选定仓位链参数未完成，不报精确收益 |
| sAMM/USDC | 1 | 2/2 | 仅2262838 raw份额，极小；错误token报价全部作废 |
| USDS/USDC | 1 | 1/1 | 抵押API估值约$0.000000114，未追加链核 |
| AFAKE/WETH | 4 | 267/267 | 较多清算者、资产价值/兑现未知，不因健康差自动判坏账 |

## 有限兑现核实与错误排除

sAMM链上市场参数抵押地址`0x5fede9d65714907381a76aa9bf949219dd1c5023`，初稿误用`0x940181…`产生3条报价；全部排除、保留旧raw且未重采。报价脚本新增市场参数/API/token绑定校验，二级实际读单例参数raw确认错配。

PT正确接口核实expiry=1758758400、isExpired=true，YT及SY地址已读取。PY index和post-expiry index均1e18，SY唯一输出USR；按当前8234358484719378740 raw PT数量的SY `previewRedeem(USR)`返回同量USR raw，USDC preview失败。官方到期机制支持PT经YT兑换SY、再由SY兑换支持资产，但本批未核实SY实际USR余额、USR→USDC滑点及完整费用，不能称原子路径已闭合或利润>gas。[Pendle官方机制](https://docs.pendle.finance/pendle-v2-dev/Contracts/YieldTokenization)、[SY接口](https://github.com/pendle-finance/pendle-core-v2-public/blob/main/contracts/interfaces/IStandardizedYield.sol)。

PT的`maturity()`和RLP的`asset()`盲selector失败不证明无赎回能力。PT三档无直接V3池，RLP有直接池但Quoter失败，也不能推出所有DEX或专用路径不可达。RLP官方来源的可访问性与Base同链部署未获充分复核，不能将Ethereum请求式说明或跨链方案当Base零本金原子兑付。

## 升级事项：精确清算偿还額计算未通过

T009首提交`e611edb5`用简化floor(collateralValue/LIF)遗漏shares/取整；修订`3d7743f8`仍将官方分支方向写反，并用min shares掩盖可能无效的输入。二级复跑2tests虽通过0.005秒，测试镜像错误，不能作为该算法正确性证据。

官方seizedAssets输入为mulDivUp→wDivUp→toSharesUp→toAssetsUp；repaidShares输入的seized计算为toAssetsDown→wMulDown→mulDivDown。所有初稿/修订所谓精确cap、oracle reward数字撤回，外置摘要保留并标为被拒草案。主线函数说明及报告已经标REJECTED，算法尚未修复，不得用于净额推算。[Morpho官方清算实现](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol)。

按本线协议同一子项两次正式交付失败，停止再派修复、模型升级，等待一级裁决。183原始仓位覆盖与4项健康核对独立保留。既无已验证清算偿还额，也无完整即时兑现和费用证据，不能给日均可得净利；事件次数/毛奖励代理不能代替收益预测。

## 验收、资源与交付

执行器均luna-medium，独立工作树`wt-base-T008`、`wt-base-T009`。市场矩阵与仓位交集经两线离线交叉核对；二级复跑T008两项分层/延迟边界测试通过，T009测试通过但清算公式正确性拒绝。只验收已保存raw和实际命令，拒绝错误输入/未复核公式。

T009共14官方POST：13success、1HTTP400；13成功中12份原始body存档，临时同名响应被覆盖1份、error body缺失，报告已记录。最终两页body完整。RPC25唯一begin/25success（22eth_call、2head、1header），USR本地guard无begin；raw613571字节，meta77391字节。预算200POST/300RPCbegin/150MB未触及，没有复观/持续轮询。

T008三阶段quotes/adapters/Pendle的共享begin窗口保守上界为40/33/56，合计129（包括同期并发，不是成本独占）；raw4786字节，meta31次外层call记录23success/8error。初报40只是quotes窗。Pendle阶段12次外层RPC（10成功、2revert）超过该阶段10次限制2次，已停止并记偏差，总任务400begin预算未达。阶段窗可能含并发重复，不能与T009的25次简单相加当精确总额。账目`T-008/R018/rpc_accounting.json` SHA-256：`a359eceb8c845de1ceb4ecb3302db9a1988d85d2e10bb9a2e87e4863be77ee9b`。

RLP引用的两个官方链接在二级web复验返回404；三级没有可提供的本地源码/hash，已在修订`32f8ab4f`撤回requestBurn/service-role/白名单/队列断言。仅保留“Base赎回路径未证实”，不作已证据不可达判断。T008输入错误及来源未复核均写入验收记录，没有用失效报价或不可验来源闭合净利。

最终统一台账冻结以全R018窗口为准：首begin 02:08:04.338216Z、最后begin 02:28:04.593107Z、最后completion 02:28:05.535036Z；175唯一request IDs，126success/49error/0pending。RPC161（113/48）、GraphQL14（13/1）；服务商success/error为public53/8、publicnode28/8、developer14/12、tenderly6/12、Alchemy12/8、Morpho13/1。错误为HTTP400 1、HTTP503 10、URLError 10、RPCcode3 28。此全窗口覆盖各阶段间隙/health与并发；129阶段窗之和并非全R018总量，也不能与T00925简单相加替代161。全RPC161均低于两线各自预算，T008阶段12>10的偏差仍保留。冻结`T-009/R018/meta/r018_ledger_freeze.json` SHA-256：`a5b901bc864636d5aa7c1fb213c7b7d2cc103888b8d0a5c0fa896efa4430ac6c`，3349字节，纯离线统计无新调用。

数据根目录`/Volumes/My Passport/Local-Migrations/base-research-data/`。关键hash：历史覆盖`58e9960bba61433c9cf83bd3dabdec7580e6b56349a00f8763b1d08b9a78a1db`；T008矩阵`21194891dcf8d323ded6db2b714bcdc3727a98d718c058d1bbecb56d87fedc75`；T009最终两页`859a9e368e4928e3058141e9890b5c5c865268758dc8403f4dac1966b3cefc07`、`4957de16a219621733da9ba069b4386097bd0614ea6eaa90dc89c65a8fc08655`。完整request IDs/raw/meta/hash、命令输出见[REPORT-T008.md](REPORT-T008.md)及[REPORT-T009.md](REPORT-T009.md)。

主线已合并T008提交`c34574d2`及修订`32f8ab4f`（主线`52e3b1a4`），T009提交`3d7743f8`的快照代码/报告已合并，但cap明确拒绝并由二级标REJECTED。实际ps匹配T008/T009采集进程为空。当前不进入影子，未新增付费、资金、节点或跨链动作。下一步是否仅补PT的backing/USR退出路径或改研究对象，由一级裁决；本轮不自动扩大范围或改模型，提前交08Z首版并等待INBOX。
