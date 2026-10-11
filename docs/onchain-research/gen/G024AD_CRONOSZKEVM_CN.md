# G024AD Cronos zkEVM

- 免费公开端点：`https://mainnet.zkevm.cronos.org`；2026-10-11T00:40Z `eth_chainId` 返回 HTTP 403，chainId、窗口、候选量与覆盖均 UNKNOWN。
- 本链本轮 1 个请求、累计 1；ledger pre/post 各 1，失败响应 raw body 与 SHA256 已保留。
- 无快照或 Swap 扫描，因此无候选并非“候选为 0”；V2/V3、V4/hook、非标事件覆盖 UNKNOWN。
- 逐请求证据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ad/ledger/cronos_zkevm.jsonl`；manifest/raw 在同目录 `runs/`、`raw/`。
- 免费 RPC 可用性受限；未切换 IP、未使用 key。closed fixture NOT_TESTED，WETH/native NOT_VALIDATED，closure/route/net profit/infra/bot count 与 G015 均 UNKNOWN。
- 端点地址取自 [Cronos zkEVM 公告](https://blog.cronos.org/p/cronos-zkevm-launches-its-alpha-mainnet)；现场响应决定本次可用性。
