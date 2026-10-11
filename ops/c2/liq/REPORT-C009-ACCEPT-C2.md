# REPORT-C009-ACCEPT-C2（c2-liq 验收覆盖率审计，回应假设①，2026-10-11T22:2xZ）

验收：**逐行数据接受；支持类型口径偏离规格，二级按逐行重算**（agy 8400a2da，wt-c2liq-coverage）。
- 偏离：`tools/r046_coverage.py:17` 把 engine 支持类型写死为 {V3, Slipstream}，名单内的 V4（watchlist 含 616 个 V4 poolId）也判"不支持"；规格要求 V4/V2/hook 以是否收录为准。
- 二级重算（slack'≥2，字面口径；含 ≥256 少量，比例影响 <1 pt）——FULL = 套利所有池都在 engine watchlist 且类型被计为支持：
  | 数据集 | slack'≥2 $ | 仅 V3+Slipstream | + 名单内 V4 无 hook | + V4+hook + V2 |
  |---|---|---|---|---|
  | 周末 W0 | $19.2 | 5.0% | 5.5% | 8.8% |
  | 工作日 | $110.8 | 6.1% | 14.2% | 24.5% |
  （slack'=1 参考：工作日 9.2% → 21.3% → 38.1%）
- 主因不是池类型，是**名单缺口**：对手触及的池中，工作日 3,553 次池出现为"不在 watchlist 且类型未识别"（UNKNOWN），另有 V4 无 hook 2,162 次 / V3 1,891 次中相当部分不在名单。Top 缺口为 V4 poolId（0xe7cbe0… $9.71、0xd8fb52… / 0xf0f3b7… 各 $7.64）及 V3 0xeb576c…（$5.49），见 `out/coverage/top_missing_pools.csv`。
- Algebra 修复（C010）对 slack'≥2 的增量小：工作日 +48 笔 / +$0.38（2.66 h 窗口）。
- **对 R-046 判定的含义**：按现有 engine 名单（仅 V3+Slipstream 可初始化）可达日均 ≈ $239 × ~6% ≈ **$14/天（不过线）**；若 V4（含 hook）与 V2 都可用 ≈ $239 × ~22% ≈ **$50 上下**；要达到"暂时通过"的 $239，前提是**发现器覆盖到对手实际使用的全部池**（扩名单 + V4/hook/V2 状态支持）——这是工程量，不是速度问题。
- 待补（UNKNOWN）：UNKNOWN 类池的协议识别（决定扩名单成本）；名单内 V4 / V2 / hook 在 engine 中是否真能初始化与报价（R-044 系列未单测，按"收录即支持"为上限假设）。
- 证据：`wt-c2liq-coverage/out/coverage/{rows_w0,rows_weekday}.csv`；重算脚本内联于本次验收（按 in_watchlist 与 pool_types 列逐池判定）。
