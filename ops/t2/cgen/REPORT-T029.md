[ESCALATE] S0管线已恢复且原P0代码验收；新dRPC429/共享闸缺口阻断报价与S1第二预飞。两个独立后续已在跑，未签发。

1. S0 P0两质量轮后，二级小修默认端点/budget持久失败/mutex，63tests/1.765s OK+40线程物理attempt错归属0；提交ad164e38，五生产SHA前后全核。17:17旧2133741缺失/HB15:46:40 HTTP525→按一级16:12预授权start_pipeline后新3077954 PPID1；17:21 HB running/loop40/line338/offset130672。
2. 原STOP规程/16:46:40旧预算保守窗口遵守；备份s0/backups/p0-20261013T1716Z。S0+908277服务数2；observer2684789 lag0/gaps1、影子908277不碰，S1sender/钱包无改动。
3. 20点617.128s监视60355已结束：全部进程alive/HBloop113→421，offset仍130672=输入338行EOF，candidate0；RPC持久reserved156→304。没有新输入不推论零清算，旧batch终结记录缺失仍UNKNOWN/不回退offset。
4. 新阻断：watchlist281仓/304次375.254s后17:26:25 dRPC429，暂停600s到17:36:25；17:39:05又429到17:49:05。本轮报价coverage0，不称报价全PASS，异常已ESCALATE。
5. 实核路径：S1与observer共同/tmp/c112_host_rate_limiter.json（aliases公共两端点），S0只C2host_guard未参与前者。缺口属同机跨服务<=1rps无法保证，不猜免费档精确额度，不加key2/不绕暂停。S0-RPC-429-SHARED-GATE medium90109/guard95328，deadline18:15Z，仅local/mock候选；observer生产若需额外patch另报一级。
6. S1定时器12997在17:39:41已启动而我拟暂缓动作晚于due，安全断言阻止盲杀；实际second.exit=1/first RPC之前HostBanned，stdout空，未签发。不掩成PASS，原SHA保持；17:55:32Z新机预算实核仍125/250（此次0 RPC）。第一PASS16:34:40保留，补共享闸后同SHA≥65min再读，不reset250、不先写授权原文。
7. S0-SENDABLE-PAIR-AUDIT-PREP medium66051/guard73682退出，二级7/.003s OK但实反例三个完全相同/schema-invalid gas=-1候选+单actual/无registry/no fees仍targetPASS，错txhash也pairPASS，坏offset标签不阻断、新rmtree/增量统计错误。REJECT-1，不合入/不计3条。
8. 首medium质量失败，按协议升同任务high R2 PID97931/guard241，deadline18:25Z；只修严格独立pair/economic+schema证据/时序fees/calm60s+全日/持久增量/禁删除，无RPC。生产真实候选0快照与无本地候选文件UNKNOWN分开，不假的0利润。二级全量独立核approved30与338条position交集确为0、336条censored；不能以collector EOF delta0作此依据。
9. 下一项：验共享闸候选/必要一级observer裁决；dRPC无ban且原SHA/同一budget后重做S1第二只读预飞，全PASS才钉SHA写≤3笔合计<$0.10早退原文ESCALATE。采集器R2验后持续收本线真实信号，10/17≥3逐对仍未达到。
10. 17:55:32Z最新管线HB running/loop1060/line338；watch第3轮17:50:48因HTTP408停本轮（23RPC/103.4s/297仓/coverage0），下一轮等600s。此新现象留live-state-1755.stdout，不把共享闸修复等同已根治报价吞吐；后续需基于payload/方法/真实响应诊断，禁扩大key2/配额。
