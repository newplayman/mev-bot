[DONE] T-004-R017-REWARDS
30 日 2,384 个清算事件中，2,108 个可用 Morpho `historicalPriceUsd` nearest-prior 点估算 USD 毛奖励，276 个保持 unknown。
估值覆盖全部 60 个唯一 loan/collateral token 地址；小时点间隔 3,600 秒，严格只用 `x ≤ event timestamp`，并保留两侧价格年龄。
按历史 repaid USD 规模，毛奖励中位数/P90 为：<$100 $2.00/$9.38；$100–<$1k $38.66/$118.52；$1k–<$10k $350.37/$987.04；≥$10k $3,552.01/$10,542.41。
这只是历史 API USD 价格乘事件数量得到的毛差代理，不是块内 oracle、DEX 可执行价或费后利润；276 笔 unknown 未填零。
下一步：T004 合并独立 receipt、兑换与费用证据；net profit 仍为 unknown。

数据从冻结的 R016 90 日 GraphQL 事件页派生。R017 外置路径为 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/rewards/`；`raw/asset_history_30d_hourly.json` 是官方 Morpho API/RpcPool 批量响应，`meta/asset_history_30d_hourly.json` 与 `hourly_price_coverage.json` 保存 request/attempt、filter、range、pageInfo、哈希及覆盖。单次批量查询请求 60 个资产地址、返回 60/60 个资产、43,072 个 hourly datapoints，raw 为 1,564,023 bytes，无 missing address 或空 series。历史价格点范围为 2026-09-09T00:00:00Z 到 2026-10-09T00:00:00Z；查询范围从 2026-09-08T23:18:22Z 开始（比 30 日截点提前一小时），到冻结上界 2026-10-09T00:18:22Z。逐事件均按不晚于事件时间的最近价格点取值；不会使用事后点。

接口实测依据：`Asset.historicalPriceUsd(options: TimeseriesOptions)` 的 options 为 `startTimestamp:Int`、`endTimestamp:Int`、`interval:TimeseriesInterval`；枚举 `HOUR/DAY/WEEK/MONTH/QUARTER/YEAR`。返回 `FloatDataPoint{x:Float,y:Float|null}`。WETH 单资产测试返回 720 个 3,600 秒间隔点，证明小时采样实际可用；批量所有 60 地址返回 43,072 点。全量响应 request `8d54e855db09419e8c2fa58659834c20` / attempt `36b14c696c33466ab5f4ae4ba27b50fb`，raw SHA-256 `217b41d6d693b1d229bbd5ca64daca8f10a0bdd2049a59f388868ef01bcdcbe3`。相关 schema 与 WETH 探测 raw/meta 在同目录 `schema/`、`history_probe/`；本次未使用新数据源、key 或链上 RPC。

估值逐事件投影为 `r017_30d_historical_gross_events.json`，汇总为 `r017_rewards_competition_summary.json`。`gross ≈ seizedAssets × collateral historical USD/unit − repaidAssets × loan historical USD/unit`，使用原始整数量和 `Decimal` 运算；USD 价格源返回浮点点值，故结果本身仍是近似。历史 repaid 的桶统计如下：

| 事件时 repaid USD 桶（hourly nearest-prior 估值） | 毛奖励可估 n | unknown n | 毛奖励中位数 | P90（nearest-rank） |
|---|---:|---:|---:|---:|
| <$100 | 1,040 | 274 | $2.00 | $9.38 |
| $100–<$1k | 623 | 0 | $38.66 | $118.52 |
| $1k–<$10k | 333 | 0 | $350.37 | $987.04 |
| ≥$10k | 112 | 0 | $3,552.01 | $10,542.41 |
| 桶未知 | 0 | 2 | unknown | unknown |

2,108 个完整两侧估值的价格年龄分开统计：loan 侧中位 1,429 秒 / P90 3,003 秒 / 最大 13,649 秒，超过 1 小时 17 笔、超过 6 小时 0 笔；collateral 侧中位 1,429 秒 / P90 3,003 秒 / 最大 51,623 秒，超过 1 小时 3 笔、超过 6 小时 1 笔（该笔亦超过 12 小时）。主要毛奖励统计要求两侧都可估，故最坏/较旧一侧取 `max(loan_age, collateral_age)`：中位 1,429 秒 / P90 3,005 秒 / 最大 51,623 秒，超过 1 小时 20 笔、超过 6 小时 1 笔。两侧年龄均≤1小时保留 2,088 笔，中位毛奖励 $14.26、P90 $584.05；两侧均≤6小时保留 2,107 笔，中位 $13.74、P90 $578.01；全体2,108笔中位 $13.73、P90 $578.01。年龄回溯只延续最近过去的非空点，不插值；这些结果仍不能证明事件块内真实可交换价格。

276 笔缺少完整毛奖励估值的 collateral 侧均无可用 prior `y`：其中 274 笔属于历史 repaid <$100 桶，抵押品构成为 `AFAKE` (`0xf4bbe24eb210bf39f10fcfe07a997224e58576fe`) 267 笔、`stUSD` 5 笔、`sAMM-USDC/cUSDO` 2 笔；另 2 笔的 loan 侧也没有 prior 点，repaid 桶未知，collateral 为 `mwUSDC`。missing 价格保持 unknown；不按 symbol、稳定币名称或当前价替代。

点估价格毛差全部为正（2,108/2,108），但此处不扣交易 gas、L1 fee、DEX 滑点、池深、路线成本或收款归属，也不保证清算奖励可在该价位卖出，因此不能称作净利润或可达机会。80 笔按桶 receipt/成本样本另有 t005 manifest `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs/sample_manifest.json`，本报告没有把费用或报价缺失填作零。90 日的收益价格桶未另请求日频 history；90 日竞争规模表在另一份报告使用现价快照 provisional 分类。

复现命令：

```text
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 tools/t004_r017_rewards_competition.py
events30d=2384 tx30d=1249 current_price_assets=49 hourly_assets=60 priced_gross=2108 unpriced=276
..                                                                       [100%]
2 passed in 0.02s
```

验证测试：`test_nearest_prior_never_uses_future_point_and_keeps_age` 与 `test_bucket_boundaries_are_explicit_and_unknown_stays_unknown`。测试验证不取未来时点、保留价格年龄、桶边界与 unknown 不补零。

操作记录：曾有一次命令把小型测试 stdout 重定向到 `/tmp/r017.out`（非密钥、非数据页）；未清理该文件，以遵守禁止删除要求。R017 正式 raw 均保存在外置研究盘。
