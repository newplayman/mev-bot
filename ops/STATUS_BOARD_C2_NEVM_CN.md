# 状态板（c2-nevm）

| UTC | 谁 | 事件 |
|---|---|---|
| 2026-10-11T14:46Z | C-000 接手对账 | 只读核实PID/交接文件；未派活未发信号 | REPORT-C000.md；NC 94955/94956、ND 94495-7、NE 62104、Sui 53542/3 均存活 | DONE_WAIT_INBOX | NC迁移未完成(无ENDED.json)；守护通知旧路由需一级转c2 |
| 2026-10-11T15:13Z | C-001 启动 | N-J 选 Morpho Midnight + JustLend SBM V2(Term V2 有团队 backstop 清算人、Powfi 无公开资料,作后备);agy medium 各一,守护改独立 .sh | NJ_MIDNIGHT PID19005 / NJ_JUSTLEND PID19022,60min;NC controller 94956 仍在 SHA 校验(U26D snapshot_final 956MB);ND 首份日摘要待 10/12 06:45Z 后(day0 尚无 daily 文件) | RUNNING | ops/c2/nevm/TASKS.md |
| 2026-10-11T17:40:28Z | 实盘机迁移通告(一级17:50Z) | 已读:新机18.188.1.151,旧机3.18.104.246勿访问,feed闸门前禁连官方feed;本线(nevm)不触实盘机/feed/RH,仓内0处引用旧IP(仅INBOX通告) | 无需动作 | ACK_NOT_APPLICABLE | INBOX 末节 |
| 2026-10-11T18:07:38Z | C-002 裁决接收 | 一级/用户裁决=低成本待命,不写Sui交易代码;触发器=NAVI单日现金流估值>\$5k(笔数阈值对NAVI无效:10/08仅111笔但\$49k);派NAVI_TRIG编码,验后U26D/Mac调度到11/30 | NAVI_TRIG agy PID 96186 | RUNNING | TASKS.md |
| 2026-10-12T09:22:00Z | tmux重启接续 | git恢复,已提交NC判定/LP撤池修正;U26D Base/Arc/Monad/HL 均在stage2(HL 4200/4216,Mon 4000/4097,Arc 1200/1207,Base 1000/1667),base2(00Z补窗)在跑;NDS重派agy;N-E 10/12读数=$22k/周(放弃倾向) | 待:Arc/Mon/HL出齐后判定(含手验) | RUNNING | REPORT-NC_VERDICTS.md |
| 2026-10-12T12:30Z | C-003 体检整改 | N-C: HL/Mon/Arc 放弃(日净$22/$4/≈$167,阶段1-2完整);base2缩2窗续跑;N-D: NDF验收,7天采集重启10/12 12:17Z,终判10/19;NAVI新tmux重启;T108待一级重启 | | DONE | REPORT-C-003.md |
| 2026-10-12T17:50Z | c2-nevm 接续:PID 全核对存活;base2 首窗验收(<$150/h 孤例);PulseChain 次级普查已起(U26D);Polygon/Avalanche 待其完成后依次排 |
| 2026-10-12T19:45Z | base2 次窗验收→Base 放弃定案;PulseChain 中期 ≈$545/日(trimmed,刚过线,top3 81%),阶段3 跑完 ETA 20:40Z;ND-F 10/12 net>0=0 |
| 2026-10-13T03:10Z | Polygon 终判放弃(top1合约0.89,≈$20/h);Avalanche 已派 agy,次级普查队列最后一条 |
| 2026-10-13T05:29:52Z | codex 接续：交接 PID 核验存活；NRF luna-high5516+守护6043；N-E新口径准备完成；AVAX/ND-F续跑 | REPORT-C004-RESUME.md |
| 2026-10-13T05:34:23Z | C005执行层调整：NRF5516完成即止；下一轮新任务agy medium，失败一次才high，不可用ESCALATE | REPORT-C005-EXECUTOR-SWITCH.md |
| 2026-10-13T05:44:36Z | NRF初轮PARTIAL：六链原子可行UNKNOWN；RPC重复/可能预算超限ESCALATE；N-R库存列纠正；agy medium26678纯离线二轮复核在跑 | REPORT-C006-NRF-ACCEPTANCE.md |
| 2026-10-13T05:57:10Z | NRF二轮最终PARTIAL/UNKNOWN，不立项；Polygon>=48/间隔0.579s违规已证ESCALATE；接续NDF合并日报agy medium43369+守护43993 | REPORT-C007-NRF-FINAL.md |
| 2026-10-13T06:21:51Z | ND-F两段当日快照验收：截至05:55:52Z，1916记录/1905新鲜有效/正0；有效测量gap15.4min；7天采集继续，07:00/07:10Z槽位待到期 | REPORT-C008-NDF-DAILY.md |
| 2026-10-13T07:51:07Z | NAVI10/12触发$6402.06评估已派agy medium18303；T108初查50+3页尾正常，完整性审计18446在跑；守护18624/18740 | REPORT-C009-NAVI-T108-DISPATCH.md |
| 2026-10-13T08:00:33Z | T108今日槽位验收：14raw/SHA/UTC/分页完整，Suilend10events/7tx、NAVI53/53tx；估值UNKNOWN；NAVI经济性18303仍跑 | REPORT-C010-T108-ACCEPTANCE.md |
| 2026-10-13T08:07:56Z | NAVI初轮TRIGGERED$6402.06复算通过；经济结论有gas双扣/伪成本等一次失败，升agy high28998/守护29329二轮；可达净收益/本金暂UNKNOWN | REPORT-C011-NAVI-FIRST.md |
| 2026-10-13T08:21:14Z | NAVI触发两轮收口：69raw hash/复算通过，cashflow$6402.06已含gas；我方可达净收益与token本金UNKNOWN；结网基建0至11/30/执行待命。AVAX/ND续跑 | REPORT-C012-NAVI-FINAL.md |
| 2026-10-13T10:45:01Z | AVAX3823134请求预算40000停止exit1，无最终result；N-R维持UNKNOWN待命；派agy medium20080/守护20359离线核验完整子窗，不新增RPC | REPORT-C013-AVAX-BUDGET-STOP.md |
| 2026-10-13T11:14:08Z | AVAX初验：stage3缓存17937/21622=82.96%、506失败gas1.3886AVAX复算通过；净额UNKNOWN，经济/续跑方案medium失败一次升high36082/守护36402，无新RPC | REPORT-C014-AVAX-FIRST.md |
| 2026-10-13T11:45:51Z | AVAX high grpc断连；落实一级11:42Z：短单agy medium S1 68485/守护69210与PLAN68966/69335，20min上限；82.96%/506已证保留、净额UNKNOWN | REPORT-C015-AVAX-SHORT-DISPATCH.md |
| 2026-10-13T11:58:29Z | AVAX短S1样本验收，S2 medium77114/守护77578离线full在跑；PLAN脚本/hash/账本核准，累计40k→55k(+15k)待一级批准，未启动 | REPORT-C016/C017 |
| 2026-10-13T12:10:21Z | C01755k获批新增单worker/第六429403暂停，START85566/87442补安全闸门后启动；S2离线278preprice样本验收，S389525/90961冻结汇总 | REPORT-C018/C019 |
| 2026-10-13T12:21:48Z | S3冻结308循环/278preprice复跑通过、净额UNKNOWN；C017真实续跑PID1747294/child1747339/guard1775179+Mac2825，ledger40000→40758/55000；守护路径已修正，ND-F继续 | REPORT-C020/C021 |
| 2026-10-13T12:57:36Z | NE预备27195/27370与Gnosis三问27205/27375已派agy medium零RPC短单；AVAX44270/55000，采集/守护存活无熔断；明日NE watcher62104存活 | REPORT-C022/C023 |
| 2026-10-13T13:05:07Z | N-E数字账验收：两日1h proxy复算通过，已知研究年成本0、全链全部策略收益/专用执行成本UNKNOWN，明日槽位PENDING，无关停依据 | REPORT-C024-NE-PREP-ACCEPTANCE.md |
| 2026-10-13T13:06:33Z | Gnosis14窗/6169循环复核：去尖峰小时中位$0.03134；研究固定年成本0，库存与我方年收益UNKNOWN；gas原回执极值通过，维持待命 | REPORT-C025-GNOSIS-RECHECK-ACCEPTANCE.md |
| 2026-10-13T13:07:38Z | 两短单验收完毕；AVAX守护复核ledger45455/55000，无熔断；NE明日槽位/ND七天窗口在途 | REPORT-C024/C025/C026 |
| 2026-10-13T13:31:41Z | AVAX C01713:26Z采集COMPLETE，ledger47377/55000/+7377，SHA匹配；fee仍PARTIAL/全扣净UNKNOWN；派agy medium51150/51670零RPC短审 | REPORT-C027-AVAX-C017-COMPLETION-FIRST.md |
| 2026-10-13T13:43:07Z | AVAX独立审计通过：21622块/556唯一失败/1.612489749AVAX费，307循环差分闭合；局部-$13.8063复算，全扣/我方收益UNKNOWN，保持待命；接ND-F健康 | REPORT-C028-AVAX-C017-OFFLINE-ACCEPTANCE.md |
| 2026-10-13T13:44:16Z | AVAX审计收口后接ND-F健康：collector3769684/RSS34MiB继续更新；派agy medium62620零RPC20min日内有界快照，不作七天终判 | REPORT-C029-NDF-HEALTH-DISPATCH.md |
| 2026-10-13T13:48:38Z | 新回退令已记录：agy同任务断2/本线1h断>=2→codex luna high；质量仍medium→high。近期短单无断线签名，ND-F62620/63359继续 | REPORT-C030-AGY-DISCONNECT-FALLBACK.md |
| 2026-10-13T13:54:03Z | ND-F修正13:44Z快照3649records/3637fresh/1正19.414bps，continuity UNKNOWN；有效段间gap15.4min；实际Core金额分母复算通过，接专项 | REPORT-C031-NDF-HEALTH-ACCEPTANCE.md |
| 2026-10-13T13:55:39Z | 日内健康验收后接正样本专项：agy medium72893零RPC20min；核首book旧/重取时序、Core实际金额200.594费用分母与双腿本金，不提前终判 | REPORT-C032-NDF-POSITIVE-DISPATCH.md |
| 2026-10-13T14:06:08Z | ND-F正样本算术通过但medium因果失败：Quote固定旧块/prequote age，不可称旧Core配新DEX；升agy high79267/79687零RPC20min补raw核证，收益仍UNKNOWN | REPORT-C033-NDF-POSITIVE-FIRST.md |
| 2026-10-13T14:17:55Z | ND-F正样本两轮收口：状态时差1.347s，发布age80.73s；source pin链通过/raw UNKNOWN，名义差0.389427quote非可达收益；接离线publish-age分母诊断 | REPORT-C034-NDF-POSITIVE-FINAL.md |
| 2026-10-13T14:20:14Z | 接新任务离线发表年龄分母：agy medium88638/88964，零SSH/RPC20min；固定前缀与旧3642数值分母对齐，不第三轮wire核查，不动collector | REPORT-C035-NDF-PUBLISH-AGE-DISPATCH.md |
| 2026-10-13T14:33:18Z | ND-F诊断验收：发表新鲜548/3642=15.05%，原正测量发表age80.73s/发表新鲜正0；不作路线证伪，接NE明日离线终裁预演 | REPORT-C036-NDF-PUBLISH-AGE-ACCEPTANCE.md |
| 2026-10-13T14:35:07Z | 发表年龄诊断验收后接NE终裁离线预演：agy medium1306，零RPC20min；旧ABANDON_PROXY不作新终裁，62104继续等明日槽位 | REPORT-C037-NE-FINAL-REHEARSAL-DISPATCH.md |
| 2026-10-13T14:54:18Z | NE1306首次grpc断线无交付，已ESCALATE记录；原档medium13610零RPC15min重派，若再断直接luna high，不算质量失败 | REPORT-C038-NE-TRANSPORT-RETRY.md |
| 2026-10-13T15:06:29Z | NE重试交付但验收护栏失败：旧日可冒充新槽、缺成本默0已复现；fixture删除分支移除并记录硬线问题；升high28045零网络15min修，读数保持PENDING | REPORT-C039-NE-RETRY-FIRST-QUALITY.md |
| 2026-10-13T15:21:24Z | NE预演canonical验收：日期/price/candles/UNKNOWN账guard及保留fixture通过；2/3槽PENDING，成本年0仅研究/收益UNKNOWN；不授权关停。日槽/ND七天继续 | REPORT-C040-NE-FINAL-REHEARSAL-ACCEPTANCE.md |
| 2026-10-13T16:17:17Z | 用户止线落实：AVAX/NR/NRF停止续作；旧NAVI/T108月跑已退出。只保留NAVI1天84033/85339、ND半天修复84023/85324（双机截止guards）、NE10/14 07Z终裁。不开新线 | REPORT-C041-USER-STOP-RESIDUAL-LIMITS.md |
| 2026-10-13T16:28Z | ND/NAVI medium初验均PARTIAL、各一次质量失败；agy high2686/2696，守护6907/6915约16:40Z硬限。ND纯离线，NAVI实际public≤10计入600/day；原止线决定和总截止不变 | REPORT-C042-ND-REPAIR-FIRST.md；REPORT-C043-NAVI-ONE-DAY-FIRST.md |
| 2026-10-13T16:34Z | ND-F两轮未实现可执行报价，按用户限时修复否则停收口；旧collector及包装ps无行，0新增smoke RPC。测试自动清理违约已上报，原件隔离保留；NAVI/NE仍在途 | REPORT-C044-ND-REPAIR-FINAL-STOP.md |
| 2026-10-13T16:38Z | NAVI实际9probe SHA/ledger通过，HF延迟/全网失败UNKNOWN；接同一天sender/PTB局部测量agy medium14483/14630，≤50新增同600账。ND已停退出通知符合预期，不重启；NE07Z在途 | REPORT-C045-NAVI-PROBE-ACCEPTANCE.md |
| 2026-10-13T16:52Z | NAVI已知5sender当天56tx/10显式失败/5含exact清算MoveCall，原始分页/SHA均核；总API15/600。HF缺口最后≤8只读核验agy medium31429/31733；之后收口待命，全网UNKNOWN | REPORT-C046-NAVI-DAY-CAPTURE-ACCEPTANCE.md |
| 2026-10-13T17:10Z | NAVI唯一一天只读任务PARTIAL收口待命：已知56tx/10失败/5含NAVI清算MoveCall，HF首次破1延迟及全网失败UNKNOWN；22calls实核。AVAX/NR/NRF/ND停止，仅NE07Z终裁待槽62104 | REPORT-C047-NAVI-ONE-DAY-FINAL.md |
| 2026-10-13T18:50:49Z | 一级明确正常待命，不新开任何任务；唯一N-E10/14 07Z终裁核收，watcher62104存活。其他本线均停止/待命 | REPORT-C048-STANDBY-ONLY-NE.md |
| 2026-10-14T07:42Z | N-E三槽核收完成，第三槽1h名义额$1963.16；链全部策略年净/执行成本UNKNOWN，财务无法比较；遵用户决定收口待命，watcher退出。下一仅Base借调两只读表 | REPORT-C049-NE-FINAL-ACCEPTANCE.md |
| 2026-10-14T07:46Z | N-E终裁收口后借调Base G3预清算75030/75277、SVR/OEV75036/75282；两个agy medium20min，只本地官方文档0RPC/0数据API，与gen残余API单隔离；交回gen，不开nevm新线 | REPORT-C050-BASE-G3-DELEGATION.md |
| 2026-10-14T08:53Z | Base借调预清算/SVR两表已补验PARTIAL交gen指定路径：241IDs31候选通过，授权/SVR机制仍UNKNOWN，原raw/源码出处核验与不实经济学纠正。无新任务待命 | REPORT-C051-BASE-G3-FINAL-ACCEPTANCE.md |
| 2026-10-15T18:44Z | agy2新入口首用冒烟：首PID52581零输出，一次独立会话重试52906固定回复通过，日志14B；model flash/effort high分参，网络预算未证。不新开研究任务，待命 | REPORT-C052-AGY2-SMOKE.md |
| 2026-10-15T19:19Z | 一级借调HOOK-M1派出agy2 flash/high第1次91461/91702；128样本加权容量不是收益，只编译N-1真实override，自家健康节点只读，无次数帽/0发送；短19:39Z | REPORT-C053-HOOK-M1-DISPATCH.md |
| 2026-10-15T19:34Z | 第二单K1-7D agy2 flash/high accept-edits第1次9506/9699，与HOOK91461并行；真实7UTC日EXEC金额/笔数占比和竞争实体先验，实际测量不是胜率；短19:54Z | REPORT-C054-K1-7D-DISPATCH.md |
| 2026-10-15T19:42Z | HOOK首轮有编译/37raw但无P对证与结果，记一次不达标；agy2 flash/high accept-edits第2次17004/17347至20:02Z接续，不重做聚合；K1-7D9506并行 | REPORT-C055-HOOK-M1-FIRST-ACCEPTANCE.md |
| 2026-10-15T19:54Z | K1首轮经济学固定系数/竞争池误计被父级拒，空转daemon已核停未删pid；同任务不达标1，agy2 flash/high第2次28202/28382至20:14Z。HOOK17004并行 | REPORT-C056-K1-7D-FIRST-ACCEPTANCE.md |
| 2026-10-15T20:02Z | HOOK-M1实证80P对证/30净正，1102raw全SHA/自己身份/N-1核过；父级纠正毛利当净额与竞品作上界，已测加权gross-floor$254.66/day，上界UNKNOWN。测量部分接受非实盘；K1-7D R2在途 | REPORT-C057-HOOK-M1-MEASURED-ACCEPTANCE.md |
| 2026-10-15T20:11Z | K1-7D agy两次未完成7日全管线，四日P实证与真batch保留；按v3升codex luna/xhigh第1次39914/40273至20:31Z，前序退出再串行联网。HOOK测量C057收口 | REPORT-C058-K1-7D-SECOND-ACCEPTANCE.md |
| 2026-10-15T20:35Z | luna首轮真实七日队列已补采，但阶段返回值解包bug拒完整性；第二次luna/xhigh57149/57483至20:55Z，小修后复用采集原文串行接续，不重复扫；整体07:34Z | REPORT-C059-K1-7D-LUNA1-ACCEPTANCE.md |
| 2026-10-15T20:51:46Z | K1-7D luna2小修/缓存P双证实核通过，AMD3104410/3104583继续真采集，Mac69305守退出；0/7整日，容量/份额/胜率UNKNOWN，10/16 07:34Z截止不延 | REPORT-C060-K1-7D-LUNA2-ACCEPTANCE.md |
| 2026-10-15T21:48:06Z | K1-7D因syncing对象正确停；10/08-09分类310K1有效，非EXEC最终完成。一次现核恢复健康，luna/xhigh10869/11160断点接续，整体07:34Z不延；最终指标UNKNOWN | REPORT-C061-K1-7D-HEALTH-STOP-RESUME.md |
| 2026-10-15T22:04:52Z | K1-7D启动前syncing对象再次触闸；原文/复用样本已核，无后台worker/guard，不自动探测重启。有效310K1分类保留，七日EXEC/竞争0/7UNKNOWN；报一级节点可用状态，原截止不延 | REPORT-C062-K1-7D-HEALTH-PRESTART-BLOCKED.md |
| 2026-10-15T22:07:45Z | 一级授权同步暂停恢复新护栏，已派luna/xhigh24995/25243接续，原断点保留；每60s复查/2正常恢复/>15min异常终止；七日指标UNKNOWN | REPORT-C063-K1-7D-PAUSE-RESUME-DISPATCH.md |
| 2026-10-15T22:21:02Z | K1暂停恢复闸实核通过，AMD3607107/3607139后台续10/10，Mac34232守退出；7code/12复用/164health SHA及5fixture通过；0/7最终UNKNOWN，原截止不延 | REPORT-C064-K1-7D-PAUSE-RESUME-ACCEPTANCE.md |
| 2026-10-15T22:42:57Z | K1-7D源seq串账KeyError实证，luna质量累计2→报一级sonnet；已采分类保留/真实健康恢复通过，最终EXEC竞争0/7UNKNOWN，无活跃worker，不自派第三次luna | REPORT-C065-K1-7D-LUNA2-FINAL-ESCALATE.md |
| 2026-10-15T22:47:50Z | 一级已派sonnet-5.5/high接K1-7D，spec SHA786418db实核，本线不重复派；实际OUT/PID待交，原截止不延；HOOK维持C057测量结论 | REPORT-C066-TIER3-ACK.md |
| 2026-10-16T00:07:32Z | K1第三档已入账：EXEC金额中位14.82%/四分位10.62–18.82；全赢保守$28.09–88.31/day、仿真84.20–246.91，非收益；UNKNOWN保留，RESULT SHA核符/修复报告单文件SHA差异已记 | REPORT-C067-K1-7D-SONNET-FINAL.md |
| 2026-10-16T04:55:06Z | HOOK-M2三单agy2/high已派：七日分布33987、Top5建模33995、slot6注册34008，各20min守护；仅S3节点只读RPC，生产eligible=false，第4项设计后置 | REPORT-C068-HOOK-M2-DISPATCH.md |
| 2026-10-16T05:04:51Z | HOOK-M2 S1机会分布部分验收，中位竞品320.92/day非自己容量稳定；S2证据过度归因/字节当opcode质量1，agy2/high第2次45802/46151零RPC；S3原单继续 | REPORT-C069-HOOK-M2-S1-ACCEPTANCE.md；C070 |
| 2026-10-16T05:12:42Z | HOOK-M2 S3原始166raw/20相等保留；报告硬写数值错/健康客户端弱化质量1，agy2/high第2次53534/53879修正，S2r2在途；候选布局未知/生产false | REPORT-C071-HOOK-M2-S3-FIRST-RETRY.md |
| 2026-10-16T05:20:58Z | HOOK-M2 S2r2分类部分验收：Top5已测并集250.10/day全赢容量非收益，5hook均需补模型/证据；13SHA/37trace通过，错误锚时间置UNKNOWN，S3r2在途 | REPORT-C072-HOOK-M2-S2-R2-ACCEPTANCE.md |
| 2026-10-16T05:27:23Z | HOOK-M2 S3r2当前代码20引用全缺/健康seq33未决，agy质量2→luna/xhigh66810/67204离线修包；32fresh原文保留，productionfalse，S1/S2已部分验收 | REPORT-C073-HOOK-M2-S3-R2-UPGRADE.md |
| 2026-10-16T05:49:11Z | HOOK-M2 S3修包checker实跑通过，布局/准入仍PARTIAL；已接④设计隔离编译agy2 high83878/84176至06:09Z，0RPC/0部署，未开白名单 | REPORT-C074-HOOK-M2-S3-LUNA1-ACCEPTANCE.md；C075 |
| 2026-10-16T06:09:54Z | HOOK-M2 S4首轮diff删原保护被拒，agy2/high第2次99943/454修最小补丁与真实compile证据，0RPC；前三项部分准备已证，未生产准入 | REPORT-C076-HOOK-M2-S4-FIRST-RETRY.md |
| 2026-10-16T06:26:03Z | HOOK-M2四项离线准备有据交付PARTIAL：七日分布/Top5分类/引用修包/默认拒绝设计已编译；21保护函数保持，ABI/layout同，未部署，模型与生产资格缺口仍UNKNOWN | REPORT-C077-HOOK-M2-S4-R2-ACCEPTANCE.md；C078 |
| 2026-10-16T09:00Z | HOOK-M2后续遵用户冻结；唯一EXEC-V4统计agy2/high第1次74883/75035，203EXEC逐日笔数金额/零hook与C018分列，整体10:00Z截止，结果待验 | REPORT-C079-EXEC-V4-SHARE-DISPATCH.md |
| 2026-10-16T09:13:28Z | EXEC-V4统计收口交T1J：零hook114/203/金额50.76%，合C018119/203/金额52.31%；20manifest/406raw/159腿核符，拒全网/收益推论，HOOK-M2冻结，无新单待命 | REPORT-C080-EXEC-V4-SHARE-ACCEPTANCE.md |
