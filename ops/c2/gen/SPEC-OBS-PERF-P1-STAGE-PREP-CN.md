unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是三级agy gemini-3.8-flash-medium，新P1-STAGE-PREP只编写只读验证driver与离线mock，不实际发RPC/SSH/HTTP、不启动长任务，不改observer源码或ART/生产/钱包/签名/资金/key2；不提交、不删除文件/测试cleanup、不派下级。二级核安全后自己启动长跑，避免上一65429把30min任务放后台被harness杀掉。本轮截止10/13 14:00Z。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-observer-gap-probe-20261013（仅harness目录，不读取其旧代码）
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-perf-p1-stage-20261013
SOURCE只读ART: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/tools/onchain_research/gen_c112_base_shadow.py
候选final blob a01d5f40744d20837779ca14ed49e2e08b9f1518 / SHA256 c485788103d5866a71b2da503f6e48daef2d039285e8c8388d65761b454eebf7；源基线c158，R2+二级3line小修。实际30tests .227s/OK，84,488B/188calls→2s408后二分42,376B×2/188decoded、全host/endpoint原限速模拟5.20s已证；真正链头性能UNKNOWN。模型不要宣称稳态1/32：只有backlog窗口够32才摊销。每poll finally HB已证，标准最终两机连续30min稳定<150截止10/14 00Z。
目标：交一个自包含Mac只读研究stage supervisor.py与配置manifest，root将从DATA前台运行约660s。你这轮只准备/离线模拟driver，不联网/不实际长跑。Mac单进程<300MB nice10，缓存/产物TMP全外置；不在新机跑研究作业，不扰U26D生产599177，不动Mac已有c112-sync2976/exitwatch2981、observer/S0。
实现约束/阶段验收：
1. 单一foreground stage进程（driver内observer与supervisor可用受控线程/子进程，但不要由worker直接后台起实际任务）；先freeze SOURCE到DATA并核expectedSHA，读gate/代码不得加载key2。使用no_key2=True、显式免费两端publicnode/drpc，禁base_org/key2；未创建钱包/资金/交易对象。
2. 准备阶段launch only一次，启动fresh out/runtime（不得用任何production目录），candidate_lock使用DATA独立文件，HostRateLimiter保持原temp全主机shared c112_host_rate_limiter.json及schema/lock，endpoint1.05s/host.56s，429600s全endpoint暂停。不改共享限额/规避已ban/换IP。写stage provenance原commit/blob/SHA及wrapperSHA，noteobserver主机Mac与U26D不同实网络不能外推。
3. 用实际候选ConnectionGate统一auditPRE预算2000，observer/bootstrap GraphQL/head/RPC/fallback、supervisor每30s独立head抽查/1receipt抽验都同份累计PRE账本。全部attempt含失败先占账，restart不会reset、PRE/UPDATE引用ID、rawbody完整SHA。不通过新gate固定预算池名来刷预算；stage与既有S1超额100无关（P1研究独立授权），发现超额/缺raw停/FAIL不改计数。不得另用urllib/curl未计账探针。
4. observer.run(max_duration_sec=660)与外层墙钟硬上限720s（含bootstrap），只允许终止自己stage，TERM后若线程/子进程仍在则记录blocked，不做任何productionkill或文件删除。Rss>300MB或预算耗尽/异常/无进展要停止自己的stage；RSS通过进程实际ps采样，代码未知就标UNKNOWN不假0。stage输出events/minute/lag/head/HBage/last_success/cursor+delta/gap/requests/errors/Morpho事件块，累计CPU/RSS、记录start/endtime，guard退出消息由二级启动守护。
5. 每30s独立freehead与实际cursor（HEAD查询不能更新observer内部head/HB避免自证lag），至少21点跨600s；同时每poll产生heartbeat/raw记录，不把仅live timestamp当fresh。仅Mac全窗口<=10min研究，PASS>=600s持续外lag<150+cursor推进+>=1含真实Morpho事件块+费用字段独立receipt raw/hash/block/topic一致+allPRE/UPDATE/raw审计完整/key2zero/gap显式；未知/漏点/0事件不能PASS，0errors不是用户门槛，错误原因计账且不能吞。连续latency上升/处置不会无限retry，STOP可预算/720s/RSS/进程exit。准入后仍需两机30min窗口，Mac10min不等于生产绩效。
6. 独立receipt抽验最好从getLogs raw及events找到一个positivegas/L1普通Morpho tx，使用drpc免费eth_getTransactionReceipt对应BLOCKTAG验证实际block/hash/gasUsed/egp/l1Fee/Morpho topic。publicnode单receipt403不要发探针，mainreceipt本来BlockReceipts可用；所有request严计2000预算，失败也算。未知fee不假0；系统deposit零fee不能取样冒充成功。
7. 候选局限必须在结果注释：同tx多logs目前eventfile仅一tx行（统计单位变了，完整getLogs raw保留；不能对比旧eventcount直接说减少/零），MC3失败前event输出可能重复（尚无整个block输出事务），报告metrics按block/tx/log原raw去重；hash字段只非空未完整hex校验，独立抽验不能照抄它。baseline对照只是新code range1 vs16，非c158逐行等价。若这些实跑影响内容，报告fail/partial，不修改source去掩盖；生产未授权部署P1候选，只有stage root launch获范围内授权。
8. 生成RESULT.json与REPORT-P1-STAGE.md必须从raw判据变量计算，schema能随数据翻转，不能预先写PASS结论。你本轮只交driver/preflight selfcheck/mock result与REPORT-P1-STAGE-PREP.md<=30行、不写实际stage报告伪完成。离线mock复现不联网、失败不能漏HTTPattempt、超预算停止、wrapper时间到停止、rawSHA坏FAIL、缺Morpho FAIL，验证sample完成跨度不能靠elapsed包括bootstrap冒充。
交付DATA/stage_supervisor.py、candidate frozen源、manifest.json、离线测试输出/driverSHA及完全前台root运行命令（不会自运行网络）；二级用source/code/PID实际抽查后自行启动，不在worker等30min或后台假“前台”。
反造假原文：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
