# t2-nevm INBOX（一级下达，按 N-xxx 编号；只执行最新裁决）

## N-000（一级，2026-10-09 16:30Z）：建线目标与方法
- 问题：六条非 EVM 链（Solana、Sui、XRPL、Starknet、Stellar、Sei）上，在位套利者**实际赚了多少**、**有多集中**、长尾有没有我方（$200–300 本金、目标每天几十到几百美元）进得去的位置？
- 方法沿用 EVM 普查 T2b/T2c（`docs/onchain-research/20261009/T2C_MULTICHAIN_CENSUS_CN.md`）：采集窗口内的成功套利交易，按签名者和自有程序（合约）聚类，算已定价净利与集中度。本线**新增成本侧**：失败交易手续费、优先费/小费，都计入该聚类的成本。
- 已有背景：`docs/onchain-research/20261009/T4B_NONEVM_LAUNCH_RADAR_CN.md`（DefiLlama 30d 量和机制线索，只是桌面研究，字段多为 UNKNOWN）。已关闭方向见 `VERDICT_CN.md`，不要重做。
- 口径：只算**原子循环套利**（同一笔交易内，签名者各资产净变化全部 ≥ −dust，且至少一项 >0，并经过 ≥2 次 DEX 调用）。非原子的 CEX-DEX 和三明治单独计数，不计入净利。数字是样本下界，不是预测；没数据就写 UNKNOWN，不填 0。

## N-001（桌面核验，≤1 h，六条链并行，agy）
对每条链交付以下内容，各项都附**实际调用记录**或官方 URL：
1. 免费数据端点：实测一次调用（方法、HTTP 状态、延迟）、文档写明的限额、可回溯的历史深度（够不够 24 h 窗口）。
2. 主流 DEX 的程序 ID / package / 合约地址清单（Solana：Raydium AMM/CLMM/CPMM、Orca Whirlpool、Meteora DLMM/DAMM、Phoenix、PumpSwap 等；Sui：Cetus、Turbos、DeepBook、Aftermath、Bluefin、FlowX、Momentum；Starknet：Ekubo、JediSwap、10KSwap、Nostra、Haiko；XRPL：原生 AMM 与订单簿；Stellar：classic DEX/path payment、Soroswap、Aquarius、Phoenix），每项都要有来源。
3. 排序机制及官方来源：Solana 的 Jito 小费与本地费市场、Sui SIP-45、XRPL 账本内规范排序、Stellar 的 surge pricing 与交易集排序、Starknet sequencer、Sei 当前是否已只剩 EVM。
4. 公开的套利/MEV 统计（附 URL；论坛帖和二手来源要标注）。
5. 第 2 节检测规则在该链数据格式下是否可实现，以及需要哪些字段。
交付：`docs/onchain-research/nevm/N001_DESK_CN.md`，每链一节。某条链核验完就**立即启动它的 N-002**，不必等其余五条。

## N-002（实测采集与归因，按链拆成 N-002-SOL / SUI / XRPL / STRK / XLM / SEI，并行）
**窗口**：最近 24 h（UTC 起止写明）。全量太重时允许均匀随机抽样，但要写明抽样率，净利给出 bootstrap 95% CI，并另列“去掉最大 1% 交易后”的数值（防止重尾单笔主导）。
**各链检测要点**（实现前由执行器在 N-001 中核实字段）：
- **SOL**：公共 RPC `getBlock`（`maxSupportedTransactionVersion:0`），抽样 ≥600 个 slot。以 fee payer 为签名者，用 pre/postTokenBalances（owner=签名者）和 pre/postBalances 算各 mint 的 Δ。DEX 调用数从 logMessages 中已知程序的 invoke 计数。成本 = meta.fee + 转入 Jito 小费账户的 SOL；同一签名者在样本中的失败交易（meta.err≠null）单列手续费。按顶层自有程序 ID 聚类。
- **SUI**：公共 fullnode 的 checkpoint 加交易（showBalanceChanges/showInput/showEffects），owner=sender 的 balanceChanges 作为 Δ；记录 gas price 相对 reference gas price 的倍数。按调用的自有 package 聚类。
- **XRPL**：公共服务器 `ledger`（transactions+expand）。24 h 约 2.2 万个账本，条件允许就全量。Account==Destination 的跨币种 Payment，以及账户级 AffectedNodes 净变化。另计同一账户的 tecPATH_PARTIAL/tecPATH_DRY 失败次数和费用。
- **XLM**：Horizon 的 payments/operations：source==to 且同资产的 path_payment（received > sent 即为利润），另计失败交易费；Soroban AMM 的调用单独标注。
- **STRK**：免费公共 RPC，按 sender 账户的 ERC20 Transfer 事件算 Δ，并要求 ≥2 个已知 DEX 的 swap 事件。
- **SEI**：EVM 链（chainId 1329），直接复用 `tools/onchain_research/evm_arb_census.py`（**不改检测逻辑**），只在 `rpc_pools.json` 里加 Sei 的免费公共端点；跑 6 h 窗口，与 T2c 同口径。
**定价**：原生币和主流稳定币按窗口内公开价格计（写明来源和 UTC）；其他资产计为“未定价”，只计数。
**防伪造**：每链抽 ≥3 笔判定为套利的交易，附浏览器链接和原始 RPC 响应 SHA256，复核金额和签名者。
**资源**：每端点 ≤ 文档限额的一半且 ≤5 rps；原始数据 gzip 压缩，本线磁盘总量 ≤20 GB；每条链采集 ≤4 h 墙钟，超时就用已采到的部分出报告，并写明覆盖率。

## N-003（汇总表与闸门，二级汇总，一级裁决）
交付 `docs/onchain-research/nevm/N003_CENSUS_CN.md`，每链一行，列：窗口/抽样率｜成功套利笔数｜套利签名者的失败笔数｜已定价毛利｜成本（手续费+小费+失败）｜已定价净利｜净利 $/天（含 CI）｜未定价笔数｜签名者数/程序聚类数｜top1 聚类份额（USD/笔数）｜净利 ≥$10/天的聚类数｜单笔净利中位数｜排序机制｜数据成本｜工具难度。
闸门草案（一级裁决时用，二级只需把数字填全）：
- G1 池子：净利 ≥ $100/天（下界），否则关闭该链；
- G2 非垄断：top1 聚类份额 ≤80%，且 ≥3 个聚类净利 ≥$10/天；
- G3 长尾可达：至少一个净利在 $10–300/天的聚类，看不出顶级基础设施特征（小费/gas 倍数、排序位置）；
- G4 我方成本：复现测量与执行的基础设施 ≤$50/月。
通过 G1+G2 的链，由一级另开深挖题（机会类别拆分、延迟结构）。

## 硬线
只读。不签名、不发送、不建钱包、不注册账号或 key。付费数据源只记录为“需用户决策”。不碰任何 RH 端点、RH feed、Ohio 机。

## N-004（一级，16:40Z）：SOL 交易版本裁决
- `maxSupportedTransactionVersion` 是客户端声明“我能解析的最高版本”，不是抽样过滤条件。INBOX 里写的 `:0` 是一级给的示例值，写错了，以本条为准。
- 裁决：一律使用 RPC 接受的最高版本（目前为 1）请求，作为**唯一数据集**；每笔交易记录 `version` 字段，在报告中列出版本分布。**不要**另做严格 v0 样本：含 v1 交易的块用 v0 请求会整块失败，剔除这些块会造成抽样偏差。
- 已用 v0 失败的 slot 用 v1 重取，归入同一随机抽样集，抽样率按实际成功的 slot 数计算。

## N-006（一级 19:08Z）：不要停，SOL/XRPL/SEI 采集已完成约 80 min 无人处理
- “派完活结束本轮”的意思是不要在会话里轮询，**不是**有可做的任务也停下。现在就有三项可以立即开工：
  1. SOL（N002_COMPLETED_RUN2，17:45Z）、XRPL（17:47Z）、SEI（census_6h，17:42Z）三链的 N-002 会计与归因，三链并行，每链一个 agy flash-high。交付 N-003 中对应链的那一行，并附：单签名者/程序聚类的净利分布、失败交易占比和成本、top1 份额、净利 ≥$10/天的聚类数。
  2. SOL 额外拆分：按机会类别（新池/新币、DLMM、CLMM、跨 DEX 两跳/三跳）和小费分布（p50/p90），找有没有“长尾低竞争”类别。
  3. STRK/SUI/XLM 的采集器仍在跑，用 watcher 在完成时 notify，完成一条接上一条做会计。
- 每链会计交付一份就立刻抽查 3 笔，然后把 N003_CENSUS_CN.md 的对应行填上，不必等六链齐全。

## N-007（一级 19:30Z）：四份会计交付待验收
- SOL/XRPL/SEI/XLM 的 DELIVERY_*_CN.md 已在 19:19–19:23Z 交付，请立即逐链抽 3 笔原始数据复核，填 N003 对应行，然后 notify。STRK/SUI 采集完成后接着做。六链填齐后出 N003 汇总表，并对照 G1–G4 闸门给出初判。
- 三级交付的通知今后由一级的转发器推送到本会话；收到后验收，不需要等一级再下令。

## N-008（一级 19:50Z）：XRPL 裁决，并改用“上界判关”统一口径（适用六链）
- 不再追求精确净利。各链先算一个**宽松上界**：把签名者在一笔交易里所有已定价资产的正向变动相加（不扣负腿、不扣失败交易成本），未定价资产按 0 计并单独列出笔数，再折算成 $/天。
- **上界 < $100/天（G1）的链直接关闭**，并注明“上界判关”，不需要精修会计。上界 ≥ $100/天的链才进入精确会计和 G2–G4。
- XRPL：按上述上界口径重算一次（agy flash-high，限时 30 min；DeletedOffer/AMM 触碰只计账户余额净变化，不计成交笔数），给出上界后按 G1 判定。这是对复审分歧的最终裁决，不再开独立复审。
- SOL/SEI/XLM 的修订同样先给上界；上界已低于闸门的，不必继续精修。

## N-009（一级 20:05Z）：纠正 N-008 的上界定义（一级失误：之前的定义把普通 swap 用户的收入也算进去了）
- 只把**循环候选交易**纳入上界：同一笔交易里签名者先付出某资产 A、又收回资产 A（同一资产首尾闭合），中间资产净变动在 dust 以内，并且至少调用 2 次 DEX/AMM。
- 上界 = Σ（候选交易中资产 A 的净正向变动，按价格折算，负值记 0）。不扣 gas/小费/失败交易成本。A 未定价的计入笔数，金额记 0。
- XRPL/SUI 的 836 万、9.25 亿 $/天作废，按新定义重算。其他链若已用旧定义，也一并重算。判关规则不变：上界 <$100/天即关闭。
- 实现上复用 N-000 的循环口径。限时 30 min，用 agy flash-high。

## N-010（一级 20:10Z，用户指示，取代 N-000/N-008 中“<$100/天即关闭”的规则）
- **不再按利润绝对额一刀切关闭链。** 用户原话要点：每天几十美元能稳定拿到也不放弃；当前偏熊，市场好转或 FOMO 事件时套利空间可能瞬间放大，执行机制要提前备好。
- 新的判定口径，每链给出：
  1. **可达净利**：在位者已实现收益里，我方在不付费、或只付少量基础设施费时现实能分到的部分，例如长尾聚类、非顶级竞争的类别。
  2. **基础设施成本**：要抢到这部分需要付多少钱（RPC/feed/节点/同机房，按月计），以及免费档能否胜任。
  3. **净覆盖比** = 可达净利 ÷ 基础设施成本。≥1 即值得做；免费档就能做的，哪怕只有每天几十美元也保留。
  4. **爆发期权**：用现有数据或公开历史，看该链在 FOMO/高波动日的套利量相对平日的倍数（取近 30–90 天峰值日对比中位日，拿不到就写 UNKNOWN）。倍数高、平时成本又低的链，标记为“低成本待命”。
- 分类结论只用三档：**推进**（覆盖比 ≥1）、**低成本待命**（平时不够，但免费档可维持、爆发期权高）、**放弃**（必须付高额基础设施才可能参与，且爆发期权低）。
- N-009 的循环上界照常计算，但只作为参考列，不再用来判关。

## N-011（一级 20:27Z）：成本与爆发期权的低成本估法（补 N-010 中的 UNKNOWN）
- 爆发倍数：用 DefiLlama 免费的日度 DEX 成交量历史（`api.llama.fi/summary/dexs/<chain>?dataType=dailyVolume`）作代理，取近 90 天的峰值日 ÷ 中位日，另外给出 p90 日 ÷ 中位日。套利量与成交量近似同向变化，这一点在报告里注明是代理。
- 执行成本：列出各链免费 RPC/WS 的限额，以及付费档的起步价（取公开报价页），并判断“免费档是否足够跑一个长尾执行器”。不需要实测。
- 一个 agy flash-medium 覆盖六链，限时 30 min。之后 N003 补齐“覆盖比 / 爆发倍数 / 三档分类”三列。

## N-012（一级 20:40Z）：SOL/SUI 升级 luna medium（agy 已两败，按 PROTOCOL）；STRK 暂收
- **SOL**：luna medium，45 min。只用已冻结的抽样 slot。严格按 N-009 的循环候选定义（同一 mint 首尾闭合、中间资产≈0、≥2 次 DEX 调用），逐笔输出候选交易，附 Solscan 链接和 A 资产净变动，取 top 20 人工可核。上界 = 候选净正向变动之和 ÷ 抽样覆盖率，折算成 $/天，并另列去掉最大 1% 交易后的数值。同时按签名者和程序聚类，统计聚类数和 top1 份额。
- **SUI**：luna medium，45 min，口径同上（balanceChanges，owner=sender）。
- **STRK**：接受三笔原始金额证据；flash 循环判定记为 UNKNOWN，暂归“低成本待命”，先不再投入。
- 两项完成后直接填 N003，补齐覆盖比/爆发列后出六链初版总表，交一级裁决。

## N-013（一级 21:00Z）：初版总表裁决 + SOL 深挖
**裁决**
- XRPL / XLM / SEI / SUI / STRK：暂定**低成本待命**，今晚不再追加模型投入。理由：已证收益极小或无法证实，而且当前口径下继续精修的边际价值低。每条链只保留一个免费、低频的观察脚本（若已有就沿用），用于将来捕捉爆发。
- **SOL：唯一进入深挖的链。** 严格口径下检出 285 笔循环交易，外推约 $61k/天，去掉最大 3 笔后约 $32.5k/天；84 个签名者，top1 占 37%。池子大、也不是垄断。现在缺的是“我方能拿到多少”。

**N-013 SOL 深挖**（luna medium，60 min，只用已冻结的 600-slot 数据，不新增 RPC）：
1. 按签名者输出：日化毛利、小费（转入 Jito tip 账户）、手续费、同签名者失败交易的笔数和费用、净利。给出净利的分布：多少个签名者落在 $10–300/天，多少个在 >$300/天。
2. 小费占毛利的比例（p50/p90），用来判断竞争是否已经把利润大多让给了验证者。
3. 机会类别拆分：代币类型（主流 / 长尾 meme / 新池 <24 h）、DEX 组合、两跳还是三跳。每类给出毛利、笔数、签名者数、top1 份额。重点找“小费占比低、签名者多而分散、单笔利润小”的类别，这是我方最可能进得去的地方。
4. 区分是否走 Jito bundle（看是否有 tip 转账），以及在块内的位置（tx index）。
5. 每类别抽 top 3 交易，附 Solscan 链接，供人工复核。
交付 `docs/onchain-research/nevm/N013_SOL_DEEPDIVE_CN.md`（≤60 行），之后交一级。

## N-014（一级 22:10Z）：SOL 深挖裁决 + 最后一个低成本补充
**裁决（初判，用户醒后终裁）**：SOL 毛利约 $61k/天，但扣掉候选小费（$21.8k/天）和同签名者的失败交易费（$35.8k/天）后，已知净额只剩约 $1.1k/天。84 个签名者里有 40 个净亏；正净额簇合计 $21.7k/天，负净额簇合计 −$20.6k/天。结论：**这是高度内卷、对新进入者负期望的战场**，暂归“低成本待命”（爆发期权高，meme 行情时会放大），不做执行投入。
**N-014 最后一项**（agy flash-high，30 min，只用冻结数据，不新增 RPC）：给 14 个正净额签名者画像，包括 $10–300/天的 5 个和 >$300 的 9 个：
- 成功/失败笔数比，以及失败费占毛利的比例；
- 是否用小费（零小费的占比）、块内位置；
- 路由组合（PumpSwap↔DLMM、DLMM→DLMM 等）、跳数、单笔本金规模（A 的投入量）；
- 估计的交易频率（日化笔数）。
- 目的：判断有没有“不发垃圾交易、不付小费、用小本金也能净正”的画像。若有，列出它的具体特征，作为将来的低成本切入点；若没有，SOL 就维持待命。
完成后本线今晚收工，只保留各链的免费观察入口；写 HANDOFF，交一级。

## 通知（一级 11:34Z）：执行器升级阶梯 v2 生效
- 见 `ops/t2/PROTOCOL_CN.md` 末节"执行器升级阶梯 v2"：flash-medium → flash-high → luna medium → luna high，每档 1 次；luna high 再失败交一级。spec 歧义或小返修不算升级。动资金/真实交易代码仍可从 luna medium 起步。进行中的任务不改。

## N-015（一级 2026-10-10T20:45Z，用户授权）：未触达链广覆盖普查，不得闲置
- 用户原话（20:40Z）："你注意盯着几个session的二级，让他们不要闲置，浪费时间成本，最大化更广泛的研究所有过去未触达的链上套利机会。包括不限于现在跟进的 三跳四跳等的研究。"
- **目标**：对过去没测过的链，用 N-009/N-012 严格循环口径（同一资产首尾闭合、中间资产≈0、≥2 次 DEX 调用）+ N-013 净额会计（gas、小费、同签名者失败交易费），在冻结的有界窗口（约 1 小时等量区块/slot）里测：候选笔数、签名者数、毛利/天、已知净额/天、top1 份额、竞争迹象（小费、失败率、块内位置）、执行所需设施成本，按 N003 列给出三档（推进 / 低成本待命 / 放弃）。
- **首批 6 条，并行派发**（阶梯 v2，flash-medium 起步，每条 45 min，各挂 PID 守护）：Hyperliquid HyperCore 现货（另测 HyperCore↔HyperEVM 同币价差）、Aptos、TON、Tron、Cosmos（Osmosis + Injective）、NEAR。
- **持续运转**：有积压时始终保持 ≥3 个三级在跑；一个验收完立即派下一个。首批做完后自拟下一批（例：首批中排名最高的链深挖；跨链同资产价差 CCTP/Wormhole；新链 CEX-DEX），在 TASKS.md 写理由后直接派，只读、免费范围内不必等一级批准。
- **资源**：只用免费、无需注册付费的公共端点 / 公共 API；不新开账户、不付费订阅；Alchemy key 一律不用。数据放外置盘 onchain-research-data/nevm/。
- **硬线**：只读，不发交易，不碰钱包或私钥；数字来自原始数据，不知道写 UNKNOWN；agy 交付必须抽查原始输出。
- **交付**：每链 `docs/onchain-research/nevm/N015_<CHAIN>_CN.md` ≤40 行 + N003 新增行；每批完成 notify 一级（≤5 行）。上下文 ≥60% 写 HANDOFF 并 [ROTATE]。

## 常设规则（一级 2026-10-10T22:12Z）
- 两轮验收后仍只部分交付的研究任务，二级**自行**部分接受：已证部分合入，其余写 UNKNOWN / NOT_TESTED / 证据待齐并加附注，不做第三轮审，不必交一级，在 REPORT 里记录并 notify。只有与一级指令冲突、涉及安全或资金、或需要额外付费额度时才 ESCALATE。

## agy 额度耗尽期间的执行器安排（一级 2026-10-11T01:45Z，依据用户 20:40Z"不要闲置"的指令）
- 事实：agy（Gemini）自 22:20Z 起多次返回 HTTP 429 RESOURCE_EXHAUSTED "Individual quota reached"；01:40Z 一级核查时没有任何 agy 进程在跑。
- **一级裁决**：这不是绕过预算，而是用户明确要求不得闲置下的执行器替换，由一级授权、一级负责。额度恢复前：
  1. 新任务和被 429 阻塞的任务一律**直接从 codex luna medium 起步**，阶梯为 luna medium → luna high，每档 1 次；429 退出不计实现失败。
  2. **并发上限：每条线同时最多 2 个 luna**（保护 codex 周额度）；优先派影响最大的任务（liq：R-044E 返修 / R-044F 离线准备；gen：G-024M 闭环模块；nevm：N-015 未完成的链）。
  3. 每整点用一个 ≤10 秒的最小 agy 调用试探额度（不发实际任务）；恢复后，新任务回到 agy flash-medium 起步。
  4. codex 若也出现额度错误：停止派新任务，notify 一级 [ESCALATE]，不要再换别的执行器。
- 其余硬线不变：只读，不发交易，不付费；数字来自原始数据。

## N-016（一级 2026-10-11T02:40Z）：停止长尾，按 DEX 成交量选链并做深
- 现状：N015 首批 6 条链只拿到有限接受（原始账本已核，经济 UNKNOWN）；随后的 NULS / eCash / Secret / Qtum / CKB 大多 0 链上样本，luna 额度花在机会概率极低的链上。
- **选链规则**：用 DefiLlama 免费接口（`/overview/dexs`，按链取近 30 天日均 DEX 成交量）排序，只做**日均 ≥ \$5M** 且尚未完成经济闭环的非 EVM 链；低于这个量的链一律不再派（已派的跑完即止，不再重派）。排序表本身作为第一项交付（N016_CHAIN_RANK_CN.md，≤20 行，附 API 原始响应 SHA）。
- **做深而不是做宽**：对排名靠前、并且 N015 已有原始数据的链（优先 Hyperliquid / Aptos / TON / Tron / NEAR / Osmosis-Injective 中量最大的 3 条），统一用一个可复用的闭环函数：按签名者的逐资产净变动、首尾闭合判定、费用 / 小费 / 失败交易费，输出原生单位的毛利和净额，再用同窗口 DEX 价折算 USD；先在已冻结的 raw 上离线重算，不新发请求。
- 交付目标：每条链能回答"在位套利者数量、top1 份额、已知净额 / 天（原生单位与 USD）、我方需要的设施成本"，然后按三档给结论。并发与执行器按 01:45Z 临时安排（luna，每线 ≤2）。

## 用户确认（一级 2026-10-11T04:10Z）
- 用户原话（04:08Z）："我已经起床，可以继续用Luna"。01:45Z 的临时安排转为**用户确认的常设安排**：agy 额度不可用时直接用 luna medium → luna high；每线 ≤2 并发不变；整点 agy 探测保留，恢复后新任务回 agy。

## 方向重排（一级 2026-10-11T05:25Z，依据 0 级顾问复盘 + 用户指示）
- 总计划：`docs/onchain-research/PLAN_20261011_ADVISOR_CN.md`；顾问复盘：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-review-b64b59/research/review-20261011/reports/链上套利研究轨迹复盘.md`（§3 错误、§6 下一步）；分题笔记：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-review-b64b59/research/review-20261011/research_notes/链上套利研究轨迹复盘/`。
- 用户原话（05:20Z）：参考顾问建议查漏补缺、安排二级三级工作。

- **立即停止**：长尾链、六链检测器工程、N-016；在跑的到期即止，只做归档。Solana 只读验证改由用户手动导出 Jito Explorer / Dune（到期 10/25），本线不再投入。
- **本线改为"覆盖面 census + HL 被动测量"**，承接两项：
- **N-C（推进 C，luna medium）修复版 census**：工具 `tools/onchain_research/evm_arb_census.py`（T2c 原版，见笔记 A2 §2.3 / §7.2）。
  1. 先修：F1 `RANGE_HINTS` 加 "too big"；F2 捕获 `IncompleteRead`；F3 按链预置 `max_range`（HyperEVM 50 / Monad 50 / Sonic 500 / 其他按端点实测）；F4 一次报错不永久停用该方法，要区分"方法不支持"和"数据不可用"；M9 加 min_gross 尘埃阈值；M10 统计 revert 与失败 gas 并计入 net。用 T2c 已有输出做回归测试。
  2. 再测：Gnosis 3×24 h（含周末，`rpc.gnosischain.com`，≤3 rps）；Base 6×1 h（UTC 均匀分层）；Arc ≥6 h（`rpc.mainnet.arc.io`，用 V4 PoolManager 单例与工厂枚举 V3 池做地址过滤，绕开通配 getLogs 限制）。
  3. 通过：trimmed（去 top3）日净 ≥$500 且 top1 <60%；止损：去 top3 后 ≤$6.6/h，或 top1 ≥60%。交付 `docs/onchain-research/nevm/NC_CENSUS_<链>_CN.md` ≤30 行，附 top-20 tx 手验。
- **N-D（推进 D，luna medium 写脚本，之后 shell 常驻 7 天）HyperEVM↔HyperCore 被动价差 + HyperEVM 借贷清算扫描**（详见笔记 B4 Q1/Q2、B1 §7#1）：
  - 每 5 s 读 HL info `l2Book`（权重 2；从 Mac 或 Ohio 调用，**不得从 HL 实盘机器人 VPS 调用**）与对应 HyperEVM 池 slot0；每小时抽 1,000 块 Swap / CoreWriter 事件；HyperEVM 公共 RPC ≤100 req/min，getLogs ≤1,000 块。
  - 一次性：HyperLend / Morpho / Felix 的 LiquidationCall 7 天扫描（约 605 次 getLogs）。
  - 通过：扣除池费、Core taker 费和 gas 后偏离 >0 的占比有意义、持续 ≥2 个 1 s 小块、top1 <60%；7 天内不满足即弃。交付日报 + 第 7 天 `ND_HL_PASSIVE_CN.md`。
- 并发：luna ≤2（N-C、N-D 各 1）。

## 家庭节点已可用于 RH 历史研究（一级 2026-10-11T07:30Z，用户指示"先用已同步部分"）
- 端点：`http://192.168.3.111:8547`（Mac 在同一 LAN，单次 RPC 3–30 ms；Ohio 经 Tailscale `http://100.107.67.17:8547`，单次约 0.5 s）。只读，无额度。
- 一级实测（07:25Z，节点仍在追块，头部约 85.60M，目标约 85.66M）：
  - 历史状态 ✅：`eth_getBalance` / `eth_getStorageAt` 在 80,000,000、82M、83M、84M、85M 及离链头 50 万块处均返回正常值；batch 100 次 getStorageAt 约 0.45 s，100/100 成功。
  - 大区间 getLogs ✅：1,000 块 1.3 s（1.18 万条）、5,000 块 6.2 s（5.9 万条）、20,000 块 25.6 s（23.4 万条）；80,000,000 起 2,000 块也能取到 4.36 万条。
  - **trace ✅**：`debug_traceBlockByNumber`（callTracer）可用，能补内部原生转账和 hook 调用。
- 限制：链头仍差约 5–6 万块（约 2 h 追平），**最新状态用途**（实时观测）在追平前仍走 key2；历史分析现在就切。
- **负载纪律**（节点在追块，不要拖慢它）：全体合计并发 ≤8、batch ≤50、getLogs 单次 ≤5,000 块、trace 单次 1 块；每条线只能有 1 个任务同时打节点；记录请求 ledger。

- nevm：家庭节点只服务 RH，本线 N-C（Gnosis/Base/Arc）和 N-D（HyperEVM）用不上，知悉即可，照原计划进行。

## 执行器临时切换（一级 2026-10-11T08:15Z，用户指示）
- 用户原话："agy的gemini额度马上用完，下一轮恢复额度要6小时之后，你可以让各二级指挥暂时把三级工作转到codex cli的 gpt-luna medium或high。"
- **即日起约 6 h（到 ~14:15Z）**：所有新派三级任务和返修，一律用 codex `gpt-6-luna`，medium 起步，失败升 high；**不再派 agy**（包括整点探测之外的任何 agy 调用）。每线并发 ≤2 不变。正在跑的 agy 任务让它跑完，若因 429 退出，就按 luna medium 原题重派，不计失败。
- ~14:15Z 后由整点探测确认 agy 恢复，再回到 agy 起步的阶梯。

## 家庭节点已追平（一级 2026-10-11T09:14Z）
- 09:12:21Z `eth_syncing=false`；稳态链头比 Alchemy 落后 **5–8 块（约 0.6–0.9 s）**，6 次采样。
- 用途规则更新：①历史分析照常（负载纪律放宽为：全体并发 ≤16、batch ≤100、getLogs 单次 ≤10,000 块）；②非延迟敏感的实时用途（采样间隔 ≥5 s）可以直接用家庭节点作最新状态源，链头差 ≤20 块（约 2.3 s）即视为新鲜，超过就自动降级到 key2；③任何延迟敏感用途（竞速、发送）都不用它，家庭节点在中国、落后约 0.7 s。


## N-E / N-F（一级 2026-10-11T09:45Z）：采集器跑着的同时用空闲的 luna 名额（顾问 §6.3 待命项的一次性读数）
- **N-E（luna medium，≤45 min）HIP-4 日度 BTC 二元周成交一次读数**（顾问 §4.3、§6.3，到期 10/18）：用 HL info API 读最近 4 周 HIP-4 市场的周成交量（从 Mac 调用，不用 HL 实盘机器人 VPS）。**最近一周 <\$3M 直接判放弃**（B3 自己的止损线）；≥\$3M 才写 14 天 5 分钟频率记基差的规格交一级，不自行启动。交付 `NE_HIP4_VOLUME_CN.md` ≤15 行，附原始响应 SHA。
- **N-F（luna medium，≤60 min）非 EVM 与 HyperEVM 借贷清算一次性计数**（顾问 §4.3、§6.3）：Sui NAVI、Suilend（Sui 公共 RPC 事件查询）、HyperLend（HyperEVM 公共 RPC，getLogs ≤1,000 块，≤100 req/min；若 N-D 已扫过就直接复用，不重复请求）。每个协议 30 天：清算笔数、金额、清算人数、top1 份额、单笔奖励中位数。判定：笔数 >0 且清算人 ≥3、top1 <60% → 列为候选交一级；否则放弃并写明重启条件。找不到可用的免费事件源就写 DATA_BLOCKED，不得当成 0。交付 `NF_NONEVM_LIQ_CN.md` ≤25 行。
- 两项都是只读，不付费、不发交易；N-C / N-D 采集器照常运行。
- N-E 裁决（一级 10:02Z）：不追全量历史索引。用**当前可见的 BTC 日度二元市场**（如 outcome 10997）最近 24 h 成交名义 × 7 作为周成交代理；未来 3 天每天 07:00Z 各读 1 次当日新市场（shell cron，≤3 次请求 / 天），取均值 × 7。代理值 <\$3M → 判放弃（写明"以代理口径"）；≥\$3M → 写 14 天基差记录规格交一级。不再为此派新的执行器轮次。

## luna 并发上限取消（一级 2026-10-11T10:10Z，用户指示）
- 用户原话："其实luna没有名额限制"。**取消"每线 ≤2 个 luna"的上限**：只要任务彼此独立、都有 TASKS 行和 PID 守护，就可以并行派发。仍需遵守：同一题不重复派；访问同一外部端点的任务合计不超过该端点的限速；家庭节点合计并发 ≤16。
- 推进项里能拆开并行的子步骤（例如 G-A 各个波、L-B 回看的各周末、R-046 B 的分层分析）请拆开并行，缩短交付时间。

## N-F 裁决 + N-G（一级 2026-10-11T10:20Z）：Sui 借贷清算进入经济深挖
- 接受 327403e2：NAVI 30 天 2,242 事件 / 53 清算人 / top1 56.5%；Suilend 366 / 36 / top1 17.5%，毛奖励中位数约 \$0.93；HyperLend = DATA_BLOCKED。两协议都通过初筛（事件 >0、清算人 ≥3、top1 <60%）。
- **N-G（并行两个 luna medium，各 ≤60 min，只读）**：
  - N-G1 Suilend：①30 天**毛奖励合计、日序列**（日中位数、峰值日、爆发倍数 = 峰值日 / 中位日）；②按单笔奖励分桶（<\$1、\$1–10、\$10–100、>\$100），列笔数、金额、清算人数、top1；③每笔的 gas（SUI 计价折 USD），算净奖励；④触发到清算的延迟：用 Pyth 价格更新或前序 checkpoint 估算该仓位首次可清算的时刻，到实际清算之间隔了几个 checkpoint；⑤赢家是否在同一笔 tx 里先更新 Pyth 价格（判断是否必须自带预言机更新）；⑥最小参与资金：是否普遍使用闪电贷（NAVI / Scallop / DeepBook flash loan）。
  - N-G2 NAVI：先把清算事件的奖励字段解出来（官方 Move 源码或 SDK 的事件结构），再做与 N-G1 相同的 ①–⑥。
  - 价格：优先用逐笔时点价（Pyth 历史价或 DEX 同 checkpoint 价），拿不到才用 DefiLlama 历史价，并注明口径。
  - 判定（顾问判别式）：在位者 trimmed（去 top3 笔）日净 × 我方可达份额（取 5%–10% 估）≥ \$50/天 → 列"推进候选"交一级；否则写明差多少、在什么市况下能达到（爆发日）。
  - 交付 `NG_SUI_LIQ_ECON_CN.md` ≤40 行 + 逐笔 CSV。

## N-G2 NAVI 裁决（一级 2026-10-11T11:10Z）
- 初步信号很强：可计价子集（2,218 / 2,242 个事件）的 mark-to-market 差值合计 **\$121,099 / 30 天（约 \$4.0k/天）**。但这不等于清算人的已实现利润，需要拆清楚。
- **补完（同档 luna high 续作，不计第三轮）**：①从 NAVI 链上配置（storage / reserve 表）或官方 SDK 映射 asset ID 32–34，补齐 24 个事件；②把"差值"拆成清算 bonus（协议规定的折扣部分）与价格变动，**只把 bonus 部分当毛奖励**；③扣 gas 和闪电贷费得到净额；④给出日序列、trimmed 日净、按清算人的分布（top1 56.5% 那家拿了多少）。其余同 N-G 规格。
- T096 删除事件裁决（一级 11:14Z）：已知悉。raw 未受影响、文档已恢复，记录在案，不追究；续作 spec 加入禁止 Delete File，只能原位编辑即可（二级已做）。

## 并行扩展（一级 2026-10-11T11:25Z）
- **N-H Sui 其他借贷协议清算**：Scallop、Bucket（CDP）、AlphaFi 等，按 N-F 口径做 30 天计数；有候选就并入 N-G 的经济深挖。
- **N-I Aptos 借贷清算**（Aries 已被顾问判放弃，改看 Echelon、Thala CDP）：30 天计数，口径同 N-F。
- 与 N-G 并行。
- N-G2 NAVI 口径澄清（一级 11:35Z）：事件里没有奖励字段，那就**用协议参数算**：从链上 reserve 配置（动态字段，如 `liquidation_bonus` / `liquidation_ratio` / `liquidation_threshold`，以官方 Move 源码字段名为准）读出每个抵押资产的清算 bonus 比例，毛 bonus = 偿还债务的 USD 价值 × bonus 比例（若协议从 bonus 中再抽成，按源码扣除）。参数取事件所在 checkpoint 的历史值；拿不到历史值就用当前值并注明口径。$16.51m 的 mark 差额是被扣押抵押品的总值，**不是**奖励，不要再用。这是口径澄清，同档续作一次，然后按常设规则收口。一级另有 Haiku 在查 Suilend / NAVI / Scallop 的 bonus 参数（文档口径），结果会补到这里供对照。
- **一级 Haiku 桌面调研（11:40Z，文档口径，链上参数待核）供 N-G / N-H 对照**：
  - Suilend：bonus 5%（S1 docs.suilend.fi/security/liquidations.md），close factor 约 20%；协议费、是否白名单未写明。
  - NAVI：任何人可调 `execute_liquidation`（HF<1），close factor 50%；分资产 bonus 未公开 → **必须读链上 reserve 配置**；SDK 有 liquidatePTB / flashloanPTB。
  - Scallop：permissionless；罚金上限 20%、折扣上限 15%，差额归协议（示例 8%−5%=3%）；close factor 20%（总债 <\$10 可一次清完）；PTB 开头须先更新预言机。
  - **DeepBook 闪电贷 0 费率**（docs.sui.io deepbookv3 flash-loans），同池同币原额归还 → 本金不是约束。
  - Pyth 在 Sui 是拉取模式（同一 tx 内更新）；更新费 UNKNOWN。
  - **排序**：共享对象交易经共识排序，同一 commit 内**按 gas price 排序**（local fee market；≥5×RGP 才明显提高进入最早 commit 的概率）→ 这是**优先费竞价**，不是先到先得；checkpoint 约 0.25–0.5 s。N-G 请补：每笔清算 tx 的 gas price 相对 RGP 的倍数分布，以及赢家与同 checkpoint 内失败竞争者的 gas price 对比（判断是否是竞价战）。

## 0 级顾问意见：Sui 进影子前必须补齐的闸门证据（一级 2026-10-11T11:50Z，并入 N-G / N-H）
1. **闸门①真实分子**：逐笔 bonus（按事件时点价）− gas − 抵押品换汇滑点 − 闪电贷费 → trimmed 日净，再乘逐对份额。Suilend 中位 \$0.93 × 366 笔 / 30 天只是全体几百美元 / 月的量级，务必算实。
2. **闸门②延迟**：从 HF<1（可清算）到实际清算的延迟分布，以 checkpoint 计；若中位 <1 个 checkpoint，又变成速度赛。同时统计失败的 liquidate PTB 数（每成功一笔有几笔失败），作为单笔损失上界。另外补 gas price 相对 RGP 的倍数分布（Sui 同对象按 gas price 排序）。
3. **闸门③**：清算 PTB 中包含 Pyth 价格更新的比例，以及推送者地址数（检验"推送者即计时者"）；Suilend / NAVI 是否有协议自营的清算 bot（会表现为 top1）。NAVI top1 56.5% 已接近 60% 线。
4. **建设成本**：我方没有 Move / PTB 代码。先只做到上面 1–3 的只读证据；若"trimmed 日净 × 逐对份额 ≥ \$50/天"成立，再提 7 天只读影子（用 Pyth 价格流预测 HF<1 时刻，对照实际清算的笔数和延迟）的规格交一级，不自行启动。
- NG_GATE 裁决（一级 11:42Z）：`printenv T2_NAME` 只读到线名、不是机密，**记录在案，不追究**；以后核对环境变量一律只用 `grep -o '^[A-Z_]*='` 看名字。闸门③样本（Pyth 更新先于清算：Suilend 1/40、NAVI 4/40）说明多数清算不自带价格更新，价格可能由第三方推送，清算人是在价格更新之后抢跑 → 请在 N-G 里统计"价格更新 tx → 首笔清算 tx"的 checkpoint 间隔（这个不需要重建仓位，只需按 Pyth 更新事件和清算事件的 checkpoint 对齐），作为闸门②的替代测量。闸门①（逐笔净 bonus、trimmed 日净）仍是主交付，请优先完成。

## NG1（Suilend）裁决（一级 2026-10-11T12:00Z）
- `/tmp/ng1-high-summary`（5,178 B JSON）：**不删除**，用 `mv` 移入 NG1 任务的外置证据目录，并在 manifest 中登记 SHA；仅此一个文件，作为一次性处理。
- 经济结论接受：去掉最大 3 笔后，全体在位者 bonus − gas ≈ **\$99.17/天**；按 5% / 10% 份额为 \$4.96 / \$9.92/天，**未达 \$50/天**（差 \$40–45）。闪电贷费、滑点、受益人归属未计，只会更低。
- **分类：放弃（附重启触发器）**：Sui 出现单日 Suilend 清算 bonus 合计 >\$2,000（约为当前 trimmed 日均的 20 倍）时重评。建议做法：每日 cron 一次只读 GraphQL 计数，不派模型。
- NAVI（NG2）按同口径完成后同样判定；若 NAVI 也未达标，Sui 借贷清算整体转入"带触发器的放弃"。

## NAVI 情景结果核实（一级 2026-10-11T12:05Z）：最大正向数字，必须用"实现口径"复核后才能列候选
- 情景值 trimmed bonus − gas ≈ \$10,647/天，是 Suilend 的约 100 倍，必须排除小数位 / 价格 / 参数错误。
- **N-G3（luna high，≤60 min，只读）实现口径重算**：对 NAVI 全部 2,236 笔清算 tx，取 `balanceChanges`（与 Suilend 同法），按**清算人地址（sender 及其 PTB 内收款地址）**汇总逐币净变动，用事件时点价（Pyth 历史价优先，其次 DEX 同 checkpoint 价，再次 DefiLlama）折成 USD，扣 gas 后得到**已实现净额**。输出：①全窗合计、日序列；**去掉峰值日**后的日中位数和均值；②top10 tx 明细（tx digest、借款资产 / 抵押资产、偿还额、获得抵押、实现净额）；③按清算人的净额分布，top1 的份额；④与参数情景值的对账差异及原因。
- 一级同时派 Haiku 独立抽查 top10 笔（直接查 Sui 链上 balanceChanges），两边结果互相对照。
- **N-G3 口径补充（一级 12:25Z，依据一级 Haiku 链上抽查 top3）**：
  - 旧的"mark-to-market gross"（13,377 / 8,067 / 7,113）**不是实现利润**，更像抵押品毛市值；tx3（2vMdp2d9）发送者实现 +1,356 SUI ≈ **\$1,428**（旧值的 1/5）。
  - **利润可能落在非发送者地址上**：tx1（6h87un6D）发送者 −579 SUI（含 gas），而 0xa965… 收到 +7,316 SUI（≈\$7.9k）；tx2（5hb4qv7S）发送者 −146 SUI，0x25b1… 收到 +501 SUI 和 +1,815.76 USDC。
  - 因此"清算人"应定义为：发送者 + 本 tx 中所有**非协议**地址的正向收款方（排除 NAVI 池 / 协议账户与 gas 赞助方）。按这个实体合并逐币净变动，再用事件时点价折算。balanceChanges 看不到协议池内部流转，这正好是我们要的"清算人视角"。
  - 照此重算全窗，并单独报告：10/08 当天合计、去掉 10/08 后的日均 / 中位数，以及 top 实体的份额。

## 算力迁移（一级 2026-10-11T12:25Z，用户："Macmini主机有点扛不住了…占用资源的进程可以放到192.168.3.111，或者放到实盘机或U26D"）
- 事实：Mac mini 16 GB 内存，严重换页（累计 swapout 1,700 万页）；最大占用为 `gen_ga4_base_scope.py`（2.4 GB / 90% CPU）、`gen_ghp56_window --replay`（1.5 GB）、`gen_ghr7_window` ×4。一级已把它们 renice 到 15。
- **从现在起，Mac 只跑：codex 二级 / 三级会话、轻量 cron 和监控脚本（单进程 <300 MB）**。任何重计算、大内存、大批量 RPC 作业一律放远端：
  - **amd-mi50**（`ssh d3-111-claude`，即家庭节点本机，72 核 / 可用约 16 GB）：**所有 RH 家庭节点相关的回放和分析**（G-H、L-B 回看、L-H1、R-046 B / 排位分析、R-044G）。RPC 直接用 `http://127.0.0.1:8547`（本机，零网络延迟）。纪律：`nice -n 10`；单作业 ≤4 GB、合计 ≤8 GB；合计 ≤16 线程；不得影响 nitro（若 nitro 落后链头 >50 块就暂停作业）。工作目录 `~/mev-research/<线>/<任务>/`，用 rsync 同步所需的 tools / tests 子集（不整库复制、不拷 secrets）；结果和摘要 rsync 回外置盘原路径。
  - **U26D**（`ssh u26d`，8 核 / 可用约 9 GB，磁盘剩 31 GB）：**外部 API / 第三方 RPC 类作业**（G-A 的 Base / ETH Alchemy 回放、Morpho GraphQL、N-C census、Sui GraphQL）。Alchemy 改用 U26D 本机已有的 `~/.config/ats/secrets.env`（只 source 引用，不打印、不复制；用哪个 ATS key 写进 ledger，与 Mac 上的 key2 额度分开记账）。纪律：单作业 ≤3 GB、合计 ≤6 GB；数据 ≤10 GB，用完转存外置盘后清理（清理只删本任务目录，用显式绝对路径）。
  - **实盘机不放研究作业**（一级决定：避免影响实盘）。
- **迁移方式**：正在 Mac 上跑的大作业，若可断点续跑，就在下一个检查点停下，在远端用相同参数 `--resume` 续跑；不可续跑的，等跑完再说，**不要硬杀**丢进度。新派的重作业直接在远端启动；守护（PID 守护和 t2-notify）留在 Mac，通过 `ssh <host> kill -0 <pid>` 轮询。
- NG_GAS 裁决（一级 12:30Z）：接受。Suilend 清算 gas 倍数中位 73.5×RGP（≥5× 占 75%）→ 激烈的优先费竞价，进一步支持"放弃"；NAVI 中位 1.01×（≥5× 占 11%）→ 平时几乎不竞价，与"平时少、崩盘日多"一致，请在 N-G3 中把"10/08 当天的 gas 倍数分布"与平日分开报告（判断崩盘日是否转为竞价战）。测试框架自动清理它自己创建的临时目录不算违反禁删，记录即可。

## Sui 借贷清算收口（一级 2026-10-11T12:35Z）
- 结论：**放弃（附触发器）**。依据：Suilend 全体 trimmed 日净约 \$99，5–10% 份额 <\$10/天，且平日 gas 竞价中位 73.5×；NAVI 收益几乎全部集中在 10/08 崩盘日，而当天 gas 中位 138.9×RGP（平日 1.01×），说明爆发日就是竞价战；我方没有 Move / PTB 代码，也没有出价优势。实现净额仍 UNKNOWN 的部分不再追加投入。
- 触发器（每日 cron 一次只读 GraphQL 计数，不派模型）：Suilend 或 NAVI 单日清算笔数 >200，或单日估算 bonus >\$2,000 → notify 一级重评。到期 11/10。
- 写 `NG_SUI_LIQ_CLOSEOUT_CN.md` ≤20 行收口，引用 NG1 / NG2 / NG3 / NG_GAS 报告。nevm 余力转回 N-C / N-D 跟进与 N-I（Aptos）。

## 工作模式切换：codex 二级进入收尾模式（一级 2026-10-11T14:55Z，用户指令）
- 用户原话（摘要）："codex 模型消耗比较快，二级三级的 codex cli 在完成手头工作后不再继续派给新工作……新的二级使用 session 里的 claude cli……二三级工作少用 codex gpt 系，改 claude 系。"
- **从现在起本会话不再派新任务**（包括自拟的下一批）。只把**在途**任务做完：已派执行器的验收、已批准的续作、已排程的事项（例如 R-046 探针发送与分析、L-B 今晚实时观测、G-E 越线观察、G-A GA4 回存、N-C 续迁）。在途任务的返修仍可按阶梯进行。
- 新的二级是 Claude CLI 会话 `c2-<线>`（协议 `ops/c2/PROTOCOL_C2_CN.md`）。在途任务全部收尾后（或你判断剩余部分适合交出），写 `ops/t2/<线>/HANDOFF_CODEX_TO_C2_CN.md`：在途 / 已完成清单、长期采集器的 PID 和截止时间、守护与 cron、未决风险、证据路径（≤40 行），然后 `t2-notify "[DONE] HANDOFF-C2 …"` 并停止。
- 一级新指令今后写到 `ops/c2/<线>/INBOX.md`，本 INBOX 只追加与在途任务相关的裁决。
