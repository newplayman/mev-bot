[DONE] T-004-R016-API

Morpho 官方公共 GraphQL endpoint 经 RpcPool 成功完成 9 次有界只读 POST：6 次 schema introspection、1 次 Base 近 30 日样本查询、2 次 OP 市场规模查询；均 HTTP 200，无 Alchemy、无 key、无 mutation，累计响应 47,724 bytes。适配器已接入唯一共享 ledger，collector 可开始分页；此次只确认接口/首条样本，不声称已取得完整 Base 30 日数据集。

官方文档说明 GraphQL endpoint 为 `https://api.morpho.org/graphql`，Blue 市场交易可查询 `marketTransactions`，Liquidation 类型及 `repaidAssets`、`seizedAssets`、`badDebtAssets`、`liquidator` 字段见 [Morpho Get Data](https://docs.morpho.org/developers/borrow/tutorials/get-data/)。API 文档列明公开 GraphQL playground、Base chainId 8453 与 OP Mainnet chainId 10，以及复杂度上限 1,000,000；企业 API 使用独立 private endpoint/key，未使用：[Morpho API Get Started](https://docs.morpho.org/developers/api/get-started/)。官方也提示缺省首100项及默认 Ethereum 网络，故查询显式使用 chain/time/type 过滤和分页参数。

新增 `RpcPool.query_morpho_graphql(query, variables=None, timeout=20, return_meta=True)`，别名 `get_morpho_graphql`。仅接受以 `query` 或 `{` 开头的查询操作并拒绝 mutation/subscription；固定官方 host、固定 UA、共享 `morpho_graphql` rate reservation 为 0.2 RPS，每次 POST 统一写 canonical begin/outcome event 与 snapshot 计数。成功 metadata 返回完整 JSON body、provider、request_id、attempt_id、HTTP status、原始响应 SHA256 和原始文本；HTTP/transport 与 GraphQL errors 记 error outcome，不将错误信息/响应体写入 ledger。GraphQL `errors` 的安全异常 metadata 仍保留原始响应供 probe 落外盘。单响应上限 20 MiB。

schema 实测 IDs 与外置证据：

| 请求 | request_id / attempt_id | 发现 |
|---|---|---|
| Query root | `d810d9b203c540b29a52b5abd0412fd6` / `c3b2e36316494cc7b34afdc234f9dea9` | `marketTransactions(first, skip, orderBy, orderDirection, where)` |
| 过滤与分页类型 | `800994d3165b46d088717161a719961e` / `6f83210096694a4c9ea7a934ddf5ffea` | `type_in`、`chainId_in`、`timestamp_gte/lte`；pageInfo 为 `count/countTotal/limit/skip` |
| transaction、enum、cursor | `afc6f153781049d492e529288c5c0794` / `c5fa9f39791e48088a38ff6540e8fdb9` | transaction 有 timestamp/block/tx/log index；Liquidation enum；cursor 由 txHash/logIndex 组成 |
| liquidation、market、asset | `59e367a387ee4d51af39435c69f56494` / `a62677044ed242c4b26256f714884875`；`62110fc992a746708274d7fb070524b8` / `11c86fa7ee7a4e3a913fd1556d583f82` | liquidation 数据含 liquidator/repaid/seized/badDebt；market 有 LLTV、loan/collateral Asset；Asset 有 address/name/symbol/decimals 与 price/historicalPriceUsd |
| OP 市场过滤、市场状态字段 | `89fd0fc61e134cc98f62c16047d88dbc` / `502c7d513d954fb6acf6cfe732c9277e` | `markets(where:{chainId_in:[10]})` 可行；`MarketState` 有 borrow/supply assets 和 USD 字段 |

首条 Base 样本 query 显式筛选 `chainId_in:[8453]`、`type_in:[Liquidation]`、Unix timestamp `[2026-09-09T00:15:40Z, 2026-10-09T00:15:40Z]`，`first=1,skip=0`。response `pageInfo.countTotal=2384`、`count=1`；返回 tx `0xbebce2b48823c04371d82ed74b6f876c6ffef07d8395384ab9ab2f39b8180b3b`，block 52356935，时间戳 1791503217，borrower `0x17f5…1f132`，liquidator `0x41C7…874Ae`，WETH/WETH、LLTV 0.945，repaid 2487500000000000、seized 2607456013920407 raw units。response 为 GraphQL 数字类型解析结果；原始 JSON 与 hash/ids 分开落盘，BigInt 金额保留原始 JSON 数值/字符串，不转换浮点。

OP 规模两次 query：先 `first=1` 的分页头验证 `pageInfo.countTotal=18`，request `d9b2b52380b84e42b4e63e3cea4ba478` / attempt `e4f53ef6e0134c08a8c1d33227b94ceb`，body 显示 chainId 10。该 request 在 adapter neutral-chain 修正前 ledger 的 `chain` 标签仍是 `base`，是客户端标签而非数据过滤；不改历史 ledger，按变量与返回 body 判定实际 OP。随后固定过滤 chainId 10、`first=100` 取齐 18 个市场，request `6b39454531844384b1012b651240e3b2` / attempt `6ce50183c03f4487bca74e5c21a9b189`，`countTotal=count=18`、返回行 chain IDs 全为 10。18 市场中 17 个 USD 状态非空，API状态值的非空项和为 `borrowAssetsUsd≈2,727,974.26`、`supplyAssetsUsd≈3,269,738.45`；同一市场 `0xfe1d…ff1fb` 两字段均为 null。各 market state 时间戳从 `2026-03-26T14:04:39Z` 到 `2026-10-09T00:14:59Z`，区块也从 149,467,551 到 157,953,061，不是同一时点快照，故此和仅是 API 返回的跨时间非空状态汇总，不可当成 18 市场同步 TVL。raw/meta 为 `op_market_aggregate.json`、`op_markets_aggregate_all.json`。

对应 raw/meta 在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016/{raw,meta}/`：`schema_query_root.json`、`schema_transaction_types.json`、`schema_transaction_shape.json`、`schema_transaction_fields.json`、`schema_asset_fields.json`、`schema_market_aggregate.json`、`base_liquidation_sample.json` 及上述 OP aggregate 两页。probe 源码为 `tools/probe_morpho_graphql_r016.py`。Probe 运行输出确认各响应 HTTP 200 与 SHA256；Base sample request `cbe948a078fc4b51b7c1b46cc8efe85e` / attempt `450f88bc0ad24889b3d38cd891388513`，SHA256 `16f5875c1ab476fc54542c563659cea2001e56b3493df138868569e9b58403e6`，953 bytes。

验证命令：`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. pytest -q tests/research_base/test_rpc_pool.py -k 'morpho_graphql_query_is_fixed_post_read_only_and_ledgered or morpho_graphql_errors_are_ledgered_without_raw_message'` → `2 passed, 34 deselected in 0.03s`；`git diff --check` 通过。测试覆盖固定 POST/UA/host、mutation 拒绝、request ID 与 ledger begin/success 对齐、GraphQL errors 只记录安全原因并保留错误 raw metadata。没有跑全套测试。

未覆盖项：OP 仅作了两个规模 query，没有查询 OP 清算活动或作“市场太少”推断。`Asset.price` 为当前 spot/有最大延迟语义，不能当作历史成交价格。后续 collector 应显式保留交易 timestamp 与链、按 `first/skip`（或 schema 暴露的 cursor）分页，核对 `pageInfo.countTotal`；历史 USD 估值须验证 `historicalPriceUsd` 的实际参数/时间语义，否则保持 unknown。完整 30–90 天分页由 t003b collector 承担。空 `data` 已作为语义错误计入 ledger；GraphQL `errors` 响应不被当成空集。
