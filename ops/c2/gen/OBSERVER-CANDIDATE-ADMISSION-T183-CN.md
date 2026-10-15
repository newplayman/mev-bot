# Observer 当前候选 head / 全成本 / 准入边界（T183）

冻结252113d7c2572d7e3036bf7e9a4c6543be6f6e5f/source26dec2d7947372a62b56893ffa94c023a0e3baa71c34965d84473772b778b3a1。38项离线独审通过；尚非生产放行。

|情景|head/logs/MC3|CU|美元|H/G/B余量|
|---|---:|---:|---:|---:|
|正常满日+49次采样保守模型|21600/21600/43249|1728980|0.518694|0/10/8541|
|另叠20历史块（保守，head可能重复）|21601/21601/43269|1729420|0.518826|-1/9/8521|
|各方法额外1次（head同节奏时会替代成功）|21601/21601/43250|1729040|0.518712|-1/9/8540|
|receipt失败且pending开启|21600/21600/43249|1728980|0.518694|0/10/8541|

- 代码依据：gen_c112_base_shadow.py:997–1015每轮_verify_samples最多20market各2调用+20position各1调用，共60子调用、1outer；空采样0outer。一日49次=初始化+48轮的保守端点上界，真实半开时间窗可少1。不把+9等无来源文字作证。
- poll_head :1733–1741同时约束上次成功/尝试时刻，单进程每次实际attempt间隔≥4s（force启动除外）；失败会占原有head槽位。连续半开UTC日最多21600个4s槽，强制重启可能新增请求，不能把保守21601表当必然发生，也不能保证任意重启仍够。不得由汇总余量8551推导logs余量8551；实际G仅10。
- head在batch/block边界检查，真实RPC阻塞仍可能超6s；last_head_read_time只成功后写，失败不伪造新鲜。LIVE3块/6s/30s不放宽；head方法帽无重启余量不是模型分母退化，不采worker DEGENERATE自动总裁决。
- 队列模式durable enqueue先于MC3/游标，receipt公网失败不阻游标；实际caller容量/fsync故障停机不跳gap。尚无drainer；verified费单列、net UNKNOWN，不是完整研究PnL。默认未指定journal仍legacy，必须在实际命令显式启用。
- 全部paid H/G/B每attempt20CU，失败不减，先记账后key；总日1.9M/$.57、H21600/G21610/B51790、月$10（比批准17更严）、本地估算余额>$2、50/80告警。它们保证停止上界，不证明吞吐、RTT或错误率。GraphQL/公共回执不计paidCU但有外部请求/耗时；队列满与64MiB日记满拒绝，不清空。
- 新入口profile无效None即退出2，防静默公共回退；不认定历史落后根因。五本地Python模块SHA清单已核，尚不含目标机环境/原账/pin证明的实际可用性。
- 仍须：冻结包本地0RPC装载（在跑）→目标机stage0RPC依赖/实际原配置身份与账余额只读核→一级/用户单独决定付费试跑→批准后部署代码与精确PID/gap/10min真实lag/age/paused/429验收。不自动重启，不移除STOP，不以本页替代批准。

数值原件：DATA/observer-cost-admission-r2-pinned-xwwo2esk/{COST.json,MANIFEST.json,run.json,ROOT-ACCEPTANCE-T183.json}，driver28e5def8；两轮部分收口，原ADMISSION的40子调用、+9余量、8531差值均拒。
