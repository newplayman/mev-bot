二级验收附注：仅接受有界诊断；实际174PRE/POST、172bodySHA，2超时无body。XDC日志3599s/22候选已证，但fullblock取样-32603超时中止，fee_sampling=null，失败费用UNKNOWN。HAQQ3584s/Telos3600s仅时间锚，logs覆盖UNKNOWN。负时间差只报告观测差，不证明时钟同步。真实闭环、完整费用/net/G015证据待齐，不追加采集。

# G024O XDC 普查与闭环诊断报告
- 端点与标识：公共免费端点 `https://rpc.xdcrpc.com`，chainId=50（0x32）；首快照 block 108216769 / timestamp 1791675351，观测UTC与块时间差约 -3.3 秒（FRESH）。
- 实际覆盖窗口：block 108215093–108216769，timestamp 1791671752–1791675351，跨度 3599 秒；二分法锚定真实边界时间戳。
- Swap 日志与候选：返回 94 条受支持 V2/V3 Swap logs（65 笔交易），经 runtime topic 与 shape 校验后合格候选 tx 22 笔（>=2 Swap）；V4/hook 日志 0 条；全量候选 22 笔。
- 候选抽样：确定性抽样 22/22 笔（上限 50），均同时外置保存真实 tx 与 receipt。
- 闭环诊断：22 笔候选由公共 `tools/onchain_research/cycle_closure.analyze` 诊断；`closed_loop` 22 笔均为 None（UNKNOWN / 未验证），不能称真实闭环 0；observed token cycle 为 True 者 2 笔（仅诊断性观察，非真正闭环）；full_closure 均为 None。
- 限制与诊断：closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；原生资产 decimals/符号未实证不充 ETH；路线、净利、bot 数量与基础设施成本均 UNKNOWN；证据待齐不做 G015 定档。
- 区块费用追溯：在确定性区块费用追溯探测（xdc-000090）时公共端点报 network-level failsafe timeout 错误；全窗失败费、未扫块费用保持 UNKNOWN，不默认 0。
- 账本与审计：累计唯一请求 90（含失败探测 2 笔），ledger 事件 180 条，无 RPC 429；全部 90 笔 raw body 与 SHA-256 全量核验一致，持久化于外置 `gen/g024o/xdc`。
