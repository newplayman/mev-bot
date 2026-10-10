二级验收附注：仅接受有界诊断。Gnosis/opBNB分别真实3600秒窗口，候选434/19、抽样50/19；Gnosis 20块内12匹配含3失败，执行费合计9669000000000 wei，不代表全窗费用或净利。Manta窗口UNKNOWN，端点失败不代表全链无机会。路线、完整闭环、native币种、完整费用、净利及G015定档证据待齐。原件保留，父验收副本在规范外置gen/g024h/accepted-source。

[G024H] Manta Pacific 只读可得性
- 首试端点 `https://manta-pacific.publicnode.com` 返回 HTTP 404；chain identity/window 均未建立。
- 改用官方 Manta Pacific 信息页列出的公开 RPC `https://pacific-rpc.manta.network/http`。
- 官方信息页与实测 chainId=169 一致；首个有效 identity 请求后，真实 timestamp 边界读取超时。
- 同一免 key 端点独立重试一次，`eth_chainId` 再次超时；按有界策略停止，没有再换端点或把错误当空数据。
- 累计 22 次请求：404 探测 1、官方端点首次尝试 20、重试 1；所有 attempts 均有 ledger 唯一 ID，失败 raw/status/error 可审查。
- 首个官方 RPC 最新块曾读到 9744920 / timestamp 1791673159，但未取得窗口边界块 pair；不声明 1h 覆盖。
- 窗口、候选总量、receipt 样本、Swap/V4 数、fee 样本、closure 结果均 UNKNOWN / NOT MEASURED。
- closed fixture NOT_TESTED；WETH/native NOT_VALIDATED；route、net profit、infra cost、bot count、G015 档均 UNKNOWN。
- 数据与失败响应：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024h/accepted-source/manta/`、`.../ledger/manta.jsonl`、`.../runs/`。
