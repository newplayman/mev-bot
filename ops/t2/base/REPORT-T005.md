[DONE] T-005 公共 RPC 池路由收口：普通只读方法能力表缺项时仍先尝试公共池，Alchemy 仅在公共尝试失败或无已验证专用路由时兜底。
行为：eth_getLogs 跨度、显式历史状态读取归档深度/单点、debug/trace 仍按实测能力守卫；兜底原因区分无公共配置、未验证能力与公共端点失败。
机会证据：knownswap 高度 51666924 的 WETH decimals=18、output token `przUSDC` decimals=6；其 asset 指向 Base USDC，fee-500 同块池给出约 2759.34 USDC/WETH 的终态中间价。
验证：8 个定向 mock 测试通过，含普通读公共成功/失败后 Alchemy、历史状态归档守卫；本轮修复没有发网络请求。
限制：指定公共恢复探测中 Base public 日志 HTTP 429，developer-access 健康头 HTTP 503 因而日志请求未发；没有新日志源可续跑，配额基线仍 unknown。

## 实现
- `research/base/rpc_pool.py` 提供公共优先 JSON-RPC、chain ID 与头滞后守卫、能力/深度路由、加权轮询、熔断恢复、周期复测、Alchemy 兜底原因、logs 自动跨源抽样对账与争议异常；日志争议不会被普通重试吞掉。
- 公共 endpoint 与能力配置分别由 `research/base/public_rpc_endpoints.json`、`research/base/public_rpc_capability_manifest.json` 驱动。普通只读方法即使 manifest 未列也先尝试公共端点；logs 跨度、显式历史 state reads、trace 仍要求已验证能力。归档历史上限仅记录本轮成功验证的 678,013 blocks；后续定向实测作为同一个目标高度证据记录，不外推到更远区间。
- Blockscout `get_json` / `get_blockscout_logs` / `get_address_logs` 限定官方 host/path；Etherscan `module=logs&action=getLogs` 与 v2 全量 `next_page_params` 原样透传。返回 metadata 关联 provider/request_id/attempt_id。
- RPC/REST/WS 共用外置账本；每 attempt 的 `begin` 唯一计数，outcome 共用 ID 不重复累计。账本 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl`（336 行、168 begin attempts）；快照 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.json`。探测文件 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/public_probe.json`。探测计数含健康/周期调用：provider begin 数 base_public 50、base_publicnode 50、base_developer_access 29、base_tenderly 29、Blockscout 4、PublicNode WS 2、Flashblocks WS 4。
- OP 没有任何网络请求。所有实际请求使用固定 UA `Mozilla/5.0 base-research/0.1`，没有更换 IP/代理/身份。Alchemy 占比目标无法由定向端点探测验证，不能声称低于 10%。
- `research/base/rpc_direct_lint.py` 覆盖 `research/base` 与 `tools/t003*.py`，旧 `tools/t003_pooltogether_census.py` 四处直接网络调用导致检查非零退出并阻止运行；文件未修改、未执行。T-003b/c 改为走统一 adapter。

## 验证
执行：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests/research_base -p 'test_rpc_pool.py' -v`，22 tests passed。关键项：`test_same_ledger_allows_parallel_pool_instances_and_appends_attempts`、`test_call_raises_dispute_with_raw_source_metadata`、`test_historical_route_respects_measured_depth_ceiling`、`test_blockscout_get_logs_path_allowlist_and_meta_preserve_raw_page`。
`python3 research/base/rpc_direct_lint.py` 按预期报告上述 4 处 legacy direct access；命令断言该退出码为 1，检查本身通过。

## 实测结论与限制
详细能力表及官方来源见 `docs/base/T002_RPC_CAPABILITY_CN.md`；原始逐请求响应见上述外置 JSON。四个 HTTP endpoint chain ID 均为 0x2105。PublicNode/Tenderly 的 1/10/100/1000-block logs 成功；mainnet.base.org 四跨度实际返回 HTTP 429，developer-access-mainnet.base.org 四跨度实际返回 HTTP 503。known receipt 在 mainnet/Tenderly 成功，PublicNode 403、developer-access 503。历史 WETH decimals eth_call 在 mainnet/developer-access/Tenderly 成功，PublicNode 403；只声明约 100k-block 已测深度。trace 均未能验证成功。PublicNode WSS chainId/head 成功；Flashblocks WS 得到 `ConnectionClosedError`。Blockscout REST 为 `URLError_SSLEOFError`，当前结果不足以区分本地传输与服务端问题。交错头轮询小样本不是传播排序保证。没有对账完整交易日志数据，也没有声称并集完整。

早期测试曾使用 `TemporaryDirectory()`，自动清理了其自身外置临时夹具；未作用于仓库或研究数据。得知本线禁止删除后，测试已改为保留式外置 tempfile helper，不再自动清理。没有删除旧探测账本 `T-005/rpc_usage.json/jsonl`；当前 canonical ledger 仅以上述 shared append JSONL 计数，不合并旧文件。


## 日用量快照（2026-10-08T17:08:26Z 截止）
本段仅读 canonical shared JSONL 一次，按 `outcome=begin` 每 attempt 计数；账本读取时为 88,298 bytes、350 行，其中 175 begin attempts。快照文件 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/rpc_usage_summary.json`；T-003b/c 仍可能追加，所以此快照只对应冻结截止时间。公共 RPC 160 (91.43%)、Alchemy 4 (2.29%)、REST 5 (2.86%)、WS 6 (3.43%)，OP 0。Alchemy 兜底原因字段记录 `all_public_failed` 3 次；其余一次 chainId 校验 attempt 没有兜底原因字段。Alchemy methods 为 eth_blockNumber 1、eth_chainId 2、eth_getBlockByNumber 1；公开方法 CU 表估算 30 CU (占公开 30M CU 额度 0.0001%)，真实账户起始用量与账户占比仍 unknown。所有 provider method-weighted CU 是 4,752，包含公共端点，不能当作 Alchemy 账单。REST 的 `address_logs` / `blockscout_get` 与 WS 的 `websocket_first_frame` 无可直接套用的 JSON-RPC CU，标 unknown。未合并旧 `T-005/rpc_usage.json/jsonl`，也未改写此前日行。


## 同块 archive 能力窄核验（2026-10-08T17:11:59Z）
`knownswap` 目标块 51666924，参考 head 52344937，差值 678,013 blocks。RpcPool 经三家公共 HTTP provider 各发一个 WETH `decimals()` `eth_call`，全部返回 `0x12`。request/attempt IDs：mainnet `f4990cfe24ae4fd4ab48fa598a0229ab` / `b037c84e55884b8cb18cb9313bcf18c3`；developer-access `8ecf0132eba9411eadf2a0e4bcd6534f` / `dacadde0cec342038bf2ce3942eebf38`；Tenderly `e78bef782a33477d914f96d0f7bd256d` / `6d13c1bdd0af425184f96d0f7bd256d`。外置原始记录 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/archive_target_probe_20261008T1712Z.json`，统一账本仍为 `shared/base_rpc_requests.jsonl`。临时 probe 深度边界为 678,013，仅测试进程内设置；本次成功后 manifest 持久记该实测深度和 reference head，不宣称更深历史能力。此前一次本地 route eligibility 拒绝因缺少 `last_head`，ledger 无新增 begin、未触网；记录在 `archive_target_probe.json`。无 Alchemy/OP 请求。


## knownswap token 结构与同块定价辅助核验（2026-10-08T17:18:59Z）
本轮经 `RpcPool` 在 block 51666924 做 11 个 eth_call，加上首次 chainId 校验共 12 begin attempts，全部记录于 canonical `shared/base_rpc_requests.jsonl`；没有 Alchemy/OP 请求。外置完整结果 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/knownswap_token_structure_quote.json` 包含各 request/attempt ID、ABI 原始返回值与解码。

output `0x5e568e9601b049eda5f3e538ff685e5f30284e38` 在该块返回 decimals=6、symbol=`przUSDC`；标准 `asset()` 返回 `0x833589fcd6edb6e08f4c7c32d4f71b54bda02913`，即本次作为 underlying 地址读取的 Base USDC 合约；EIP-4626 `convertToAssets(6713)` 返回 6713 raw。以上表明该 token 的接口行为与 ERC-4626 vault 一致，但不是完整标准符合性审计。selector 与 ABI 来自 [EIP-4626](https://eips.ethereum.org/EIPS/eip-4626)，没有从币名推定价格。

按 [Uniswap 官方 v3 deployment 表](https://docs.uniswap.org/contracts/v3/reference/deployments) 的 Base factory `0x33128a8fc17869897dce68ed026d694621f6fdfd`，用官方 [factory 接口](https://github.com/Uniswap/v3-core/blob/main/contracts/interfaces/IUniswapV3Factory.sol) `getPool` 查询 fee 500、3000、10000，均返回非零池：500=`0xd0b53d9277642d899df5c87a3966a349a798f224`，3000=`0x6c561b446416e1a00e8e93e221854d6ea4171372`，10000=`0x0b1c2dcbbfa744ebd3fc17ff1a96a1e1eb4b2d69`。本次只对 fee-500 池进一步读取 `slot0` 与 `liquidity`：tick=-197093，sqrtPriceX96=4161811962261732103497469，liquidity=1544792102350520871。按 WETH token0、USDC token1 和各自 decimals 归一化，得到约 2759.34333 USDC/WETH 的同块终态中间价。

原样本 WETH input=8,794,849,885 wei，output shares=6713 raw，经 `convertToAssets` 对应 0.006713 underlying USDC；该 input 按 fee-500 终态 midprice 约值 0.0000242680 USDC，事件 output/input 的比值约 276.62 倍。这个差异是排查线索，不能直接视为套利收益：slot0 是区块终态而非该笔交易执行前报价，未测真实执行路径/滑点，且没有同块美元锚；完整交易费用也未按本机会独立归因。因此 `net_profit_usd=null`，未假定 USDC 恒为 1 USD。

## Tenderly logs 官方限制与授权内历史数据源核验（2026-10-08；仅查官方文档，无 API 请求）
Tenderly Node RPC 官方文档明确 keyless public endpoint 按 caller IP 跟踪；Base `eth_getLogs` 每请求最多返回 3,000 条匹配结果，超过会返回 `-32602`，并给出 `Query returned more than 3000 results.`；Base 每 IP 每日响应数据上限 1 GB。该文档没有写 Base `eth_getLogs` 的最大 block span，也没有给该公有 endpoint 的 RPS 数字。因此 `-32602` 本身不能证明跨度上限：若 2000/10000-block 请求的原始 error message 是上面精确文本，应归为结果数限制；若原始 message 不可得，错误细因保持未知。官方文档来源：[Tenderly Node RPC public endpoint limits](https://docs.tenderly.co/node-rpc/overview)（keyless limits 章节）、[Tenderly Base production node announcement](https://tenderly.co/blog/changelog/tenderly-now-supports-base-mainnet-goerli-testnet/)。

以 R-001 采用的 37,836,503-block 历史区间粗估，1000-block 窗口的理论下界为 37,837 次请求；按本线 0.5 RPS 客户端速率约 21.0 小时。该估算假设每窗均可用且结果未触发 3,000 条限制，不含重切、失败/退避和 1 GB/day 响应数据上限；实际耗时可能显著更长。基于 event topic 与 91 个 address OR 的响应密度，官方文档没有能替代实测的结果分布数字。

R-001 授权的地址级替代源仍只有 Base Blockscout；官方 API quick reference 列出 `/addresses/{address_hash}/logs` 与 `module=logs&action=getLogs`，但当前官方文档把 API 入口引到带 key 的 PRO API。Blockscout rate-limit 文档写明免费 PRO 档需要从 dev portal 获取 key（5 RPS、100K credits/day），并说明 public per-chain explorer host 可能因 bot protection 对脚本返回 403，建议程序化访问使用 PRO API。故目前没有官方保证的、无需注册且适合完整程序化地址日志下载的 Blockscout 路径；T-005 实际 REST TLS EOF 也没有证明当前端点可用。来源：[Blockscout API overview](https://docs.blockscout.com/devs/apis)、[API quick reference](https://docs.blockscout.com/endpoint-overview)、[API rate limits](https://docs.blockscout.com/rate-limits)。

R-001 列出的 PoolTogether 官方 subgraph 只获准用于计数交叉核验；需要 The Graph key 时需用户申请免费档，不能在当前权限内改作唯一来源。dRPC / Infura / Envio HyperSync 等需要注册的免费 key 也必须先列明省调用量并请求审批；本轮没有注册、调用或添加数据源。Tenderly 是现有公共 RPC 池中的 keyless `eth_getLogs` 入口，不是另一个地址级索引 API；Blockscout 以外当前无已授权的 keyless address-index source。

## 单次 Tenderly 10k 查询及精确归档高度路由
- 2026-10-08 UTC 单次显式 `eth_getLogs`：沿用 T-003b 91 个 pair 地址与 Swap topic，区间 51662408–51672407（10,000 blocks），固定 UA、0.5 RPS，经 RpcPool `base_tenderly`，无 Alchemy 重试。返回安全错误分类 `code32602_reason_unknown`；request_id `f432d059693848859a5417f6bc488d3d`，attempt_id `3c23ac95dafd41c7aefb2241d51d69e7`，耗时 15.208 秒。不能从该次错误推断跨度限制或 3,000 条限制；10k 能力仍未知，未写入能力清单。
- 修正精确归档高度复用：RpcPool 读取 manifest `archive_probe_block_tag`（或 `archive_verified_block`），该高度可作为单点证据路由，不受后续 head 增长或新进程缺少 head 状态影响；其他历史块仍受实测深度上限约束。回归测试 `test_archive_exact_verified_block_survives_head_growth_but_not_older` 与 `test_historical_route_respects_measured_depth_ceiling` 均通过。

## 公共 RPC 续跑探测与日用量冻结
- 2026-10-08T17:41:43Z 冻结读取唯一来源 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl`，只统计 cutoff 前 `begin`：669 attempts，public RPC 639（95.52%）、Alchemy 16（2.39%）、REST 8（1.20%）、WS 6（0.90%），OP 0。按代码 CU 方法表估算已知方法合计 27,438 CU（Alchemy 120；不是供应商账单）；REST 8 次与 WS 4 次方法 CU unknown。Alchemy 账户既有基线与公共服务配额均 unknown；cutoff 内 16 个 Alchemy begin 中 12 个有 reason `all_public_failed`、4 个无 reason 字段；该原因统计补入 RPC_USAGE.md，JSON snapshot 本身未提取此字段。详见 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/rpc_usage_20261008T174143Z_final.json`；旧 T-005 ledger 未合并，cutoff 后其他采集仍可能追加。
- Base public 对窗口 52002938–52003937、91 地址 OR + Swap topic 发出一次 eth_getLogs，HTTP 429，request_id `3ddd407c619444e398c98565ae495016` / attempt_id `439c005d25d74700b728d3d3a7cffed3`。Developer-access 的 chainId 已校验；周期健康检查 eth_blockNumber 收到 HTTP 503，request_id `9a62515346914f4b8e2a59f70b332d44` / attempt_id `f2633b6038664b08b640e1534c1f545e`，所以日志查询没有发出。两家本轮没有成功日志结果，不可恢复 T-003b 续跑；没有 Alchemy/OP 请求，没有 TLS 验证关闭或代理。
- 地址级替代仍限 R-001 已授权的 Base Blockscout。免费 PRO API key 需用户自行申请/授权，当前未申请、未注册、未调用。[NEED-APPROVAL] 若要用它节省完整扫描调用：对 91 地址逐地址分页，调用数公式为 `Σ ceil(L_i / P)`（`L_i` 为各地址历史日志数，`P` 为每页条数）；相对 37,837 个 1,000-block RPC 窗口，节省量为 `max(0, 37,837 - Σ ceil(L_i/P))`。当前历史条数与每页有效容量未知，故不虚构调用数或节省比例。
