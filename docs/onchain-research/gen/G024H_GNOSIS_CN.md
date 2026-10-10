二级验收附注：仅接受有界诊断。Gnosis/opBNB分别真实3600秒窗口，候选434/19、抽样50/19；Gnosis 20块内12匹配含3失败，执行费合计9669000000000 wei，不代表全窗费用或净利。Manta窗口UNKNOWN，端点失败不代表全链无机会。路线、完整闭环、native币种、完整费用、净利及G015定档证据待齐。原件保留，父验收副本在规范外置gen/g024h/accepted-source。

[G024H] Gnosis 只读窗口结果
- RPC：公开免 key `https://rpc.gnosischain.com`；实测 chainId=100。
- 首次快照：block 48691949 / timestamp 1791672830 / 2026-10-10T22:53:49Z。
- 冻结窗口：48691335 (1791669230) 至 48691949 (1791672830)，真实跨度 3600s；边界取块 timestamp。
- Swap topic 日志 1540；两条及以上 shape-valid V2/V3 Swap 的候选 434；按 tx hash 确定性抽样 50 (11.52%)。
- 闭环只调用公共 `cycle_closure.analyze(tx, receipt)`；50 笔 closed_loop=0，observed cycle=0；不代表路线不存在。
- closed fixture NOT_TESTED；WETH/native NOT_VALIDATED；route、net profit、infra cost、bot count 均 UNKNOWN。
- Fee：20/615 块 (3.25%)；只按候选 tx 的 top-3 `to` 匹配，12 笔 receipt 全有 status，3 笔失败，样本 execution fee 合计 9669000000000 wei。
- 未扫块/全窗失败分母费用 UNKNOWN；L1 fee、native symbol/decimals、USD 均 UNKNOWN；失败费是样本值。
- Receipt 样本地址集中度：sender top1=0.1600 / HHI=0.0504；recipient top1=0.2800 / HHI=0.1328；不是 bot 指标。
- 累计请求 154（ledger unique id）；raw body SHA 与每请求 pre/post 事件在外置 ledger；单次窗口请求 154。
- 原始数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024h/accepted-source/gnosis/`；manifest/stdout：`.../runs/G024H_20261011T225349Z/` 与 `.../dispatch/`。
- V4 topic probe 0；其它非标事件、全窗池/路线覆盖 UNKNOWN；不定 G015 档。
