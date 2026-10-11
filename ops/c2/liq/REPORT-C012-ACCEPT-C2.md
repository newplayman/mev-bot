# REPORT-C012-ACCEPT-C2（c2-liq 验收覆盖工程账，一级 C010，2026-10-11T22:5xZ）

结论：**接受**（agy 38c19919，`wt-c2liq-coverage/ops/c2/liq/REPORT-C010-COVERAGE-PLAN.md`）。最小过线档 = **中档（+V2 + 无 hook V4），1.5–3.0 人日，加权日均 $50.09（slack'≥2 盘中 $68.73）——仅刚过 $50 线，且依赖股票代币池**。
- 复核：tiers.json 自洽（中档窗口 $28.17 → ×6.5/2.664 = $68.73；(5×68.73 + 135.5×0.0519)/7 = $50.10）。源码证据抽查属实：`rh_quote/src/leg_quote.rs` `v4_hooks_nonzero` 对非零 hook 拒报价；`rh_replay/src/window.rs` 有 `extsload` V4 读状态、无 `getReserves`（V2 启动读取缺）；`rh_core/src/v2_math.rs` 在；`config/unsupported_v3_variants.toml` 把 Algebra factory 0x16494a80…/0xf03875b5… 列为 drop。
- 三档（保守父块口径，slack'≥2，100% 捕获上限）：最小档（V3+Slipstream 加名单，0 人日）加权 $9.58 ✘；**中档 1.5–3.0 人日 $50.09 ✔（勉强）**；全档（+ 0xe5e7 Class-D hook + Algebra）6.5–10.5 人日 $60.72 ✔；理论上限（全部协议）$145.32、15+ 人日。
- **敏感项（终判须写明）**：
  1. 股票代币池占前 150 池的 72 个 / $98；**剔除股票代币池后中档 $34.28、全档 $37.51 → 不过线**。RH 股票代币对美国人的发售 / 持有限制与用户司法管辖（PLAN §4 待用户确认）直接决定能否计入。
  2. 中档余量仅 $0.09：工作日样本只有 10/8、10/9 共 2.66 h；10/12 盘中窗口（20:15Z 补跑）可能上下移动结论。
  3. 100% 捕获、对手同规模、探针排位（旧 12 笔）等假设同 C008。
  4. C010（Algebra 初始化修复）只覆盖 globalState 读取，C012 估的 Algebra 全支持（费率数学 + 回调）是 3–5 人日，二者不等价。
- 只差加名单（零代码）的池：35 个（23 V4 无 hook + 12 V3/Slipstream），见 `out/coverage_plan/top_pools.csv`。
