# R-044F 家庭节点影子重跑规格（DRAFT / NOT_STARTED）
依据一级 2026-10-11T01:25Z 裁决；本文件仅预案，须一级后续放行，当前不访问节点、不启动任务。
目标：家庭节点追平后，复用 R044 同一 engine/watchlist/config，Mac 运行 2h 只读影子，再按 R044C 固定口径对照；不含 hook 模型。
状态源候选：http://192.168.3.111:8547。禁止访问路由器/管理口，不改节点、不启停服务，不使用 Alchemy/key3、不加载私钥，不发交易。
放行前只读闸门（收到放行后才执行）：eth_chainId=4663；eth_syncing=false；链头及链头附近 eth_getBlockByNumber/eth_getLogs/必要 eth_call 可查；记录 block/hash/timestamp/观测时间和延迟。
一级所述预计08:20Z追平只是估计；以实际闸门为准，闸门失败即不启动。两次链头观测须持续增长且与可信参考差距在一级批准阈值内。
输入冻结：R044 binary SHA d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3；watchlist SHA cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f；taxcache、runconfig亦核SHA。
平台待核：旧二进制为 aarch64-musl，Mac 原生兼容性尚未证实；先核 file/架构与现成同构运行方式。若不能运行同二进制，停止并交一级决定同源码构建方案，不静默换版。
bootstrap 和 bridge 区间 getLogs 全部走家庭节点只读 gate，白名单限制为必要读方法；禁发送/签名/trace全量探测/私钥访问。
不依赖 Alchemy 10块限制；区间上限、并发、rps、请求硬上限由一级放行时批准，先给保守12rps/有限切片方案。返回过大可缩片，失败保留原文，连续失败≥10次停机。
启动新 run 目录，旧语料只读；禁止覆盖旧 ledger/输出。记录部署源码/二进制/输入SHA、起止链头与单调时钟、所有RPC请求/响应/ID/错误、逐区间完整交付ledger。
时长7200s，外层超时与收尾余量在放行包中固定；root起进程、独立PID守护自动notify，engine退出码不吞。
覆盖率：窗口链上块为分母，bridge完整区间交付≥95%，空块拉logs记0且不留内部gap；engine事件完整性/ bootstrap成功失败分列，缺失jobs_failed记UNKNOWN。
关机豁免仅最后2片≤20块且缺口/断开时间≥window_end，仍计覆盖分母；中途gap/断连照实FAIL。记录CPU/RSS每10s及block→decision延迟p50/p90/p99。
状态诊断沿用R044E证据字段：初始化/引用/tick/reserves/税/decimals问题逐池记录，不把不限量状态源当已修复engine。
2h后冻结原始输出与manifest，engine/quota/state/feed stop条件均记录；无失败自动换源或重试授权。
R044C口径：非hook watchlist且同tx≥2swap候选，receipt+fulltx+Transfer/WETH Deposit/Withdrawal做资产闭环；缺内部native trace明确UNKNOWN。
Hit：order信号N的池集合⊆对手池集合且成交N+1..N+3；FN：对手池全在非hookwatchlist且N−3..N无相交order，分无信号/有信号未下单；FP为无对应成交上界。
明确去重单位：order associations与unique对手tx分列；部分token-cycle不宣称已证经济套利全集。WETH两路官方router返回相同并保存代码SHA才采用。
对Hit按同资产毛利−我方估算gas统计p50/p90/合计；无法同块换算的净利/USD/日化记UNKNOWN，不以Transfer零差额冒充盈利。
后采预算/方法和停止条件须一级放行明确：receipt/fulltx优先batch，沿用只读gate按元素记账，任何网络UNKNOWN锁存；不自动沿用或增加key3预算。
交付：REPORT-R044F.md≤25行、逐笔Hit/FN/FP CSV、相对R044C/D/E计数与缺陷变化、SHAmanifest、命令和实际输出；根抽3Hit/3FN/3FP逐字对raw。
待一级确定：平台兼容方案、链头新鲜度阈值、家庭节点rps/切片/后采请求预算与启动放行。当前状态NOT_STARTED。

一级01:28Z补充已纳入：①优先同源码commit在Mac编aarch64-apple-darwin，报告“同源不同二进制”，冻结输入离线重放与d343逐条一致后才可候选；②家庭Linux直接运行d343需用户账号；③Ohio经Tailscale需用户执行tailscale up。仅①离线准备已派，源commit/binary对应与重放完整性未证则不放行。
