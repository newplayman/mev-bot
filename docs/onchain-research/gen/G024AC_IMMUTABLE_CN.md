# G024AC IMMUTABLE 采集结论

- 端点：https://rpc.immutable.com；实际 chainId：13371。来源：https://docs.immutable.com/
- 首次 snapshot UTC：2026-10-11T00:37:29.288762+00:00；latest block/timestamp：44698027 / 1791679049。
- 原采窗口：44696228–44698027；边界真实 timestamp：1791675450–1791679049；实际覆盖秒：3599。
- 候选总数：11；receipt 抽样：11；候选规则为≥2条 runtime keccak 与 shape 校验的 V2/V3 Swap。
- 累计请求：79/1500；HTTP 计数：{'200': 79}；raw body：79；ledger SHA256：`c9a71f2298b801a200f0fba4d2c1798af2876dd55d559debcc50de69e7e85215`。
- 原始响应和 ledger：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ac/immutable_zkevm/raw/`、`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ac/ledger/immutable_zkevm.jsonl`；运行 manifest：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ac/runs/run-20261011-a/immutable_zkevm/manifest.json`。
- endpoint 采集错误：无；窗口日志 archive/pruning 完整性 UNKNOWN。
- 公共 closure：closed_loop UNKNOWN（旧输出0不作真实闭环结论）；observed token cycle true 2 仅诊断；真实 closed fixture NOT_TESTED，WETH/native NOT_VALIDATED，route/net/profit/infrastructure/bot count UNKNOWN。
- 同 to 失败费用：抽样 20/1800 块 (0.011111111111111112)；样本偏差只覆盖候选 top3 to；未扫区间失败数、L1 fee、native 符号金额及全窗费用 UNKNOWN。

- 原窗口与本次累计账本分开；报告不推断成交价、USD 金额、bot 数或策略盈利。
