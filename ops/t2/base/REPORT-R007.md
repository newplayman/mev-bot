[DONE] R-007 OP RPC 首轮验证 checkpoint：公共池暂停解除，`RpcPool.from_env` 不再硬禁用 optimism，链 ID=10 守卫保留。
证据：PublicNode HTTP 返回 chainId `0xa`、head `0x96a01ec`，官方 PoolTogether OP factory code 为 4,369 bytes；OP Alchemy 兜底 chainId也为 `0xa`。
下一步：从该官方 factory 做低成本 pair/日志/receipt 抽样，给出执行者与扣费后机会证据；当前还没有 OP opportunity 或净利润结论。
限制：mainnet.optimism.io 的 chainId 调用失败，旧 event ledger 受损，缺少该次底层错误与request ID；归档/eth_getLogs/trace 与 PublicNode WS 能力未验证。
用量：旧 cutoff 的 669 begin 保留为历史基线；发现原 `.jsonl` 被误写成 snapshot 后已原样备份，不恢复或伪造缺口。R-007 新 segment 独立记账；未发 OP 交易、无 Alchemy历史扫块。

## 端点与验证

- Optimism 官方公开 RPC `https://mainnet.optimism.io` 由官方工程博客介绍，OP Stack 官方规格示例也使用该 endpoint。此次通过 `RpcPool` 做一次 `eth_chainId` 检查但失败；原始 event 文件已损坏，无法安全恢复底层 HTTP/TLS 分类或 request ID，因此仅记 `RpcCallError`，不判断服务长期不可用。
- PublicNode 官方 OP gateway 页面列出 HTTP `https://optimism-rpc.publicnode.com` 与 WS `wss://optimism-rpc.publicnode.com`；页面把 RPC/WS endpoint 公开展示，Archive access 另行申请。HTTP 经固定 UA `Mozilla/5.0 base-research/0.1` 和 RpcPool 低频验证：`eth_chainId=0xa`，`eth_blockNumber=0x96a01ec`，对 PoolTogether 官方 OP factory `0x80F86691632d9863E6bCaa472e5c34574F77c7D1` 调 `eth_getCode` 得 4,369 bytes。
- OP Alchemy fallback 使用用户配置的 OP 变量，通过 RpcPool 一次性验证 `eth_chainId=0xa`；return_meta request_id `7bc140f8f46c49ca9ff1b72717dd82a1`，attempt_id `55241e03d66a4d5ab18520570fc3eeb0`。这次发生在损坏前的 snapshot path，未能在新段事件账本中重建。
- PublicNode HTTP 已验证的方法只有 `eth_chainId`、`eth_blockNumber`、`eth_getCode`。`eth_getLogs`跨度、archive、debug/trace 均为未知，WS 尚未探测；不会从 endpoint 页面信息推定这些能力。

来源：[Optimism 官方 Reliability and Hardening](https://optimism.io/blog/reliability-and-hardening)、[OP Stack 官方规格](https://specs.optimism.io/protocol/isthmus/derivation.html)、[PublicNode OP Gateway](https://optimism.publicnode.com/)、[PoolTogether 官方 Optimism deployments](https://dev.pooltogether.com/protocol/deployments/optimism/)、[PoolTogether factory ABI](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpairfactory/)。

## Ledger 轮换与证据边界

- canonical event 文件 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl` 当前内容是 8 行 provider snapshot JSON，不是 NDJSON。未修改原件；副本保存在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/base_rpc_requests_jsonl_corrupt_backup_20261008T181403Z.copy`（6817 bytes，SHA256 `45991b2efec8fd35d7e7ac6ed147619cef16184188cfcdcc84a55aca809678d4`）。原因已由 T-004 确认为脚本把 `.jsonl` event path误当 snapshot path。
- 新增工作段使用 snapshot `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json` 与派生 event `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`。截至 2026-10-08T18:15:10Z 已有 6 个 PublicNode `begin`：`eth_chainId`×3、`eth_blockNumber`×2、`eth_getCode`×1；3 个额外的 begin 是 RpcPool 自动 chainId/head 健康复测。已返回给调用方的目标请求ID：`acd9d7fadf634d6d87e461028964335b`、`a6fca26859aa4df58612edfc6ff1af61`、`311ed90df90041179b5b2e997e8a6f52`。Alchemy与 mainnet.optimism.io 的本次 request IDs 不属于该段账本，依 return_meta/错误表现单独披露，不合并计数。
- 旧 cutoff 的 669 begin 是已知历史基线，不代表当前总量；新的 6 begin 单独作为 increment。事件文件覆盖区间中发生过的请求总量无法复原，累计量与按原因 CU均保持 unknown，不以 677 作为精确累计数。
