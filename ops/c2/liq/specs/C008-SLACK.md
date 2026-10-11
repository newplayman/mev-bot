unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C008：R-046 终判新判据——逐块回溯 slack（只读离线）

GOAL
对每笔对手原子套利（落在块 N），找"首次可盈利块" c：在块 b 开始前的状态（= 块 b−1 结束态）重放该套利 tx 能盈利，记 profitable(b)=True；c = 满足 profitable(c)=True 且 profitable(c−1)=False 的块（从 N 往回找）。slack = N − c（profitable(N)=False 时 slack 视为 0，即机会在块 N 内才出现）。据此算一级新判据，交付 `ops/c2/liq/REPORT-C008-SLACK.md`（≤30 行）+ 数据。

判据（一级 20:49Z，取代 k=0 份额判据）
- 可达 $ = Σ[slack≥2 的净利] + Σ[slack=1 的净利 × 探针逐对胜率]。探针 = 10/10 R-041 旧 12 笔（N+1 落地，块内 index 分布见 amd-mi50 `~/mev-research/liq/r046-probe-c2/r041-dryrun.json` 的 p_at_j1（值 1,1,1,1,1,2,2,3,3,3,4,7），或用 `/tmp/journal-r041-live.jsonl` 重算），slack=1 逐对胜 = P(我方 index < 对手 index)；12 笔样本小，用自助法给 90% 置信区间。
- 扣成本：我方 gas（RH 每笔约 21k–200k gas × 实际 effectiveGasPrice，按样本块价算）与失败 revert 成本（对 slack=1 中预计输掉的那部分，按一次 revert gas 计）。
- 过线 = 可达日净 ≥ $50/天 且 slack≥2 部分单独 ≥ $25/天。工作日盘中、周末分开报，再给加权日均（工作日 5 天盘中 6.5 h + 其余时段按周末速率；写明口径）。
- 按金额分层（<$1 / $1–10 / >$10）给 slack 分布；检查长 slack 是否集中在某类池（V2/V3/V4、hook、股票代币 vs ETH）或某对手；排除"依赖块 N 预言机更新"的情形（若某套利在 profitable(N)=False 而块 N 内有该池相关的预言机/价格更新 tx，标 ORACLE_DEP，不计入可达）。

核心方法（二级已验证，直接复用并扩展）
- 模拟器：`ops/c2/liq/verify/k0/preexist_profit.py`（ART 分支；amd-mi50 `/tmp/preexist_profit.py`）——`debug_traceCall` callTracer `withLog:true`，{from,to} 合并计各 ERC20 Transfer 净流；PROFIT = 有正流且无负流；REVERT / NO_FLOW / LOSS_OR_MIXED。二级试点：工作日 k=0 300 笔，块 N 前状态 PROFIT 225（$20.9 / $58.0），对照"块 N 结束态" PROFIT 仅 12。
- 加上原生 ETH 流（callTracer 的 value 转账，与 ERC20 同口径）；起始资产按真实套利一致性检查（模拟得到的盈利资产应与真实 arbs.csv 的 start_asset 一致，不一致标 MISMATCH）。
- 搜索：利用单调性，先指数回退 1,2,4,…,64 块定位区间再二分，最多回溯 256 块（超出记 slack≥256）。**另抽 20 笔做逐块线性回溯核单调性**；不单调的案例记 NON_MONOTONIC，不进可达（视为重放伪影），报告其比例。
- 家庭节点 archive 只覆盖块 ≥约 80,000,000；回溯越界记 UNKNOWN。

数据（只读）
- 套利表：周末 W0 `~/mev-research/liq/r046-analysis-c2/opponent_full_c2fix/arbs.csv`（941）；工作日 `~/mev-research/liq/r046-weekday-c2/weekday_arbs_all.csv`（7,431）。字段 tx_hash, block_number, tx_index, k, trigger_tx, start_asset, net_profit_native, profit_usd。
- 10/12 盘中窗口稍后由二级补采（`~/mev-research/liq/r046-weekday-c2/W3*`），工具要能一条命令补跑。
- RPC：amd-mi50 `http://127.0.0.1:8547`；新鲜度闸门（`eth_syncing==false` 且最新块距今 ≤10 s，否则每 60 s 重试）；并发 ≤8；`nice -n 10`，单作业 ≤4 GB，≤8 线程。禁止不带过滤的 `ps`/`ps aux`/读 `/proc/*/cmdline`。

纪律
- 只读；不发交易；不碰钱包/私钥；不连任何 feed。禁止删除。数字来自原始数据，不知道写 UNKNOWN，不当 0。
- do NOT use run_in_background / background shells; run everything in the foreground and finish. 预计全量 >90 min 时：先跑周末全量 + 工作日分层抽样 2,000 笔出结果，再续跑剩余。
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-k0`（分支 c2liq/k0）。不要 git push；`git add <具体路径>`，message 以 `liq: C008 slack` 开头。大文件放 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r046/slack/`，manifest 记 SHA256。

DELIVERABLES
1. `tools/r046_slack.py`（`--arbs <csv> --out <dir> [--sample N] [--linear-check 20]`）+ `tests/test_r046_slack.py`（单调搜索、slack=0/1/≥2、NON_MONOTONIC、越界 UNKNOWN、成本扣减、置信区间、过线判定）。
2. 每数据集：`slack_rows.csv`（tx、N、c、slack、状态、profit_usd、层、池类、对手）、`summary.json`（各层 slack 分布、可达 $ 与区间、过线判定）、`monotonic_check.csv`。
3. `ops/c2/liq/REPORT-C008-SLACK.md` ≤30 行：`[DONE]`/`[BLOCKED]`；工作日 / 周末 / 加权：slack 分布（笔数与 $）、可达日净（点估计 + 90% 区间）、slack≥2 部分、是否过线；单调性核查结果；长 slack 集中在哪；UNKNOWN。

VALIDATION
- pytest 全过（贴输出）。附录：slack=0、1、≥2 各 2 笔实例（tx、N、c、c−1 与 c 状态下的模拟结果）。
