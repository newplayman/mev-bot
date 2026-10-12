unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C016 全档 hook 缺口做账（R-046，只读，不写 engine 代码）

GOAL：C014-R2 中 UNSUPPORTED_HOOK 类：宽口径·含股票 277 笔 $19.17（298 腿 / 47 个 V4 hook 池，2.664 h 工作日窗口）。按 hook 地址 / 类型列出金额占比、语义复杂度、engine 支持所需人日。只做账。交付 `ops/c2/liq/REPORT-C016-HOOK-GAP.md`（≤25 行）+ 表。

数据（只读）
- 逐腿 / 逐笔：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-midtier/out/midtier/replay_engine.csv`（leg status = UNSUPPORTED_HOOK）、`replay_engine_tx.csv`、`population_weekday.csv`（含股票标记）。周末同类若有数据一并列出，没有写 UNKNOWN。
- hook 地址：V4 poolId → PoolKey（hooks 字段）用 trace 解析（工具 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-r046-analysis/tools/r046_trace_poolkey.py`），或 C012 `.../wt-c2liq-coverage/out/coverage_plan/top_pools.csv` 已有的 hook 信息。
- 语义：V4 hook 地址低 14 位即权限位（beforeInitialize … beforeSwapReturnDelta / afterSwapReturnDelta 等）——逐 hook 解码权限位；用家庭节点只读 `eth_getCode` 取字节码哈希聚类（同一实现的多个部署归为一类）；能识别的已知实现（如 C012 提到的 0xe5e7 Class-D、动态费率 hook）写出依据；不确定写 UNKNOWN。RPC：LAN `http://192.168.3.111:8547` 只读，并发 ≤8。
- engine 现状：`rh_quote/src/leg_quote.rs` 对非零 hook 直接拒报价（`v4_hooks_nonzero`）；`rh_plan/src/leg.rs` PoolKey 可带 hook 地址。

输出
1. 每个 hook（及字节码聚类）：池数、笔数、$（含 / 不含股票）、占 $19.17 的比例、权限位、语义类别（仅动态费率 / beforeSwap 改价 / ReturnDelta 自定义记账 / 限制性 hook 如白名单 / 其他）、报价能否用 view 调用复现（例如有无 getFee 类 view）、风险、人日（区间 + 依据）。
2. 累计：按 $ 排序，前 1 / 3 / 5 / 10 类 hook 覆盖比例与人日累计；"最划算的前 k 类"及其可达增量（窗口 $ → 盘中日 ×6.5/2.664 → 加权 (5×盘中 + 135.5×0.0519)/7 的增量）。

纪律：只读；不改 engine；不发交易；不连 feed；禁止删除；Mac 单进程 <300 MB；数字来自原始数据，不知道写 UNKNOWN。do NOT use run_in_background / background shells; run everything in the foreground and finish. 工作树（当前目录）`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-coverage`，不要 git push，`git add <具体路径>`，message 以 `liq: C016 hook gap` 开头。
DELIVERABLES：`out/hook_gap/hooks.csv`、`summary.json`、报告。VALIDATION：附 3 个 hook 的权限位解码与字节码哈希原始值。
