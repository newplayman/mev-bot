[DONE] R017 锁通知已核实为有界采样竞争；返修尚未冻结，持续daemon尚未启动。
- 先前锁PID7001已退出/根flock AVAILABLE；随后新PID7542取得同一锁，lsof fd3及ps实核，其父5562为返修执行器。
- PID7542参数 --onchain，无 --watch；一次快照输出TMPDIR/r017_evidence/sample_snapshot.json，state同目录state.json，并非持续daemon。
- 最新锁快照PID7542、flock_available=False、errno=35；全程锁文件不截断、不修改、不删除；不新起重复采样。
- 前次状态notify引用较早7001快照，文件归档时遇新锁持有者；原命令归档/commit未成功，本报告纠正，以实际动态快照为准。
- 返修5555/session76533仍在运行，HEADa638d4b9且3文件dirty，25PASS为中间测试；没有最终commit/SHA，不冒充验收完成。
- 有界真样本退出且作者冻结后，根按覆盖/触发/限速反例验收，再启动原锁路径30min周期监控到10/16，不绕过锁。
- R029阶段2与R03040min返修继续，本轮不终止其他任务/生产进程、不新开feed、无真钱。
- 原始根证据T001/R017-LOCK-PARENT-EVIDENCE.json；实际核实 2026-10-09 21:14:44Z。
