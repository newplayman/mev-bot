unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级agy gemini-3.8-flash-medium，独立新scope默认档，不派下级。截止2026-10-13T22:00Z。
硬线：不签名/广播/真实资金/钱包私钥/key2/桥/付费开户/部署/生产启停，不碰~/rh/18.191/路由/节点服务；不删除任何文件/目录/reset/forcepush/他人分支。fixture/temp/raw/cache只外置DATA，RSS<300MiB，保留所有原证；不提交，不改本任务范围外源码或sender冻结manifest。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-watch-worker-exit-20261013
ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-watch-worker-exit-20261013
基准HEAD=519d8938（签前smoke最终source7db2d1bb，冻结stage不能变）。
新运行阻断：S0新管线3324719 20:43:08启动，watchlist HB仍19:40旧408。21:04:47UTC /proc/3324719/task仅主线程3324719，ps-L主线程futex_wait；watch线程已不存在。candidate20:48锁超时后20:58下一轮line354offset136479，21:01:05 drpc429停轮98/120。新source 4088c1a5694/nativea29c32af已验部署，不是同spec第三轮；本任务定位实际部署后watch worker无声退出新故障。
请只local/offline/mock诊断+最小修复 s0_candidate_loop.py unified watchlist_worker异常吞掉ret_codes但没有日志/HB/复原的路径；必要watchlist_precompute.py局部异常处理/heartbeat，不改host_rpc_guard/S1/原预算/路由/资金。先证明worker异常在什么边界消失，精确原生产异常不可知要写UNKNOWN，不能凭HB旧伪造traceback。模拟真实pipeline入口让watch抛出GateTimeout/429/RpcFailure及普通异常，candidate继续与watch状态不掩盖；生产RPC ban600s/hour2400/round450+candidate120原纪律保持。
合理恢复设计：可预期临时错误按既有调度与ban结束后有限继续，stop/预算/账损坏fail closed；不得紧循环重启/绕ban/无限多RPC，不因unknown错误自动不断重试；可仅先补显式故障HB/traceback给二级处理。每poll候选健康保留。持久日志能看到watch thread已死，不能旧HB算正常。
所有完整fixture保留；现watchlist save_watchlist_cache失败分支temp_file.unlink违反禁删，若触及该函数须改为保留临时证据/rename而非删除。测试不得TemporaryDirectory/unlink/rmtree，旧suite用KeepDir隔离，本地mock不外网。用现场原source真实入口，保存requests计数/启动次数/间隔/ban与offset不退assert；没有真实quote不可宣恢复。
交REPORT<=40行、diff+SHA/manifest、全专题与相关P0/watch regression完整stdout/exit、持久反例driver，给二级审拟部署文件列表/回滚。你不部署，二级按已有一级S0预授权另验。
现场只读原证：DATA父/s0-native-wait-fix-20261013/r2/parent-review/deploy/readonly-thread-20261013T2105Z.stdout（内容真实UTC21:04:47）；readonly-20261013T2115Z.stdout（内容真实UTC21:03:11，文件名非时间证据）、apply.stdout、ART/REPORT-S0-NATIVE-WAIT-FIX-R2-ACCEPT.md。禁止沿文件名伪造时间。
