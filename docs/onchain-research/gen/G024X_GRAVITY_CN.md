# G024X Gravity 普查与闭环诊断报告
- 端点与标识：公共免费端点 `https://mainnet-rpc.gravity.xyz`，chainId=127001（0x1f019）；首快照 block 54061483 / timestamp 1791678244，观测UTC与块时间差 -0.92s（FRESH，无 STALE_ENDPOINT_SNAPSHOT）。
- 时间窗口：按真实边界块 timestamps 锚定 block 54046254–54061483，timestamp 1791674644–1791678244 UTC，跨度 3600 秒（15230 块）；日志覆盖与剪枝状态 UNKNOWN。
- 候选提取：分片（chunk 5000 blocks）扫描获得 0 条标准 V2/V3 Swap 日志，合格候选交易 0 笔；全候选量 0。
- 抽样与闭环诊断：候选量为 0，receipt 抽样量 0；未执行闭环分析；`closed_loop` 保持 UNKNOWN，不称真实闭环 0；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 诊断与证据限制：V4 topic 0 条，非标与未知协议 UNKNOWN；原生符号/decimals 未绑定不充 ETH。
- 费用核算：20 块确定性采样覆盖率 0.13%（15230 块分母），因无候选 to 地址，同 to 匹配 0 笔；未扫块费用与全窗失败费均 UNKNOWN，不补 0。
- 证据与定档：路线、净利润、bot 数、基础设施成本均 UNKNOWN；依据规范保持三级有界诊断，证据待齐不做 G015 定档。
- 账本与审计：累计唯一请求 47，ledger 94 条，无 429 速率熔断；47 份正常响应 raw body SHA-256 全量核验一致；外置持久化于 `gen/g024x/gravity`。
