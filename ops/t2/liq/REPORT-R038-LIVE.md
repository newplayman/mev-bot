[BLOCKED] R038 按 UNKNOWN 即停结束（12/20已上链）；只读链上资金对账已闭合，未继续运行。
时间10:06:26–10:15:12Z，525.979s，exit=-15；max20/run1800/outer1860。
批准fdbc8049，本线338ab4dd；Ohio runner SHA256 dd9c61f384ffc7ed578990bb2d5b147249219cca533a7b36c6e6916cb0824ca3。
配置SHA256 bc1dd16fe7100e2d7901c2b9a4481a92f363a1da40857e74971a27babe4ee1b9；部署全SHA PASS、预飞PASS、启动前feed空闲。
nonce235：BR ACK后EIRA route_send UNKNOWN；监督50ms检查、日志出现约40ms后停止，无交易重试、nonce释放或journal改写。
journal：12 TRIGGER、24 SEND_START、23 ACK、11 SETTLED、1 UNKNOWN；results仅前11笔完整。
根10:21:46Z独立canonical复核12/12成功且仅授权EOA零值自转账；nonce latest/pending224→236/236，无链上未决探针。
保留原journal UNKNOWN及reducer未消解nonce235（历史状态）；侧证root-chain-closeout证明该hash已上链，不补写SETTLED或释放nonce。
余额下降=回执gas=5078668320000wei；本轮spot=$0.01266262，upper=$0.013928880161805840。
当日upper=$0.0197604150433088410；累计upper=$0.0396122164426327790，均在日$1/累计$3限额内。
我方Δ块 p50/p90=1.000/1.000 (n=12)，12笔均下一块；绝对块内idx=2.000/3.900 (n=12)。
每触发首个同实际池其他地址竞争者Δ块=8.000/14.200 (n=5)；绝对idx=5.000/6.000 (n=5)。
竞争者找到5/12；完整20块窗内未见6/12；无可识别V3/V4 Swap池1/12，归因UNKNOWN=8.33%；未见不证明无竞争。
按receipt全部实际池归因，V4以(manager,poolId)区别；每触发仅取最早竞争者，避免多池重复权重；无bot因果结论。
分段ms p50/p90(n=11)：arrival→decode 27.442/43.091 (n=11)；decode→match 0.059/0.072 (n=11)。
match→queue消费 0.116/0.154 (n=11)；queue消费→send_start 0.516/0.562 (n=11)；arrival→send_start 28.297/43.790 (n=11)。
send_start→ACK(ms)：EIRA 68.783/73.310 (n=11)；BR 3.361/3.488 (n=11)；第12笔EIRA无ACK，不纳入完整配对耗时。
stale分原因={"ARRIVED_BEFORE_ARMED": 161, "AGE_GT_50MS": 726}；skip={}。
前11完整样本hotpath_fsync全部0；第12笔未产results，不能推断其计数；nonce周期最小35.999s，全部≥30s。
12周期均尝试EIRA+BR；11周期双ACK；结束feed锁可取，已停止持有feed。
helper末尾main输出引用不存在unknown_count，导致KeyError覆盖报告；其资金/归因JSON已生成，根独立复核并重建报告。
证据T001/R038-LIVE-EVIDENCE/：原journal、results、canonical-evidence、posthoc-attribution、root-chain-closeout、root-metrics-verification及SHA清单。
恢复运行需新的一级指令；本轮不自动重启。
