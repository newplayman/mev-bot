unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C012（一级称 C010 覆盖工程账）：R-046 覆盖面工程——累计覆盖曲线、补齐清单、三档方案（只读离线）

GOAL：一级 22:16Z 裁决：R-046 定性为"覆盖面工程"。回答"补齐覆盖要花多少、能拿回多少"。交付 `ops/c2/liq/REPORT-C010-COVERAGE-PLAN.md`（≤35 行）+ 表。

口径（必须遵守）
- 保守"字面父块"口径：slack' = agy_slack − 1；只用 slack' ≥ 2（= agy slack 3–255；slack ≥256 剔除）。可达 $ 以对手真实利润 profit_usd 计（100% 捕获上限），另给 slack'=1 部分 × 探针逐对胜率作参考，不计入过线。
- 已有结果：加权日均（5 × 6.5 h 工作日盘中 + 其余按周末率）约 $239，其中 slack'≥2 约 $173；工作日窗口 2.664 h、周末 22.122 h。日化：工作日盘中 = 窗口 $/2.664×6.5；加权日均 = (5×盘中 + 135.5 h×周末率)/7。

数据（只读）
- 逐笔与逐池：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-coverage/out/coverage/rows_{w0,weekday}.csv`（slack, slack_prime, profit_usd, pool_count, in_watchlist（;分隔 1/0）, pool_types（;分隔）, has_stock, coverage_status）；池地址/poolId 在 amd-mi50 `~/mev-research/liq/r046-analysis-c2/opponent_full_c2fix/arbs.csv`（W0）与 `~/mev-research/liq/r046-weekday-c2/weekday_arbs_all.csv`（工作日）的 `pools` 列（按 tx_hash 连接；pools 顺序与 pool_types 顺序一致性须核对，不一致就按池地址重新分类）。
- 分类工具与 watchlist：`wt-c2liq-coverage/tools/r046_coverage.py`（**注意第 17 行把支持类型写死为 {V3, Slipstream}，与规格不符；本任务以 engine 源码实际能力为准重判**）；watchlist `.../wt-c2liq-r044g/out/r044g/phase1/collector-run-v2/watchlist.source.json`（1,080：429 V3 类、616 V4 poolId、35 其他）；分叉分类 `.../wt-c2liq-r044g/out/r044g/phase2/clusters.json`。
- engine 源码（判断"已支持什么"）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-algebra` 的 9c89292f 基线（另一个执行器正在该工作树改 `rh_replay/src/window.rs` 做 Algebra，**只读，不得修改该工作树任何文件**；用 `git show 9c89292f:<path>` 读原始版本）。重点 crate：rh_replay、rh_quote、rh_core、rh_plan、rh_engine——确认 V2（getReserves / Sync）、V3、Slipstream、V4（PoolManager / StateView、hooks）、股票代币池是否有状态读取、报价数学、路由与执行编码；列出证据文件:行号。
- RPC（为 UNKNOWN 池识别协议）：amd-mi50 `http://127.0.0.1:8547` 只读（factory()/token0()/getReserves()/slot0()/globalState() 探测；V4 用 trace PoolKey 取 hooks，工具 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-r046-analysis/tools/r046_trace_poolkey.py`）。新鲜度闸门（`eth_syncing==false` 且最新块距今 ≤10 s），并发 ≤8。

要做
1. 累计覆盖曲线：slack'≥2 的 $ 按单池（每笔 $ 记到其每个池，另给"按路径池组合"）排序；前 10 / 20 / 50 / 100 个池（及路径）累计占比。W0、工作日分开。
2. 前 N 池（取覆盖工作日 slack'≥2 $ 80% 所需的池，最多 150 个）逐个识别协议类型（V2 / V3 / Slipstream / Algebra / V4 无 hook / V4 + hook（按 hook 地址归类）/ 股票代币池 / 其他）；标注"已在 watchlist""类型 engine 已支持（源码证据）""只差加名单（零代码）"。
3. 按类型写 engine 需补什么（状态读取、报价数学、hook 语义、路由 / 执行编码）与人日估计（给区间并写依据，例如参照已有 V3 实现的代码量）。
4. 三档方案：最小档（只加名单，零代码）、中档（+ V2 + 无 hook V4）、全档（+ 已识别 hook 类型 + 其他）。每档：覆盖的池数、可达 slack'≥2 $/天（工作日盘中 / 加权日均）、人日、风险（hook 语义误判、数学误差、发送端编码）。标出能过线（加权 ≥$50 且 slack'≥2 ≥$25）的最小档。

纪律：只读；不发交易；不连 feed；amd-mi50 `nice -n 10`、≤4 GB、≤8 线程，禁止不带过滤的 ps / 读 /proc/*/cmdline；Mac 单进程 <300 MB；禁止删除；数字来自原始数据，不知道写 UNKNOWN。do NOT use run_in_background / background shells; run everything in the foreground and finish. 工作树（当前目录）`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-coverage`（分支 c2liq/coverage），不要 git push，`git add <具体路径>`，message 以 `liq: C012 coverage plan` 开头。

DELIVERABLES：`tools/r046_coverage_plan.py` + 测试；`out/coverage_plan/{curve_w0,curve_weekday}.csv`、`top_pools.csv`（池、类型、$、在名单、支持、需补项）、`tiers.json`；报告 `ops/c2/liq/REPORT-C010-COVERAGE-PLAN.md`（附 engine 支持能力的源码证据表）。VALIDATION：pytest 全过（贴输出）；抽 3 个 UNKNOWN 池列出探测原始返回。
