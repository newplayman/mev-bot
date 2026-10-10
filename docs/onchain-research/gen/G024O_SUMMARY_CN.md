二级验收附注：仅接受有界诊断；实际174PRE/POST、172bodySHA，2超时无body。XDC日志3599s/22候选已证，但fullblock取样-32603超时中止，fee_sampling=null，失败费用UNKNOWN。HAQQ3584s/Telos3600s仅时间锚，logs覆盖UNKNOWN。负时间差只报告观测差，不证明时钟同步。真实闭环、完整费用/net/G015证据待齐，不追加采集。

# G024O 三链普查汇总
- 普查目标：XDC / HAQQ / Telos 的约 1h 真实时间戳冻结窗口；严格使用无 key 公共免费端点，无账户/无私钥/无交易发送。
- 速率与预算控制：每链 <=1500 请求，全局 <=4500；每链 <=1 rps，全局 <=3 rps；未触发 429 速率熔断。
- 快照 Freshness：三链最新块时间与观测 UTC 均在 1h 阈值内（FRESH），无 STALE_ENDPOINT_SNAPSHOT。
- XDC（chainId 50）：3599 秒窗口（1677 块），返回 94 条受支持 Swap 日志，合格候选 tx 22 笔；抽样 22/22 笔，全部入库 tx 与 receipt。
- XDC 闭环诊断：22 笔候选经公共 `cycle_closure.analyze` 诊断，`closed_loop` 22 笔均为 None（UNKNOWN / 未验证），不能称真实闭环 0；observed token cycle 为 True 者 2 笔仅诊断参考。
- HAQQ（chainId 11235）：3584 秒时间锚（6 块）；公共端点要求指定地址，无地址 `eth_getLogs` 返回 RPC error -32701，方法受限，候选量 UNKNOWN。
- Telos（chainId 40）：3600 秒时间锚（7201 块）；公共端点分片 `eth_getLogs` 响应超时（原因未证），方法受限，候选量 UNKNOWN。
- 诊断与证据限制：closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；原生符号/decimals 未绑定不充 ETH；路线、净利润、bot 数量与 infra 成本均 UNKNOWN；证据待齐不做 G015 定档。
- 累计请求核数：XDC 90，HAQQ 26，Telos 58，三链总唯一请求 174（远低于预算 4500）；ledger 记录 348 条；172份响应body SHA匹配；另外2次超时无body，不能算SHA通过，外置持久化于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024o`。
- 离线验证：7 项 offline 单元测试全部通过；交付物具备可独立审查之完整证据链。
