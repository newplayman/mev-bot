unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C029 L-B 周一开盘补记：HL 1m K 线核对 01:00Z 偏离 D 的方向一致性（小任务，只读）

GOAL：对 6 个 HL xyz 永续（`xyz:MU`、`xyz:SPCX`、`xyz:SNDK`、`xyz:NVDA`、`xyz:INTC`、`xyz:SKHY`），取 2026-10-12 01:00Z→14:00Z 的 1 分钟 K 线（Hyperliquid 公共 info API：POST https://api.hyperliquid.xyz/info，`{"type":"candleSnapshot","req":{"coin":"xyz:MU","interval":"1m","startTime":<ms>,"endTime":<ms>}}`；免费公共端点，每个标的只请求 1–2 次，总请求数 ≤20，请求之间间隔 ≥1 s，遇 429 立即停止并记 UNKNOWN）。

计算：
1. 每个标的的永续收盘价：P(01:00Z)、P(02:00Z)、P(13:29Z)、P(13:45Z)，以及收益率 r1 = P(13:29)/P(02:00) − 1、r2 = P(13:45)/P(01:00) − 1（单位 bps）。
2. 01:00Z 时点的偏离 D_rh、D_pool：从 `RUN/normalized.jsonl` 取 01:00:00–01:10:00Z 的中位数（字段定义见下方报告：D = RH 中价或池价 per-share ÷ HL mid − 1，单位 bps），RUN = `/Volumes/My Passport/Local-Migrations/codex-t2/lb/LB-night-home20-20261011-093135Z/run`。若字段名不确定，先读 `RUN/../c2_first_analysis.txt` 和 normalized.jsonl 的前 50 行确认，不要猜。
3. 方向一致性：sign(−D_pool) 与 sign(r1)，sign(−D_rh) 与 sign(r1)；6 个标的分别列出，再给一致数 / 6。同时列出 |D| 与 |r1| 的量级对比（D 只有个位数 bps，通常远小于 r1）。

约束：除上述 HL 公共 API 外不连网；不 ssh；不读任何 key；只在 OUT 写；不改仓库文件。Do NOT use run_in_background / background shells; run everything in the foreground and finish. 数字必须来自原始响应或文件，不知道写 UNKNOWN。

OUT = /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c029/
交付：`c029_monday.py`（stdlib；把原始 K 线响应存成 `OUT/raw/<coin>.json`，复跑时读缓存、不重复请求）、`monday.json`、`REPORT-C029.md`（≤20 行，含表格和一句结论：D 是否预测了开盘方向、量级是否超过往返成本约 ±20 bps）。
验收：`python3 OUT/c029_monday.py --offline` 只读缓存，输出与 monday.json 一致。

参考：`ops/c2/liq/REPORT-LB-20261012-NIGHT1.md`（同仓库，路径相对 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3）。
