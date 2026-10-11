# N-003 六链初版总表（N012完成；交一级裁决）

取消100美元/天自动关闭。N008普通正向收入全部作废；N009金额只作研究参考，不代表我方可达净利。以下“未验收/候选包络”不作为已证循环上界。历史原表见 ops/t2/nevm/N010/N003_BEFORE_N010_CN.md。

| 链 | N009参考USD/天 | 我方可达净利USD/天 | 必需执行设施USD/月 | 免费数据 / 抢到收益 | 同期净覆盖比 | 90天DEX量代理峰值/中位、p90/中位 | 三档分类 | 当前状态 |
|---|---|---|---|---|---|---|---|---|
| SOL | 已检出285子集61,357.26；总体UNKNOWN | UNKNOWN | API订阅0或49；总执行费UNKNOWN | 低频观察条件可行 / 可达UNKNOWN | UNKNOWN；49订阅保本1.6333/day | 1.9058 / 1.5366（量代理） | 低成本待命（一级N014初判，用户终裁） | 最后N014 agy high30min画像；不做执行投入 |
| XRPL | 检测器0.00；总体上界未证 | UNKNOWN | API订阅0或49；总执行费UNKNOWN | 低频观察条件可行 / 可达UNKNOWN | UNKNOWN；49订阅保本1.6333/day | 8.7394 / 2.5276（量代理） | 低成本待命（一级N013暂定） | 今晚停止模型投入；仅保留每日量代理观察入口 |
| SEI | 签名者0.6220；总体上界未证 | UNKNOWN | API订阅0或49；总执行费UNKNOWN | 低频观察条件可行 / 可达UNKNOWN | UNKNOWN；49订阅保本1.6333/day | 2.9691 / 1.7480（量代理） | 低成本待命（一级N013暂定） | 今晚停止模型投入；仅保留每日量代理观察入口 |
| XLM | 候选包络8.227469；已证3笔子集0.032826 | UNKNOWN | API订阅0或49；总执行费UNKNOWN | 低频观察条件可行 / 可达UNKNOWN | UNKNOWN；49订阅保本1.6333/day | 6.9693 / 3.5025（量代理） | 低成本待命（一级N013暂定） | 今晚停止模型投入；仅保留每日量代理观察入口 |
| SUI | 直接已证集合0；2借贷未知；总体UNKNOWN | UNKNOWN | API订阅0或49；总执行费UNKNOWN | 低频观察条件可行 / 可达UNKNOWN | UNKNOWN；49订阅保本1.6333/day | 4.1168 / 2.2107（量代理） | 低成本待命（一级N013暂定） | 今晚停止模型投入；仅保留每日量代理观察入口 |
| STRK | UNKNOWN；旧518.46仅未证基线 | UNKNOWN | API订阅0或49；总执行费UNKNOWN | 低频观察条件可行 / 可达UNKNOWN | UNKNOWN；49订阅保本1.6333/day | 9.0114 / 2.7468（量代理） | 低成本待命（一级N013暂定） | 今晚停止模型投入；仅保留每日量代理观察入口 |

最终分类仅推进、低成本待命、放弃；证据待齐是处理状态。不能以在位者利润、免费读RPC或高候选上界直接判推进；不能以低绝对金额直接放弃。六链保留研究；N012的STRK一级暂收分类及N011桌面条件初判见本表，不把缺证可达收益当推进依据。

覆盖比按可达日净利×30/月执行设施费；本次执行成本为UNKNOWN，不能拿数据API边际费0作分母，也不能声称无穷大。若以后证实总执行成本0，再标明数学退化。N011允许以DefiLlama近90完整UTC日DEX成交量估爆发期权，报告峰值/中位及p90/中位；这是成交量代理，不是实测套利收益倍率。

## 本轮限定验收

- SOL三样本原始SHA/签名者/净变动复跑exit0；600/327330 slots、710063交易，唯一v1请求数据集，legacy475996/v0 114541/v1 119526。执行器聚合未有逐笔A出入证明，且67212.92未加回tips，不接受“推进”。
- XRPL三排除例金额复跑exit0；1200 PSU金额和0已对账。零仅是检测器输出：DeletedOffer/AMM成交证明、正A小于dust的过滤及A真实支出/收回仍有限制；不再追加复审，不据此判关或自动待命。
- SEI三样本脚本exit0，但其一排除仅打印，不能提升为完整认证。0.839637只为旧48候选联合子集；执行器summary全候选联合4739.392882为另一范围、合约归属未证。signer缓存正额0.155502635757/6h折算0.622039。psuledger仅27条，不能声称47476零PSU完整账本；原始stock采集窗口不等于完整循环归因，native trace未知。
- XLM三笔实际effects重建exit0：gross692/619/1062 stroops，实际多次成交；3成功+同账户3失败后的已知子集净1173stroops。57包络中54缺effects，42赞助/15签名者，不能把8.227469称已证循环净利。24 PSU权重金额已对账；3已证gross子集日化0.032826不是总体上界。
- SUI三样本脚本exit0只验证有限字段；调用识别按名字含swap，把还款辅助调用计入；2500/377772 checkpoint，候选聚合8399.22未验收。
- STRK三原始receipt样本SHA/Transfer/费用/已知Ekubo事件复跑exit0；600/47011块，缺89receipt+4布局，51候选518.46未验收，收款总额与净额/闪借闭环仍待修。

SOL/SUI/STRK各一次agy flash-high修订已于20:35:44Z截止，三个runner均rc124；未重启。STRK部分原始金额证据接受，flash上界UNKNOWN；SOL聚合未验收，SUI完整交付缺失。XRPL不再独立复审；SEI/XLM仅限定登记，完整性缺口交一级裁决，不额外开模型精修。

证据：ops/t2/nevm/N009/T2-SOURCE-REGISTER.json、T2-REFERENCE-RECONCILE.log、六链T2样本日志；N010/T2_ACCEPTED_RESULT.json、T2-PROBE-VERIFY.log。全线只读。

## N011 接续（20:27Z）

一个agy flash-medium六链公开资料任务已启动，30min有限runner。收集DefiLlama90天日DEX量、免费RPC/WS限额与付费起步报价，按明确工作负载估免费档长尾可行性。覆盖比、代理双倍率、三档分类三列待交付后逐项验收填写；可达净利未知时不把候选上界替作可达利润。此前“成交量不可作为爆发代理”的约束由N011取代。

## N009 截止后部分结果（T016）

- 三修订均rc124，不能把runner的[DONE]通知当任务通过。三个独立WT仍未提交；差异快照/SHA已保存N009/*-TIMEOUT-PARTIAL.patch，不合入工具。已停止各自遗留agy及其子进程，未影响N011或其他研究进程。
- STRK实际三样本再次核对Transfer净额/费用/直出本金0，exit0；51候选本金0仅限定候选框，不等于整个窗口上界0，89回执+4布局缺失仍UNKNOWN。修订文本所谓“漏计上限3.29%”作废：3.29%是缺失笔数占比，利润漏计无已证上限。
- SOL修订样本两正例加一排除例exit0；旧第三例事实上终结于USDC，无WSOL返还，旧三笔闭环声称撤回。部分提案90,587.26未验收：新代码任意非签名者owner的A出入即可通过，池账户也可能命中，不能当我方程序/真实循环；缺完整交付与提交。目录名字20261010T042500Z硬编码，不作为真实UTC证据。
- SUI只有未提交代码差异，没有完整修订row/delivery，包身份与真实成交口径未验收。
- SOL已完成两次本目标抽查，不再派第三轮；超时/证据缺口汇总升级一级。N011代理/报价任务继续，收到交付后接续三列，不轮询。

## N011验收 / N012接续（20:40Z）

六链90完整日量代理已复算，三列已补：覆盖比仍UNKNOWN并列API49/月的保本额，爆发列填双倍率；SUI/XRPL/XLM/SEI为已有机器低频观察可维持条件下的待命桌面建议，一级终裁。STRK按N012一级裁决暂归低成本待命、不再投入；SOL待N012。不得沿用原交付全部六链强制待命或免费总执行费0。报价细节及额度错误修正见N011_VOLUME_COST_PROXY_CN.md。

SOL/SUI N012已在21:25Z前完成并限定验收；本表为六链初版，UNKNOWN缺口交一级裁决。

## 六链初版循环与集中度证据总表（N012）

| 链 | 样本覆盖及窗口 | 已证/检测范围 | 候选参考USD/天 | 去最大1%USD/天 | 签名者/自有程序聚类 | top1金额/笔数份额 | 完整总体净利/上界 |
|---|---|---|---|---|---|---|---|
| SOL | 600/327330 slots，10-08 16:29:26..10-09 16:29:24Z；710063tx | 已检出严格285笔，未定价0；租金/原生转账等未知排除 | 61357.26，仅已检出子集外推 | 32548.89（ceil1%=3笔） | 签名者84；自有程序UNKNOWN；首次DEX触碰7 | 签名者37.2581%/2.1053%；首次DEX触碰60.2143%/20.7018% | UNKNOWN；不当我方可达净利 |
| SUI | 2500/377772 checkpoint，10-08 16:20:22..10-09 16:19:42Z；65903tx | 直接已证集合0；2借贷路径未核，575commands缺失 | UNKNOWN；两诊断样本0.091283非总体 | UNKNOWN | 候选签名者/自有package均UNKNOWN | UNKNOWN | UNKNOWN，不推总体0 |
| XRPL | 1200/22358 ledgers，10-08..10-09 16:27:42Z；125863tx | 检测器0；成交/资产范围限制 | UNKNOWN；检测器0只限定描述 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN；按指令不追加复审 |
| STRK | 600/47011块，10-08..10-09 16:55:02Z；2828tx | 3raw金额暂收；flash循环UNKNOWN；89receipt+4布局缺失 | UNKNOWN；518.46为旧未证基线 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN；一级低成本待命，停止投入 |
| XLM | 分层24/17281 ledgers，10-08..10-09 16:53:47Z；6375tx | 3成功+同账户3失败已核；包络57中54缺effects | 包络8.227469；已证3 gross子集0.032826 | UNKNOWN | 已知子集1sender；总体/自有程序UNKNOWN | 子集100%；总体UNKNOWN | 总体UNKNOWN；已知子集净1173stroops |
| SEI | 47476块冻结6h，10-09 10:38:52..16:38:51Z；仅449缓存多swap receipts | ERC20 signer限定27；native/所有权/全零PSU未证 | signer0.622039；旧48联合0.839637仅子集 | UNKNOWN | 严格所有权/总体簇UNKNOWN | UNKNOWN | 总体UNKNOWN；T2c旧48成功减gas0.120119USD/6h |

SOL检测子集额按600/327330权重外推，不能因为被排除项归因未知就当总体上界；SUI空已证集不代表总体0。自有程序身份与首次DEX协议触碰严格区分。费用/失败/tips完整在位者会计、可达净利及覆盖比尚缺证；不为填表编造数值。

六链三档初判均为低成本待命：STRK是N012一级明确裁决；其余为公开免鉴权低频观察+已有机器条件下的准备建议，交一级终裁（SOL代理峰/中位1.9058、p90/中位1.5366，爆发证据弱于其余链，不宣称高爆发必成立）。不发布推进或放弃，不按100绝对门槛关闭，不授权真钱执行。没有注册或购买任何API档。

两N012执行器已结束。SOL源d360474cc8e7cf88c7f770b52aa46dca3be579e0，SUI源8b9da2365f4fcb8e5ac7b52fd4cee3baf6dfb326；实际样本日志ops/t2/nevm/N012/*-T2-VERIFY.log、T2-ACCEPTANCE.json。已选择性合入两份工具和报告，未合入三级对旧N003的改动。

## 一级N013裁决（21:00Z，取代此前桌面初判）

XRPL/XLM/SEI/SUI/STRK五链暂定低成本待命，今晚不追加模型。每链保留一个免费低频观察入口：ops/t2/nevm/N013/observers/*.sh，复用N011 DefiLlama reader，每UTC日最多一次单次快照，量代理不等于利润；本轮未启动RPC/后台服务。SOL唯一进入深挖；一个luna medium任务于2026-10-09T20:56:39Z启动，截止2026-10-09T21:56:39Z。按84signer成功gross/fee/tips和同actor全部失败成本算net，拆token/DEX/hops、tip占比、Jito tip代理和原块tx位置，每类top3。新池年龄/真实bundle/我方可达仍需证据；冻结数据不新增RPC。

## N013 SOL深挖限定结果（REPORT-T020）

285候选毛利61357.26/day不变；成功候选fee2655.57/day、Jito tip21769.84/day、同84signer全部失败9790笔fee35834.97/day，扣三项后已知净额1096.88/day（样本2.010598USD）。这是候选收入加全actor失败费压力口径，失败原因未全归套利，成功非候选成本未并入，整体与我方可达净利UNKNOWN。

84signer的已知净额分布：10–300/day 5；>300/day 9；0–10/day 30；≤0/day 40。单笔tip/gross p50/p90=12.70%/58.96%；signer聚合=10.87%/53.02%。有tip169/285，原块位置中位60.15%，零tip中位52.71%；Jito tip代理不确认bundle或因果排序。

DLMM→DLMM作为长尾人工复核入口：11笔/10signer、top1gross41.54%、tip占比p50/p90=15.18%/50.62%、成功fee/tip后单笔中位0.00006432USD。两条PumpSwap/DLMM方向路由参与者更多但top1gross56.9%–62.1%；具体每类top3 Solscan/rawSHA/金额/txindex见N013外置category-top3.json。meme分类、新池<24h、实际bundle、程序所有权及我方可达性UNKNOWN。

N013报告<=60行已验收及交一级，源697bb2c3，实际样本证据N013/T2-VERIFY.log、T2_ACCEPTED_RESULT.json。截止前完整交付，无预算延长，无新增模型或RPC；五链待命政策继续。

## 一级N014裁决与最后补充

SOL初判低成本待命，不做执行投入；用户醒后终裁。最后一次单一agy flash-high30min任务，目标是14个已知净额>=10USD/day的signer（5个10–300、9个>300），而非所有44个正净额signer；另30个0–10/day不混入本次名单。画像失败率/失败费gross占比、零tip比例与位置、路由/hops、A投入本金和抽样外推频率，检验0观察失败+0已识别tip+本金p90<=300USD的交集及敏感性；不把画像当我方可达收益。截止2026-10-09T22:37:11.363086+00:00，交付验收后写最终HANDOFF今晚收工。六链每日免费观察入口保留（含SOL），本轮均未启动。

## N014最终限定验收与收工

14个>=10USD/day画像已核（合计21674.00/day，不含另30个0–10的signer）；0观察失败4个、全候选0已识别Jito tip6个、A流出p90<=300USD10个，交集1个。AXmnRBrNtYYyyo82cLBBhnWJ7o1iqNLZbuEVpDB3V666：已知净额303.06/day，6候选/3531全成功/0失败、候选零tip100%、A流出p90/max97.94/138.78USD，主导组合DLMM+PumpSwap（2/6）。放宽失败<=候选数的敏感性交集2个，增加CzYQ2k..vyr（17.59/day、6候选/6613全成功/4失败）。

这只是冻结样本画像，不证明无垃圾交易、程序所有权、预检机制、未来无失败或我方能捕获收益；整体策略净利/可达净利/覆盖比仍UNKNOWN。14画像和3原始交易核查PASS，旧RESULT SHA纠正；硬编码生成器未合入，数字与修正报告限定接受。六链均按一级暂定低成本待命，SOL不做执行投入；用户醒后终裁。N014 rc0已结束，今晚不再派模型，六链每日免费观察入口保留但未启动。

## N015首批新增行（验收状态，不复用未证数）

| 新链 | 原始证据与覆盖限制 | 严格循环/毛利/已知净额日化 | 设施/可达/覆盖比 | 当前状态 |
|---|---|---|---|---|
| HyperCore + HyperEVM | medium仅swapLogs，候选金额/gas硬编码缺receipt | UNKNOWN | UNKNOWN | medium FAIL；high取证运行，三档待一级 |
| TRON | 3排除例owner/转账/fee/energy/swap/SHA已核；声称60/1200块，整体未复算 | UNKNOWN（中间dust检测未实现） | UNKNOWN | raw-only限定接受；high重算，低成本待命建议待一级 |
| TON | 3单向消息排除例hash/account/fee/in/out/SHA已核；分页缺口 | UNKNOWN（静态false不是检测结果） | UNKNOWN | medium FAIL；high缓存/分页核实，三档待一级 |
| Aptos | 300版本抽样另57目标actor账本；3raw sender/status/gas已核，profit事件非资产闭环证据 | UNKNOWN（7所谓严格候选未验收；top1误用单笔份额） | UNKNOWN | medium FAIL；high冻结缓存会计重算，三档待一级 |

HyperCore high更新：3receipt gas与流核实，但所有signer USDC out0（第一笔in48825，其余in0）；strict1宣称拒收。签名者循环/合约借款归属、净额/总体上界仍UNKNOWN；两agy档失败已按v2派luna medium45min冻结缓存重建，不新增网络。

## N015接续限定验收（REPORT-T029）

HyperCore luna三raw签名者/gas/Transfer及离线变异通过；3笔已证签名者循环0，第一笔只有48825 raw USDC利润入账，合约flash借還受益归属UNKNOWN。这只说明三个筛选例不满足同signer实际A出入，不表示HyperCore/HyperEVM全链零套利。总体/日净额/可达/设施覆盖比UNKNOWN，低成本待命为研究建议待一级；离线三例工具已修真实A总出入字段，不宣称通用detector正确。

| NEAR | 声称35/6126块339tx，但原始RPC未落盘；2swap不足A闭环 | strict/日净额/同actor失败费UNKNOWN | medium FAIL；high45min取证运行，三档待一级 |
| Algorand（第二批） | 未触达链，atomic group与单tx严格循环分开 | 候选/毛利/净额/覆盖比待实测 | medium45min已派，待交付验收 |

N015 TRON/TON/Aptos high最新验收：均不可作为严格普查。TRON入选逻辑net负集合与正集合交集必空；TON静态false；Aptos仅flash事件与跳数入选，owner/dust/balance_diff未参与判据。三项循环数/日净额/覆盖比继续UNKNOWN，已按v2派luna medium45min冻结缓存实现；旧字段不合入。TRON全样本失败费即使复算也不能当套利同actor成本。

## N015 T031 有限验收与广覆盖接续

| 链 | 验收证据范围 | 全链严格/净額/可达/覆盖比 | 三档状态 |
|---|---|---|---|
| TON | 14块/558笔；原始缓存native费用299463830 nanoton | UNKNOWN；不外推总体0 | 低成本待命为研究建议，待一级裁决 |
| APTOS | 冻结actor窗口57笔，51成功/6失败；费用3848880/1619280 octas | UNKNOWN；不外推总体0 | 低成本待命为研究建议，待一级裁决 |
| NEAR | 3原始tx+receipt树排除；费用2505010015525000000000、868527831720100000000、2116910682556400000000 yoctoNEAR | UNKNOWN；不外推总体0 | 低成本待命为研究建议，待一级裁决 |
| TRON | 60/1200块、14899笔；238失败，全部失败fee91577500 SUN；样本签名者token循环0 | UNKNOWN；不外推总体0 | 低成本待命为研究建议，待一级裁决 |
| Cosmos (Osmosis/Injective) | medium缺RPC原始字节，借还断言不成立，旧数字拒收 | UNKNOWN | high45min取证已接续 |
| Hydration / Cardano / MultiversX | 三个未触达生态flash-medium首档实跑 | UNKNOWN，待交付验收 | 第二批广覆盖45min |

N015 Algorand T032：medium原始三tx局部证据/SHA已核；严格普查因ASA利润+ALGO手续费误拒、无A gross出入、理论53round覆盖不成立拒收。候选/日净额/可达/覆盖比UNKNOWN，旧0不合入。flash-high45min接续；分类待证（免费观察具备条件，待一级）。

N015 MultiversX T033：三tx真实对象与HTTP批次一致/hash/owner/status/费用/shard/SHA已核；严格普查因owner库存误判、collector/verify不一致、实际DEX/SCR完整性未证、背景100未采拒收。旧strict0/921及tip0不合入；候选/日净额/可达/覆盖比UNKNOWN，high45min优先离线修复，分类待证。

N015 Cosmos T034：high补原始proof，3actor gross转账/fee/SHA已核；但未成交订单+单向赠款误判strict的反例复现，旧strict5与日化18066.4拒收。Osmosis第二例caller净A0/contract利润7925分开；全链严格/日净额/可达/覆盖比UNKNOWN。按v2 luna medium45min冻结数据离线实现；三档待证。

N015 Algorand T035：high有限接受25定向缓存组账本；3组递归gross/fee/SHA已核，内部金库ASA31566704净2703 raw，外部组fee14000 microALGO。金库owner与窗口USD估值未证，不当签名者净利；总体strict/日净额/可达/覆盖比UNKNOWN，低成本待命为建议待一级。Flow未触达接续medium45min，两域分开，待交付。

N015 Hydration T036：三extrinsic hex/blockhash缓存一致性核实，但runtime metadata/raw SCALEevents缺证；static strict0、3058总量及价格/90d量代理常量、1508全覆盖均拒收。实际缓存41非空块非完整覆盖证明，严格/日净额/可达/成本比/三档UNKNOWN待证。high45min取证修复已接续。

N015 T037 Cosmos：luna有限接受3raw多币gross/fee/SHA及随机缓存83/348tx计数；A转账净12867raw USDC/10868raw USDT/359988836162100raw INJ只为样本原始delta。detector0/2不外推，native成本/归属/日化/可达UNKNOWN，低成本待命建议待一级。Cardano medium rc3无RESULT/交付→high45min；Tezos未触达medium45min接续。

N015 MultiversX T038：high自测exit0但distinct直接event长度、SCR缺失默认True；跨shard空SCR+重复同pool事件仍strict反例复现，严格普查拒收。3冻结raw hash/owner/status/费用/SHA核实；旧0/921不合、严格/日净/可达/覆盖比UNKNOWN。v2 luna medium45min冻结缓存接续，三档待证。

N015 T039 MultiversX：luna3raw operations/SHA/fee有限验收，UNKNOWN2/失败排除1；原始两成功费1094410070000000 atto/失败429185000000000 atto非全部actor成本，全链/日净/可达UNKNOWN，待命建议待一级。Flow3raw receipt已核但源码gate无status/2DEX/dust，Cadence缺执行账本，medium严格普查拒收→high45min；IOTA新medium45min接续。

N015 Tezos T040：3raw精确operation IDs/token contract+tokenId gross/费用核实，A净4659/3102/2392raw重现；medium gate未用applied且dust1e9与报告<=1冲突，failed+大额库存亏损仍strict反例复现。旧strict14/top1/日净USD不合；全链/可达/成本比UNKNOWN，high45min接续，三档待证。

N015 T041 Cardano：high16raw SHA/200UTXO+info/总fee39488964lovelace与3金额守恒核实，有限账本验收；ADA-only盈利/脚本出现不证全资产2DEX，整体strict/日净/可达UNKNOWN，低成本待命建议待一级。Hydration high rc3无新产物，旧medium文件不采→luna medium45min冻结离线；Neo未触达medium45min接续。

N015 T042 Hydration：luna6标准化测试实跑OK，三冻结hex/block/index/缓存SHA一致性有限接受；派生fee/tip不证独立SCALE解码及包含关系，owner全账本/decimals缺证，3strict UNKNOWN，总体循环/日净/可达UNKNOWN。按22:12Z常设规则二级自主部分接受，低成本待命研究建议；Stacks未触达medium45min接续。

N015 T043 FLOW：三EVM receipt/tx SHA与sender Transfer gross重算；原始不同资产单向出入非同A循环。11测试OK；V2/V3事件topic只能给部分协议识别，不证完整DEX覆盖；Cadence全资源账本/原生fee缺证。 按22:12Z自主部分接受三raw账本，严格总体/日净/可达/覆盖比UNKNOWN，低成本待命研究建议。

N015 T043 TEZOS：三raw精确operation IDs/token contract+tokenId gross独立重算A净4659/3102/2392raw；bakerFee10109/9308/7862mutez复算。7测试OK；gate仍凭entrypoint/alias认DEX，未强制成交transfer/官方pool证明；12strict/top1不采。 按22:12Z自主部分接受三raw账本，严格总体/日净/可达/覆盖比UNKNOWN，低成本待命研究建议。

N015 T044 KADENA：medium/high实际429配额耗尽、rc3无RESULT/DELIVERY；全链普查/会计/可达及分类UNKNOWN。已纠正实现失败误分类，不转luna绕过；23:01:31Z后同agy high脚本恢复一次，当前排队不算运行。

N015 T044 VAULTA：medium/high实际429配额耗尽、rc3无RESULT/DELIVERY；全链普查/会计/可达及分类UNKNOWN。已纠正实现失败误分类，不转luna绕过；23:01:31Z后同agy high脚本恢复一次，当前排队不算运行。

N015 T044 IOTA：medium/high实际429配额耗尽、rc3无RESULT/DELIVERY；全链普查/会计/可达及分类UNKNOWN。已纠正实现失败误分类，不转luna绕过；23:01:31Z后同agy high脚本恢复一次，当前排队不算运行。

N015 T044 Neo：3applicationlog SHA/status/rawfee/sender核实，sender gross为空、第三方Transfer每笔1raw；5合成测试及verify exit0不证生产gate。Transfer数量除2推DEX/事件名猜协议不可用，首次严格验收FAIL，旧0/日净/可达UNKNOWN；high首档等配额恢复23:01:31Z脚本启动。

N015 T045 Stacks：medium因429全局配额退出，无RESULT/DELIVERY；231文件7677232bytes仅库存，owner/严格/日净/可达及分类UNKNOWN。两partial脚本SHA已记录保留，同档medium23:01:31Z后脚本恢复一次；当前模型0运行、五项排队不算运行。

N015 T046 2026-10-10T23:01:51.765843+00:00：Kadena/Vaulta/IOTA/Neo high及Stacks medium五执行器配额恢复实启，均截止23:46:31Z、watcher已核；只记录运行状态，各链候选/日净/可达尚未验收，维持UNKNOWN。

N015 T047 Stacks：medium恢复3raw SHA/status/sponsor/vault账本核实，vault净397171/102218/865594microSTX不证signer收益；生产gate无>=2DEX、noDEX赠款误判且verifier13vsRESULT8。严格普查/旧日化拒收，owner/净额/可达UNKNOWN，v2 high首次45min冻结修复。

N015 T048 Neo：high3raw SHA/HALT/signers/fee与四字段NFT owner转移1raw核实，sender gross空；6生产函数测试及verify实际exit0。部分接受NFT/owner/fee样本；allowlist+事件非完整实际成交/总体证明，全链strict/日净/可达UNKNOWN，低成本待命研究建议。不第三轮审，ICP未触达medium45min接续。

N015 T049 KADENA：8份原始HTTP SHA独立核实；3DoH返回Status3/NXDOMAIN；官方release/changelog缓存记录2025-11-15T23:26:15Z停块。无真实tx，3合成样本不计真实交易；6合成测试实跑OK。 有限接受原始可得性/字段证据，严格总体/日净/可达UNKNOWN，低成本待命研究建议；不合通用检测器。

N015 T049 IOTA：三raw SHA/sender/status/净gas2000000/2000000/1000000与真实MoveCall/balanceChanges独立核实；verify实跑exit0。swap关键词筛选非实际成交证明，net balance非gross A出回；5864/100%完整覆盖与strict0不采。 有限接受原始可得性/字段证据，严格总体/日净/可达UNKNOWN，低成本待命研究建议；不合通用检测器。

N015 T050 Vaulta：三raw gzip/bytes SHA/auth/executed/canonical transfer及CPU/NET字段独立核实，A净5/3raw、EOS2raw仅token差。三锚点全部声明窗口外，不采窗口3strict/日化；自报CPU/NET总量不一致拒收。部分接受历史raw，全链/实际资源成本/日净/可达UNKNOWN，低成本待命研究建议；Zilliqa未触达medium45min接续。

N015 T051 ICP：三Rosetta原始block SHA/account/COMPLETED/转账1510000000、10000、136035832390e8s与fee各10000e8s独立核实；account identifier不可倒推已证principal+subaccount/签名者归属。 原始账本有限接受，离线测试实跑通过但不证实际DEX/allowner，全链strict/日净/可达/成本比UNKNOWN；低成本待命研究建议，不合通用检测器。

N015 T051 ERGO：三原始block SHA/实际box输入输出金额守恒1225697552、344002820367、832000000nanoERG及首输入地址净变化独立核实；首输入地址非完整策略owner。 原始账本有限接受，离线测试实跑通过但不证实际DEX/allowner，全链strict/日净/可达/成本比UNKNOWN；低成本待命研究建议，不合通用检测器。

N015 T051 Stacks：high rc3 grpc、旧medium HEAD/RESULT陈旧，无新交付；原medium实际失败证据保留。v2 luna medium45min冻结离线修复，旧strict/日净拒收、总体UNKNOWN。ICP/Ergo有限接受后Radix/Koinos未触达medium接续。

N015 T052 Stacks：luna17pages/209details SHA、实际6tests exit0；二级unique208/截断19与3raw sponsored/vault净独立复核。11形似循环缺共同owner/官方完整pool成交证明，旧8/13及日净作废，不能确认不等全链零；所有经济总量UNKNOWN。有限原始审计接受、不合通用检测器、不第三轮审；误写旧resume manifest已披露，冻结输入未改；Mina未触达medium接续。

N015 T053 Koinos：1200唯一原始block/8receipt/RC667219631及3raw SHA/payer独立核实，实际跨度3482.09s；实际1正向6负向测试通过。仅接受原始资源账本，payer不证owner、常量成功/零直接费用不采；全链strict/日净/可达/成本比UNKNOWN，低成本待命研究建议。接未触达Hedera medium45min免费只读，截止00:21:47Z。

N015 T054 Zilliqa：medium rc3远端连接关闭，无RESULT/DELIVERY；34缓存/三响应SHA/bytes/HTTP200有限核实，链ID0x8001。partial静态低延迟结论与实际冲突拒收，空块不推全链0；全链strict/日净/可达UNKNOWN，分类待核。按v2 high一次45min免费只读接续。

N015 T055 Radix：medium sourcef32afdb1三原始回执SHA/fee/status/manifest核实，原4tests实跑通过。但foreign提款owner反例仍strictTrue，旧strict8/gross415.25/net398.14XRD拒收，payer不证signer、非XRD利润不能记负gas完整净亏；全链strict/日净/可达UNKNOWN，分类待核。按v2 high一次45min冻结离线修复。

N015 T056 Waves：267HTTP SHA/61连续block/530tx/3raw核实，实际测试exit0；311非native feeAsset推翻源报告全native断言，完整费用UNKNOWN。仅原始Ride/Exchange账本有限接受；单层函数名检测0不采全链strict，日净/可达/成本比UNKNOWN，低成本待命研究建议。不追加模型修不采字段，接BCH/CashTokens首次medium45min。

N015 T057 Zilliqa：high17HTTP SHA核实，12缓存块仅5在窗，旧12等距scope拒收；两轮后仅RPC可得性有限接受，全链经济UNKNOWN、低成本待命研究建议。Hedera175SHA/3raw gross/payer fee与3tests核实，但B库存损失+空delta反例仍True，owner未证、旧strict5/日化4.89/tips0拒收，全链经济UNKNOWN；high冻结修复，取消旧100USD门槛。接Polkadot Asset Hub未触达medium。

N015 T058 Mina：25连续raw SHA/stateHash/60userCommands/0zkapp与三command载荷核实，实际跨度112.5min；实际1正4负合成测试通过。缺HTTPmeta/command执行status，payload fee不证明charged，0zkapp不推全链或生态无DEX；仅原始可得性有限接受，全链strict/日净/可达/成本比UNKNOWN，低成本待命研究建议。接ICON未触达medium45min。Hedera首档重复通知去重，high继续。

N015 T059 Radix：high修提款owner反例，5tests实跑通过；63HTTP SHA/59raw/3manifest账本核实，success28/failure31、对应费用32.798654397113333332/35.28843324549XRD独立重算。两轮后仅manifest/余额/费用有限接受，strict9/候选净428.5463未证完整pool/gross/同payer失败费不采，全链经济UNKNOWN，低成本待命研究建议；不第三审。接Aeternity未触达medium45min。

N015 T060 Hedera：high175SHA/3raw/10calls与3tests实核，库存反例已拒。只接受合约raw token流与payer fee；5success/5revert费128027016/28519080tinybar，token精度缺证不可标tinybar。strict0仅缺证未确证，不推全链零；source缺证即放弃拒收，低成本待命研究建议。owner/pool/payer全量失败覆盖/tips/decimals/全链净可达均UNKNOWN，按两轮不第三审。接Vite/ViteX首次medium45min。

N015 T061 Aeternity：72HTTP SHA/6699unique/3真实raw核实，6258call/438spend/3payingFor；原7tests实际exit0但synthetic判断字面量拒收，RESULT末timestamp与raw key摘要不一致，交易micro范围与key anchor分列。首档交付拒收，全链经济UNKNOWN，不把function名0检测当生态零；high冻结45min修复实派。

N015 T062 Vite：实际11probe SHA/bytes核实，5HTTP200/6本机连接失败，0真实链上样本；4结构tests实跑通过，仅端点可得性有限接受。19endpoints/globaloffline/必须private node/全链无原子组合/$100–300月成本推断不采，TESTNET不混主网，strict NOT_TESTED/经济UNKNOWN，低成本待命研究建议。接Ontology medium45min免费只读。

N015 T063 Aeternity high72SHA/6699unique/3raw/7tests实际核实，key anchor3755.505s与micro4031.762s分列，静态controls已修；两轮仅generation索引账本有限接受，全链经济UNKNOWN、低成本待命研究建议。BCH676parsed/666embedded prevout金额fee/3样本核实，但strict常量0/DEX启发/无HTTP原字节拒收，全链经济UNKNOWN；high冻结修复。THORChain原生pool结算未触达medium45min接续，异步不合原子循环。

N015 T064 Ontology：168连续raw block/87unique tx-event State1/3payer与6probe SHA核实，6tests实跑通过；3580s历史窗口13:48..14:48Z距采集约9h，非fresh生态观测。仅native事件/付款人账本有限接受，GasConsumed和ONG transfer raw10000000分列不猜总费用；严格全链/日净/可达/覆盖比UNKNOWN、低成本待命研究建议，历史单域不推100%全链。接WAX未触达主网medium45min。

N015 T065 BCH：high冻结scope SHA未变，666embedded-prevout金额fee及3parsed样本核实，run_control_test正例实际PASS。两轮只接受解析金额账本；53HTTP metadata无原bytes、父prevout/owner未知，confirmedDEX2仍字面量不采、strict0仅启发式观察，全链经济UNKNOWN、低成本待命研究建议，不第三审。接NULS未触达medium45min，隔离Nerve数据。

N015 T066 THORChain1662unique/3raw证据及Polkadot300解析块/612extrinsics/3hex SHA保留；前者全coin_spent当fee及恒reject，后者非法top1/固定偏移/字节搜索及理论窗口，费用/strict/日净拒收。全链经济UNKNOWN，低成本待命研究暂存。各high冻结第二轮排队。WAX/ICON/NULS共享429无交付，同档medium续跑；当前0实际执行器，5项由实启脚本在04:01:31Z自动启动与watcher，不换模型绕额度。

N015 T067执行安排更新：一级01:45Z授权额度期直接luna medium，当前WAX/ICON各45min已实启，本线最多2并发；NULS/THORChain/Polkadot排队。T066五agy04:01自动调度已停用；02:00Z起每整点<=10s探测由脚本执行，恢复后新任务回agy。各链已有经济UNKNOWN不变。

N015 T068 WAX：15SHA/4raw executed/auth/市场资产精度核实，58单账户动作/12 match非全链scope，2 synthetic tests通过只作结构测试；仅原始有限账本接受，owner gross/费用/全链经济UNKNOWN，不合graph False常量检测。ICON：4tx+receipt SHA/nid/status/SCORE及stepUsed×stepPrice合计0.8893821ICX核实，fee payer未知；75高度/1768本地span非全链概率，离线audit exit0；旧constant0不采。两链低成本待命研究建议，净覆盖比为可达净额/设施成本仍UNKNOWN。NULS/THORChain luna medium45min接续，2/2运行，Polkadot待空位。

N015 T069 THORChain：3raw/1101转账事件/10tests实核，旧coin_spent网络费撤回，真实proof缺证，两轮仅原始账本接受。NULS：6 GET文件SHA核实，1 HTML+5本机错误，0链上样本；facility0与全局不可达推断不采。Polkadot：第二轮3hex/metadata SHA核实，旧8signer/0DEX/0strict/0tip/理论窗口已撤回，34metadata/30batch非原body，parsed范围有限接受不第三审。三链经济UNKNOWN，低成本待命研究暂存。接CKB/eCash未触达native cell/token-covenant各luna medium45min，2并发；02:00agy probe3.963s仍429。

N015 T070 eCash：7body/manifest SHA实核，2HTTP200（HTML+README）/5路径404 protobuf；实际0链上样本、未证主网/API schema/1h窗口。结构化成果原在外置缓存已归档，原repo RESULT缺失事实保留。只接受GET可得性证据，路径错误不推全局API不可用，所有经济/闭环UNKNOWN，低成本待命研究暂存。接Secret Network公开费用/加密执行证据边界luna medium45min，与CKB并发<=2，禁钱包/viewing key/permit/签名。

N015 T071 Secret：21manifest bytes/SHA/3单笔raw/TX hash实核，secret-4约3621s锚点/39code0只属endpoint query。独立protobuf费用声明992303uscrt，payer/granter缺省不等于无代付/费用已归属；19ExecuteContract消息/9tx不证明DEX，gross/库存/owner/实付/全链经济UNKNOWN。官方端点文档缓存失败不采文档已证说法；原始公开账本有限接受，低成本待命研究暂存。接Qtum native UTXO+合约gas/refund/sender边界luna medium45min，与CKB并发<=2。

N015 T072 Qtum：9缓存SHA/8manifest GET实核，4schema200+4本机API错误，0链上样本；README另存，旧6GET修正。原一级01:45Z授权误作deadline导致提前退出，按v2 spec歧义规则同档medium唯一重派，在原03:06:58Z硬截止剩余预算内，不升级/不加45min。文档字段不代表live raw，连接失败不推全链不可用；所有闭环经济UNKNOWN，低成本待命研究暂存，待续作验收。与CKB<=2并发。

| CKB T073 | 文档+tip有限接受，17SHA/0真实tx | 严格候选/净额/可达UNKNOWN | 覆盖比UNKNOWN | 爆发UNKNOWN | 低成本待命（研究暂存） | tip20700038；13synthetic tests不当raw；Archway接续 |

| N016 T074优先级 | 30日均DEX≥5M；NEAR192.35M/Tron63.86M/Injective12.10M | 共用闭环函数离线冻结raw，经济待交 | 覆盖比UNKNOWN | 设施UNKNOWN | 三档待证；停止长尾扩张 | scheduler93522待空位，≤2luna |

| QTUM T075最终 | 19GET/4schema200/15本机错误；0真实tx | 候选/原生净額/USD/日化UNKNOWN | 覆盖比UNKNOWN | 爆发UNKNOWN | 低成本待命（研究暂存），N016不再重派 | DELIVERY滞后数纠正，manifest与RESULT一致 |

| N016 T076审计 | NEAR/Tron/Injective各3raw SHA已核 | 经济medium失败，strict0拒用，日净UNKNOWN | 可达覆盖UNKNOWN | 成本UNKNOWN，旧49USD拒用 | 原生账本部分可证；high最后一档修复 | 去重/同owner/receipt fee缺陷实证 |

| ARCHWAY T076最终 | 736SHA/184时序高/1IBC tx | feegrant fee257219100000000000aarch非套利净 | 净覆盖UNKNOWN | 爆发UNKNOWN | 低成本待命（研究暂存），N016不重派 | 5原文tests PASS，不推全链0 |

| N016 T077三链终轮 | NEAR/Tron/Injective9raw+15合成tests，原始部分接受 | 套利人数/top1/原生及USD日净UNKNOWN | 可达净覆盖UNKNOWN | 设施UNKNOWN | 低成本待命（研究暂存建议） | 两轮停止，经济闭环未证；Tron2014顶层fee2606867100SUN非套利日费 |

| APTOS N016 T079待返修 | 57actor raw，51success/6fail，3raw毛流SHA实核 | 成功费3848880/失败费1619280octas；strict2未知，不采信 | 可达覆盖UNKNOWN | 设施UNKNOWN | 低成本待命（研究暂存建议） | 119FA归属缺证，子账本-3130644octas非最终净；同档原截止返修 |

| APTOS N016 T080最终 | 单actor57raw/51success6fail，7checks/3raw核实 | 2patterns非strict；费用3848880+1619280octas，完整原生/USD日净UNKNOWN | 可达净覆盖UNKNOWN | 设施/FOMO UNKNOWN | 低成本待命（研究暂存） | 119FA owner缺证，子账本-3130644非最终净；两轮止 |
