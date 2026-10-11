二级验收附注：仅接受有界诊断；63PRE/POST、60响应SHA，3无body超时保留。Aurora14候选仅5对tx/receipt，receipt覆盖不全且fee未完成；Velas/IoTeX只时间锚、日志未知。负时间差不证明时钟同步，真实闭环/net/G015证据待齐。IoTeX外侧锚3602s（53253988）、另可核内侧3600s锚（53253989），都不能冒完整logs窗口。

# G024U IoTeX 普查与方法限制诊断报告
- 端点与标识：公共免费端点 `https://babel-api.mainnet.iotex.io`，chainId=4689（0x1251）；首快照 block 53255418 / timestamp 1791677012，观测UTC与块时间差 -10.40s（FRESH）。
- 时间锚定覆盖：二分法探测真实边界块 block 53253988–53255418，timestamp 1791673410–1791677012 UTC，跨度 3602 秒（1431 块）；仅为时间锚，非全量覆盖。
- 方法受限诊断：在二分探测最后一步 `eth_getBlockByNumber` 遭遇公共端点超时中断（iotex-000016）；端点响应能力受限，未能获取日志。
- 候选与闭环：候选量 UNKNOWN，receipt 抽样量 0；未执行闭环诊断；`closed_loop` 保持 UNKNOWN，不称真实闭环 0；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 费用核算：因无候选及 receipt，未执行区块费用抽样；未扫块费用与全窗失败费均 UNKNOWN，不补 0。
- 证据与定档：路线、净利润、bot 数、基础设施成本均 UNKNOWN；依据规范保持三级有界诊断，证据待齐不做 G015 定档。
- 账本与审计：累计唯一请求 16（含 1 笔超时错误），ledger 32 条，无 RPC 429 速率限制；全部 15 笔正常响应 raw body SHA-256 全量核验一致，1 次超时无 body 不计 SHA 通过；外置持久化于 `gen/g024u/iotex`。
