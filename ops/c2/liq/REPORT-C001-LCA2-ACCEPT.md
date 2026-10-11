# REPORT-C001-LCA2-ACCEPT（c2-liq 验收 LC-A2，2026-10-11T21:3xZ）

结论：**接受"最近 30 天（块 60,356,505–85,935,660）RH 新股票代币 = 0，候选 0"**（agy c3688202）。
- 二级独立复核：amd-mi50 家庭节点 getLogs（Transfer from 0x0，194 个代币地址过滤，块 0–60,356,504，10k 块/次，单线程）→ **193/194 在窗口前已有 mint**；唯一缺失 0x2F62fC9f…7020 = BND（链上从未 mint，与 agy 一致）。
- 修正：agy tokens.csv 中 96 个 first_mint_block = 20,000,000 系二分下限截断（真实最早 mint 在块 143,822）；以 `ops/c2/liq/evidence/lca2/pre_window.json` 的 first 值为准，不影响"新代币 0"结论。
- 绑定方法（topic 过滤 + factory()==emitter 链上自洽）2 个抽样池验证通过，可复用于 LC-B 新币出现时的 72 h 回放。
- L-C 状态：历史侧无候选；监控侧 LC-B 轮询（PID 29815，至 10/25）照常，新币出现即 notify。
