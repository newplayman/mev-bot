[DONE] 持续peer长等待诊断已证有界反例，接仅S0有界等待实现；不把947s整轮归因全确认。

- medium63359/guard64290退出，WT29ee12f9无diff；AST原c158 c32e25e4.../冻结S1 822fd138.../当前S0 hguard9204...提取校验真实，driverSHA b59676e54445e7d3902e75ce178ecb984ab97d20cf0c21d4a57911797fd9404c。
- 原raw SHA b3e168b68fdb180c1bb8f097a2ac5b479b4261f0ecf3cc862fb7a188f483868e复核：3实际进程/24OBS+6S0+3S1，33.441s、S0首请求28.3006s，min1.00135s。二级独立持久fixture复跑33.3628s/3参与者全完成，S0首等待28.24537s、min1.00054s、0间隔违规，exit0。
- 已证当前不对称native锁竞争可让S0直到连续24peer结束才得首次turn。仅是有限peer反例；“必然无限starvation”、实际947s全部来自gate、报告所称全路由timeout30s均不接受为已证。route.SerializedRpc默认timeout12s，其他transport可能30s；远程分段仍UNKNOWN。
- 队列epoch/time.monotonic未发现混算，不能编造生产clock bug；S0真实watch acquire无自定义clock。新实证范围与旧有限6派发安全任务不同，旧两质量轮已收口，不第三同spec。
- 接独立S0-NATIVE-WAIT-FIX medium77558/guard78692 PPID1、deadline20Z；仅research hguard/pure tests，兼容旧c158和冻结S1、持续peer有界得turn或UNKNOWN、绝对等待deadline，保持<=1rps/host1.8与budget/ban，不动observer/S1/生产。如需协作协议变更只具体准备报一级。
- 证据DATA/native-wait-diag/parent-review/{driver_review.py,driver.stdout,driver.exit,independent-summary.json,fixture-*/raw_timestamps_audit.json}，所有mock/无RPC/不删除文件。
