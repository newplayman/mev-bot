# C015 状态漂移逐笔归因（R-046，离线只读，最高优先）

GOAL：C014-R2 的"误差 >10 bps（ERROR_GT_10BPS）"类——宽口径·含股票 140 笔 $19.28、C012 严·含股票 101 笔 $15.55（其余口径见 summary）——逐笔判定原因，并算出"修好后严格闸门下的可达 $/天"。交付 `ops/c2/liq/REPORT-C015-DRIFT.md`（≤30 行）+ 数据。

核心方法（同一时刻的真值）
1. 对每笔 ERROR_GT_10BPS 的对手套利 tx：在**创造块 c 结束态**用 `debug_traceCall`（callTracer withLog）重放该 tx（from/to/input/value/gas 同原 tx），取出每腿 Swap 事件的 amount_in / amount_out（V4 为调用方视角，V2/V3 为池视角，C014 已核对）。若重放 revert 或无 Swap → 记 NOT_PROFITABLE_AT_C。
2. 用 engine（C014-R2 的 `rh_replay::replay_engine`，`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-midtier`，tip 384f9e13）在同一 c 态、以**第 1 步重放得到的每腿 amount_in** 报价，比对第 1 步的 amount_out → err_c_bps。
3. 归因（每笔取最差腿）：
   - DRIFT：err_c ≤10 bps（engine 在同一状态是准的；原误差来自 c→对手成交之间的池更新）→ 我方在 c+1 成交时可构造；
   - MATH_FEE / MATH_TICK：同状态下 err_c >10 bps，且能定位到费率（与事件 fee / 工厂表不符）或跨 tick（重放中跨了已初始化 tick、engine 窗口未覆盖）；
   - PATH：重放中的腿序 / 方向 / 池与 engine 路径不一致；
   - HOOK_OR_TAX：涉及 hook、转账税 / rebasing 代币（Transfer 数量 ≠ Swap 数量）；
   - OTHER：以上都不是，写观察到的现象。
4. 可达 $：对 DRIFT（及修好后的 MATH/PATH）用第 1 步 c 态重放的**实际净利**（{from,to} 资产净流，按 C014 计价口径折 USD）计入，而非对手真实成交利润；给出"修复后严格可达"= C014 严格可构造 $ + DRIFT 的 c 态净利（+ 若修复则加上相应类）。四个口径（宽 / C012 严 × 含 / 不含股票）都给：窗口 $、盘中日（÷2.664×6.5）、加权日均（(5×盘中 + 135.5×0.0519)/7）。
5. 逐类写：能否修、修复思路、人日（区间 + 依据）。

数据（只读）
- C014-R2 产物：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-midtier/out/midtier/{replay_engine.csv, replay_engine_tx.csv, summary_engine.json, population_weekday.csv, diag_state_tx_minus_1.json}`；原始应答缓存 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/c014r2-rawcache/raw_rpc_cache.jsonl`（只读，可另建新缓存文件）。
- 参考模拟器（资金流 / traceCall 用法）：ART 分支 `ops/c2/liq/verify/k0/preexist_profit.py`、`slack_verify_alt.py`（注意：c 结束态 = 以块号 c 调用）。
- RPC：家庭节点 LAN `http://192.168.3.111:8547`（只读；C014 已证可用），并发 ≤8；先过新鲜度闸门（eth_syncing=false 且最新块距今 ≤10 s）。

纪律：只读链上；不改发送 / 签名 / nonce / 资金代码；不部署；不连任何 feed；禁止删除；Mac `CARGO_BUILD_JOBS=2`，单进程尽量 <300 MB（超出请说明）；数字来自原始数据，不知道写 UNKNOWN。do NOT use run_in_background / background shells; run everything in the foreground and finish. 在 wt-c2liq-midtier 工作，不要 git push，`git add <具体路径>`（out/ 需 -f），message 以 `rh: C015 drift` 开头。

DELIVERABLES：归因工具（可扩展 replay_engine 加 `--trace-at-c` 模式或独立 Python + Rust 组合）+ 测试；`out/midtier/drift_attrib.csv`（逐笔：tx、口径标记、最差腿、err_orig、err_c、类别、c 态净利 USD、对手利润 USD）、`drift_summary.json`；报告正文（若你不能写 .md，就把完整正文放在最终回复里，由 c2 落盘）。最终回复 ≤25 行摘要 + 正文。
