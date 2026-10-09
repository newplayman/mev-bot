[DONE] T-004-R017-COMPETITION
30 日 provisional <$1k 规模为 1,937/2,384 个事件，拆为 <$100 1,314 行、$100–<$1k 623 行；共 93/44 个 API liquidator。
<$100 桶 top1/3/5 事件份额 11.2%/29.1%/40.1%，distinct-tx presence 12.6%/30.4%/41.0%；低集中与小单专门地址可见，但不能单独证明可抢或可盈利。
90 日对照为 1,787 / 844 / 432 / 155 / 6 行（<$100 / $100–<$1k / $1k–<$10k / ≥$10k / unknown）；按两种历史分桶阈值，30 日 2,384 行均未跨桶。
30 日 unlisted 标记市场中 312/318 行落在现价 <$100 桶，历史毛奖励 unknown 主要来自单一 AFAKE collateral 市场。
liquidator 来自 API `data.liquidator`，不是全量 EOA `tx.from`；所有份额为事件/地址证据，不能据此宣称低竞争机会。

规模桶划分按“repaidAssets × 该资产 USD 价”近似，**不得称全仓债务规模**。本报告的竞争桶使用 R016 `Asset.price.usd` 快照作 provisional current-repaid 分类，快照按 asset 更新，时间分布见 `REPORT-T004-R016-PRICE.md`，不是各笔清算时价格。历史收益报告则用 R017 hourly `historicalPriceUsd` nearest-prior 点；两种价格的币值分类在 30 日阈值上迁移为 0/2,384，但这只说明样本没有跨 `<$100 / $1k / $10k` 这些宽阈值，不能说明现价等于成交时价格。90 日对照维持现价桶，不为非必要的完整 90 日日频价格再发请求。

| 窗口 / current-repaid 桶 | 事件行 | 含至少一行的 distinct tx | 不同 API liquidator | top1/3/5 事件份额 | top1/3/5 distinct-tx presence 份额 |
|---|---:|---:|---:|---:|---:|
| 30 日 <$100 | 1,314 | 897 | 93 | 11.2% / 29.1% / 40.1% | 12.6% / 30.4% / 41.0% |
| 30 日 $100–<$1k | 623 | 322 | 44 | 22.5% / 48.3% / 60.4% | 16.5% / 45.3% / 60.9% |
| 30 日 $1k–<$10k | 333 | 184 | 31 | 32.4% / 52.6% / 67.3% | 25.0% / 51.1% / 66.3% |
| 30 日 ≥$10k | 112 | 67 | 16 | 53.6% / 69.6% / 81.3% | 41.8% / 64.2% / 77.6% |
| 90 日 <$100 | 1,787 | 1,282 | 173 | 8.3% / 23.6% / 32.7% | 11.5% / 24.0% / 32.4% |
| 90 日 $100–<$1k | 844 | 470 | 81 | 16.6% / 37.3% / 46.6% | 11.3% / 31.3% / 43.8% |
| 90 日 $1k–<$10k | 432 | 255 | 56 | 25.0% / 43.3% / 55.6% | 18.0% / 39.6% / 52.2% |
| 90 日 ≥$10k | 155 | 102 | 31 | 38.7% / 56.8% / 67.7% | 27.5% / 48.0% / 60.8% |

历史 nearest-prior 重分桶后，30 日竞争主表已按历史 repaid USD 重算，而非只报现价桶。交叉矩阵为严格对角：历史桶 <$100 / $100–<$1k / $1k–<$10k / ≥$10k / unknown 的行数分别为 1,314 / 623 / 333 / 112 / 2；跨上述宽阈值迁移 0/2,384。重分桶后的各桶 tx 数、liquidator 数及 top1/3/5 事件份额与现价 provisional 表相同（如 <$100 为 897 tx、93 地址、11.2%/29.1%/40.1%），但不表示价格一致；这是本样本在宽桶边界下的观测结果。历史桶报告仍是 API nearest-prior 估值，不是事件块 oracle。

窗口总数为 30 日 2,384 个 liquidation event 行 / 1,249 个独立 tx，90 日 3,224 行 / 1,841 个独立 tx。一个 tx 可含多个市场/borrower liquidation 行并跨金额桶，因此桶内 distinct-tx 数可重叠，不可加总为窗口独立 tx 数。每桶中交易内多个 API liquidator 地址的 tx 数为 0；`distinct-tx presence` 份额仍采用非排他口径。

| current-repaid 桶 | 30 日上市标记 / 未上市标记事件 | 90 日上市标记 / 未上市标记事件 |
|---|---:|---:|
| <$100 | 1,002 / 312 | 1,385 / 402 |
| $100–<$1k | 620 / 3 | 830 / 14 |
| $1k–<$10k | 332 / 1 | 424 / 8 |
| ≥$10k | 112 / 0 | 154 / 1 |
| unknown | 0 / 2 | 0 / 6 |

`market.listed` 是 GraphQL 返回的 market 标记，但 schema 未说明其为事件时点历史快照，所以表中只称上市标记。30 日 API 中 unlisted 318 行里 312 行分在现价 <$100 桶、4 行在 $100 以上、2 行 size unknown；90 日 431 行 unlisted 中 402 行在 <$100。R017 的小时历史价 gross 未知事件中，276 行有 collateral historical prior 缺失，其中 267 行来自一个未上市 AFAKE collateral market（`0xde70aae6f81a39f4144149ba97e48f547cc6a9f36163f856acbf29e0e02ed8fd`）；这解释了 unknown 集中的来源，但不能把它们按零价值或坏债处理。

**低额地址画像（基于 API liquidator 字段，不等于 EOA caller）**：

| 地址 | 30 日 <$100 行 / 地址总行 / 地址内<$100占比 / 桶内份额 | 90 日 <$100 行 / 地址总行 / 地址内<$100占比 / 桶内份额 |
|---|---:|---:|
| `0xff290c1aed96fbd0dd26d419e0ffcb87157cde9f` | 123 / 123 / 100.0% / 9.36% | 126 / 126 / 100.0% / 7.05% |
| `0x30e91ff0bb5220f9df82a52841602de44f2eeab3` | 113 / 124 / 91.1% / 8.60% | 148 / 161 / 91.9% / 8.28% |
| `0xaf1674ef4bb68bc3b6c3f765d9b42bc9a04af182` | 85 / 87 / 97.7% / 6.47% | 85 / 87 / 97.7% / 4.76% |

脚本生成的全地址分母、每桶 top1/3/5 与 current→historical 迁移矩阵在 `r017_rewards_competition_summary.json`。历史分类对账的矩阵为对角：2,384/2,384 事件 current snapshot 与小时 nearest-prior 分桶相同，迁桶 0；这是区间宽度造成的桶一致，不证明价格一致。

交易独立 caller（EOA）无法从 3,224 行 API 字段全量得出。API `liquidator`、`user.address` 和事件数量是现有字段；不得把 liquidator 地址自动称为 caller，也不得把每行都计为独立 tx。R016 的十笔 receipt 样本可以支持样本级 `tx.from`，不外推总体。低额桶有许多地址且 top5 份额低于大额桶，且有少数地址交易几乎集中在 <$100 桶；这只是已观察竞争画像。估值未知、费用/可成交路径/资本上限/可清算前态未覆盖时，不推断进入机会。

实际命令：

```text
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 tools/t004_r017_rewards_competition.py
events30d=2384 tx30d=1249 current_price_assets=49 hourly_assets=60 priced_gross=2108 unpriced=276
30d buckets={"<$100":{"rows":1314,"tx":897,"liquidators":93,...},"$100–<$1k":{"rows":623,"tx":322,"liquidators":44,...}}
90d buckets={"<$100":{"rows":1787,"tx":1282,"liquidators":173,...},"$100–<$1k":{"rows":844,"tx":470,"liquidators":81,...}}
bucket_migration total_rows=2384 same_bucket_rows=2384 migrated_or_became_unknown_rows=0
..                                                                       [100%]
2 passed in 0.02s
```

验证：`test_nearest_prior_never_uses_future_point_and_keeps_age`、`test_bucket_boundaries_are_explicit_and_unknown_stays_unknown`；`git diff --check` 通过。费用与滑点样本由 T005/T004 分支另行衔接，此处均不填零。
