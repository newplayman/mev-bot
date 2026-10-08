[DONE] R-002 已落实并复核；T-002b 无需重复派发
结论：T-002已合并，指定UA覆盖HTTP/REST/WS；三级luna-medium已交付T-002b，与T-005一并验收合并。
证据：Base公共链ID正确；PublicNode/Tenderly 1–1000块日志可用，公共历史读成功；Blockscout TLS EOF、Flashblocks首帧失败均如实留证。
下一步：OP按R-001等用户更正配置；免费源恢复后按既有断点继续普查，当前不重复网络请求。
待批：Blockscout免费key方案见REPORT-T005；本次复核未注册账号、未付费、未调用API。

核实命令：`git merge-base --is-ancestor d00a4d98... HEAD`、`git merge-base --is-ancestor 1b1ce2b4... HEAD` 均exit0；代码固定 `Mozilla/5.0 base-research/0.1`，HTTP/REST请求头与WS `user_agent_header` 已逐处确认。交付、测试和原始数据路径见 REPORT-T002b.md、REPORT-T005.md、T002_RPC_CAPABILITY_CN.md 与 ACCEPTANCE_LOG_CN.md。

默认Python UA造成403与后续日志429/健康503不是同一结论；不得从后续失败推断公共端点永久不可用，也不能将WS握手失败称为免费订阅已经验证成功。固定UA复测已完成，OP暂停遵循R-001的错链等待裁决。
