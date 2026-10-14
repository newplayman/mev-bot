[ESCALATE] L-B R1源码与21离线测试部分接受；关键安全/测量缺口拒启，唯一high R2已派。
UTC 2026-10-14T05:27Z；agy medium actual97115于04:49:35Z退出0，d9c6309a clean；原退出是验收起点。
AST禁删除0；C2原pytest21PASS/exit0，外置accelerated-20261014T0440Z/LB/c2-r1-audit原stdout保留。
握手header尾帧被discard；arrival在首2bytes而非整帧后；4096×16MiB队列无总bytes闸；overflow静默丢、writer异常未传主线程。
SystemMetricsCollector未CLI启动；缺app指标填0；stage mkdir-p复用与log/pid覆写、停止无PID身份、manifest无真实SHA。
要求high修至真实有界WS+bytequeue+loss/metrics+唯一path+停止身份/SHAs，测试首帧同包/fragment/overflow/writer失败。
实际high28582(shell28564)/guard28908/截止28909至05:32:05Z，spec LB-R2-20261014。
一级04:29预授权只读第二录制，源码验收后起内部relay；未动原官方录制/producer/任何feed服务。
