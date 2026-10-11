# G024X Redstone 普查与方法限制诊断报告
- 端点与标识：公共免费端点 `https://rpc.redstonechain.com`，预期 chainId=690（0x2b2）；未配置 key，严格遵循无凭据公共探测。
- 快照与 Freshness：在首笔探测 `eth_chainId` 时遭遇端点连接重置（redstone-000001, URLError SSL UNEXPECTED_EOF_WHILE_READING）；首快照 missing UNKNOWN，Freshness 无法实证。
- 方法受限诊断：公共端点连接中断，属于端点可得性受限之有界诊断，不代表全链不可用，亦不无限重试或违规引入第三方 key。
- 候选与闭环：时间窗口未建立，候选量 UNKNOWN，receipt 抽样量 0；未执行闭环诊断；`closed_loop` 保持 UNKNOWN，不称真实闭环 0；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 费用核算：因无块高度与候选 receipt，未执行区块费用抽样；未扫块费用与全窗失败费均 UNKNOWN，不补 0。
- 证据与定档：路线、净利润、bot 数、基础设施成本均 UNKNOWN；依据规范保持三级有界诊断，证据待齐不做 G015 定档。
- 账本与审计：累计唯一请求 1（dispatched 1 / error 1），ledger 2 条，无 429 速率熔断；1 次连接中断无 body 不计 SHA 通过；外置持久化于 `gen/g024x/redstone`。
