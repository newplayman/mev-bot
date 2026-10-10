二级验收附注：仅接受有界诊断。Gnosis/opBNB分别真实3600秒窗口，候选434/19、抽样50/19；Gnosis 20块内12匹配含3失败，执行费合计9669000000000 wei，不代表全窗费用或净利。Manta窗口UNKNOWN，端点失败不代表全链无机会。路线、完整闭环、native币种、完整费用、净利及G015定档证据待齐。原件保留，父验收副本在规范外置gen/g024h/accepted-source。

[G024H] opBNB 只读窗口结果
- RPC：官方文档列出的公开免 key `https://opbnb-mainnet-rpc.bnbchain.org`；实测 chainId=204，与官方网络资料相符。
- 官方 opBNB 网络信息列原生符号 BNB；本任务未据此换算费用，decimals/金额 USD 仍 UNKNOWN。
- 首个 PublicNode 探测累计 21 次后，`eth_getLogs` 因缺 address 被拒；保留原错与 raw，改用官方公开端点重开窗口。
- 首次成功快照：block 194224478 / timestamp 1791673050 / 2026-10-10T22:57:31Z。
- 冻结窗口：194210077 (1791669450) 至 194224478 (1791673050)，真实跨度 3600s。
- Swap 日志 89；合格候选 19，确定性抽样 19 (100%)；V2/V3 支持 topic shape 校验通过。
- 公共 closure 对 19 笔逐笔分析；closed_loop=0、observed cycle=0；closed fixture NOT_TESTED、WETH/native NOT_VALIDATED。
- route、net profit、infra cost、bot count 均 UNKNOWN；不因候选数少而定 G015 档。
- Fee 块样本 20/14402 (0.139%)；top-3 candidate `to` 在已扫块未匹配到 tx (分母 0)，不能据此声称无失败或零费用；全窗费用 UNKNOWN。
- Receipt 样本地址集中度：sender top1=0.2105 / HHI=0.1136；recipient top1=0.7895 / HHI=0.6343；仅 19 笔地址指标。
- 累计请求 129（含首端点失败的 21）；成功窗口新增 108；每链预算 1500 内。RPC error 不当空日志。
- 外置数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024h/accepted-source/opbnb/`、`.../ledger/opbnb.jsonl`、`.../runs/G024H_RECOVERY_20261011T225731Z/`。
- V4/Hook、其它非标事件、未扫块和全窗口费用 UNKNOWN；无 USD 执行价。
