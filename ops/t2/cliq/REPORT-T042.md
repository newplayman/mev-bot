[DONE] FEED-DROP全量快照与三级派发已完成，当前统计/方案待三级与c2验收，未判任务完成。
UTC 2026-10-14T01:30:11Z。新范围只读/离线，不改feedguard/producer、不新增feed/RPC或碰钱包/秘密。03:00Z前终ESCALATE。
原快照01:18:39–41Z，7745B/26完整行，SHA8afd0601072d95f9965ff826c25fc75c3a90a5415474cadd6a45336acf9f4ee5；7seqgap/9failure/8recovered/2guardrefused，不直接当26断开。
二级初核8恢复观察gap共622.186498077s，最近302.263746361与304.260646077s，前6为1.9287–2.7588s。最后01:11两failure合到同一恢复窗，缺口起点不能用sidecar_failure attempt_start。
sidecar补快照24B/1line，SHA72f3399477ed3f2f81e5660ad069955e2107466d30be9a208b56531ae7cd5b43；后5个recovered的raw_error SHA恰同，可能复用累计stderr，不认5次新增server主动close。
例archive源码feed_conn_guard按连接存活≥300s清failure，短连接才累计/300→600退避；runtime local Unix sock有1s读超时并捕获BaseException。源码与实际部署绑SHA未核，因此只作机制线索，不认已定因。
agy medium实际PID51495在跑；启动器51490已退，最初误给launcher守护51491提醒去重，更正actual guard53071；01:40:36Z截止guard51492。模型按命令指定medium，远端身份未另核；不是退出即通过。
数据、capturemanifest、二级独立event/间隔重算原件在外置codex-t2/c2liq/feed-drop-20261014T0117Z。方案只设计、无生产写或重连尝试。
安全留痕：c2初核ledger输出open对象时带出lease识别token字段（非V006 tunnel凭据）；未据此获取/释放lease、未转写报告值。后续仅列计数/已知PID，避免再次输出该字段，原生产lease未改。
