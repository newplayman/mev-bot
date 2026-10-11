# G024X 三链普查汇总
- 普查目标：Blast / Gravity / Redstone 的约 1h 真实时间戳冻结窗口；严格使用无 key 公共免费端点，无账户/无私钥/无交易发送。
- 速率与预算控制：每链 <=1500 请求，全局 <=4500；每链 <=1 rps，全局 <=3 rps；未触发 429 速率熔断。
- 快照 Freshness：Blast 与 Gravity 最新块时间与观测 UTC 均在 1h 阈值内（FRESH，无 STALE_ENDPOINT_SNAPSHOT）；Redstone 因首探中断保持 UNKNOWN。
- Blast（chainId 81457）：3600 秒窗口（1801 块），分片获得 49 条 Swap 日志，合格候选 tx 3 笔；入库 3 笔真实 tx 与 receipt；经公共模块 `tools/onchain_research/cycle_closure.analyze` 诊断，3 笔 `closed_loop` 均为 None（UNKNOWN），不能称真实闭环 0；observed token cycle 0 笔为 true。20 块确定性抽样覆盖率 1.11%，同 to 命中 0 笔。
- Gravity（chainId 127001）：3600 秒窗口（15230 块），分片扫描标准 Swap 日志 0 条，候选交易量 0 笔；20 块抽样覆盖率 0.13%；闭环保持 UNKNOWN。
- Redstone（chainId 690）：公共免费端点连接重置（SSL UNEXPECTED_EOF），方法受限，快照与候选量 UNKNOWN，有界收口。
- 诊断与证据限制：closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；原生符号/decimals 未绑定不充 ETH；路线、净利润、bot 数量与 infra 成本均 UNKNOWN；证据待齐不做 G015 定档。
- 累计请求核数：Blast 43，Gravity 47，Redstone 1，三链总唯一请求 91（远低于预算 4500）；ledger 记录 182 条；90 份正常响应 body SHA 匹配；1 次连接中断无 body 不计 SHA 通过；全部数据外置持久化于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024x`。
- 离线验证：8 项任务测试通过（父小修后9项）；交付物具备可独立审查之完整证据链。

- 二级附注：91 PRE/POST守恒、90原bodySHA、4原块锚及3真实tx/receipt复跑通过；旧冻结manifest closed_loop_true=0字段排除，三笔实None保持UNKNOWN。Gravity无候选仍扫20fullblocks属无必要预算消耗，未来不得追空块，本次不补采。负freshness差不证明时钟同步；费用/net/infra/G015证据待齐。
