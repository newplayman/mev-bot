二级验收附注：仅接受有界诊断；63PRE/POST、60响应SHA，3无body超时保留。Aurora14候选仅5对tx/receipt，receipt覆盖不全且fee未完成；Velas/IoTeX只时间锚、日志未知。负时间差不证明时钟同步，真实闭环/net/G015证据待齐。IoTeX外侧锚3602s（53253988）、另可核内侧3600s锚（53253989），都不能冒完整logs窗口。

# G024U Aurora 普查与闭环诊断报告
- 端点与标识：公共免费端点 `https://mainnet.aurora.dev`，chainId=1313161554（0x4e454152）；首快照 block 219447618 / timestamp 1791676856，观测UTC与块时间差 -2.76s（FRESH）。
- 时间窗口：按真实边界块 timestamps 锚定 block 219441471–219447618，timestamp 1791673256–1791676856 UTC，跨度 3600 秒（6148 块）；日志覆盖与剪枝状态 UNKNOWN。
- 候选提取：分片（chunk 2000 blocks）扫描获得 131 条受支持 Swap 日志，14 笔交易满足 >=2 真实 V2/V3 Swap topic 及 shape 校验；全候选量 14。
- 抽样与闭环诊断：按确定性 hash 排序处理，成功入库 5 对真实 tx+receipt；交由公共模块 `tools/onchain_research/cycle_closure.analyze(tx,receipt)` 诊断，`closed_loop` 5 笔均为 None（UNKNOWN），不能称真实闭环 0；observed token cycle 0 笔为 true。
- 方法限制：后续候选 `eth_getTransactionReceipt` 响应 null 及端点超时中断，抽样上限截至已存 5 笔；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 费用核算：因区块及 receipt 获取超时中断，未执行区块费用抽样；未扫块费用、全窗失败费、USD 估算均 UNKNOWN，不强算不填 0。
- 证据与定档：路线、净利润、bot 数量与 infra 成本均 UNKNOWN；依据规范保持三级有界诊断，证据待齐不做 G015 定档。V4 topic 0 条，非标 UNKNOWN。
- 账本与审计：累计唯一请求 37（含 1 笔超时错误），ledger 74 条，无 429 速率熔断；36 份响应 body SHA-256 全量一致，1 次超时无 body 不计 SHA 通过；外置持久化于 `gen/g024u/aurora`。
