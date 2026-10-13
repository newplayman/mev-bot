unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级agy gemini-3.8-flash-medium，独立新运行长等待诊断scope默认档，不派下级。deadline2026-10-13T19:40Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-native-wait-diag-20261013，HEAD29ee12f9。
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-native-wait-diag-20261013
证据：兄弟s0-rpc-429-shared-gate-20261013/r2/network-retry-1/parent-review/{postdeploy-monitor-summary.json,observer-rollback-postaudit.json}。新S03185242十分钟HB进度正常、watch旧HB未写；后19:00:49首新watch 22RPC/947.35s/408/coverage0，另正确生产请求格式head probe在shared gate等了分钟级才200（probe快照19:05:21，返回UTC约19:09；只证明等待长，精确分段未知）。
原共享闸两质量轮已收口，不第三同spec。本任务只诊断实际部署后新增947s等待来源，与原有限3进程6派发安全测试不同；不修改研究源码/生产，不假称STARVATION已证，不给同spec第3轮修复。
只local/offline/mock，禁止SSH/联网/RPC/钱包/key2/签名广播/生产启停/删除/提交，RSS<300MiB，fixture外置留证。另一medium在修408 partial/小包，不碰其WT文件。
1. AST提取当前生产c158 HostRateLimiter（兄弟sharedgate/parent-review/observer-c158-source.py SHA c32e25e4...）；比较29ee12f9 host_rpc_guard.dispatch_shared_rpc/acquire。注意observer等待时持native锁，新S0等待时释放锁并持C2host锁；是否持续peer循环能让新caller反复落后、无有界queue等待？禁止只用两个请求证明真实持续竞争。
2. 用持续observer peer（20~40次纯dispatch，最大实测60s）与S0/冻结S1纯dispatcher参与共享文件，捕获实际起/排队/获得/nativecommit/yield时间、锁竞争、sleep长度/公平性，<=1rps间隔不能放宽。所有socketmock，无外部请求；deadline严格60s内停止测试，fixtures不删除。若未复现写UNKNOWN，不无限测/不架空宏观provider因果。
3. 区分API读取/原HTTP超时/预算锁/全局native排队/BudgetTracker mutex、候选与watch共享gate的wait来源。枚举调用栈和时间来源time.time/monotonic是否正确（实际watch.acquire没有传自定义clock，不要编造clock混用）。不能将947s全部归因gate。
4. 提出最小具体有界排队/公平锁方案与回滚风险（仅建议，不改代码），保留S0可发送/UNKNOWN纪律、120/2400/450、60min账/600s ban、S1冻结与预算，observer目前已按一级条件回滚c158，新机PID3209830。若涉及observer生产要一级新裁决；不做getLogs架构/性能方案。
交REPORT<=40行、可复跑driver及mock raw timestamps/stdout/exit、SHA/blob、已证/UNKNOWN与最小方案。不重复原sharedgate PASS，不把peer短测当全机生产保证。
