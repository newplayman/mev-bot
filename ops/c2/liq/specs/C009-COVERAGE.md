unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C009 覆盖率审计（R-046 关键假设①，只读离线）

GOAL：R-046 已按"字面父块口径"暂时通过（加权日均约 $239，其中 slack≥2 约 $173）。该口径下 slack' = agy_slack − 1；"slack'≥2" = agy slack 3–255 的行（≥256 剔除）。回答：这部分 $ 有多少落在我方 engine（R-044 发现器）能识别的池里？交付 `ops/c2/liq/REPORT-C009-COVERAGE.md`（≤25 行）+ 表。

数据（只读）
- slack 逐行：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r046/slack/{w0,weekday}/slack_rows.csv`（tx_hash, block_number, c, slack, status, profit_usd, pool_type, opponent, start_asset）。
- 每笔触及的池：amd-mi50 `~/mev-research/liq/r046-analysis-c2/opponent_full_c2fix/arbs.csv`（W0）、`~/mev-research/liq/r046-weekday-c2/weekday_arbs_all.csv`（工作日），`pools` 列（V4 为 poolId）。
- 我方 engine 观测池清单：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-r044g/out/r044g/phase1/collector-run-v2/watchlist.source.json`（1,080 条：429 个 V3 类地址、616 个 V4 poolId、35 个其他）；分叉分类 `.../out/r044g/phase2/clusters.json`（Uniswap V3 / Slipstream 6-word / Algebra 44 / Pancake / 其他）。
- V4 hook：对 V4 poolId 用 trace 解 PoolKey（`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-r046-analysis/tools/r046_trace_poolkey.py`）取 hooks；V2 池用 `factory()/getReserves()` 识别。股票代币清单：`.../wt-c2liq-lca2/out/lca2/tokens.csv`（194 个）。
- RPC：amd-mi50 `http://127.0.0.1:8547`（只读），新鲜度闸门（`eth_syncing==false` 且最新块距今 ≤10 s），并发 ≤8。

输出
1. 每笔"slack'≥2"套利：池数、各池是否在 watchlist、池类型（V2 / V3 / Slipstream / Algebra / V4 无 hook / V4+hook / 其他）、是否含股票代币；判定 FULL（全部池在 watchlist 且类型 engine 支持）/ PARTIAL / NONE。engine 支持类型以 R-044G 结论为准：V3 7-word、Slipstream 6-word 可初始化；Algebra 目前不可（修复中，单列）；V4 / V2 / hook 以 watchlist 是否收录为准，不确定写 UNKNOWN。
2. 汇总：按 W0 / 工作日、按池类型的 $ 与笔数；FULL 覆盖 $ 占比；"Algebra 修好后可增"的 $；"不在 watchlist"的 top20 池（$ 排序）。
3. 同表也给 slack'=1 部分的覆盖率（参考）。

纪律：只读；不发交易；不连 feed；amd-mi50 `nice -n 10`、≤4 GB、≤8 线程，禁止不带过滤的 ps / 读 /proc/*/cmdline；Mac 单进程 <300 MB；禁止删除；数字来自原始数据，不知道写 UNKNOWN。do NOT use run_in_background / background shells; run everything in the foreground and finish. 工作树（当前目录）`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-coverage`，不要 git push，`git add <具体路径>`，message 以 `liq: C009 coverage` 开头。

DELIVERABLES：`tools/r046_coverage.py` + `tests/test_r046_coverage.py`（分类逻辑单测）；`out/coverage/{rows_w0,rows_weekday}.csv`、`summary.json`、`top_missing_pools.csv`；报告。VALIDATION：pytest 全过（贴输出）；附 3 笔逐池核对实例。
