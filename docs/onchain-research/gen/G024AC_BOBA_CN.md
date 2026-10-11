# G024AC BOBA 采集结论

- 端点：https://mainnet.boba.network；实际 chainId：288。来源：https://chainid.network/chain/288/
- 首次 snapshot UTC：2026-10-11T00:37:01.003637+00:00；latest block/timestamp：40337090 / 1791679021。
- 原采窗口：40335290–40337090；边界真实 timestamp：1791675421–1791679021；实际覆盖秒：3600。
- 候选总数：0；receipt 抽样：0；候选规则为≥2条 runtime keccak 与 shape 校验的 V2/V3 Swap。
- 累计请求：28/1500；HTTP 计数：{'200': 28}；raw body：28；ledger SHA256：`1418474be7c46e698c2a8cd2528b1d05c971b1b6315fa7a11aff8a577ad23d07`。
- 原始响应和 ledger：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ac/boba/raw/`、`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ac/ledger/boba.jsonl`；运行 manifest：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ac/runs/run-20261011-a/boba/manifest.json`。
- endpoint 采集错误：无；窗口日志 archive/pruning 完整性 UNKNOWN。
- 公共 closure：closed_loop UNKNOWN（旧输出0不作真实闭环结论）；observed token cycle true 0 仅诊断；真实 closed fixture NOT_TESTED，WETH/native NOT_VALIDATED，route/net/profit/infrastructure/bot count UNKNOWN。
- 同 to 失败费用：抽样 0/1801 块 (0)；样本偏差只覆盖候选 top3 to；未扫区间失败数、L1 fee、native 符号金额及全窗费用 UNKNOWN。

- 原窗口与本次累计账本分开；报告不推断成交价、USD 金额、bot 数或策略盈利。
