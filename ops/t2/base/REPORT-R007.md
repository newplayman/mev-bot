[DONE] R-007 OP已解除阻塞并纳入T-003b；RPC公共池优先，Alchemy仅最后兜底。
证据：公共与Alchemy复测均chainId=0xa；OP factory已枚举74pairs，免费PRO单活跃pair取801tx历史。
机会：补回一笔历史sender奖励851780831273 wei WETH，减API报告费111320052072 wei后正差740460779201 wei（按WETH/ETH 1:1）；当前可达性未证。
下一步：OP单pair801tx与单笔费用/转账样本已合并；和Base两条有界采样并行，不等待OP变量，不外推历史收益。
待批：暂无；R009 Base PRO402不付费，OP免费历史源按统一台账使用。

## 端点与验证

- Optimism 官方公开 RPC `https://mainnet.optimism.io` 由官方工程博客介绍，OP Stack 官方规格示例也使用该 endpoint。此次通过 `RpcPool` 做一次 `eth_chainId` 检查但失败；原始 event 文件已损坏，无法安全恢复底层 HTTP/TLS 分类或 request ID，因此仅记 `RpcCallError`，不判断服务长期不可用。
- PublicNode 官方 OP gateway 页面列出 HTTP `https://optimism-rpc.publicnode.com` 与 WS `wss://optimism-rpc.publicnode.com`；页面把 RPC/WS endpoint 公开展示，Archive access 另行申请。HTTP 经固定 UA `Mozilla/5.0 base-research/0.1` 和 RpcPool 低频验证：`eth_chainId=0xa`，`eth_blockNumber=0x96a01ec`，对 PoolTogether 官方 OP factory `0x80F86691632d9863E6bCaa472e5c34574F77c7D1` 调 `eth_getCode` 得 4,369 bytes。
- OP Alchemy fallback 使用用户配置的 OP 变量，通过 RpcPool 一次性验证 `eth_chainId=0xa`；return_meta request_id `7bc140f8f46c49ca9ff1b72717dd82a1`，attempt_id `55241e03d66a4d5ab18520570fc3eeb0`。这次发生在损坏前的 snapshot path，未能在新段事件账本中重建。
- PublicNode HTTP 后续已实测 `eth_getLogs` 单次1000块跨度和 `eth_call` 工厂/Pair只读方法；仅标记本次跨度成功，不外推全链或更大跨度。archive、debug/trace 均未知，WS 尚未探测。

来源：[Optimism 官方 Reliability and Hardening](https://optimism.io/blog/reliability-and-hardening)、[OP Stack 官方规格](https://specs.optimism.io/protocol/isthmus/derivation.html)、[PublicNode OP Gateway](https://optimism.publicnode.com/)、[PoolTogether 官方 Optimism deployments](https://dev.pooltogether.com/protocol/deployments/optimism/)、[PoolTogether factory ABI](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpairfactory/)。

## Ledger 轮换与证据边界

- canonical event 文件 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl` 当前内容是 8 行 provider snapshot JSON，不是 NDJSON。未修改原件；副本保存在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/base_rpc_requests_jsonl_corrupt_backup_20261008T181403Z.copy`（6817 bytes，SHA256 `45991b2efec8fd35d7e7ac6ed147619cef16184188cfcdcc84a55aca809678d4`）。原因已由 T-004 确认为脚本把 `.jsonl` event path误当 snapshot path。
- 新增工作段使用 snapshot `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json` 与派生 event `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`。截至 2026-10-08T18:15:10Z 已有 6 个 PublicNode `begin`：`eth_chainId`×3、`eth_blockNumber`×2、`eth_getCode`×1；3 个额外的 begin 是 RpcPool 自动 chainId/head 健康复测。已返回给调用方的目标请求ID：`acd9d7fadf634d6d87e461028964335b`、`a6fca26859aa4df58612edfc6ff1af61`、`311ed90df90041179b5b2e997e8a6f52`。Alchemy与 mainnet.optimism.io 的本次 request IDs 不属于该段账本，依 return_meta/错误表现单独披露，不合并计数。
- 旧 cutoff 的669 begin是已知历史基线，不代表当前总量；首轮新段6 begin与近端增量25 begin分段记录，不将受损区间加总。事件文件覆盖区间中发生过的请求总量无法复原，累计量与按原因 CU均保持 unknown，不以 677 作为精确累计数。

## 端点与验证

- Optimism 官方公开 RPC `https://mainnet.optimism.io` 由官方工程博客介绍，OP Stack 官方规格示例也使用该 endpoint。此次通过 `RpcPool` 做一次 `eth_chainId` 检查但失败；原始 event 文件已损坏，无法安全恢复底层 HTTP/TLS 分类或 request ID，因此仅记 `RpcCallError`，不判断服务长期不可用。
- PublicNode 官方 OP gateway 页面列出 HTTP `https://optimism-rpc.publicnode.com` 与 WS `wss://optimism-rpc.publicnode.com`；页面把 RPC/WS endpoint 公开展示，Archive access 另行申请。HTTP 经固定 UA `Mozilla/5.0 base-research/0.1` 和 RpcPool 低频验证：`eth_chainId=0xa`，`eth_blockNumber=0x96a01ec`，对 PoolTogether 官方 OP factory `0x80F86691632d9863E6bCaa472e5c34574F77c7D1` 调 `eth_getCode` 得 4,369 bytes。
- OP Alchemy fallback 使用用户配置的 OP 变量，通过 RpcPool 一次性验证 `eth_chainId=0xa`；return_meta request_id `7bc140f8f46c49ca9ff1b72717dd82a1`，attempt_id `55241e03d66a4d5ab18520570fc3eeb0`。这次发生在损坏前的 snapshot path，未能在新段事件账本中重建。
- PublicNode HTTP 后续已实测 `eth_getLogs` 单次1000块跨度和 `eth_call` 工厂/Pair只读方法；仅标记本次跨度成功，不外推全链或更大跨度。archive、debug/trace 均未知，WS 尚未探测。

来源：[Optimism 官方 Reliability and Hardening](https://optimism.io/blog/reliability-and-hardening)、[OP Stack 官方规格](https://specs.optimism.io/protocol/isthmus/derivation.html)、[PublicNode OP Gateway](https://optimism.publicnode.com/)、[PoolTogether 官方 Optimism deployments](https://dev.pooltogether.com/protocol/deployments/optimism/)、[PoolTogether factory ABI](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpairfactory/)。

## Ledger 轮换与证据边界

- canonical event 文件 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl` 当前内容是 8 行 provider snapshot JSON，不是 NDJSON。未修改原件；副本保存在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/base_rpc_requests_jsonl_corrupt_backup_20261008T181403Z.copy`（6817 bytes，SHA256 `45991b2efec8fd35d7e7ac6ed147619cef16184188cfcdcc84a55aca809678d4`）。原因已由 T-004 确认为脚本把 `.jsonl` event path误当 snapshot path。
- 新增工作段使用 snapshot `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json` 与派生 event `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`。截至 2026-10-08T18:15:10Z 已有 6 个 PublicNode `begin`：`eth_chainId`×3、`eth_blockNumber`×2、`eth_getCode`×1；3 个额外的 begin 是 RpcPool 自动 chainId/head 健康复测。已返回给调用方的目标请求ID：`acd9d7fadf634d6d87e461028964335b`、`a6fca26859aa4df58612edfc6ff1af61`、`311ed90df90041179b5b2e997e8a6f52`。Alchemy与 mainnet.optimism.io 的本次 request IDs 不属于该段账本，依 return_meta/错误表现单独披露，不合并计数。
- 旧 cutoff 的669 begin是已知历史基线，不代表当前总量；首轮新段6 begin与近端增量25 begin分段记录，不将受损区间加总。事件文件覆盖区间中发生过的请求总量无法复原，累计量与按原因 CU均保持 unknown，不以 677 作为精确累计数。

## OP PoolTogether 近端样本（2026-10-08 UTC）

- 全部请求经 `RpcPool` 和新 event ledger `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`，固定 UA，PublicNode 0.5 RPS；未使用 Alchemy。自动健康探测包含在25个begin中（16次目标调用、9次自动检查）。
- `eth_getLogs` 1000-block测试 `[157941428,157942427]`：PoolTogether官方 OP factory PairCreated topic返回0条，request_id `c57c6119b78e4b7badcc3e280ee43fd9`；对抽样pair Swap topic返回0条，request_id `9853691b1b7b49c8b0e0a1f33686080c`。因此成功跨度只表示该单次请求未触发错误，不表示跨全链通用支持或日志覆盖完整。
- 官方factory `totalPairs()`=74（request `6414f21345c34c3f82854029a0097d11`）；读取最新三个已创建pair索引71–73及其 `tokenIn()`、`tokenOut()`、`maxAmountOut()`。raw响应和每次 request/attempt IDs分别在外置 `op_factory_nearhead_logs.json`、`op_factory_pairs_sample.json`、`op_pair_market_sample.json`。pair `0xe288…698c` 的tokenIn/tokenOut都返回OP WETH，虽 `maxAmountOut` raw非零，仍属待核疑点，不视为可交易机会。其余两pair maxAmountOut为0。无近期Swap logs，receipt数量0；净收益未知。

## OP 74-pair OR 查询checkpoint（2026-10-08 UTC）

- 使用PublicNode/RpcPool取得factory `totalPairs()`=74及全部74个 `allPairs(index)` 地址；head为 `0x96a0341`。
- 对74地址数组及官方 `SwappedExactAmountOut` topic作1000-block近端窗口 `[157941594,157942593]` 查询，HTTP 403；ledger request_id `349d8a74be924ee2bb6cf3e449d8a96c`、attempt_id `b45a1558e1ed4576a3901d4f3b8f962b`。只发出首个窗口，余9窗未发。此前3地址OR的1000窗口成功，因此此错误仅说明本次大地址过滤被拒，最大可接受地址数/原因仍未知，不能说公共源普遍不支持logs。
- 全部74个地址及各 `allPairs` attempt IDs已保留在外置 `op_all74_swap_10windows.json`；该请求错误元信息已按canonical ledger补入checkpoint artifact。没有Alchemy调用或OP交易。

## OP WETH/WETH 当前拍卖报价（2026-10-08 UTC）

Pair为 `0xe288c8a0cebaca52e68b1414b03fe0625af0698c`，前序读取的 `tokenIn`/`tokenOut` 均是 OP WETH。PoolTogether 官方 [TpdaLiquidationPair ABI](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpair/) 文档定义 `maxAmountOut()` 和 `computeExactAmountIn(uint256)`，其中后者返回给定输出所需精确输入；`lastAuctionAt`、`lastAuctionPrice`、`targetAuctionPeriod`也是官方公开状态变量。

本次对 pair 做了7个目标只读调用（latest block header、maxOut、精确输入、maxOut复读及3个拍卖状态字段），均经RpcPool/OP PublicNode，request IDs：header `8b16a2b9fabf4ceab23262ec5ecee1a1`；maxOut `db143263da99412fa2398758679ede4e`；精确输入 `57ef1190a0814bc39975e0957242251d`；maxOut复读 `98595e4c2ff74dcd976388581ca4fdf5`；lastAuctionAt `f70a1113d3074811a5b813de24057d8d`；lastAuctionPrice `fd9b5d9bba1441b195ad630e8e1cbb16`；targetAuctionPeriod `7ce8c688ed4947e5b10872c8fc4cd58d`。读取标签为 `latest`，各字段在约19秒内获取，并非严格同一区块快照；取样 block `157942679` 的时间戳为 `1791484135`。`lastAuctionAt`距该时间3360秒、period为21600秒。

maxOut = `2467008078428315` raw units；公式读数 `computeExactAmountIn(maxOut)` = `27401961613131667` raw units；同币差额 `out − in = -24934953534703352` raw units，要求输入约为输出的11.11倍。重读maxOut为 `2467403305611597` raw units。当前结果不支持同币折价毛利。它不回答callback融资与偿还是否可行、gas成本、池是否长期有效，也不是净利润估计。

第一次尝试将eth_call固定到刚读到的区块高度时，被RpcPool本地archive深度守卫拒绝（`No eligible endpoint`）；该调用未发至网络。后续改用官方ABI认可的latest状态读取，不重复74地址OR/403请求。完整原始返回及所有 request/attempt IDs见 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/OP/op_weth_pair_pricing_sample_latest.json`。

R007本轮补核dfafddbe已验收合并：Blockscout PRO四次只读请求，交易状态ok、tx.value=0、三笔WETH流精确闭合并将奖励转入tx.from；internal-transactions空页。二级实际读取原始detail/transfers/internal响应并抽跑两项固定资源/安全输入mock：2 passed。fee为API actual字段，未单列operator fee；正差仅按报告费用与WETH1:1计值，非原生ETH直接收入，不承诺完整净利或当前可达收益。
