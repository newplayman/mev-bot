二级验收附注：仅接受有界诊断；63PRE/POST、60响应SHA，3无body超时保留。Aurora14候选仅5对tx/receipt，receipt覆盖不全且fee未完成；Velas/IoTeX只时间锚、日志未知。负时间差不证明时钟同步，真实闭环/net/G015证据待齐。IoTeX外侧锚3602s（53253988）、另可核内侧3600s锚（53253989），都不能冒完整logs窗口。

# G024U 三链普查汇总
- 普查目标：Aurora / Velas / IoTeX 的约 1h 真实时间戳冻结窗口；严格使用无 key 公共免费端点，无账户/无私钥/无交易发送。
- 速率与预算控制：每链 <=1500 请求，全局 <=4500；每链 <=1 rps，全局 <=3 rps；未触发 429 速率熔断。
- 快照 Freshness：三链最新块时间与观测 UTC 均在 1h 阈值内（FRESH），无 STALE_ENDPOINT_SNAPSHOT。
- Aurora（chainId 1313161554）：3600 秒窗口（6148 块），分片获得 131 条 Swap 日志，合格候选 tx 14 笔；入库 5 笔真实 tx 与 receipt；经公共模块 `tools/onchain_research/cycle_closure.analyze` 诊断，5 笔 `closed_loop` 均为 None（UNKNOWN），不能称真实闭环 0；observed token cycle 0 笔为 true。后续因 receipt 响应 null 及超时中断，有界收口。
- Velas（chainId 106）：3352 秒时间锚（90 块）；端点在探测边界块时响应超时（velas-000010），方法受限，候选量 UNKNOWN。
- IoTeX（chainId 4689）：3602 秒时间锚（1431 块）；端点在探测边界块时响应超时（iotex-000016），方法受限，候选量 UNKNOWN。
- 诊断与证据限制：closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；原生符号/decimals 未绑定不充 ETH；路线、净利润、bot 数量与 infra 成本均 UNKNOWN；证据待齐不做 G015 定档。
- 累计请求核数：Aurora 37，Velas 10，IoTeX 16，三链总唯一请求 63（远低于预算 4500）；ledger 记录 126 条；60 份正常响应 body SHA 匹配；3 次超时无 body 不计 SHA 通过；全部数据外置持久化于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024u`。
- 离线验证：7 项 offline 单元测试全部通过；交付物具备可独立审查之完整证据链。
