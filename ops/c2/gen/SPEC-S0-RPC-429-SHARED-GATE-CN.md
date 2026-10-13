unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是三级agy gemini-3.8-flash-medium（独立新运行429范围默认），不是二级，不派下级。deadline2026-10-13T18:15Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-rpc-429-gate-diag-20261013
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-rpc-429-shared-gate-20261013
输入证据=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-p0-progress-20261013/r2/parent-review/gate-path-evidence.json及postdeploy-monitor-summary.json；读前两文件，不通读仓库。
用户/一级已预授权S0 P0修好恢复，本P0已两质量轮+二级小修合ad164e38、17:20Z按start_pipeline恢复3077954；本任务是实际恢复后新429/跨服务共享闸缺口，不是第三轮旧P0。严禁三级生产部署/SSH/联网/RPC/启停/钱包/资金/私钥/key2/签名/广播/删除文件/提交/改ART他人分支。所有TMP/guard/fixture外置DATA，RSS<300MiB。
事实：新机observer2684789 c15806a9/SHA c32e25e4...已跟上、只保留新机主/U26D备不做吞吐优化；S0首watch304RPC/375s后17:26:25 drpc429，正确ban到17:36:25；17:39:05再次429 ban到17:49:05。20监视样本617s新S0全部alive、HBloop113→421，offset130672=338行EOF无新input，candidate0，watchlist本轮coverage0；不得叫行情0清算/不盈利。
S1最终冻结sender822fd138...，第一真实只读预飞PASS16:34:40；同SHA第二17:39:41已被共享hostGuard本地HostBanned挡在第一个RPC前，exit1，不是PASS，剩125预算没有重置。不得改S1源码/配置/原R4 SHA/预算，不增加S1预飞请求。
实际共享路径：observer HostRateLimiter /tmp/c112_host_rate_limiter.json（canonical aliases publicnode/drpc，endpoint1.05s/host.56s）；S1也同文件且先走/home/ubuntu/.cache/c2-rpc-guard（smoke_host_guard_dir=null）。S0 ad164只走后一个host guard，**未参加前一个native共享状态**。这是跨作业相同端点<=1rps保证的缺口；不凭429断言provider免费档精确额度，不猜付费额度/不换key2。
任务：只修改S0/research限速适配，local/mock可验，交具体候选和部署方案给二级审：
1. S0参加与现observer/S1同native state/同.lock/同aliases的跨进程dispatch。读WT sender/sender.py中canonical_rpc_alias+dispatch_shared_rpc作只读参考，禁止改sender，也不能导入/初始化Sender/Account；若抽取纯gate函数到research helper需完整独立实现/兼容字段并测试，不调用签名/发送路径。保留S0总2400/逐仓120/watch450/600s、物理attempt计费和持久故障failclosed；不能私有state绕开原共享状态。
2. 明确锁次序与实际socket前timestamp更新。现S1在C2host acquire后又排native队，C2.last可能早于实际dispatch；S0适配需native后最后核ban/预算，不基于logical入口虚称<=1rps。三个真实进程/线程参与同文件、多alias已时戳兼容，真实单endpoint间隔>=1s且无相同端点重叠；不长期持native全局锁600秒导致另一endpoint卡死。clock/monotonic单位不混。
3. 429保持整机该端点600s，native shared endpoint_pauses与C2host .ban路径一致可读；不能用另一IP/端点绕掉受禁方法发同量请求。坏state/半JSON/不可写/锁异常不得回退{}。S0只scope，不写永久525全年全机ban，不改observer/U26D/其它服务。
4. 若现生产c158 Native实现不识别C2.ban/endpoint_pauses，则原样列出UNKNOWN和一个**只准备、不部署**的最小observer兼容patch与local反例，报二级需一级额外批准；不得假称S0-only能给未参与者强制暂停。当前lag未失控，不做getLogs架构/吞吐新优化、不自动重启observer。S1源码保持冻结，可用其pure dispatcher作为只读测试参与者。
5. 报真实请求来源诊断范围：目前没有逐socket全机日志，不能算具体provider RPS或断言全机实际已越1rps；只证共享状态缺口和两次429。提出更保守S0节奏/更小报价batch等方案但不抬2400/120、不牺牲未知为0、不做全套S0定价重构。本任务重点正确共享gate，不扩大经济学/observer架构。
测试使用实际独立进程共享文件的观察者/S0/S1纯gate participants；至少同端点3参与者各2次真实wall-clock间隔>=.98s、跨端点不死锁、429暂停后0socket、state坏时0socket、失败/排队也原budget不逃、S0两thread预算mutex仍正确。文件不删除、源库的TemporaryDirectory测试以持久fixture替代；可以少量实际sleep1s但不长睡10min。全部HTTP mock无外联。
交DATA/REPORT-S0-RPC-429-SHARED-GATE.md<=40行、SHA/blob/diff、tests.stdout/exit、具体S0部署文件/observer待批patch分开路径、二级待shared-gate验真且ban过期后重新同SHA跑S1第二预飞的说明。三级不自行写READY/PASS证书给生产timer。
