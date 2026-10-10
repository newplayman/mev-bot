二级验收附注：仅接受有界诊断；实际174PRE/POST、172bodySHA，2超时无body。XDC日志3599s/22候选已证，但fullblock取样-32603超时中止，fee_sampling=null，失败费用UNKNOWN。HAQQ3584s/Telos3600s仅时间锚，logs覆盖UNKNOWN。负时间差只报告观测差，不证明时钟同步。真实闭环、完整费用/net/G015证据待齐，不追加采集。

# G024O Telos 普查与方法限制诊断报告
- 端点与标识：公共免费端点 `https://rpc1.us.telos.net/evm`，chainId=40（0x28）；首快照 block 493306755 / timestamp 1791675653，观测UTC与块时间差约 -9.9 秒（FRESH）。
- 时间锚定覆盖：二分法探测真实边界块 block 493299554–493306755，timestamp 1791672053–1791675653，跨度 3600 秒（7201 块）；真实边界时间锚定。
- 方法受限诊断：在执行多分片 `eth_getLogs` 时，公共端点在部分区块跨度响应极慢导致连续 HTTP/TCP Timeout（telos-000024、000058）；端点在免费公共负载下超时受限，未能完整采集窗口日志。
- 候选与闭环：候选量 UNKNOWN，receipt 抽样量 0；未执行闭环诊断；`closed_loop` 保持 UNKNOWN，不称真实闭环 0；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 费用核算：无候选及 receipt，未执行区块费用抽样；未扫块费用与全窗失败费均 UNKNOWN，不补 0。
- 证据与定档：路线、净利润、bot 数、基础设施成本均 UNKNOWN；依据规范保持三级有界诊断，证据待齐不做 G015 定档。
- 账本与审计：累计唯一请求 58（含 2 笔超时错误），ledger 116 条，无 RPC 429 速率限制；全部 58 笔 raw body（56 正常 + 2 超时异常）SHA-256 全量核验一致，外置持久化于 `gen/g024o/telos`。
