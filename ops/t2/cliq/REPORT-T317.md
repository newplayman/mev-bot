[ESCALATE] T317 新监护已生效，8548实验规格就绪，首空槽自动派agy2 high（实际PID另报）

- 一级当前裁为来源，未称用户新授权。仅改Mac监护，不改/重启冻结影子、feed、生产服务。
- 本地监护PID34957，unified session15699；影子原PID2031668。滚动小时DIFF>2%或连续≥3条即本run STOP，原连接/RSS/load/submit/节点暂停闸保留。启动重读历史并按seq关联event recv_wall_ns；完整追平后计算比例，无历史初值假停。
- 最新2026-10-16T00:45:59.775446+00:00：57/11436 DIFF=0.4984%（实观测1176s，不冒充已跑满1h）；连接1，RSS65448KiB，load1.3984375。
- 分组按实际cold_reads.reads：无冷读n=195 p50/p99=1.231929/583.035049ms；含冷读n=11241 p50/p99=21.964083/1147.684802ms。初始校准/UNKNOWN单列，无冷读分类不等于生产就绪；冷读ns含探测与fetch，不伪称网络RTT。每小时持续快照/通知。
- 逐条DIFF原件：截至00:45:42Z共55条/11276审计，55条均绑同seq事件/冷读上下文；54条含v3:0、4条含v3:4、1条含v2:8（可重叠）；38条下一审计MATCH，其余含相邻DIFF。保留pred/node/XOR及sqrtPrice/tick字段差，机制根因未有逐tx反事实证据，仍UNKNOWN，不凭‘重置后恢复’断言根因。
- drop当前UNKNOWN：冻结运行输出尚未暴露精确队列计数，已登记下次代码迭代暴露，不填0。
- 新实验T317：specSHA 08ddca2d3393dfa2cab8fbb3764b83df95a1243bcddb63ce7d35a4bed9322c4a；档1第1次agy2 gemini-3.8-flash effort high。当前四实际agy27849/27856/27863/27870仍在跑，上限4；排队守护PID36206，首个已知任务退出即实际起派并追加TASKS/通知PID，不抢杀已有任务。
- 实验先交轻量代码+真实离线测试，根验后实盘机新增恰1条自家8548 newHeads WS运行≤3600s；现有9642仅追读文件，0新增feed、0交易。匹配N+hash及同主机时钟，不用tail落盘时刻；原始时标/负差/未配对/时钟跳变/丢弃分母齐全。真实1h尚未开始，不能报已完成。
- 原件目录：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t317-newheads-and-monitor-20261016T004412Z；新spec：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/specs/T317-newheads-feed-onehour-20261016T004412Z.md。

2026-10-16T00:57:11.782506+00:00 实际派发续记：首空后00:50:06Z已起agy2 high模型PID39963，非守护PID；dispatch原件已存t318-intake/T317-ACTUAL-DISPATCH.json。真实1h采集仍待代码验收。

2026-10-16T01:09:55.280954+00:00 验收续记：原7SHA/旧13tests核，但Close/追读/统计验证/raw等不放行起跑；T321唯一R2 actual48682，8548尚未连；详REPORT-T321。
