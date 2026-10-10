unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
R044 AlchemyHigh原档小返修一次，截止仍18:32:17.912262Z，不增预算；当前tree wt-liq-r044-alchemy-high，base68f10b51。只离线，只改tools/r044_acceptance.py及针对测试/自有R044-ALCHEMY报告；不SSH/RPC/秘密/live/删除/重置，不改Rust和冻结二进制。
根已复跑acceptance15与controller4 PASS；13/3409真实字段解析correct。但独立真实反例：bootstrap_job_counts={'jobs_ok':13}，engine stdout initialized10，被解析failed0/n13/statusCOMPLETE。与注释“缺字段UNKNOWN”冲突：缺任一真实字段必须UNKNOWN，不用别名或猜0；jobs_ok13/jobs_failed0可以COMPLETE，13/3409仍rate13/3422。负值/无穷/坏类型也UNKNOWN，不能抛出或伪造成功。加入这几项真实反例，跑原测试，交新commit与SHA。
根另发现spec口径不可满足：rh_engine/src/main.rs canonical_head_subscription=false（约850行），只处理NodeFullLog并写池事件日志，空块无任何engine处理ACK；不能将日志块/全链块当处理覆盖率。不能自行改口径为bridge delivery，不能改Rust/重建二进制。保留coverage failclosed并在交付首行标[BLOCKED]，报告清楚只能证明watchlist事件块处理，无法证明全链95%，待一级选“bridge逐块完整交付+事件处理对照”的口径或另批engine ACK补丁。此spec歧义本身不算模型失败，不继续做无用升级。
按根实际测试完善报告，不跑真实900s，不自行notifyPASS。实际输出/commit/工作树状态交根，本次截止原预算，独立PID守护已有wrapper自动挂。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
