# T-002 免费 RPC 能力探测

探测日期：2026-10-09。所有链调用只读，Alchemy 按每端点 0.5 RPS 起步。私有 WebSocket 变量不在本任务读取范围；本轮仅使用用户确认的 Base / OP Alchemy HTTP 变量和两个公共 HTTP 端点。API key 与含 key 的 URL 不写入本文或探测结果。

## 实测结果

| 别名 | 链校验 / HTTP | `eth_getCode` | `eth_getLogs` | 历史 `eth_call` | Debug / Trace | 限速样本 |
|---|---|---|---|---|---|---|
| `alchemy_base` | chain ID 8453，head 可读 | WETH 非空 | WETH 地址过滤；跨度 1 块成功、46 条；跨度 10 块成功、583 条；跨度 11 块单独复核为 HTTP 400（详细错误原因未保留）；跨度 100、1000 块返回 HTTPError，未保留状态码 | 距 head 100,000 块读取 WETH `decimals()` 成功 | 对 head 内一笔 tx 的 `debug_traceTransaction` 与 `trace_transaction` 均 HTTPError | 3 次连续 head 请求均成功，耗时 8.348 秒，样本约 0.359 RPS |
| `alchemy_op` | 配置变量名指向 OP，但实际 chain ID 为 8453；按 expected chain ID 10 fail closed | 未探测 | 未探测 | 未探测 | 未探测 | 未探测 |
| `base_public` | 本轮 chain ID 请求 HTTPError，端点不可用 | 未探测 | 未探测 | 未探测 | 未探测 | 未探测 |
| `op_public` | 本轮连接为 URLError，端点不可用 | 未探测 | 未探测 | 未探测 | 未探测 | 未探测 |

原始范围、响应数量、调用计数与错误类别保存在外置盘 `base-research-data/T-002/T002_CAPABILITY_PROBE.json`；独立用量账本在 `base-research-data/T-002/T002_RPC_USAGE.json`。链头在测试期间继续推进，因此 46 与 583 是不同查询的返回条数样本。没有找到结果条数上限，也没有把 583 条误写成上限。观察到的跨度证据是 10 块成功、11 块返回 HTTP 400；由于 11 块的响应正文没有保留，不能从这个码独立确认失败原因。官方文档明确写明 Free 的 Base/OP `eth_getLogs` 范围为 10 blocks。后续 T-003 应按不超过 10 块分段，并对单段实际返回做核验；这项建议同时受官方文档与样本支持。

距 head 100,000 块的历史 `eth_call` 成功证明该点可回溯，不代表完整历史范围已被逐段验证。Alchemy 文档列出 Free 套餐支持 Full Archive Data，但本轮没有做全历史扫描。Debug/Trace 失败与免费档文档列出的 Free 不含 Debug API、Trace API 一致；实测只尝试了一笔交易，未运行区块级或筛选式 trace。

RPS 数字只是 3 次调用的低频样本，不表示稳定吞吐上限或服务 SLA。Alchemy Base 在该样本中约 0.359 RPS；每端点客户端默认速率 0.5 RPS。未做压力或持续负载测试。按官方方法价格重算后，本任务独立台账记录 486 CU 的方法成本估算；这是按已尝试调用估算的工作量，不是供应商计量值。账户既有用量仍未知，故无法给账户余额或使用比例的准确数值。

## 公共 Flashblocks WebSocket

Base 官方 `base/base` 仓库 `.env.mainnet` 将 `RETH_FB_WEBSOCKET_URL=wss://mainnet.flashblocks.base.org/ws` 列为可选 Flashblocks 配置；官方 `base/flashblocks-websocket-proxy` 仓库说明该代理向下游节点广播 Flashblocks。依据此来源，本轮尝试对 `mainnet.flashblocks.base.org:443/ws` 做一次 WebSocket 握手，open timeout 5 秒、最大帧 4096 bytes，未发送 JSON-RPC 请求。连接在握手阶段报 `ConnectionClosedError`，未收到首帧，未拿到 HTTP 状态码。

官方代理仓库描述的是 Flashblocks 原始 WebSocket 广播流；它没有把该流说明为 JSON-RPC `eth_subscribe` 服务，也没有在这些来源中承诺公开服务免费额度。本轮因握手失败，未发送 `eth_subscribe`。能确认官方配置中的目标地址，但公开服务的当前可用性、是否免费以及订阅协议仍为**证据不足**。握手记录写入外置探测 JSON。

## 免费额度与 CU 估算

Alchemy 官方定价页当前列出 Free 每月 30M CU，并显示 25 RPS；官方 pricing-plans 文档列出 30M CU，并将 Base Throughput 写为 300 CU/s；Alchemy 2026-08-20 更新的 CU 说明则列 500 CUP/s。官方页面吞吐口径存在差异。本任务从 0.5 RPS 起步且只报告本次样本，不据此推导服务商硬上限。

官方 CU 表确认 `eth_blockNumber` 10 CU、`eth_chainId` 0 CU、`eth_getBlockByNumber` / `eth_getCode` 20 CU、`eth_call` 26 CU、`eth_getLogs` 60 CU、`debug_traceTransaction` 40 CU、`trace_transaction` / `trace_filter` 40 CU、`trace_block` 20 CU。虽然免费档不开放 Debug/Trace API，官方方法价格表仍给出了这些方法的 CU。客户端按官方每方法价格记账，尝试请求（包括失败请求）也会计入估算。将来若 allowlist 增加未出现在价格表中的方法，客户端不杜撰该方法 CU，标记估算不完整、隐藏对应 quota 百分比并将速率降至 0.1 RPS。

30M CU 是账号级公布额度，Base / OP 两个端点在同一台账中共用 `alchemy_account` 预算组。账户在本任务开始前已用 CU，以及其他独立任务同时产生的用量，都无法由本任务的 RPC 台账确认，所以账户基线记为 `unknown`；账本百分比字段只描述本任务估算相对公布额度的比例，不代表账户真实使用比例或剩余额度。台账按 UTC 日/月累计，跨日重启保留月累计、重置日累计；长运行会在每次请求前做桶切换，跨月归零。相同台账路径由进程排他锁保护。达到已知配置额度的本地估值 80% 后自动降至 0.1 RPS 并记录告警。日额度未由官方来源确认为独立固定值，默认留空；调用者可通过 `Endpoint.daily_cu_limit` 配置。

Alchemy 免费 `eth_getLogs` 文档写明 Base / OP 单次跨度 10 blocks，响应上限 150 MB；本轮跨度实测与该跨度限制相符。官方免费档全历史能力不代表无限跨度查询，也不代表一次响应条数固定上限。

## 客户端接口

`research/base/rpc_pool.py` 的 `RpcPool.from_env(ledger_path=...)` 只解析 `RPC_BASE_ALCHEMY_HTTP` 与 `RPC_OP_ALCHEMY_HTTP`；空变量跳过，不运行 shell。默认还纳入公共 Base / OP HTTP 端点。每个 endpoint 首次使用时先校验 chain ID：Base 必须为 8453，OP 必须为 10；不匹配会禁用端点并 fail closed。方法白名单拒绝所有未允许的调用（包括广播、签名与写方法）；按 endpoint 轮转、速率限制和失败退避，按方法计数。调用方必须指定独立台账路径；同一路径同时运行的第二个进程会被拒绝。

T-002 原始 mock 覆盖安全 env 解析、读方法白名单、计数和台账、失败调用记账、重启恢复、共享额度与 80% 降速、链 ID 错配 fail closed。T-005 扩展 mock 增加并行账本、公共池路由、熔断恢复、来源一致性和 REST 元数据覆盖。

## T-005 公共池复测（2026-10-09）

清单位于 `research/base/public_rpc_endpoints.json`，并由 `RpcPool.from_env` 读取；能力结果保存在 `research/base/public_rpc_capability_manifest.json`。候选来源包含 ethereum-lists/chains 的 Base (8453)、OP (10) RPC 字段，以及 Base 官方、PublicNode、Tenderly 官方页面。此次探测只访问 Base；OP 端点已配置为暂停，等待用户纠正配置后再探测，未尝试绕开配置问题。

固定 UA 为 `Mozilla/5.0 base-research/0.1`。外置探测产物 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/public_probe.json` 记录逐 provider 结果。四端点均确认 chain ID `0x2105`。在本次低频小样本中，`base-rpc.publicnode.com` 与 `base.gateway.tenderly.co` 对 factory `eth_getLogs` 的 1、10、100、1000 块请求均成功；`mainnet.base.org` 对这些跨度实际发送后均返回 HTTP 429，`developer-access-mainnet.base.org` 均返回 HTTP 503。这里的 HTTP 错误是真实发出的请求结果，不等价于端点永久不支持这些跨度。receipt 在 mainnet.base.org 与 Tenderly 成功，在 PublicNode 返回 403、developer-access 返回 503。历史约 100,000 块的 WETH `decimals()` eth_call 在 mainnet.base.org、developer-access、Tenderly 成功；对 knownswap 高度 51666924 的追加定向探测中，mainnet.base.org、developer-access、Tenderly 在参考 head 52344937（678,013 块深度）均成功读取 WETH decimals `0x12`，所以 manifest 更新为已测 678,013 块边界；不外推更远历史。PublicNode 的该 eth_call 返回 403。四家 trace 方法均未成功：响应为 HTTP 401/403/429 或 JSON-RPC `-32601`，故不标记支持。

PublicNode WebSocket 成功返回 `eth_chainId` 与 `eth_blockNumber`；Flashblocks WS 握手/首帧尝试失败，错误类为 `ConnectionClosedError`。Blockscout REST 请求在 TLS 连接阶段得到 `URLError_SSLEOFError`，没有 HTTP 状态或响应体，属于当前客户端传输证据不足，不能据此判定服务不可用。头块交错轮询的小样本观察到多个相同高度首次可见时刻，最大观察间隔约 17 秒；这些时间差受轮询间隔约束，仅作采样观察，不是排序保证或稳定传播优势。

原统一请求账本曾位于 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl`，但该文件已被误写成 provider snapshot；原样备份保存于 T-005 数据目录，不能当作可读事件流或恢复完整历史。R-007 新段改用 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json` 作为 snapshot path，由 RpcPool派生同名 `.jsonl` event path。每个 attempt 的 `begin` 是唯一计数来源；outcome 使用相同 request/attempt ID，不重复累计。URL、key 和异常 message 不写入。旧 cutoff 的 669 begin 是已知历史基线，不代表当前完整总数；R-007新段和损坏区间分别记账，不虚构补齐。

Blockscout 只读接口为 `RpcPool.get_json` / `get_blockscout_logs` / `get_address_logs`，固定官方 host/path allowlist，不接受调用方任意 URL；Etherscan 兼容 API 只放行 `module=logs&action=getLogs`。v2 的 `next_page_params` 原样保留供下游分页。REST/JSON-RPC/WS 请求共用 ledger 与跨进程 provider 限速。新直连检查 `python3 research/base/rpc_direct_lint.py` 覆盖 `research/base` 与 `tools/t003*.py`；当前会阻止含 4 处旧直连的 `tools/t003_pooltogether_census.py`，该 legacy 文件未运行。

## R-007 OP 公共 RPC 首轮验证（2026-10-08 UTC）

R-007 已解除 OP 暂停。`RpcPool.from_env` 不再硬禁用 optimism；OP chainId=10 守卫仍在。OP 官方公开 HTTP 候选为 `https://mainnet.optimism.io`，依据 Optimism 官方 [Reliability and Hardening](https://optimism.io/blog/reliability-and-hardening) 与 OP Stack 规格示例；另启用 PublicNode 官方 [OP Gateway](https://optimism.publicnode.com/) 所列的免 key RPC 与 WS 地址。Tenderly 仍未启用；Blockscout 只作既有只读 REST 候选。

OP `mainnet.optimism.io` 的本轮 `eth_chainId` 调用失败（RpcCallError，原事件文件已损坏，未保留 ID/底层安全错误码），因此不将其分类为端点永久不可用。PublicNode HTTP 经 RpcPool 实测：`eth_chainId=0xa`，`eth_blockNumber=0x96a01ec`，对官方 PoolTogether OP factory `0x80f86691632d9863e6bcaa472e5c34574f77c7d1` 的 `eth_getCode` 返回 4,369 bytes。对应 request_id：`acd9d7fadf634d6d87e461028964335b`（chainId）、`a6fca26859aa4df58612edfc6ff1af61`（head）、`311ed90df90041179b5b2e997e8a6f52`（factory code）。OP Alchemy fallback chainId也实测为 `0xa`，request_id `7bc140f8f46c49ca9ff1b72717dd82a1`；其事件未进入新段账本，故此项只按 return_meta 记录。Factory 地址来自 [PoolTogether 官方 Optimism deployments](https://dev.pooltogether.com/protocol/deployments/optimism/)。

R-007后续小样本将 OP PublicNode HTTP 的可用能力扩展为实测 `eth_getLogs`（单次1000块跨度成功）和 `eth_call`（factory `totalPairs()`/`allPairs()`及 pair getter）；manifest仅记录已测上限1000块，archive/debug/trace仍未知，WS仍未探测。UTC 18:20–18:22 的近端窗口 `[157941428,157942427]`：factory PairCreated 0条，抽取pair 71–73的Swapped事件亦0条。`totalPairs()`=74；抽样三pair `maxAmountOut()`分别为2422940247492372、0、0 raw units；第一个pair的tokenIn与tokenOut均为WETH，先作疑点，不视作机会。Ledger在该窗口共25个PublicNode begin，包含9个自动chainId/head检查；Alchemy与OP交易数为0。无swap日志，也无receipt/净利润证据。
## 官方来源

- [Alchemy Free 与其他套餐的官方定价](https://www.alchemy.com/pricing)
- [Alchemy 官方套餐额度说明](https://www.alchemy.com/docs/reference/pricing-plans)
- [Alchemy 官方 CU 说明（2026-08-20 更新）](https://support.alchemy.com/articles/8414803342-what-are-compute-units-cus-and-throughput-compute-units-cups)
- [Alchemy 官方 CU 方法价格表](https://www.alchemy.com/docs/reference/compute-unit-costs)
- [Alchemy `eth_getLogs` 范围与响应限制](https://www.alchemy.com/docs/chains/ethereum/ethereum-api-endpoints/eth-get-logs)
- [Base 官方公共 RPC 状态与变更](https://status.base.org/)
- [Base 官方交易排序与 Flashblocks 说明](https://docs.base.org/specifications/transactions/transaction-ordering)
- [Base 官方 `eth_getTransactionCount` 文档及 preconf HTTP 示例](https://docs.base.org/base-chain/api-reference/ethereum-json-rpc-api/eth_getTransactionCount)
- [Base 官方 mainnet 环境配置中的 Flashblocks WebSocket 地址](https://github.com/base/base/blob/main/.env.mainnet)
- [Base 官方 Flashblocks WebSocket proxy 说明](https://github.com/base/flashblocks-websocket-proxy)
- [ethereum-lists/chains Base (8453) RPC 列表](https://raw.githubusercontent.com/ethereum-lists/chains/master/_data/chains/eip155-8453.json)
- [ethereum-lists/chains OP Mainnet (10) RPC 列表](https://raw.githubusercontent.com/ethereum-lists/chains/master/_data/chains/eip155-10.json)
- [PublicNode 官方 Base 网关与公开 HTTP/WS 端点](https://base.publicnode.com/)
- [Base 状态页：公共 RPC 变更](https://status.base.org/)
- [Blockscout 官方 API 文档](https://docs.blockscout.com/devs/apis)
