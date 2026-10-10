[DONE] R041 Rust sidecar运行结束：20/20 canonical；资金UNKNOWN=0，exit=0，stop=EXIT。
时间2026-10-10T13:12:14.014090+00:00–2026-10-10T13:23:39.292224+00:00，685.278s；max20/run1800/outer1860；探针零值自转账。
批准ae23cb93；runner SHA256 dd9c61f384ffc7ed578990bb2d5b147249219cca533a7b36c6e6916cb0824ca3。
Rust binary SHA256 a0b2bd47c34542ece326b7d6fbe21a406c51135c88b2ffe1b22f6a987326a33a（Ohio核一致）。
配置SHA256 c92721a3396cca90249b4faddb048e12f51eae0bead138b94562c3ad1b1e2549；preflight PASS；仅Rust持feed。
nonce latest/pending 236→256/256；链上对账闭合=True；journal未消解=0。
余额下降=gas逐wei相等True，gas=8442354052000wei；spot=$0.02105637，upper=$0.0231620077958335220。
当日upper=$0.0429224228391423630，累计upper=$0.0627742242384663010（限1/3）；历史UNKNOWN只按已核canonical回执计预算，原journal保留。
我方Δ块 p50/p90 1.000/1.000(n=20)；idx 3.000/5.000(n=20)；R038分别1.000/1.000(n=12)/2.000/3.900(n=12)。
首个同实际池其他地址竞争者Δ块 3.000/18.000(n=9)；idx 4.000/5.000(n=9)；找到9/20。
归因UNKNOWN 1/20（5.00%，n=0则不可判）；V4按manager/poolId，20块观察窗，未见不证明无竞争。
分段ms p50/p90：arrival→decode 0.109/0.196(n=20)；R038 27.442/43.091(n=11)。
decode→match 0.064/0.081(n=20)；match→queue消费 0.383/0.627(n=20)；queue消费→send 0.487/0.556(n=20)。
arrival→send 1.059/1.466(n=20)；R038 28.297/43.790(n=11)。
send→ACK(ms) EIRA 62.485/75.825(n=20)；BR 3.472/3.802(n=20)。
stale原因 {"ARRIVED_BEFORE_ARMED": 258}；skip {}。
完整results=20，hotpath_fsync全0=True；未产results的发送不推断计数。
nonce周期≥30s=True；最小33.798899346s；路由明细见r041-summary。
journal计数 {"RUN_START": 1, "SIGNED": 20, "ARMED": 20, "TRIGGER_STALE": 258, "INTENT": 20, "PENDING": 40, "TRIGGER": 20, "SEND_START": 40, "ACK": 40, "CANONICAL_WINNER": 20, "RECEIPT": 20, "SETTLED": 20}；结束feed锁可取=True；UNKNOWN即停，不重试、不改journal或释放nonce。
R038与本轮是不同时间窗的普通路由代理触发，性能和块位置对比不能证明比bot快或策略盈利。
本地证据 T001/R041-LIVE-EVIDENCE/：原journal/results、comparison-r038、reconciliation；完整回执/Swap及配置等保留Ohio run-20261010T131121Z，批量归档连接超时。
