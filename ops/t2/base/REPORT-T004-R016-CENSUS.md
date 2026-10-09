[DONE] T-004-R016-CENSUS
Base Morpho 官方 GraphQL 90 日页集采完：冻结窗 2026-07-11T00:18:22Z–2026-10-09T00:18:22Z，返回 3,224/3,224 项；30 日子集 2,384 项。
事件级规模为 1,841 个 tx、78 个市场、220 个 liquidator；30 日为 1,249 个 tx、47 个市场、114 个 liquidator。
原始金额完整保留，未缺核心字段；未据当前价推历史净利，尚待 t004 对最多 10 笔做链上抽核。
下一步：t004 使用外置分页原文抽核并接续收益/费用分析；本报告仅证明 Morpho API 分页结果，不宣称链上全量独立验证。

本次经合并后的 `RpcPool.query_morpho_graphql` 对官方 endpoint `https://api.morpho.org/graphql` 发只读 query。参数固定 `chainId_in=[8453]`、`type_in=[Liquidation]` 和冻结 Unix 时间边界；没有加 `market.listed` 过滤，因此包含未列入 Morpho 前端列表的市场。选择字段包括链 ID、tx hash、timestamp、blockNumber、txIndex、logIndex、borrower、marketId、LLTV、loan/collateral token 地址与元数据、market listed 标记，以及 liquidator、repaid/seized/bad-debt assets/shares。

冻结 2026-10-09T00:18:22Z 一次生成；90 日 `[2026-07-11T00:18:22Z, 2026-10-09T00:18:22Z]`，30 日子窗口 `[2026-09-09T00:18:22Z, 2026-10-09T00:18:22Z]`。分页使用 schema 所示 offset：首请求 `first=100, skip=0` 返回 `pageInfo.count=96, limit=100`，下一 skip 用已返回 96；其后 200 条页按 `skip += pageInfo.count` 前进，末页返回 145 条。17 页汇总与每页 `countTotal=3224` 相符，scan state 为 `pagination_exhausted_count_total`。跨页时间戳未发现倒序边界；按 `(txHash, logIndex)` 去重为 3,224 个事件键，无重复或冲突。offset/API 排序对同一 timestamp 的稳定次序未能独立证明，故以 API 返回总数和无键冲突为来源内完整性证据，不提升为链上绝对全量证明。

机器摘要与完整 raw 页、request metadata 均在外置路径 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016/official_90d/`：`coverage_summary.json` SHA-256 `58e9960bba61433c9cf83bd3dabdec7580e6b56349a00f8763b1d08b9a78a1db`；`scan_state.json` 保存冻结点、每页 skip/first/count/cursor 边界、request/attempt IDs、response hash 与停止原因；`raw/page_skip_*.json` 和 `meta/page_skip_*.json` 保存原始响应及 envelope。17 页原文共 2,790,940 bytes。首正式页 request `ede8d87c6caa46489aebee2d9a4b25b1`，attempt `0b7471dbf303404cbc7a5671e7d3bf87`，SHA-256 `003c90d40669db5197cfc95ddfa57e4f38600c31e48e39dc1a9919ec26b7f064`。共享 GraphQL ledger 检查为 26 个 begin / 26 个 outcome 成功；其中本 collector 17 页，余下为先前 schema/smoke 查询。

摘要统计：90 日 3,224 行组成 1,841 个 tx，其中 376 个 tx 含多条 Liquidation 行、单 tx 最多 30 行；30 日 2,384 行组成 1,249 个 tx，其中 282 个 tx 多行。90 日涉及 78 个 market 和 220 个 liquidator，30 日涉及 47 个 market 和 114 个 liquidator。按 Liquidation 行数计算，90 日 top1/top3/top5 liquidator 份额为 13.37%/26.09%/35.27%；30 日为 18.08%/33.18%/43.54%。这是 API 返回行口径，不是按独立 tx 的执行者份额。

金额字段保留 JSON 原值，不转 float：90 日 `repaidAssets` 有 3,019 个整数与 205 个十进制字符串；`seizedAssets`、资产地址/精度、borrower、market、liquidator 等所选核心字段缺失计数为 0。资产 `decimals` 在 schema 是 GraphQL Float，仅作为元数据保存，计算时须按其十进制字符串处理。此 collector 未查询历史价格，也未计算历史 USD、净收益或健康度跨线延迟；任何 GraphQL 当前价不能直接当清算时成交价。未列入的链上地址事件、索引迟滞、API 索引覆盖外记录仍可能存在。

R015 已有 Base seed 离线命中：交易 `0x214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1` 有 3 行同块 52346290 / market `0x8793cf302b8ffd655ab97bd1c695dbd967807e8367a65cb2f4edaf1380ba1bda`，repaid raw 分别 `9952457`、`51310397`、`3146713284`。R015 新交易 `0xcc5953dfdd0ba1e8f6bfa7fa5fd62cce7ff5f8ac5fb8309ac3a6eba2046b9bbe` 命中 1 行，block 52356126，repaid `1490001321513096` / seized `1903890577488954` raw。两者可优先用于 API/链上对账，避免重复已有 receipt。

验证命令与实际输出：

```text
python3 -m py_compile research/base/scan_morpho_graphql_r016.py tests/research_base/test_morpho_graphql_r016.py
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. pytest -q tests/research_base/test_morpho_graphql_r016.py
..                                                                       [100%]
2 passed in 0.02s
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 research/base/scan_morpho_graphql_r016.py --max-pages 1
page skip=0 first=100 count=96 total=3224 unique=96 request_id=ede8d87c6caa46489aebee2d9a4b25b1 sha256=003c90d40669db5197cfc95ddfa57e4f38600c31e48e39dc1a9919ec26b7f064
...
pages=17 rows=3224 unique=3224 total=3224 raw_bytes=2790940 stop=pagination_exhausted_count_total
```

两项针对性测试：`test_parse_page_requires_requested_skip_and_exact_count` 验证 offset/返回计数守卫；`test_event_key_is_stable_across_hex_case` 验证 canonical log key 对地址大小写稳定。`git diff --check` 通过。无 API key/费用待批；链上独立抽核与收益估算由 t004 接续。
