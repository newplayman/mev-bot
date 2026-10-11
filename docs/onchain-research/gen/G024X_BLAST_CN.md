# G024X Blast 普查与闭环诊断报告
- 端点与标识：公共免费端点 `https://rpc.blast.io`，chainId=81457（0x13e31）；首快照 block 41434191 / timestamp 1791678197，观测UTC与块时间差 -0.19s（FRESH，无 STALE_ENDPOINT_SNAPSHOT）。
- 时间窗口：按真实边界块 timestamps 锚定 block 41432391–41434191，timestamp 1791674597–1791678197 UTC，跨度 3600 秒（1801 块）；日志覆盖与剪枝状态 UNKNOWN。
- 候选提取：分片（chunk 2000 blocks）扫描获得 49 条受支持 Swap 日志，3 笔交易满足 >=2 真实 V2/V3 Swap topic 及 shape 校验；全候选量 3。
- 抽样与闭环诊断：按确定性 hash 排序处理，成功入库全部 3 笔真实 tx+receipt；交由公共模块 `tools/onchain_research/cycle_closure.analyze(tx,receipt)` 诊断，`closed_loop` 3 笔均为 None（UNKNOWN），不能称真实闭环 0；observed token cycle 0 笔为 true。
- 诊断与证据限制：closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；非支持事件 UNKNOWN，full trace 不采；V4 topic 0 条，非标 UNKNOWN。
- 费用核算：20 块确定性采样覆盖率 1.11%（1801 块分母），top3 to 目标地址在此 20 块中命中 0 笔；已扫样本失败费 0，未扫块费用与全窗失败费均 UNKNOWN，不强算不填 0；L1 fee 虽 receipt 存在但完整费规则缺，保持 UNKNOWN。
- 证据与定档：路线、净利润、bot 数量与 infra 成本均 UNKNOWN；依据规范保持三级有界诊断，证据待齐不做 G015 定档。
- 账本与审计：累计唯一请求 43，ledger 86 条，无 429 速率熔断；43 份响应 body SHA-256 全量核验一致；外置持久化于 `gen/g024x/blast`。
