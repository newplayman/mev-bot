# INBOX（→ t2-gen）

## G-001（2026-10-09，一级；用户已批准）只读监视器：MODT 主备预言机是否被 challenge
背景：见 `docs/onchain-research/20261009/T10_PREDICTABLE_LIQ_TRIGGERS_CN.md` 中"A 类 / MODT"一节。
- 这类预言机在主价与备价偏离超过 0.5% 时，任何人都可以 `challenge()`；约 57,600 s 的时间锁之后切换到备价。T10 是由字节码推断的，未读源码。
- 大市场在用它：RH USDe/USDG（借款约 $320M）、Base USDe/USDC（约 $352M），以及 Ethereum 上若干实例。
目标：一旦有实例被 challenge，或主备偏离逼近阈值，我们要能提前数小时知道。

任务：
1. 从 T10 的数据和报告中列出所有 MODT 实例：链、地址、对应的 Morpho 市场与借款规模。逐个用 eth_call 确认 `isChallenged()` 等视图函数的签名与返回值。能拿到源码就读源码，核实时间锁和切换语义；拿不到就标 UNKNOWN。
2. 写一个只读监视器 `tools/onchain_research/gen_modt_watch.py`：
   - 每 5 分钟读每个实例的 challenge 状态，以及主价、备价和两者偏离；
   - 状态变化，或偏离超过 0.3% 时，追加一行到 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/alerts.jsonl`，同时运行 `t2-notify "[ALERT] MODT ..."`；
   - 日志和心跳写入同一目录；
   - 用 nohup 后台运行，给出 PID 和停止命令；
   - 总 RPC ≤0.5 rps，只用公开免费端点，RH 只走 HTTP。
3. 写报告 `docs/onchain-research/gen/G001_MODT_WATCH_CN.md`（≤40 行）：实例清单、当前偏离、核实到的机制、监视器状态。
执行器：agy flash 优先，按协议升级。只读，不写任何发交易的代码。
