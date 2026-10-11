# G024AC 三链汇总

- **boba**：chainId 288；原窗口 timestamp 1791675421–1791679021 (3600 秒)；候选 0 / receipt 0；累计请求 28/1500；错误 []。
- **immutable_zkevm**：chainId 13371；原窗口 timestamp 1791675450–1791679049 (3599 秒)；候选 11 / receipt 11；累计请求 79/1500；错误 []。
- **rollux**：chainId 570；原窗口 timestamp UNKNOWN–UNKNOWN (UNKNOWN 秒)；候选 None / receipt 0；累计请求 12/1500；错误 ['RuntimeError: rollux-000012 eth_getBlockByNumber: URLError: <urlopen error _ssl.c:1011: The handshake operation timed out>']。

- 请求累计 119/4500；限速为每链≥1.01秒、全局≥0.34秒。
- 公共 `cycle_closure.analyze(tx, receipt)` 是唯一闭环诊断；observed_token_cycle 仅诊断。真实 closed fixture NOT_TESTED，WETH/native NOT_VALIDATED，route/net/profit/infra/bot count UNKNOWN；G015 分档证据不足。
- 费用只覆盖 Immutable 的 20 块确定性样本、候选 top3 to 范围；全窗失败分母及未采块 UNKNOWN。Boba 无候选未请求 fullBlock。Rollux 边界块 TLS 握手超时，窗口、候选与费用 UNKNOWN，未换 endpoint。
- 原始证据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ac`；run manifests：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ac/runs/run-20261011-a`；无 key、账户、交易、签名、trace 或价格推算。

- 二级附注：119 PRE/POST守恒、118bodySHA、4父原锚与11原tx/receipt对核过；11公共模块父复跑closed_loop皆None（2 observed=true仅诊断），旧manifest闭环0排除。Immutable抽20块实际10同to匹配为9成功1失败，失败执行费10544315882264514 wei已从原receipt独立重算；全费/net/G015UNKNOWN。父修未证闭环计数并回归，原窗口与累计分开，不追加采集。
