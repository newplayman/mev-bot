[ESCALATE] T357：v3正式首报及正确停机，219s完整原件已重算

2026-10-16T04:22:27.837260+00:00。一级T356放行后04:12:37Z按新PREPARED原argv起，实际PID2219946，tmux c2liq-g3-20261016T040826Z；shadow/合成key/0提交。启动及监护时9642/8548各1条连接；截至04:16:06Z触旧规则DIFF三连，监护仅对本run写STOP(rc0)，已核PID退出、两连接均0、STOP保留；无PERMANENT_STOP、不重启。
运行218.787s，原summary事件3362；nodestate2157heads/2157discovery_unknown，全部FAIL_CLOSED_PRE_SIGN，候选0/would0；全程显式submit/broadcast0。宇宙仅2夹具池，would/天不评估。最早1222个旧feed偏移未验事件单列，未当稳态报价。
完整原件 nearest-rank分位(单位ms)：
- 同hash且number MATCH的feed→newHeads n=2140，p50=-0.252584/p90=-0.177213/p99=-0.044406；负值=节点newHeads早于同节点中继到我方，不是相对官方feed。另17 hash-only OFFSET_UNKNOWN单列；1206 UNKNOWN(node_head_missing，含初始feed回补)不填0。
- nodestate batch RTT n=2157，p50=0.599231/p90=1.479525/p99=2.554042。
- nodestate vs fullexec处理结束领先量 n=2122，p50=16.220881/p90=142.922257/p99=533.709498；NEITHER2109、UNKNOWN_FULLEXEC13；成功候选/双方would领先量n0=UNKNOWN，不能把失败关闭更快称可发送领先。
- DIFF21/2109有效MATCH或DIFF=0.9957%，三连触发块组[[89787244, 89787245, 89787246]]；监护采样RSS68100KiB=66.5MiB/load0.336，RSS全程峰UNKNOWN；原summary末RSS另保留。drop字段原件随包，不假无缺口。
原监护一份快照因2MiB分段尚未读完events/nodeevents，不能作全程分母；本报告以停止后完整raw重算，3条headlag原mono差逐ns复核，原summary近似分位与nearest-rank的差异单列为算法不同。
全部29个公开证据文件(27,773,247B)从实机冻结后SHA复制0差到AMD /data2/liq-g2-v3-stopped-20261016T041922Z/raw；含全部DIFF/原events/cold上下文/forensics/summary/原headlag等。排除合成key、wallet锁、UDS与journal，不拷凭据。供一级原作者分析v3.1。
一级最新裁已登记NEXT-SHADOW-MONITOR-RULES.json：未来v3.1影子DIFF三连/比例/哈希异常只记录并标fullexec不可靠；停进程仅连接>1/submit非0/RSS>1200/load持续>1.8/全局PERMANENT_STOP/节点暂停>1min。8548永久停只停nodestate并报。当前v3不重启，未来模板新文件已备不启动，真钱正确性/税/利润闸未改。
证据 ops/c2/liq/t357-v3-live-20261016T041234Z/；fullraw外置盘与AMD路径在STOPPED-ARCHIVE记录。unattended-run只管本PID，监护88516已随停止退出，不持久cron。
