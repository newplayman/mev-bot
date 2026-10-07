# T005h 状态缺失分区与代码断点（主代理验收版）

冻结快照191109行，窗口4841.200404秒（约80.69分钟），完整8430，不完整182679。含historical state的原因152175，占不完整83.301857%；其余互斥分组为layer stale725、slot0 subcall13587、missing pool13027、local market reference3165。分区总和182679，差值0。行是重复评估次数，非独立机会数量；缺状态的净收益未知。

源码事实：rh_engine/src/main.rs:1027调用启动引导；rh_replay/src/pipeline.rs:1284起将启动任务固定到head_block；:1150起安排有限重试与失败冷却（:50为60秒、:65为最多3次）；:791起重试可重新选current_feed_head。rh_engine/src/tri_runner.rs:216起检查本地价格/费用与池状态，未初始化窗口在评估里输出错误。pipeline.rs:409处hooked V4排除启动引导，是另一覆盖限制。

运行根因仍需每批pinned块、请求发出/完成时间、节点可读状态跨度、重试实际记录来证明。没有证据证明所有错误必然由启动队列老化导致；没有支持250ms出块或90秒样本的本次证据；取消限频前后样本混合，没有受控AB，不能归因效果。historical+stale合计152900只是错误聚合，不应命名为已证明修剪行数。

后续候选为新鲜同块分批引导、受健康护栏约束的重新固定块重试、未初始化池图剪枝及覆盖遥测。必须先比较完整率、固定块年龄及误报，不改成latest逐腿拼接，不改变实盘。

主代理8项测试、原始reason histogram独算及计数+1变异（VALID→INVALID）通过；数据详情在artifacts/ops/t2/census/REPORT-T005h.md。
