[DONE] T-004-R016-PRICE

用已核验的 Base 90 日活动 marketId 集合（78 个）通过官方 Morpho GraphQL/RpcPool 取得一次 `Asset.price.usd/timestamp` 快照；78/78 market 匹配，无额外市场、只用了 2 POST（1 schema introspection + 1 market page），均 HTTP 200。156 个 loan/collateral asset 侧中 143 个价格非空、13 个 null；不把这些现价快照当成交时历史价格或清算净利。

实际命令：`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 tools/probe_morpho_prices_r016.py`。stdout：

```text
schema_asset_price: provider=morpho_graphql request_id=79258d96bffa4959b767b6ed35bbbc57 attempt_id=3d8d3ebd29e04da1b92eda4fc58b0114 http=200 raw_sha256=895895450d0161112d83c7646d6017f9f21ac68dfcf5b17311cf0bb311a9aec1 raw_bytes=331
active_market_prices_page_000: provider=morpho_graphql request_id=e308c9128d2f40cb9e5f596f19e49a13 attempt_id=d9b1533383cb4794a47f050b432a0c69 http=200 raw_sha256=2a07cd9c962e42c8d6bba8de59b31dae379f65cf0eb560bdd73b49970b0f5128 raw_bytes=32512
coverage={"expected_market_count":78,"returned_market_count":78,"page_info":{"countTotal":78,"count":78,"limit":100,"skip":0},"missing_market_ids":[],"unexpected_market_ids":[],"loan_price_null_count":4,"collateral_price_null_count":9,"price_fields_selected":["usd","timestamp"]}
```

schema response 实测 `AssetPrice.usd` 为 GraphQL `Float`，`timestamp` 为 `BigInt`，二者均无参数。价格查询 `where` 使用 `chainId_in:[8453]` 和从 official_90d 全集交易记录去重的 78 `marketId` 作为 `uniqueKey_in`；`first=100,skip=0` 即覆盖完整集合，`pageInfo.countTotal=count=78`。交易分页 raw/meta 不变，价格结果单独写在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016/prices/`：`schema_asset_price.json`、`active_market_prices_page_000.json`、各自 `.meta.json` 和 `coverage_summary.json`；合计 `du -sk=52 KiB`。价格响应原始字节分别 331 与 32,512，均低于 10 MB 限额。

统一 ledger 的两个 POST：schema request `79258d96bffa4959b767b6ed35bbbc57` / attempt `3d8d3ebd29e04da1b92eda4fc58b0114`，begin `2026-10-09T00:23:28.729127Z`、success `00:23:29.338542Z`；市场页 request `e308c9128d2f40cb9e5f596f19e49a13` / attempt `d9b1533383cb4794a47f050b432a0c69`，begin `00:23:33.736923Z`、success `00:23:34.961070Z`。provider=`morpho_graphql`、method=`morpho_graphql_query`、ledger chain label=`multichain`；两条都有 begin/success outcome，无失败或 pending。

143 个非空价格关联的 API price timestamp 范围为 `2026-10-08T20:50:29Z` 至 `2026-10-09T00:18:59Z`，查询响应在 `00:23:34Z` 完成；这些是各资产价格对象自己的采样时间，不是历史 liquidation 时间，且更新时间不一致。13 个 null 资产侧保留 unknown，不从符号或稳定币名称补价。`usd` 返回浮点数，仅作 API 价格快照近似；跨资产估值和 seized-minus-repaid 可作为当前重估代理供 T-004 使用，不扣全样本虚构 gas，也不代表实际成交净利润。

接口/过滤结果已通知 `t004_morpho`，供其离线计算金额规模代理分桶与现价毛差代理。整个任务只发 2 次 GraphQL POST，通过 RpcPool 记录 canonical ledger，限速 0.2 RPS；未发 OP 请求，没有代码测试或其他链请求。
