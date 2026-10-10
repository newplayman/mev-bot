unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是t2-liq的三级执行器，R044离线准备，当前agy gemini-3.8-flash-high，spec更正同档重派，失败计数0；准备期限2026-10-10T16:04:35.904820+00:00，60min（不含根启动的900s冒烟和7200s影子运行）。CWD只在自己的worktree；不改他人分支。不做真实交易、签名、下单，不加载/读取/打印/复制任何钱包私钥；不设置RH_LIVE_ARMED、不碰LIVE_STOP。只用rh-engine shadow子命令，严禁run或live。禁止删除/rm/reset/forcepush、systemd/cron/节点服务/路由改动，不碰18.191.158.48。只允许Ohio3.18.104.246读取公开状态和部署研究文件，SSH引用~/.ssh/aws-rh.pem；禁止读取钱包文件。用户允许Ohio~/rh的现有输入只读副本，优先本地归档；严禁修改Ohio~/rh。本task数据、tmp、cache、构建都外置盘，不往Mac主盘写大文件。新Ohio目录只能/home/ubuntu/ohio_research/r044-shadow/<run>/。
共用资源合同：第三方免费RPC，全部请求（包括批量元素、初始化/复核/事后）合计≤10rps，要求根可审的统一gate（滚动1秒总量≤9，留安全余量）。429或JSON报quota/额度错误立即锁存停止全任务并notify；不自动换端点绕过额度、不付费。key只环境/文件引用，不入命令行/日志/报告。只公开官方RPC优先，不主动配置付费API。不得启动真实feed（可选项本轮默认不用，feed-arrival字段UNKNOWN）；无需碰liq-feed.lock。新WS订阅/HTTP轮询是第三方状态源，须受gate记账；push事件仅统计，不虚构RPC调用量。
现有材料：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/T4B_ENGINE_TRI_CN.md、T5A_RUST_HOOK_MODELS_CN.md；输入候选ops/tri3/data/inputs/tri3_focus_watchlist.json、tri3_focus_pair_persistence.json、rh_tax_probe_cache.engine.20261006a.json、pair_persistence_all3_f7976d5.json、census_watchlist_p3.json；/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T004-logs/inputs/rh_tax_probe_cache.engine.20261008a.json。旧输入必须记录生成时间/mtime/链上block覆盖、SHA和freshness，不能将旧tax视为当前已证实。缺可信tax/hook/state fail-closed；第三方readonly重建遵守统一gate。
原始输入和证据只读，输出OUT_DIR=/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R044/<A或B>。小脚本/报告/索引进repo。完成commit只自己的路径，写首行[DONE]/[BLOCKED]的中文REPORT，给测试原输出、SHA、文件实际存在、gitstatus、未决项。数字来自数据，不能先写结论。准备任务到期/worker退出独立PID守护通知根，不能靠自己自报。长跑必须根自己起：你只交脚本+RUN_PLAN+冻结pack，不自己后台跑900s/7200s，不模型常驻等数据。完成本阶段立即退出。
反造假三条原文：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

# B：事后对照分析实现与预注册口径（数据未跑完，先prepare，不能虚造研究结果）
CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r044-analysis-b，branch liq/r044-analysis-b，base a6253a63。允许只读A tree /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r044-shadow-a 以及gitshow选定候选engine的decision schemas。参考P3 census/opstri3已有普查定义，核clock、basequote/gas、persist/tax与tri_decisions字段。不要等待A或最终2h，先交可在根得到raw后自动执行的分析pack+fake tests+DATA_CONTRACT，样本未采集的汇总写PENDING而非零值成功。
逐decision两腿/tri3先规范化真实token闭合循环/方向/amount/池身份（V4 manager+poolId），同hash/同block/同loop去重，记录triggerblock N、detectUTC/mono、feedUNKNOWN（本轮默认不连feed）、estimatednet和gas/tax未知，stateblock/time/corpus出处。groundtruth：N..N+3块receipt+Swap日志完整覆盖；仅同池或出现Swap不等于同一套利机会，必须闭合token流/方向、原始receipt成功、可区分router普通用户流。对手重复sender只候选，实际环路交易从receipt/log证；实际净利用净现金/资产delta减gas/fees/tax、跨asset留token向量或以同block有依据价格折算，缺flashloan/外部transfer/税信息标UNKNOWN而不按0。
阳性定义预注册：决策可执行且净利>0、state/tax/gas完整；若无人执行不能直接误报，必须用当时状态/后续N+1状态重新计算证明不可执行/过时/成本错；未证实分类UNKNOWN。命中率与precision/recall分子分母明示，false negative从相同观测universe（watchlist两腿+三腿可覆盖池、同一时窗）独立receipt/log census发现对手已执行但无同loopdecision；排除hooked V4/缺状态/未遍历池单列OUT_OF_SCOPE，不将受限候选集当全链漏报分母。反向census不能仅查询decision相关池，否则无法估漏报。若免费RPC/数据不够，给覆盖率和UNKNOWN。
对每候选按已测N+1模型：机会首次形成区块、我方detect与对手receiptΔblock/idx、在N+1我方预测前状态重放（只有blockend状态时无法证明blockmid可执行则UNKNOWN）。计算有依据的可达净利下/上界（完整可达0或有证据净利的下界；不把名义机会当已成交）；按真实有效观察时长外推/天注明非保证/非实际盈利，小样本DEGENERATE，无未来信息充当detect时state。与对手lag分布比较。
你准备的RPC采集器只能连接A统一gate，默认不允许直接publicRPC；预算总≤10rps、429/额度锁存停止共享任务。现在只假服务器和已有localarchives，不自启全链新批量普查。ROOT /ops/t2/liq/T001/R038-LIVE-EVIDENCE/和R041及外置R042可用于fixture原receipt，不用新feed/交易。
交tools/r044_match_analysis.py及独立采集plan，schema/CSVJSON逐decision和reversecensus、summaryPENDING与metricsformula说明、tests（同池非环路不匹配、tri方向、hookpoolID、dedup、unobserved不算FP/FN、stale/费用未知、N+1因果与采样边界），READY.json/RUN_PLAN根完成2h后能跑，报告首行[DONE] B准备完成但尚无研究结果。commit自己的脚本/小索引/报告，不修改A。

## 第2档执行（首档plan-only交付失败）
首档flash-medium于15:11:15Z exit0仅计划，没有脚本/tests/READY或新commit，交付不可用。依用户阶梯v2升agy gemini-3.8-flash-high一次，工具mode accept-edits。用户已授权实现，立即做代码+实际fake测试+合同/运行pack，不要再停下等批准或只交计划。原16:04:35Z总准备截止不变。保留原数据限制，不自跑新批量RPC或长跑。
首档计划中的风险纠正：对手实际已赚净利不证明我方N+1仍可取得，不能作为我方可达净利下界；我方下界只有N+1到达位置之前的因果状态与有效费用证明可实现时才可正数，否则0或UNKNOWN。名义报价也不是无条件上界：缺税/gas/规模/状态可执行性时不能断言上界可靠。Precision/recall只能在明示完整观察且可判定的分母中计算，未观察/UNKNOWN不能填0。匹配与reversecensus以真实engine字段为准，不编造通用字段然后假装能接A。A尚在准备，请独立读取ff85a942 decision/tri schema，可先做冻结contract并列出双方待对齐项，禁止整段等待A。

## 一级15:15Z最终计数裁决（覆盖旧失败/升级叙述）
A/B之前medium plan-only和本次替换均属spec问题，不算执行器失败；失败计数归零。当前flash-high同档重派，accept-edits直接执行完整准备，必须交代码、实际测试、就绪运行包；A还必须交真实aarch64二进制。不要请求Proceed/计划审核，已有用户授权。原16:04:35Z准备截止保持，长跑根启动。原日志/缓存/代码全部保留，不能删除。

# B flash-high验收FAIL → codex gpt-6-luna medium（第1次，原deadline16:04:35Z保持）
CWD现为wt-liq-r044-analysis-b-luna，branch liq/r044-analysis-b-luna，base9e22a586。原稿保存，修复你自己的树，不改旧B/A分支。你是实现执行器，不是只复述代码审查；交真正能接rh-engine shadow的分析+采集pack，完整完成以下阻断。当前A有效进程18309，仍在准备；不碰它。
原9tests PASS，但根真实反例：
B1 evaluate_decision_match只比较set(pools)，反向token流与方向也判TP。必须验证闭环token/方向/顺序（允许同向循环轮转等价但不是反向），同池组合候选单列不算TP。
B2 extract_arbitrage_txs把任意2个不同池Swap直接is_closed_loop=True，全zfo硬写True、tokens空。严格解析signed amount/event实际token0/1（metadata source明确）、V4manager+poolId；无法证明闭合者UNKNOWN非groundtruth，普通多跳router不能判套利。
B3 int(block['number'])/txIndex/gasUsed碰原始JSONRPC '0x64'直接ValueError。支持raw hex及int，坏格式显式计错误/覆盖缺口，不默默吞JSONL坏行；added E2E必须使用raw canonical RPC格式。
B4 两腿缺token信息用0x...1/2填充、zfo硬写[True,False]，收益positive就state_complete，recv_ns当detect；三腿schema未核raw engine还只按cycle object解析。必须核ff85a942真实serializer字段（gitshow rh_engine/rh_tri +现有归档），metadata确定真实token/方向，否则UNKNOWN/no match。defrozen A-B字段包括A将加block_arrival_mono_ns/decision_ready_mono_ns仪表，不使用block_ts或recv_ns冒充detect。
B5 matched分支不查state/tax/gas/net>0先TP。阳性严格可判定分母；receipt成功同池不能跳过未知成本。FP只有因果重算证明unviable时才可判，不要造FP=0推precision1。recall分子要groundtruth独立去重，不用decisionTP数量（多decision匹配同tx、跨timefalseFN）；完整observed_universe/coverage时钟manifest明确、不完整不能VALID召回。
B6 --gate-url CLI从未使用，无采集脚本，只计划；--tax-cache/persistence仅算SHA不进scope。实现真正可执行只读collector，仅A localhost统一gate允许eth_getLogs范围分页及候选txreceipts、必要blocks/metadata；不能通过直连public绕限额。反向census从全实际watchlist池整个run时窗独立getLogs，不仅决策N..N+3；覆盖/hook/state/跨窗口缺失单列OUT_OF_SCOPE/UNKNOWN。Hooked如果未建模即使在watchlist也不得进scope。某V4manager缺poolId不兼容退化成address。
B7 net_token_deltas写TOKEN_DELTA_UNKNOWN:0是伪数字。实际现金流Transfer和Swap分别账，完整token vector（未证资产/费用UNKNOWN，不填0）。没有可折USD的同block依据就保留向量/UNKNOWN。对手利润不得当我方N+1下界；我方N+1因果重放没证据则UNKNOWN/保守0，不出虚假正日化。decimal金额精度保持，不float损wei。
B8 RUN_PLAN必须能实际执行collector→analysis，缺必需原始文件时run不能COMPLETE/成功指标，返回BLOCKED/PENDING且coverage flag。修改tests不要仅跟实现；加真实serializerfixture E2E、反方向/非闭合多跳/坏原始hex/坏JSONL缺coverage/同hash多decision去重/hook在watchlist仍excluded/receipt无token证明不能groundtruth/缺税state匹配不得TP/没有采集输入run BLOCKED。
验收的根反例工具可重写在自己tests；原case方法测试头说方向反转但实际上没有reversecase，不能照抄描述。尾部硬codedpositiveverdict禁令仍适用。
原worker9e22a586交付部分可复用，但READY状态必须重新核。所有网络测试fake服务器、真实输入仅已有本地归档；不连feed，不加载key，不启动长采集/后台模型。collector长跑交RUN_PLAN由根安全审后启动。原准备总预算截止16:04:35Z，完成commit及REPORT-R044B-LUNA.md、READY/RUN_PLAN和测试原输出，根有界PID守护已挂。时间不足就交确定能用的部分及阻断，不伪造全面就绪。
