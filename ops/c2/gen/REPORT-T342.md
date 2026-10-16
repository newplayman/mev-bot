[DONE] T342 补齐观察器15min/小时报并设置整点直接通知；实时源在跑，T308四闸仍须逐项验证
- 实采UTC07:59:30/paid head回07:59:31：head52674112/cursor52674108/lag4；起跑以来2021块/4007.9565s=0.504247块/s，HB07:59:26/年龄约5s，gaps11不增，2348048/2348045与S03696337均活，未重启/未改源。
- 本轮 paid(减起跑前20CU/$0.005256基线)=78760CU/$0.023628；日78780CU/$0.023634，占1.9M CU/$0.57均4.146316%；自$10预付累计$0.028884，推算剩余$9.971116（本地账口径，不冒provider余额）。此补报额外1paid head计入seq5328与日数。
- GraphQL错误stderr0/WATCH STOP-REASON无/EXIT无，停机判词0；实际页数UNKNOWN：gate.json updated仍2026-10-15T14:15:34、无10/16 hourly_counts，不能把内存7页/30min假成已落证21。T341离线持久化改动按一级令保持未合，不热换。
- 旧15min原件现已验：23样本/902.724s，07:07:45实head52672559/cursor52672557/lag2，HBage0.351691–11.291411s，gaps11，STOP/EXIT0；run18040CU/$0.005412(日18060/总$0.010668)。这只证明首15min和后续本次时点，不把采样间隙当连续监测证明；持续停机由常驻WATCH负责。
- 此前欠报原因已实核：我写的MONITOR-RESULT无exit_code、status=FIFTEEN_MINUTES_REVIEW_REQUIRED不在completion_wake白名单，helper实际报missing completion/deadline evidence，导致15min唤醒没送达。retained40307实际exit0已收。现原证不改，新T340-MONITOR-COMPAT.json据该exit0补格式，双通道回执均0；仅补事实通知，不新执行授权。未来副本RUN-MONITOR-FUTURE-V2带exit_code，未重跑观察器。
- 每整点一行改为独立直接通知：本地小时reporter PID18235/retained62581已真实ARMED，首次后续09:00Z，每小时1新paid head上限，经原冻结router/原账/精确PID与argv，不改guard/生产；每slot独立stdout/stderr/exit+summary，直接t2-notify不依赖唤醒schema。08:00槽用07:59:31实采补报并说明时点，不伪造整点精确观测。
- 小时脚本不启停服务/不重启/不动S0/不读钱包key；只用RPC冻结profile路径，SHA源逻辑不改；错误/停止则ESCALATE，已知observer停即结束reporter。页数继续UNKNOWN直到经批版本提供真实计数。源码/计划/原件/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t342-hourly-reconcile-bjqft8sc。
- 新机≤24只读全路径尚未执行，T343仅0RPC真CLI trace与资格出处汇总；源新鲜不等所有资格通过。T341保持现状。

[ESCALATE] Base小时报20261016T0900Z 实采2026-10-16T09:00:02.226660+00:00:lag=UNKNOWN,推进2088/7639s=0.2733块/s,HBage=3499.6s；起跑paid81260CU/$0.024378,日81280CU/$0.024384=4.278%日帽；预付累计$0.029634；GraphQL页UNKNOWN/错0,WATCH判词1,gaps11,停止=True。
