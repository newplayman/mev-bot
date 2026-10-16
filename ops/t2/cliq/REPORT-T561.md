[ESCALATE] T561 LC-B PID75889已退出，TLS握手EOF，保持DOWN不重启。

安全字段ps PID75889无输出/rc1；本run真实scheduler.stdout抛urllib.URLError(ssl.SSLEOFError UNEXPECTED_EOF_WHILE_READING)，SHA59b550414eb998fd8c391a37005c33616c4fbf8af372550a70ff45c85661de37。此为T227第二次单次恢复的实际日志，不借旧42385共享log归因。journal最后成功fetch=2026-10-16T18:01:25.681717Z，18:11:27.163068Z尝试后18:11:32.234627Z scheduler_stop；不是10/25计划截止。
证据：ops/c2/liq/t561-lcb-75889-exit-readonly-20261016T181338Z/ROOT-T561.json。按一级T227“再退出则停、只报原因”保持停止，不重启、不删pid/lock/日志、不新发HTTP、不修冻结包。本线主线优先，重启/修复待一级新裁。断档自最后成功18:01:25.681717Z起，恢复前数据UNKNOWN。无资金动作。

T1J18:12交接已登记：R7可贴终版7d241507/一级审ARTa78956749已交用户；真实用户贴出仍按t2原窗自核。C2继续四项前置、不催t2、不自行出首轮终审；新一级T1K接做。T55166402/T55573609本次安全PID仍在途；POSTHOC作者报告有AMD1628681新采集/13BOUND但0eth_call，仅在途未验收，不作14of20PASS。
