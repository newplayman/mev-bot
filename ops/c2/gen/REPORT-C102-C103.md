# REPORT-C102/C103 G-I / G-J 验收（2026-10-11T16:20Z）
## C102 G-I 预言机排程：有界 ACCEPT
- agy 审计：2199 项 SHA 全对，13 tests 与存档一致；父抽查 30 项 SHA 0 不符；ETH/USD feed `0x5424…215e` 第 0/30 轮 roundId/answer/updatedAt 均在原始 response_body 中逐字出现（60 轮齐）。
- 允许结论：Aave v3 + Compound III 在 ETH/Base/Arb 的 **38 个满 60 轮样本中 A 类（离散定时可预测跳变）= 0**，已分类的 11 个均为 C 类心跳/偏差候选；另 171 个源分类 UNKNOWN（不足 60 轮/无机制文档）。
- NOT_TESTED：Euler v2 / Fluid / Silo v2；喂价→清算延迟（47 个 403 原件保留）。G015：低成本待命（理由：主流协议无定时跳变；尾部协议未测）。
## C103 G-J 借贷清算普查：有界 ACCEPT，但实质数据为空
- agy 审计：418 项 SHA 全对、7 tests、17 原 body 重放一致；父核 attempts_summary：ETH publicnode 33/34 getLogs 为 403（要 archive token），Blockscout 第 9 页 429，Arc 锚点超时。
- 唯一覆盖：Compound III cUSDCv3 8/108 页（16,000 块，0 事件）。Euler/Fluid/Aave V4 Arc 全部 NOT_TESTED。所有清算额/清算人/top1 = UNKNOWN，**不得据此判断任何协议**。
- 原因是免费公共端点受阻，不是方法问题。重做需要 archive 级端点（ETH 30d getLogs）：要么动用付费额度（需 ESCALATE），要么换免费源（如 Dune/子图）。按总计划优先级，GJ 暂列低成本待命，不重派。
## 后续：已派 C105（GK 触发后 RH wsNET 46 笔清算估值，AMD 经 guard）。
