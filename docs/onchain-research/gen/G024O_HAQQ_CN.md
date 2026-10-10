二级验收附注：仅接受有界诊断；实际174PRE/POST、172bodySHA，2超时无body。XDC日志3599s/22候选已证，但fullblock取样-32603超时中止，fee_sampling=null，失败费用UNKNOWN。HAQQ3584s/Telos3600s仅时间锚，logs覆盖UNKNOWN。负时间差只报告观测差，不证明时钟同步。真实闭环、完整费用/net/G015证据待齐，不追加采集。

# G024O HAQQ 普查与方法限制诊断报告
- 端点与标识：公共免费端点 `https://haqq-evm.publicnode.com`，chainId=11235（0x2be3）；首快照 block 22779546 / timestamp 1791674797，观测UTC滞后 830 秒（<1h，FRESH）。
- 时间锚定覆盖：二分法探测真实边界块 block 22779541–22779546，timestamp 1791671213–1791674797，跨度 3584 秒；仅为时间锚，非全量覆盖。
- 方法受限诊断：公共免费端点对无 address 过滤的 `eth_getLogs` 返回 RPC error -32701（"Please specify an address in your request or order dedicated full node"）；端点方法受限，未能获取日志。
- 候选与闭环：候选数量 UNKNOWN，receipt 抽样量 0；未执行闭环诊断；`closed_loop` 为 UNKNOWN；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 费用核算：因公共端点 logs 限制无候选及 receipt，未执行区块费用抽样；未扫块费用与全窗失败费均 UNKNOWN，不强填 0。
- 证据与定档：路线、净利润、bot 数、基础设施成本均 UNKNOWN；依据规范保持三级有界诊断，证据待齐不做 G015 定档。
- 账本与审计：累计唯一请求 26（含 2 笔 getLogs 失败探测），ledger 52 条，无 RPC 429 速率熔断；全部 26 笔 raw body（24 正常 + 2 错误响应）SHA-256 全量一致，外置持久化于 `gen/g024o/haqq`。
