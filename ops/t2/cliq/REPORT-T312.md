[ESCALATE] T312 阶段C实盘影子首份实测（10min内）

- 一级T311核PASS后，00:26:24Z按PREPARED-START-COMMAND原argv启动，tmux c2liq-g2-stagec-20261016T001948Z，实际PID2031668；shadow/合成key/0提交，只自家9642+8547，未动R4/服务/官方feed。
- 约00:33:44Z快照（累计440s）：9642 established=1；数据帧reader_seq_max4357（完整WS/心跳数未暴露），events5082=UNKNOWN822+FAIL_CLOSED4260；dirty would-send=0/control=0，未发现提交/广播。
- 逐段p50/p99(ms)：JSON解析.0214/.1976；排队.064/440.733；tx解码3.059/25.816；热apply1.383/12.405；冷apply13.738/179.529；search.0812/.1098(n609)；recv→终点22.472/508.010；纯热recv→终点6.268/449.840。绝对mono/wall戳不当时延。全链尚未20ms及格，不把纯热/空块当通过。
- 冷读累计546030、batches106938、batch_items613647、cold总113.049s；这些是冷读+探测开销，不冒逐RPC RTT。引擎逐RPC RTT未暴露=UNKNOWN；预检独立batch RTT3.204ms另项。
- RSS51816KiB/load1 .472；节点由程序健康闸监护。queue.dropped精确计数未暴露，不填0；首份未见连续性丢失提示，不等于证明零丢帧。
- 事后对账MATCH4240/DIFF20，node/feed hash都相同；DIFF主要V3 slot0/4，最大连续2条，原件举例已保存。程序逐次重置缓存后恢复MATCH，不当正确性PASS。监护“持续DIFF”实现为连续3条，目前未触发；20个散差已本报交一级裁，不隐瞒/不外推利润。
- 资源守护每20s核：连接>1/非零提交/永久停/RSS>1200/三次load>1.8/连续3DIFF/hash mismatch/节点暂停>60s只对本run STOP，不重启、不删flag。FIRST9min与之后每小时快照通知已挂；精确字节/命令见证据目录。
- 证据ops/c2/liq/t312-stagec-first-live-20261016T003344Z；本次无真钱，准确度≤1%/无>10%未解释离群与税证齐新增真钱闸仍未过。

- 固定440s数字对应FIXED-003344-SNAPSHOT.json（原监护00:33:44逐行提取）；FIRST-LIVE-SNAPSHOT.json是入收据时另一最新截面，时间不同，不能混为同截面。

2026-10-16T01:30:26.164907+00:00 收口：三连DIFF正确STOP，实际进程结束/0连接，最终29329事件/4dirty would/0提交，dropped0已由summary证；全原件AMD新/data2/liq-g2-stagec-stopped-20261016T011709Z，详REPORT-T324，不重启。
