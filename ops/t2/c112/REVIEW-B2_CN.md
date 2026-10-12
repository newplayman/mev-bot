# REVIEW-B1/B2（c2-gen，2026-10-12T05:35Z）：ACCEPT

- B1：stable 池改为调 `getAmountOut` 后验收通过；mock 测试 10/10 PASS。
- B2：fork 测试由 c2 在本机经计数代理执行（key2，8,884 CU；journal 累计 687,961）。3/3 PASS：
  - idx128（fork 在 B0=50293053）：seized 41243783207 / repaid 54330622661，与历史事件逐位一致。利润 7,834 USDC，回测（赢家实得摊分）6,441，差 +22%，在 30% 内。fork 状态是预言机更新刚生效、赢家换币前，所以利润偏高合理。
  - idx824：minProfit 保护按预期 revert。
  - idx94（cbBTC / WETH）：利润 0.0381 WETH。
- 下一步：B3 发送端（只连 anvil，带主网锁）。
