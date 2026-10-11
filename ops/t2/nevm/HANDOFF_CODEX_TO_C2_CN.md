[DONE] HANDOFF-C2 — t2-nevm → c2-nevm（本会话收工）
核验UTC：2026-10-11T14:43:07.848455+00:00；落实用户14:55Z收尾指令；替代旧交接的当前运行状态，旧证据保留。
工作树：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
分支claude/onchain-arbitrage-research-b5afe3；交接前tip 03d4071248f896f1e5f65c6f464dbc1e078330f1；本次仅本线明确文件提交，不push。
入口：ops/c2/PROTOCOL_C2_CN.md、ops/c2/nevm/INBOX.md；后续由c2接管，codex不派新任务、不自动续会话。
证据索引：ops/t2/nevm/TASKS.md、EXECUTOR_STATE.json、REPORT-T102至T117、HANDOFF_C2_AUDIT_T117.json。
所有任务仅公开免费只读研究；禁资金/交易/密钥/删除/RH/生产变更；本线无amd-mi50任务。
Mac仅会话/轻量守护；重API去ssh u26d，nice10，单任务≤3GB/合计≤6GB/数据≤10GB；不触实盘机。
amd若后续获分配：nice10/≤16线程，仅自有pgrep或ps -o pid,comm；eth_syncing=false且最新块龄≤10s，否则暂停。
在途模型执行器：0；只剩下述既定有限脚本，现核PID见审计JSON，接手时按PID再核，勿按旧PID盲发信号。
N-C最高优先：T116 runner94955/controller94956仍运行；remote collector PID UNKNOWN，迁移尚未完成。
控制目录ops/t2/nevm/MIGRATE_T106/CONTROL_T116；看ENDED.json/controller.log；退出通知后验final_raw_verification=PASS、远端guard/collector PID、原ledger续接。
U26D任务/home/u00/mev-research/nevm/t106_nc；最终数据snapshot_final/data；snapshot_pre_sync不完整，禁止当断点。
NC原截止2026-10-12T06:50:21.650437Z；300000请求/8GiB上限沿用、不重置，Gnosis1.5/Base1/Arc1 rps。
旧Mac97716/97719/58983已退出；断点9完成/70待、27355请求，已核manifest与ledger两次SHA稳定，详T116审计。
NC源/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/20261011T055925Z/campaign_20261011T064927Z。
controller完成才产生MIGRATE_T106/watch_<stamp>/watch.pid与watch.log；watcher远端退出后回存nc/t106_return_<stamp>并核全raw SHA。
回存仅ignore-existing合并旧源；终验须用return目录的最新manifest/ledger，原源manifest不会覆盖。guard不做最终经济汇总，c2另验收/汇总。
T114 rc20是launcher Z命令变化误报复用；源已停，T116显式source-already-stopped拒绝任何旧PID存活，未新增停机信号。
若续迁失败保留partial，不删目录、不重置deadline/预算；不得把自动NC_CENSUS三文档未验数字当终裁。
N-D：collector94496/runner94495/watcher94497；截止2026-10-18T06:46:29.952712Z。
ND数据/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nd/20261011T055925Z/passive_20261011T064521Z；ops/t2/nevm/ND/PASSIVE_RUNNER_T085.log。
ND已验20tests+361SHA+35s smoke；经济/actor归属UNKNOWN，Core gas UNKNOWN，HyperLend局部0不等于全链0；不再派常驻模型。
N-E HIP4：watcher62104，ops/t2/nevm/NE/PROXY_T092/CONFIG.json；10/12、13、14每日07Z各≤3读数、120s，错过不补。
数据nevm/ne/proxy_t092；当前代理40059.63USD/周，初判以代理口径放弃；三有效日均×7<3M终裁，否则仅写14天规格交一级。
Sui触发器：scheduler53542/watcher53543，ops/t2/nevm/SUI_TRIGGER_T108/RUNTIME_T112；U26D同名runtime_t112。
10/12至11/10每日07Z读前完整UTC日，0.1rps/600req/30min/512MiB；数据nevm/sui_trigger_t108/daily_t112。
仅COUNT_ONLY，任一协议笔数>200通知重评；bonus>$2000转换尚未实现=UNKNOWN，不能声称完整OR闸门。已核NAVI36而非旧错origin零。
额度探测27143，AGY_RECOVERY_T088/CONFIG.json：10/11 15Z起最多6次整点10s最小探测；既定排程保留，不代表批准新codex任务。
上述是用户式调度脚本，无新增system cron；守护通知仍T2_NAME=nevm旧路由，一级需将后续退出/触发通知转c2-nevm，不重复启动脚本。
已完成：Sui借贷清算放弃附触发器，NG_SUI_LIQ_CLOSEOUT_CN.md；Suilendtrim99.17/day，5–10%份额<10/day。
NAVI known mark72282.02非利润，10/08=49180.49；realized全净UNKNOWN，旧121099/10647情景不可采信；爆发日gas中位138.88x。
NH Scallop/AlphaLend、NI Echelon/Thala两轮部分收口；计数/ABI证据可读，全窗/利润UNKNOWN，不以0或已证收益重开。
N015长尾/N016停；原六链初判低成本待命。旧<$100/day自动关闭已取消，资金/真实交易仍未授权。
下一步只接在途退出/回存与每日读数，核SHA/关键量/样本和原限额，更新c2报告/状态板；新题按c2 INBOX授权。
本会话交接后停止；仍在运行不等于完成，未核字段保持UNKNOWN，保留共享GEN/LIQ及NC自动产物dirty，不批量add。
