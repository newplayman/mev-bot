[DONE] C017批准续跑真实启动验收；采集未完成
核验时间：2026-10-13T12:21:48Z；START agy medium85566/守护87442已退出。
- 用户12:00Z批准累计40000→55000，不重置账本；12:12:38Z实际启动。
- U26D launcher1747294 / child1747339；--workers1、nice10、14h、maxrequests55000。
- /proc/1747339/limits实际地址空间soft/hard3221225472字节；RSS约205MB。
- 免费AVAX官方/PublicNode两端点配置各1rps，单worker；未增加验收RPC请求。
- ledger起点40000；12:20:17Z采样40758（后续见actual_verification）；55k到顶停止。
- 发现三级guard读错初始化文件；二级1行修正，仅替换本线研究守护，采集器未重启。
- 原guard1747299已停；新远端guard1775179 RUNNING；Mac退出通知守护2825。
- 实际闸门 /home/u00/mev-research/nevm/t106_nc/rate_gate.json；采样HTTP200/连续0/pausedfalse。
- child每次请求检查持久闸门，第6个连续429/403写PAUSED_RATE_GATE并os._exit75，parent退出75。
- 二级独立隔离mock实测5次exit0、第6次exit75且持久pausedtrue；无需真实429调用。
- parent启动时窗口块边界已固定，无边界RPC；旧J初始化gate不作为活动状态证据。
- 14h截止约2026-10-14T02:12:38Z；任一预算/熔断/截止停止后验收，不自动重启。
- 原始两源码SHA与preflight相同；NDF3769684仍独立存活。
- 证据 AVAX_SHORT/START/C2_ACCEPTED_JOB.json、C2_GUARD_FIX.json、c2_actual_verification.txt、code_patch.diff/tests.txt。
- 全窗完整性与净额仍UNKNOWN，续跑结果不能提前当作完成；S3另有冻结报告C020。
