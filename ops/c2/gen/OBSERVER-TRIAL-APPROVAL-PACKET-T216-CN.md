# Base observer 单次付费试跑审阅包 T216（需用户本人新批）

冻结 controller **0953b7b733b96eea46cb4145343519dbd4d267a2b43f1025747723dee62c9479**；模块候选 **d9ec36390e4cf157bf7cf321528f2437b4126872**；run_id `observer-explicit-ua-20261015T1328Z-r1`。源码 [observer_trial_control.py](</Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-realhead-approved-retry-n5lsw4im/observer_trial_control.py>)，机器清单 [manifest](OBSERVER-TRIAL-REVIEW-MANIFEST-T216.json)。T213/d153单次批准已经用尽；本包尚未启动真实observer。

- 一级13:28准所有公共/付费HTTP显式UA：4个创建点统一 `Mozilla/5.0`（controller公共head、observer公共RPC、GraphQL、keyed/paid）。相对d153，除UA/runid只改必要SOURCE_SHA/FROZEN/candidate-head元数据。gen=1bee0c55271ad78b1d931b4a7e2b7ac457c42937e5d000b888e0ac3a31c762d2；transport=9c25d4f9a839da57af91c26b568f6b8411eda3016e54dd69c0b70b199a63736c。另3模块逐字节同原件；全部差异与SHA见manifest。费用/限流/暂停/游标/身份逻辑没改。
- 原作者luna离线头捕获5/5。13:36第一次真机演练被正常2400/h硬闸拒，HTTP0/paid0；一级13:41明确准资源释放后同SHA仅再一次。**13:43:52真实新stage演练通过**：实际main preflight/apply exit0、validate5/stage/gap/cursor→两个不联网stub→精确停/wait均走通。`_public_head`及真实共享host guard保留，真实public eth_blockNumber **1次、HTTP200、块52641243、UA Mozilla/5.0**，响应原body留证；相对旧head按2s节奏外推差+28.78块，小于演练合理性界600。这是合理性验真，不是严格LIVE块timestamp新鲜度证明。
- fixture cursor52599934→52641223/gap新增1；真实生产cursor/gaps/ledger完整SHA前后同、账seq880→880，S0 PID3696337/908277存活/命令hash同。stub1480231/1480233均exit0且已gone；父进程其它网络尝试0，付费新增0CU/$0。真实observer/monitor未启动；不得把stub阶段TRIAL_STARTED日志称真实试跑。
- 非作者agy high37968退出0：实际固定 **22/22**、独立固定UA测试 **5/5**、**4条SAMPLES**（3生产文件+真实head），书面ACCEPT。root按CHECKS/SAMPLES/stderr逐项重算；正文“7/7、19 raw”分组无明确出处，不采用、不扩充样本数，原件保留。验收只覆盖UA差异+此次真实public-head隔离全路径；不是600s启动/观察或S1 LIVE PASS。
- 原件 DATA/observer-realhead-approved-retry-n5lsw4im/{REAL-HEAD-EXERCISE-EXEC.json,remote-raw/,POST-PROCESS-HOURLY-SNAPSHOT.json,ROOT-ACCEPTANCE-T216.json}。独审 DATA/observer-ua-realhead-independent-qzhwzdff/{REVIEW.md,CHECKS.json,SAMPLES.json,tests.stderr}；guard出口原证DATA/observer-ua-realhead-independent-guard-ez0dxyfq/。新stage `/home/ubuntu/base/c112/staging/observer-realhead-approved-20261015T1343Z-n5lsw4im`。T213/T214/T215旧目录全留不删。

共享小时预算与窗口（只读，不改S0/限流配置）：

- 硬闸2400/滚动小时。满闸首批自然释放后实测余量：13:42:19=74、13:43:27=141（演练前）、13:44:25=157、13:45:19=160、13:50:44=172。26项新只读预核（含schema与余量）已全部通过，报告是历史快照，**不能作为以后启动的现成凭证**。
- 可证调用方：S0 pipeline PID3696337的candidate与watchlist线程；原日志13:33:42候选遇2400/h、watchlist13:43:50有18 socket/170.92s本地等待，S0 rpc_log累计76020。累计值不等于此小时用量。另有T214 controller公共head1次、本次演练公共head1次。**共享账只有timestamps/updated_at、没有pid/caller/method，历史2400逐笔按PID精确分账无法恢复，记UNKNOWN，不伪造“其余全是S0”。** PID908277存活/旧log为空也不当作它请求数=0。
- 三原始快照与条件曲线 DATA/observer-hourly-window-readonly-fy1fzyjz。125.89s新增42（0.334/s）、54.21s新增51（0.941/s）；无新请求假设下的释放曲线不代表未来实际余量，更不是独占保留。S0可能继续消耗。
- **建议启动窗口**：用户新批后尽快执行新的只读预核，在当刻共享余量 **≥44（22次public head上界+22余裕）**、无暂停且所有其它前置PASS的窗口启动；不足不启动。使用新脚本 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-realhead-approved-retry-n5lsw4im/PRESTART-READONLY-WITH-HOURLY.py`（不读key、不RPC、不修改生产）。它13:50:44实测26/26、used2228/free172，但必须临启动再跑。没有证据保证整个20min余量不被其它调用消耗；途中满闸按冻结fail-closed停本次observer，不调高cap、不暂停S0、不自动重跑。若用户/一级要排除这项并发失败风险，须另议预算分配；本包未擅改。

真实试跑合同沿T203/T210/T213不变：

- 只observer，不动S0/S1/U26D/钱包/STOP/R5。用户新批后重新只读核controller/5SHA/profile/proof/ledger锚、保护PID身份、原deployment argv、cursor/gaps/pause/唯一生产目录、日/月/单方法剩余、本地余额估算，任一未知/不符不启动；fixture审批/输入不能复用。新生产RUNROOT/MODULES/PENDING尚未使用，旧失败目录不能删重建。
- 从当时链头−20起，停机区间追加UNOBSERVED_STOPPED_20261015F gap，保全旧状态；启动≤600s，就绪后观察600s，一次、无自动重跑。失败只停身份匹配本次observer并留证。
- max_paid_cu=20000为监视停止阈值（名义$0.006、检查间隔超调上界UNKNOWN，非dispatch原子帽）；全局日≤1.9M CU且$0.57、月≤$10、余额估算>$2、50%/80%告警，发出即记永不退款。H21600/G21610/B51790、追平≤3.4/平时≤1.4rps、public head≤22且≥1s不变。621次/12420CU/$0.003726仅条件模型，不能当启动/失败/重试全成本上界；全日1728980CU/$0.518694与head帽无重启余量限制保留。
- 最新13:50只读：当日0CU/$0、月/累计$0.002196，本地余额估算$9.997804；提供商实时余额UNKNOWN沿既有口径。真启动前全部重核。验收仍需真实head/响应、cursor推进/HB≤30s/head freshness≤6s/完整600s lag<150及趋势/paused dispatch0/429比例/仅授权gap。未知不记0错/PASS；当前controller只有eth_blockNumber，无真实块timestamp，严格LIVE head-age资格仍UNKNOWN，持久化计数也不证明整机所有发包全覆盖。

交一级终审后转用户的新批准草稿（不代表已批准）：

> 我本人批准 Base observer 单次付费试跑，冻结 controller SHA256 0953b7b733b96eea46cb4145343519dbd4d267a2b43f1025747723dee62c9479，按 T216 审阅包：启动≤10分钟+观察10分钟，max_paid_cu=20000监视停止阈值及其非原子/超调UNKNOWN风险沿T203；日帽1.9M CU/$0.57、月$10不变。只动observer，不动S0/S1/U26D/钱包。启动前重新只读重核（含共享小时余量≥44）；任一未知或不符不启动。仅此一次；失败只停本次observer并保留现场，不自动重跑。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112

## 补充：C 类原始数组与只读脚本复核已收口（2026-10-15T13:58Z）

- 非作者 agy high46505（监督46499）实际exit0，8/8检查、3原始时间戳数组，重算余量74/157/160、Counter新增42/51，结果与root汇总差0。原件DATA/observer-hourly-c-raw-independent-r2h32fnc/{REVIEW.md,CHECKS.json,SAMPLES.json}；root证据ROOT-RESOURCE-ACCEPTANCE-T216.json。
- 新启动前只读脚本SHA aa9a272d84ce02a479867827ccf12671a474b00f030448efa3f56a19b52063cd已非作者核查：坏schema拒、余量≥44进入all_pass；无RPC/签发/账本写调用，RPC key仅stat、不读取凭据内容，未访问任何钱包key。
- 13:50余量172只有root当时stdout，没有该时点完整数组，所以不计为独审第4条；只是候选窗口线索，真启动必须fresh重核。精确历史PID分账仍UNKNOWN，未来曲线仍非余量保留。本补验不新增HTTP，不重跑演练，不改0953源或限额；UA/真实head独审与C原件审均已收口。
