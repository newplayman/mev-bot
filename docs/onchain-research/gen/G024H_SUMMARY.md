二级验收附注：仅接受有界诊断。Gnosis/opBNB分别真实3600秒窗口，候选434/19、抽样50/19；Gnosis 20块内12匹配含3失败，执行费合计9669000000000 wei，不代表全窗费用或净利。Manta窗口UNKNOWN，端点失败不代表全链无机会。路线、完整闭环、native币种、完整费用、净利及G015定档证据待齐。原件保留，父验收副本在规范外置gen/g024h/accepted-source。

[DONE] G024H 有界证据交付（路线、净利与 bot 身份仍 UNKNOWN）
- Gnosis：chainId 100；timestamp 锚定 3600s；434 个合格候选 / 抽 50；closure 与路线不成立为经济证据。
- opBNB：chainId 204；timestamp 锚定 3600s；19 候选 / 抽 19；首次免费端点 getLogs 限制已记账，官方端点成功。
- Manta：chainId 169 有一次有效 snapshot；边界 RPC 两次超时；窗口及候选量 UNKNOWN，不补 0。
- 三链累计唯一请求：305 (Gnosis 154 / opBNB 129 / Manta 22)；均低于每链 1500 与全任务 4500 上限。
- 成功窗口原始采集请求：Gnosis 154；opBNB 108；Manta 0。其余为探测/失败并在累计 ledger 中保留。
- 成功窗口 fee 抽样：Gnosis 20/615 块；opBNB 20/14402 块；Manta未测。未扫块费用均 UNKNOWN。
- Gnosis top-3 `to` 命中 12 笔 receipt (3 fail)；opBNB 命中 0 笔，分母不足以推断窗口无失败。
- 闭环只用公共 `cycle_closure.analyze(tx, receipt)`；真实 closed fixture NOT_TESTED、WETH/native NOT_VALIDATED。
- 所有链 route、净利、基础设施费用和 bot count UNKNOWN；observed cycle/gross 不作为闭环或 bot 证据；不定 G015 档。
- 实际 USD 价格缺失，不转 USD；native symbol/decimals 未验证时不换算。
- 原始 tx/receipt/raw bodies、SHA、逐请求 ledger、stdout/run manifests 全在外置 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024h/accepted-source/`。
- Collector：`tools/onchain_research/gen_g024h_collector.py`；离线 guards：`tests/test_gen_g024h_collector.py`。
- 运行摘要保留于外置 `runs/`；每个 ledger 同时保留 dispatch 与结果事件，唯一请求 ID 可恢复计数。
