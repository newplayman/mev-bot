# SUI_TRIGGER_T108 交付

当前结论由判据变量和输入动态组合；脚本没有写死运行结论。**结论为负是可接受、甚至预期的结果，不要粉饰。**

脚本、配置、调度器与离线测试已准备。判据严格使用 `>200` 与 `>2000 USD`；恰等于阈值不会触发。窗口为UTC左闭右开24小时，按`(digest,event_seq)`去重并独立报告unique tx。缺时间/digest/seq时coverage不完整，bonus未知输出`PRICE_BLOCKED`，缺失笔数输出`BLOCKED`。

当前本worktree缺可核实的两个协议分页查询adapter，故采集器fail-closed，不会发API请求；尚未部署U26D，scheduler未启动。Suilend奖励单位依赖事件字段与coin metadata；NAVI bonus参数必须逐次读取reserve并按Move内部尺度核验，任一环节缺失均UNKNOWN。不能把本准备结果当作每日观察器已可运行。

离线测试：`python3 -m unittest tools.onchain_research.test_nevm_sui_trigger_t108 -v`。调度器仅前台运行，不使用cron/launchd；首日2026-10-12T07:00Z，截止2026-11-10T07:00Z，错过5分钟记MISSED且不补跑。
