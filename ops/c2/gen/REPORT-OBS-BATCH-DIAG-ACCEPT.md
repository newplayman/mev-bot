[DONE] OBS-BATCH-DIAG 二级部分验收（2026-10-13，离线核实）
- 33758已退出，原交付DATA/observer-batch-diag-20261013/REPORT-OBS-BATCH-DIAG.md，不凭退出通知判结论。
- 源码c15806a9已核：catchup_to_head:1503逐块循环；run:1583整个批次返回后才heartbeat:1586及下一轮head RPC:1569；write_heartbeat:1470真实head读数超过30s标脏。机制结论ACCEPT。
- 外部lag20–119与内部旧head快照lag0不同口径，不能刷新timestamp或放宽fresh阈值制造PASS。
- 61样本/1801.313802s推进847块，平均0.4702块/s，2.127s/块仅均值，不足以推出“>=15块必然标脏”或某一批次耗时上界。
- parent-after.log实存两次dRPC eth_call408，JSON body bytes_out=85515/83019，error code30/free-plan timeout。超大payload相关性ACCEPT；99/102市场、199/205子调用及服务端阈值未有原请求体独立复核，记UNKNOWN。
- HostRateLimiter:191–192配置同endpoint间隔1.05s/全机0.56s；2调用/块的长期理论预算>=1.12s/块，非单块延迟下界；900s是backoff封顶，非重试总耗时上界。
- 新派OBS-BATCH-FIX agy medium40206/退出守护40551，独立本地worktree，仅时间片真实head/HB与同块multicall分包+mock；无新RPC/SSH/生产部署。
- 修复需说明102market拆分后吞吐，不删查询/不改因果/逐块cursor，不声称单个阻塞RPC期间10s绝对心跳保证。
- 生产U26D599177、新机438283、S02133741/908277未动；新机更换仍待一级裁决，不把二级fresh/零错误解释写成用户硬门槛。
