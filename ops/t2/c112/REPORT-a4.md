[DONE] (a)4 C107 k=0 赢家按交易目标合约与发送 EOA 聚合完成

- 口径：C107r2 的 1,369 笔去重清算；按 `(block, liquidation tx_index)` 连接最近同块 Chainlink update (`k=0`)。匹配 236 笔、16 个 `tx_to` 调用目标、23 个 `tx_from` EOA；`tx_to` 为成功触发 Morpho 清算事件的合约调用目标。
- 合约目标份额（占 236 笔）：`0x30e91ff0…f2eeab3` 121 笔 / 51.27%，transmit→清算 index 差中位 140，priority fee 中位/p90=0.704321/2.112676 gwei；`0xe9674a87…e4283137` 45 笔 / 19.07%，差 45，费用 5/5 gwei；`0xbc7de038…e211e63` 18 笔 / 7.63%，差 107，费用 2.2/2.2 gwei。
- 发送 EOA 前三：`0xf8cf227d…3c5dc65` 114 笔 / 48.31%，index 差中位 138.5，priority fee 中位/p90=0.675054/2.0 gwei；`0x6bc5c4a5…7e3130` 45 笔 / 19.07%，差 45，费用 5/5 gwei；`0x00000000…46a9d2d` 18 笔 / 7.63%，差 107，费用 2.2/2.2 gwei。
- 全部 16 个调用目标、23 个 EOA 的计数、占比、index 差范围/中位数、priority fee 分布及逐笔 join 结果保存于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/a4/k0_winners_by_target_and_eoa.json`（SHA256 `57a8e651a660fdb2677a164398f6fbc124492498969b686c10d61391726197c9`）。
- 证据源：`gen/c2/c107-ga0-winners/out/liquidations_analyzed.json` 与 `r2/k_distribution.json`；总体 236 k=0 笔与 C107r2 验收计数一致。fee 是 C107 收据分析字段，未重新发链上请求。
- 结论边界：仅 C107 10/08 15–18Z 波；index 差很宽（合约赢家中位 45–140），说明同块交易位置不可一概而论。不是同梯队可复制性或净 EV 证明。
