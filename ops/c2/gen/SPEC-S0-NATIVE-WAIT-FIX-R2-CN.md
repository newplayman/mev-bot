unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级agy gemini-3.8-flash-high，同任务首medium77558质量失败一次，第二质量轮，不第三。目标2026-10-13T20:45Z，R5真钱预算代码最高优先（t2独立luna在跑），本任务只有S0 gate修复，与冻结S1/生产不交叉。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-native-wait-fix-20261013；HEAD29ee12f9，已有首medium未提交host_rpc_guard.py/test_shared_rpc_gate.py。
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-native-wait-fix-20261013/r2
必读上层SPEC_CN.md/REPORT.md/driver_competition_sim.py与parent-review/{deadline_counter.py,counterexamples.json,shared-tests.stdout}。首源码SHAda49ad966b4592502c6f0c1d04d80ff6095c9e0bbc939ab45380f5b4bc3eeece，testd7b59939…；二级8tests/9.134s exit0，原136全回归无独立完整stdout不当已证。
首明确反例1：native last_endpoint drpc=time.time()-.95，timeout_s=.2，sleep真实稍超时→elapsed.306s仍native_turn_committed=true/error=None。当前短sleep前检查rem，sleep后/lock获到后/commit前不再检查deadline，违反过deadline不派发。
首明确反例2：先signal.setitimer(ITIMER_REAL,5)，在空闲锁调用_acquire_flock_bounded，前4.999998后0.0；覆盖原alarm破坏调用进程计时。需要完整保留已有handler+timer或已有timer走不动signal的有界路径，不能仅恢复handler；定时器被占用也不能引无限等待/错误吞alarm。
只改host_rpc_guard.py+必要pure tests，保留兼容c158/FrozenS1 native schema、host→native锁序、<=1rps/host<=1.8、429双pause600s、2400/hour/watch450/row120durablephysical预算，不动其他WT/observer/S1/生产。
1 绝对monotonic deadline在获得lock后、sleep后、native派发commit前、host yield/socket授权前仍failclosed；超时0dispatch/UNKNOWN或明确停轮，释放锁，不再消耗physical budget。mockclock不能拿epoch和mono混算；时间来源/有限参数要校验NaN/Inf/负值，不让新增timeout形参绕安全。
2 不侵占进程已有SIGALRM/ITIMER_REAL（含周期），signalUnavailable/非主线程/系统OSError有界failclosed、不吞原外部取消。维护无既有timer的公平性；不可以为了race fix只回到首长饥饿。timer回调handler含异常的测试需隔离自己的测试子进程，不影响harness或peer，不kill他人。
3 再翻转二级两反例，同源真实acquire入口socket sentinel deadline跨sleep和锁排队0dispatch；先已有timer调用后仍按期触发；有效非过时请求可派发；429即拒0HTTP/不长持native；badstate仍拒；UNKNOWN不能被当429/永久ban；说明现S0调用者GateTimeout(GateTrip)实际如何停轮，不假进度正常。
4 连续三进程AST c158+frozenS1+S0>=24/6/3，独立fixture<=60s、min.98s及S0等待分布/peer仍活时获turn或有界UNKNOWN；driver不能覆盖旧sim_fix_1，改新DATA fixture输出。
交<=40行REPORT、SHA/blob/diff、完整专题+相关回归stdout/exit、driver/raw/明确UNKNOWN。测试fixture持久外置，不TemporaryDirectory清理/unlink/rmtree；RSS<300MiB；不RPC/SSH/联网/key2/私钥/签发/服务/删除/提交。所有改动仍未经二级部署批准，不能发READY。
