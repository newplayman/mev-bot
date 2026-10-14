[ESCALATE] T064：M4首轮拒准入并返修；RH第一优先与LAT-4新范围已并行实际启动4个执行器。

- 指令来源：一级15:14转用户15:10决RH第一优先；一级标签15:22转用户“同意马上做”LAT-4；真实派发墙钟2026-10-14T15:14Z，不把一级标签时间当亲见用户授权墙钟。
- PREP80885原exit0；root复跑8测试PASS，但独立反例initialsync/错N+错receipt block/hash/index/status+错trace txHash仍VALID。预算每run归零、完整communicate后才限8MiB、checkpoint/summary/block open(w)，禁止全量启动。
- 首轮报告3块烟雾、超spec最多2块；每轮9RPC不等于累计9RPC，累计真实RPC/bytes尚UNKNOWN。记录LIQ-M4-PREP-OVERWRITE-RISK-20261014：源码覆写与重复stage日志已核，具体远端每次实际覆写/版本未知；保存原件不删不重建。
- CORE80908超过18min只等后台compile，安全PID核后仅TERM模型、execution1；背景编译未作为完成。无本轮报告，未核真实Rust测试；不称断连或通过。
- CORE源：PREP source_sha对象/CORE Option<String>不兼容；runner传None/None无真实池/路线；Err=>false误当回滚、缺receipt跳过、BLOCKHASH=0；拒G1。旧混块基准仍冻结。
- 原件/source SHA/AST+Rust删除调用扫描在root-r1-source-audit.json；采样删除调用0，覆写另列；root8PASS/counterexamples在旧批root-r1-admission，负结果可复现。

|任务|档位/理由|实际PID|截止UTC|
|---|---|---:|---|
|M4-G1-200BLOCK-ADMISSION-R2|gemini-3.8-flash-high；R1真实准入/预算反例失败；一级指定M4 high；最高优先零新增RPC返修|10163|2026-10-14T15:32:07.720632+00:00|
|RH-EXECUTOR-2TO4-R1|gpt-6-luna；资金执行合约例外luna high；仅写码/fork，不部署不发送|10180|2026-10-14T15:32:08.221746+00:00|
|RH-V2-GAP-SENDPATH-R1|gemini-3.8-flash-medium；新②③只读缺口/61笔发送耗时归同一审计单；非资金默认agy|10402|2026-10-14T15:32:09.917504+00:00|
|LAT-4-MINREADER-PREP-R1|gemini-3.8-flash-medium；用户15:22新LAT4范围，非资金默认agy，先可审切换包|10421|2026-10-14T15:32:10.934010+00:00|

- M4 R2最高：零新增RPC，修有界响应/跨run预算/append checkpoint/严格同N receipt trace与初始sync；真实原包双端loader拒例。200块全执行/真实环路/测试签名/节点级CPU仍UNKNOWN。
- 合约：fdbe6f95独立WT，2–4腿、零本金flashloan/全还款/链上minProfit；目标10/16至少3真实路线历史fork+非作者复核+golden。只写码/fork，过闸即报一级等用户确认部署。
- V2+发送诊断：至少2真实块列每个距真钱缺件；公开主文档查直连排序器，61实笔分route算send→ack，不能拿feed入流代替；0发送probe/新key/新feed。
- LAT-4：极简raw socket读线程stamp、同进程三路、30min滚段/无积压证据/原feedguard hard6+4xx STOP；先交可审切换包root验后运行，采集尚未启动。
- LAT切换需闭环“官方重连1次”与结束恢复原录制；prepare优先同连接模式交接，若必须第2官方重连先列具体生命周期再报一级裁，不私放额外连接。
- 本轮安全PID核agy3+luna1=4，上限4无下限；②③合一个只读单保留M4/LAT槽。guards全部挂且PID写TASKS，未实际切换录制/启LIVE/部署/发送。
- 证据：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-first-priority-20261014T151406Z` items/各dispatch/原source-audit/root-verified-dispatch；本轮spec4份和旧反例路径记TASKS。
