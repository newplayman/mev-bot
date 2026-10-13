[DONE] S0 P0代码工程部分验收并按一级预授权恢复；首watchlist出现新429限速阻断，另开共享闸修复，不称报价全PASS。

- high15740/guard16203退出，二级manifest复核；旧P0两轮收口，不第三轮同spec。首R2生产默认仍mainnet与budget持久失败吞错，二级≤30行修默认free/publicnode+drpc、budget写失败0HTTP、两线程共用预算mutex。
- 二级最终63tests/1.765s/OK；两线程40物理attempt、错归属0、每row20、无存活线程、tracker恢复None。limit1/2/120、2400、坏账、403、跨重启均有实际入口测试。parent-review/{tests-final-main-guard.stdout,small-counterchecks-after.stdout,thread-countercheck.json}。
- 首二级测试驱动缺__main__导致spawn重复启动/1 ERROR，已改驱动再复跑63全通过；保留失败日志，不把驱动错误掩成SOURCE PASS。
- 提交ad164e38；生产五文件sha与parent-review/manifest-final.json相等，备份/home/ubuntu/base/c112/s0/backups/p0-20261013T1716Z。生产写前旧source五SHA全匹配、STOP不存在、旧PID缺失，无替代。
- 17:17:45Z前：2133741缺失，HB15:46:40/rpc_failure/HTTP525/loop12736；offset130672/旧line_count168。保守16:46:40窗口已过，不reset请求账。
- 按原start_pipeline.sh exit0，新PID3077954；17:21:29核PPID1/alive、HB17:21:28/running/loop40/line338/byte130672。守护实际service count2（S0管线+既有908277），Mac首条guard30740正常，未新起guard副本。
- observer2684789/影子908277保持；17:23:40 observer head/cursor52561423/lag0/gaps1，旧24838缺口UNBACKFILLED，不补成0。S1生产sender/配置/钱包/签发均未动；R4stage冻结文件没有改。
- 20只读监视点/617.128s：pipeline/observer/shadow全部alive；candidate HBloop113→421；offset130672始终等输入EOF；candidate0、没有新输入不代表零清算。RPC持久reserved156→304，源五SHA全相等。
- 首watch281仓/HF<1为0、58在1–1.02、223在1.02–1.05；304RPC/375.254s后17:26:25 dRPC429，coverage0，正确暂停600s。17:39:05又429；不是已证明完整报价恢复。S0新source只参加C2host_guard，遗漏native跨服务限速文件，另报ESCALATE。
- 共用路径证据：S1+observer /tmp/c112_host_rate_limiter.json；S0只/home/ubuntu/.cache/c2-rpc-guard。新任务S0-RPC-429-SHARED-GATE medium90109准备仅S0适配/原始证据；observer兼容patch若需生产仍一级另批，不碰U26D或新架构。
- 旧batch未完成部分UNKNOWN，start/end输入范围不能精确重建，不回退130672，不声称exactly-once所有崩溃点通过。S0≥3可发送/逐对目标尚缺，采集器另行校验。
