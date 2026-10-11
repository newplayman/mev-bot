unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C014 R-046 中档覆盖：V2 getReserves 启动读取 + 无 hook V4 联调 + 名单补齐（engine 离线发现代码）

GOAL：一级 22:39Z 裁决开工"中档"（估 1.5–3 人日）。让 engine 的发现 / 状态 / 报价覆盖到 C012 列出的中档池集合（V3/Slipstream 只差加名单 + V2 + 无 hook V4），**离线**测试与历史回放验收，量化覆盖率实测提升。不涉及发送端、签名、nonce、资金；**不部署、不替换任何运行中的二进制**。交付 `ops/c2/liq/REPORT-C014-MIDTIER.md`（≤30 行）。

CONTEXT
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-midtier`（分支 c2liq/midtier，基于 9c89292f）。另一个执行器在 `wt-c2liq-algebra` 改 `rh_replay/src/window.rs` 做 Algebra——**不要碰那个工作树**；你的改动尽量与 Algebra 分支隔离（V2 / V4 独立函数或分支），便于以后合并。
- 依据：ART 分支 `ops/c2/liq/REPORT-C012-ACCEPT-C2.md` 与 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-coverage/ops/c2/liq/REPORT-C010-COVERAGE-PLAN.md`（源码证据表）：
  - V3 / Slipstream：完全支持，只差加名单（12 个池）。
  - V4 无 hook：`rh_replay/src/window.rs` ~L1015–1080 用 `extsload` 读状态，`rh_quote/src/leg_quote.rs` `MODEL_V4_EXACT`，`rh_plan/src/leg.rs` 160 字节 PoolKey——"完全支持"，需联调与名单自动化（23 个池只差加名单）。
  - V2：`rh_core/src/v2_math.rs`（报价数学）与 `rh_plan/src/leg.rs` `LEG_KIND_V2` 编码在；**缺启动时 multicall `getReserves()`（selector 0x0902f1ac）**，目前只有 `rh_core/src/amm_state.rs` ~L283 用 Sync 日志前滚。
- 中档池清单：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-coverage/out/coverage_plan/top_pools.csv`（池、类型、$、在名单、支持、需补项）与 `tiers.json` 的 medium_tier。先找出 engine 实际读取的 watchlist / 池注册表文件（grep 配置加载路径；参考 `.../wt-c2liq-r044g/out/r044g/phase1/collector-run-v2/watchlist.source.json` 的来源），在**本分支的配置副本**里补齐，不改任何运行中主机上的文件。

要做
1. V2：启动 multicall 加 `getReserves()`（含 token0/token1、fee 来源——RH 上 V2 fork 的费率须按 factory 核对，不得假设 0.3%），初始化本地 reserves；Sync 前滚保持。单测 + 与链上 `getReserves` 一致性测试（家庭节点只读）。
2. V4 无 hook：确认 extsload 槽位计算、PoolKey→poolId keccak、hooks=0 判定、tickSpacing / fee 来源；补齐名单自动化（从 trace PoolKey 或 Initialize 事件生成条目，hooks≠0 的排除）。单测。
3. 名单：把中档池（V3/Slipstream 12 + V4 无 hook + V2）加入本分支配置副本，记录新增条目数与来源。
4. **回放验收**（关键）：对 C008 工作日 / 周末 slack'≥2 中落在中档池上的对手套利抽样 ≥100 笔（数据：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r046/slack/{w0,weekday}/slack_rows.csv` + amd-mi50 `~/mev-research/liq/r046-weekday-c2/weekday_arbs_all.csv`、`~/mev-research/liq/r046-analysis-c2/opponent_full_c2fix/arbs.csv` 的 pools 列），在其创造块 c 结束态用 engine 的状态读取 + 报价，对每一腿与链上真实 Swap 事件数量对比（误差 bps 分布），并判断 engine 能否构造出该路径；给出"engine 可识别并正确报价"的笔数与 $ 占比 → 中档实测覆盖率（对比 C012 估计的 $28.17 / 2.664 h 窗口）。
- RPC：amd-mi50 `http://127.0.0.1:8547` 只读（`ssh d3-111-claude`），新鲜度闸门（`eth_syncing==false` 且最新块距今 ≤10 s，否则每 60 s 重试），并发 ≤8；archive 覆盖块 ≥约 80,000,000。

纪律：只读链上；不改发送 / 签名 / nonce / 资金代码；不连 feed；禁止删除；Mac 上 `CARGO_BUILD_JOBS=2`；amd-mi50 `nice -n 10`、≤4 GB、≤8 线程，禁止不带过滤的 ps / 读 /proc/*/cmdline；数字来自原始数据，不知道写 UNKNOWN。do NOT use run_in_background / background shells; run everything in the foreground and finish. 预计超过 3 小时：先交 V2 + 名单 + 回放一部分，再续。不要 git push；`git add <具体路径>`，message 以 `rh: C014 midtier` 开头。

DELIVERABLES：代码 + 测试（`cargo test` 输出）+ 配置副本 diff + 回放结果 `out/midtier/replay.csv`、`summary.json` + 报告（改动文件:行、V2 费率核对表、V4 槽位核对、回放误差分布、实测覆盖率、未支持项）。
