unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C002-R046-WEEKDAY：R-046 对手侧——工作日盘中窗口采集 + 同口径分析 + 周末对比（只读）

GOAL
已完成的对手侧结果只覆盖一个**周末**窗口（10/11 09:05Z 起 0.92 天：941 笔原子套利，trimmed $35.7/天，k=0 金额份额 46.4%）。一级要求补**工作日美股盘中**样本并对比。本任务：做一个"任意区块窗口 → 对手侧结果"的通用流水线，先跑两个历史工作日盘中窗口，并把周末窗口用同一流水线重出扩展指标；交付对比报告。10/12 盘中窗口（13:30–20:00Z，尚未发生）之后由二级用同一命令补跑，所以命令必须参数化、一条命令可复现。

窗口（UTC，美股 EDT 盘中 13:30–20:00Z）
- W1：2026-10-08（周四）13:30–20:00Z
- W2：2026-10-09（周五）13:30–20:00Z
- 周末对照 W0：现有 capture-1119（不重新采集，只用新流水线重算以得到扩展指标）
- 区块号用 `eth_getBlockByNumber` 二分查找时间戳确定；家庭节点 archive/trace 覆盖块 ≥约 80,000,000（W1/W2 应在范围内；若不在，报 BLOCKED 并说明）。

数据与代码（只读复用，不改原目录）
- 分析器：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-r046-analysis`（本任务的工作树，当前目录，分支 c2liq/r046-analysis，已含二级修正 f86e3fc5）：`tools/r046_full_stream_runner.py`、`tools/r046_winability.py`、`tools/r046_trace_poolkey.py`，测试 `tests/test_r046_winability.py`（9 passed）。**原子套利闭环规则（{from,to} 合并、其他资产 ≤dust、扣 gas）不得放松**。
- 周末窗口的采集方法（与之保持同口径）：先 `eth_getLogs`（≤10,000 块/次）找含 ≥2 个 Swap 事件（V2/V3/V4 Swap topic，与 r046_winability.SWAP_TOPICS 一致）的 tx 作为候选，再对"候选块 + 前一块"取完整区块（含 tx）、`eth_getBlockReceipts`、`debug_traceBlockByNumber`（callTracer）。参考 codex 采集脚本 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r046-rank-1030/tools/r046_collect_opponents.py`（只读参考；可复制改写）。远端现成采集目录 `~/mev-research/liq/r046-collection-1230/capture-1119/` 的 raw 格式即 runner 的输入格式——新采集写成同一格式，或给 runner 加一个读你新格式的入口（加测试）。
- 池绑定：V3 用 `factory()/token0()/token1()/fee()`（latest 即可）；V4 用 trace PoolKey keccak（已有实现）。

扩展指标（一级 C-002 第 3 条，W0/W1/W2 都要）
- untrimmed 日净、trimmed 日净（去 top1%）、top3 笔贡献占比；
- 按腿数（2/3/4+）、是否含 hook 池、池类型（V2/V3/V4/混合）分层：笔数、合计 USD、k=0 份额；
- k=0 份额按净利分位（<p50, p50–p90, p90–p99, ≥p99）给出（笔数与 $）；
- 同池首位率；USD 覆盖率；窗口时长（小时）与块数；所有"日净"写清折算口径（窗口 USD ÷ 窗口小时 × 24，并另给"仅盘中 6.5 h 实收"的数字，不要把盘中速率直接当全天）。

运行与纪律
- 全部在 amd-mi50：`ssh d3-111-claude`，RPC `http://127.0.0.1:8547`，输出 `~/mev-research/liq/r046-weekday-c2/<窗口名>/`。每次 RPC 批次前过新鲜度闸门（`eth_syncing==false` 且最新块距今 ≤10 s，否则每 60 s 重试）；并发 ≤8、batch ≤100、getLogs ≤10,000 块；`nice -n 10`，单作业 ≤4 GB，合计 ≤8 GB，≤8 线程；**raw 数据单窗口若预计 >20 GB 先停下报 BLOCKED**。禁止不带过滤的 `ps`/`ps aux`/读 `/proc/*/cmdline`。
- 只读，不发交易，不碰钱包/私钥。禁止删除。数字来自原始数据，不知道写 UNKNOWN，不当 0。
- do NOT use run_in_background / background shells; run everything in the foreground and finish. 若采集预计 >60 min，先跑 W1 全流程出结果，再跑 W2。
- 不要 git push；`git add <具体路径>`，message 以 `liq: R046 weekday` 开头。结果摘要 rsync 到 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r046/weekday/`，带 SHA256SUMS。

DELIVERABLES
1. `tools/r046_window_collect.py`（参数：`--start-utc --end-utc --out`，或 `--from-block --to-block`）+ 测试；runner 能吃新采集目录。
2. W0/W1/W2 各自的 summary.json、arbs.csv、strata.csv、k_by_quantile.csv。
3. `ops/t2/liq/REPORT-R046-WEEKDAY.md` ≤30 行：`[DONE]`/`[BLOCKED]`；三窗口对比表（块数、时长、套利笔数、USD 覆盖、untrimmed/trimmed 日净、top3 占比、k=0 笔数/$ 份额、同池首位率）；分层要点；对 11:50Z 判据的含义（工作日是否改变结论）；**10/12 盘中窗口的一条补跑命令**；UNKNOWN。

VALIDATION
- pytest 全过（贴输出）。每个窗口附 2 笔套利抽样（tx、块、index、k、触发 tx、净利原值与 USD）；另抽 1 笔被闭环规则剔除的大额候选，列 {from,to} 各资产净额，证明剔除正确。
