# G024AH 三链主网普查摘要

- 运行日期：2026-10-11 UTC；只读公共免费 RPC，无 key/feed/account/交易签名/资金操作。
- Zircuit (48900)：累计 30 请求；两次边界读取 TLS EOF，原窗口与候选总数 UNKNOWN。
- EDU Chain (41923)：累计 9 请求；窗口实际 2420 秒、头部在首次观测约落后9分16.57秒；候选 0（仅已查询窗口）。
- Superseed (5330)：累计 29 请求；窗口 3600 秒；候选 0（仅已查询窗口）。
- 合计 68 RPC attempts，低于全任务 4500、每链 1500；按每链≤1rps/总≤3rps节流；未观察到 429。
- 请求均 append-only pre/post ledger；失败请求和成功响应 body SHA 在 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ah/`。
- Zircuit 第二次 snapshot timestamp 领先观测 0.41 秒，绝对时间差在阈值内；EDU 头部约落后 9 分钟；freshness 仅阈值，不作为同步证明。
- 候选规则：runtime keccak V2/V3 topic，校验 topics/data shape，同一 tx 至少两条；候选量与抽样分列。
- 无候选链未做费用块采样；未覆盖费用 UNKNOWN。Zircuit没有确定窗口；不能将失败等价为无活动。
- V4正确形状记录 0（仅两个成功扫描窗口）；hook/nonstandard UNKNOWN，不补零。
- sampled successful receipts 0；top1/HHI、失败费样本均不适用/UNKNOWN。
- `cycle_closure.analyze(tx, receipt)` 仅作代码路径；无真实候选未调用；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- closed_loop、route、net profit、infra、bot count、G015 tier 均 UNKNOWN；不把 observed cycle/gross 当作策略收益或 bot。
- 各链原窗口与累计请求分别记录；完整 manifest、交易行、raw、SHA ledger、actualstdout 均在外置目录。

- 二级附注：68PRE/POST/66bodySHA/2无body全核；4真实锚，EDU2420s/3块、Superseed3600s/1801块；Zircuit15+15请求不拼连续窗。EDU9分16.57秒滞后（38分钟文本撤回）；Zircuit负0.41s只绝对120s阈值，旧manifest freshness_pass=False字段排除，时钟同步UNKNOWN。 原窗口与累计请求分开，未测经济闭环/net/infra/G015均证据待齐，不追加采集。
