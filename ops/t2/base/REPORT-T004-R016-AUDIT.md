[DONE] T-004-R016-AUDIT

`official_90d` 已停止于 `pagination_exhausted_count_total`。离线核对 17 页共 3,224 rows；页 `countTotal` 恒为 3,224，skip 按实际返回 count 连续推进，3,224 个 `(chainId, txHash, logIndex)` 均唯一且无页内 SHA/count 不匹配。此结论只表示官方 API 分页按其报告总数收口，不是独立链上全量保证。

冻结范围：30 日窗口 `[2026-09-09T00:18:22Z, 2026-10-09T00:18:22Z]` 返回 2,384 rows、2,384 个唯一 event key；90 日窗口 `[2026-07-11T00:18:22Z, 2026-10-09T00:18:22Z]` 返回 3,224 rows。90 日实际最早记录为 `2026-07-11T16:07:51Z`，最新为 `2026-10-08T23:46:57Z`；window cutoff 本身不证明 API 索引完整。固定 `countTotal` 无变化，`conflicting_keys=0`、duplicates=0。所有 rows `chain.id=8453`、`type=Liquidation`，请求窗口内 timestamp 均在所选 90 日边界内；核心 borrower/market/liquidator/amount/block/tx/time 字段缺失数均为 0。repaidAssets JSON 解码类型为 3,019 int、205 str，消费端应以精确整数/字符串处理，避免浮点化。

分页核对摘要：页 skip 序列从 0 到 3,079，最后页 145 rows；每页 `skip_next=skip+count`，总返回数 `sum(count)=3,224`，等于 `pageInfo.countTotal` 和 unique key count。全局 timestamp 按降序排列。10 个页边界将相同 timestamp 的记录分到相邻页（每边界仍严格按 offset 连续，观察到无重复 event key）；排序只指定 timestamp，API 未提供本轮使用的 snapshot cursor/快照 token，因此并发索引改动下的稳定遍历仍不能独立证明。冻结时间和总数固定是本次收口依据。

R015 已有的 Base 4 条 Liquidate event（2 unique tx）均在 GraphQL 90 日页中找到。逐条 txHash/logIndex 核对，block、marketId、borrower、liquidator 对应 caller、repaidAssets 和 seizedAssets 全部匹配：tx `0x214dee8e…baddccd1` 的 logIndex 1358、1370、1374，以及 tx `0xcc5953df…04b9bbe` 的 logIndex 129。source event index 为 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/BASE-r015/meta/event_index_seed_plus_forward.json`，API pages 在下述 raw 目录。

未定价状态：3,224 条 transaction 的 loan/collateral Asset 均没有 `price` 或 `historicalPriceUsd` 字段，因为正式分页 selection 未请求价格；故 6,448 个资产侧没有 API 价格证据。前一轮 schema introspection 只证实字段存在，未查其参数/时间语义。不能按当前 spot 价替代历史成交时价格；历史 USD 估值保持 unknown。资产 address/name/symbol/decimals 均存在，decimals 缺失 0。官方 API 描述的资产 `price`/市场 USD state 不构成此批成交时历史价格证据：[Morpho API](https://docs.morpho.org/developers/api/morpho/)。

分页状态与 summary：`/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016/official_90d/scan_state.json`、`coverage_summary.json`。17 个 raw page 和对应 meta 在同目录 `raw/`、`meta/`；OS raw 文件字节合计 `2,790,940`，与 scan state 相同。scanner `stop_reason=pagination_exhausted_count_total`、`next_skip=3224`、`rows_returned=unique_event_keys=count_total=3224`。

canonical API ledger 冻结（只读；未改 ledger）：`/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`。本轮首 POST begin 为 request `d810d9b203c540b29a52b5abd0412fd6` / attempt `c3b2e36316494cc7b34afdc234f9dea9`，UTC `2026-10-09T00:14:45.494053Z`，ledger line 6020；官方 90 日收集最后 outcome 为 request `72ae4ac3b4754b5eba7bef8295be8e95` / attempt `ef7666e0fad941e1b47dd587ef41c31a`，UTC `2026-10-09T00:19:53.304252Z`，ledger line 6071，success。窗口共 26 unique begins/requests/attempts、52 ledger rows（26 begin + 26 success）、无 error/pending；同一 provider `morpho_graphql`、method `morpho_graphql_query`。26 次由 9 次 discovery/smoke 与 17 页组成，不和此前 R015 begin 数混算。旧客户端最初给 discovery/首个 OP 聚合请求写了 `chain=base` 的 provisional ledger label；实际样本过滤及 body 可确认 Base/OP，后续 adapter 标签为 `multichain`。该标签不是目标链证据，已保留原始账本不修改。

OP 限定结论：先前 API 规模查询返回 18 个 chainId 10 markets，17 个 USD 状态值非空、1 个为 null，且状态时间戳跨多个时段；这只能证明 API 可返回 OP market metadata，不能证明 OP 清算市场少或不存在。本轮没有查询 OP liquidation，按“当前无足够 OP 清算证据，停止额外采集”处理，不下“链上无市场”结论。

实际离线核对输出：`scan stop=pagination_exhausted_count_total pages=17 rows=3224 countTotal=3224 rawbytes_state=2790940 rawbytes_os=2790940`；`page_integrity_errors=[] adv_errors=[] all_page_timestamps_desc=True`；`unique_eventkeys=3224 duplicates=0 chains={8453:3224} types={'Liquidation':3224} missing={} invalid={}`；R015 crosscheck `found=true` 且四条每项 `block/market/borrower/liquidator/repaid/seized_match=true`；`graphql_ledger_events=52 begins=26 outcomes={'begin':26,'success':26} pending_ids=[] page_requests_without_begin_success=[]`。本任务仅离线审计，无新 API/RPC、无代码改动、无测试运行。
