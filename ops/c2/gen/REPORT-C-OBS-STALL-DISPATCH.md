[ESCALATE] C-OBS-STALL 已只读复核并派 agy medium（2026-10-13T05:39:23Z）
- 05:37:41Z 二级实测新机heartbeat：timestamp_utc=05:36:38Z、last_processed_block=52526187，心跳更新但处理块不前进。
- 原始输出 DATA/gen/c2/c112/observer-stall-20261013/parent-newbox-heartbeat.json；U26D本轮摘录见parent-u26d-heartbeat.json（以文件实际输出为准）。
- 一级05:40Z给出的链头52540103/13916块落后/403和429是诊断线索，二级未重新探测端点，不把它们写为本轮实测。
- 影响：停滞窗口不能用“0条记录”证明无清算；影子/召回有效性须按源块追赶情况重新界定。S1静态市场30/30不证明observer新鲜。
- 派活执行器agy gemini-3.8-flash-medium；独立worktree wt-gen-c112-observer-stall-20261013；PID18414（PPID1存活实证）、退出守护18807；截止2026-10-13T06:39:23Z。
- 17138首次启动立即退出且worker.log=0字节、无报告；已用detach.py隔离启动标准agy-task入口，未升档，不计模型交付失败。
- 自包含规格SPEC-OBS-STALL-CN.md；要求原始UTC/源码SHA/故障控制流、有限免费getLogs诊断、本地恢复策略+mock测试、缺口影响与待批恢复步骤。
- key2/生产进程/配置/开关均不动；archive源/阈值未知则UNKNOWN；恢复生产须一级裁决。
- 当前luna冒烟10769仍在跑，依新规做完即止；并发总数2。不再给codex派普通诊断新活。
