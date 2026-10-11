# G024AC ROLLUX 采集结论

- 端点：https://rpc.rollux.com；实际 chainId：570。来源：https://docs.rollux.com/docs/help/start-using-rollux-mainnet/
- 首次 snapshot UTC：2026-10-11T00:38:49.289303+00:00；latest block/timestamp：52156945 / 1791679131。
- 原采窗口：UNKNOWN–UNKNOWN；边界真实 timestamp：UNKNOWN–UNKNOWN；实际覆盖秒：UNKNOWN。
- 候选总数：None；receipt 抽样：0；候选规则为≥2条 runtime keccak 与 shape 校验的 V2/V3 Swap。
- 累计请求：12/1500；HTTP 计数：{'200': 11, 'NO_HTTP': 1}；raw body：11；ledger SHA256：`f14d9e7551ce5923f19d9b125e66fc09b7b9c97546284ec2a0e7c024ae6ac12d`。
- 原始响应和 ledger：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ac/rollux/raw/`、`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ac/ledger/rollux.jsonl`；运行 manifest：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ac/runs/run-20261011-a/rollux/manifest.json`。
- 可得性/错误：['RuntimeError: rollux-000012 eth_getBlockByNumber: URLError: <urlopen error _ssl.c:1011: The handshake operation timed out>']；缺失窗口及所有未采证据保持 UNKNOWN。

- 原窗口与本次累计账本分开；报告不推断成交价、USD 金额、bot 数或策略盈利。
