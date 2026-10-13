[DONE] OBS-PERF-REPLAN 89806部分接受，纠正计算并依据一级11:32Z另立P1（2026-10-13T11:43:45.273869+00:00）
- 核PID89806/守护91074均退出，DATA原报告存在：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-perf-replan-20261013/REPORT-OBS-PERF-REPLAN.md。
- 只接受网络payload/RTT未记账、固定5包成本、head/HB时间片及有界自适应方向；未执行性能实验，不采信全文结论。
- 原报告0.5秒/块（2块/s）错：二级已核900块timestamp差1800s，Base为2秒/块=.5块/s。host1.8rps理想3.6RPC/块而非.9，须扣额外请求并受各endpoint约.952rps约束。
- 原“7GraphQL+20验证HTTP”错：20market+20position样本合一个MC3；重刷不覆盖全部5000仓位，源码if (mid,user) not in self.positions已保护旧链上状态，market重写问题另核。
- 原方案A无事件/无HF<1.5省MC3违反价格使HF跨阈值的逐块因果，拒绝；不能以丢查询/范围/更新频率假降lag。
- 现c158已精确Morpho address/topics getLogs、仅事件logs非空才取receipt；新P1进一步range预取省逐块getLogs，逐块状态/HF刷新仍保留；原固定50call候选实跑失败，不生产部署。
- 原自拟零超时/RSS60/fresh90%不是一级部署门槛，不据此阻止一级11:32例外。一级目标两机连续30min lag稳定<150、deadline10/14 00:00Z。
- 二级查[供应商官方限速](https://drpc.org/docs/howitworks/ratelimiting)：公共免费节点通常120000CU/min/IP、最低50400，可能链定制，最大timeout2s、batch<=3、log<=10000；该声明不保证Base当前性能，也不放宽我方<=1rps/host<=1.8rps；HTTP408与429应区分。
- 新任务独立wt/c158基线，真实每attempt前置计账+payload/time/rawSHA；保留key2禁/所有市场/receipt费用真值/UNBACKFILLED。代码65416与两机只读诊断65429均medium，退出守护已挂。
