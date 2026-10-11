[BLOCKED] R044E 原始统计已核，小返修待验收；R044F 仅离线准备。
R044E bab92323 实际输出核对：34,298 行，metrics 34,308，records_truncated 10；11 pinned输入与11输出SHA通过。
三类计数：MISSING_POOL_STATE 16,456；LOCAL_STATE_NOT_INITIALIZED 16,362；MISSING_LOCAL_MARKET_REFERENCE 1,480。
34,298 行涉及391池，唯一block-cycle-pool key 24,328；D516关联同路线证明仍为0，不能推导516全可修。
原5项测试复跑通过，但4项未调用真实诊断判据；输入SHA不匹配未阻止产出，bootstrap分母写死，代表raw缺第三类。
原执行器原预算小返修一次：PID 73868，独立守护 73869，截止 2026-10-11T02:07:39.470300+00:00；不算升级、不增预算。
修复实际反例测试、SHA fail-closed、动态分母、三类raw代表与same_window字段；只离线0RPC。
现有证据不能证明换源可修/engine需改比例；UNKNOWN保留，不把100%潜在上界当修复预期。
R044F 按一级01:28Z开离线准备：flash-medium首档 PID 74194，守护 74195，截止 2026-10-11T02:17:49.256546+00:00。
F先核原binary/source provenance，已有工具离线Mac构建；真正冻结输入逐条重放未证则NOT_REPLAYABLE，禁假数据替代。
同源不同二进制须记录新SHA并证两向逐条差异0后才可候选；家庭节点/2h在线运行均未启动。
已有F预案更新了Mac构建、家庭Linux原binary、Ohio/Tailscale三种方案；后两种仍需用户事项。
证据 T001/R044E-FIRST-ROOT-PROOF.json、两项DISPATCH/SPEC；TASKS和状态板已追加，已notify一级。
