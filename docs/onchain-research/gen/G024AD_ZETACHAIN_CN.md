# G024AD ZetaChain

- 试用免 key 公共 URL：`https://zetachain-mainnet.public.blastapi.io`；2026-10-11T00:40Z 返回 RPC error，公告该 Blast API 已停用并提示迁移到 Alchemy；本任务不使用 Alchemy。
- 本链本轮 1 个请求、累计 1；ledger pre/post 各 1，RPC error body 与 SHA256 已保留。
- 未获 chainId/边界块时间戳；窗口、候选量、V2/V3/V4/hook/非标事件覆盖均 UNKNOWN。
- 逐请求证据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ad/ledger/zetachain.jsonl`；manifest/raw 在同目录 `runs/`、`raw/`。
- 未因端点失效继续追扫。closed fixture NOT_TESTED，WETH/native NOT_VALIDATED，closure/route/net profit/infra/bot count 与 G015 均 UNKNOWN。
- ZetaChain 文档区分 public 与 private endpoint，并说明公开端点有限制：[RPC/API endpoints](https://www.zetachain.com/docs/reference/api)。
