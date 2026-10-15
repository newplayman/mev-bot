[DONE] T218 — 0RPC现场诊断与获准3行草案已交；公共稳态模型转T219

- T217唯一试跑已停，未重跑。medium63283退出0但零交付；第二high67530退出0，只落TIMELINE/DIAG草稿、未交REPORT。两轮PARTIAL收口，不第三同spec；接受非作者high实际stdout对3原件的数值重算，不接受INITIAL_DRAFT作最终诊断，也未声称runtime测试PASS。原始命令/数值保存NONAUTHOR-HIGH-RAW-COMPUTATIONS.json，root轻核ROOT-DIAG-EVIDENCE-T218.json。
- 可证时间线：14:14:59.550055心跳；14:15:09快照仍读该值、实时cursor52642150；14:15:33.260617 STOP，距最后可证HB33.710562s。14:15:34.135353停机final HB，晚于STOP0.874736s，mtime14:15:34.135519相差0.000166s。两HB内容timestamp差34.585298s，不把30秒快照当逐秒完整写入日志；失败瞬间monitor未留HB原body，确切age/false分支UNKNOWN，不能以final fresh反驳停机。
- 路径：controller HEARTBEAT与实际producer runtime一致，realpath无跳转；未发现读错文件证据。末两付费指标wall gap25.044083s、mono gap25.044078s，差约5μs，排除此段25s由墙钟跳变造成；不能由一次SSH时差宣称全时段绝无时钟漂移。
- 229付费metrics max HTTP latency0.234460s，平均0.101478s；末两getLogs/call HTTP=.041563/.121846s。物理metric间25s不等于远端单请求耗25s，具体等待/CPU/文件锁原先未打点→UNKNOWN。
- 源码关键证据：gen_c112_base_shadow.py:1646的_prefetch_paid_morpho_logs在:1679逐个日志块调用public eth_getBlockByNumber核canonical hash，内层没有head/heartbeat调度；catchup每块外层虽已有poll+HB，但要等预取验证全部返回。write_heartbeat:1564默认10s节流进一步减少边界写入；每块外层服务不能保证内层批次期间≤30s。
- 实际独立counter：runtime-archive gate publicnode123862→最终124000，+138/错误+0，drpc/base_org计数不变；另controller public head4。此138不在229 paid里，精确逐方法/逐笔public时长未落盘，不能把138逐笔断言全为header。顺序源码与25s空档支持内层调度缺口，未证明某个具体锁或每笔都超时。
- 不改5模块而伪写HB/将cursor进度代替HB年龄/放宽30/6/3不可接受。一级14:32已准3行草案：在每个header之前poll_head(min_interval_s=4.0)、write_heartbeat()、STOP则抛出。ops/c2/gen/T218-HEARTBEAT-PROPOSED.patch只+3，内存AST过；未改原source/生产、未称运行修复PASS，canonical hash比较完整保留。
- 反例计划（未执行）：20个慢header串行仍服务head/HB；单次真正卡>30s应仍停；错hash仍拒且不推进缓存/游标；head/付费闸失败STOP前不得再取header；未来/回拨HB时间仍拒。还需注意producer head_stale为30s与严格LIVE head≤6s并非等价，不能用data_fresh=true冒称满足6s。
- 一级14:32新增要求已实派T219重要方案high，0RPC，只出observer public≤200/h稳态模型+最小方案/安全影响+patch草案；日1.9M/$0.57、月$10、3/6/30、5模块当前冻结均未动。observer保持停；新试跑仍需新包用户本人重批。

主原件DATA/observer-t216-authorized-once-q8bqaj2a/{ROOT-DIAG-EVIDENCE-T218.json,NONAUTHOR-HIGH-RAW-COMPUTATIONS.json,DIAG-READONLY-CAPTURE-EXEC.json,METRICS-MONOTONIC-READONLY-EXEC.json,PUBLIC-GATE-COUNTERS-READONLY-EXEC.json}。
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
