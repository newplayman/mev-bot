# G-A3 ETH Morpho wave

- 选择规则预先固定：在 ETH 日事件中排除 G-A2 已用的 2026-08-25，按数量降序、同数取较新日期；2026-07-15 与 2026-09-26 并列 36，选择 2026-09-26。
- 冻结源：GA morpho wave `events_rawall.jsonl`，manifest 与每条 source raw page SHA 均校验；canonical event binding 为 block、tx index、log index、tx hash、market、borrower。
- 采样窗口：2026-09-26 00:00–2026-09-27 00:00 UTC，ETH chain 1；共 36 条，sNUSD 35 条，AVLT 1 条，覆盖两个 market。
- 状态点：每条事件后第 1、2、3 个区块；共 108 个位置。108/108 经 request ID、原响应与独立重算审计通过，UNKNOWN=0。
- 分资产分类：sNUSD 105/105 零债务；AVLT 3/3 零债务；healthy=0、unhealthy=0、UNKNOWN=0。零债务表示该状态点 position debt 已清偿。
- 状态证据以请求 ID、预扣记录、原始响应 bytes/SHA、tuple、block hash/timestamp 及独立整数重算绑定；只有实际读取的状态可分类。
- 摘要含两条可复核案例：分别覆盖 sNUSD 与 AVLT，各含 canonical event source pointer 和三个 delta 的 request IDs、block anchors、原始债务与 HF。
- 清算路径、可执行 seized amount、quote、FX、gas、滑点和净收益：UNKNOWN；未把全抵押品余额当作可清算数量，也未把状态观察当作胜利。
- 三波 state-only 对照：Base 27 零债务 / 63 healthy；ETH G-A2 45 零债务 / 30 healthy / 24 unhealthy；本波 108 零债务。该对照不满足 G015 三段目标（胜率 ≥15%、月净收益 ≥150 USD），净经济证据不足，仍待证。
- 原始请求、账本预留、输出快照、manifest、摘要、当前工具/config SHA 与命令日志位于外置盘 `gen/ga3_eth_wave/out`；报告仅限本日、两资产、两个 market，不代表全资产或多资产经济结果。

二级有界验收附注：8tests/700原请求SHA-ID-run-method-params-预扣核过，108状态父独立整数深核均borrowShares=0（sNUSD105/AVLT3），4输出manifest SHA核过。原交付108状态仍status=UNKNOWN并保留旧失败reason，与summary VERIFIED矛盾；原件保留，父状态结论来自真实原position/params/block/oracle/IRM复算，不接受摘要状态计数原文。父小修审计成功清旧status/reason，新版本仅tests验证不重复RPC。共享累计101469CU、余698531；GA3 26800CU/700请求无孤立。三波末块状态可读不代表我方捕获、完整路线证伪或三波经济闸门通过；net/G015经济档UNKNOWN。
