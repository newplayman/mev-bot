[DONE] N012 SUI 严格循环重放已完成；全样本上界保留 UNKNOWN。

- 独立工作树 `nevm/n012-sui`，基于 primary HEAD `b370ad6ef4a803a4dc9d9dd45442aed8a7a94db1`。工具和报告已在该分支提交；见 `docs/onchain-research/nevm/N012_SUI_STRICT_CN.md`。
- 冻结窗口 `2026-10-08T16:20:22Z..2026-10-09T16:19:42Z`；2,500/377,772 checkpoint、65,903 唯一交易。74 个旧页按冻结 manifest 核对 checkpoint、交易数、解压响应 SHA，全体一致；无新采集。
- 严格确认的 sender 直接循环 0 笔。另有 2 笔 borrow/flash 型闭环路径因 DEX package 来源和本金归属未核而 UNKNOWN；两条样本 A 合计 `$0.0006040874`，样本权重外推 `$0.091283/day` 仅作局部诊断，不能作全样本上界或我方可达收益。
- 575 笔 programmable transaction 缺 PTB commands；候选总体上界、总体去最大 ceil(1%)、聚类数/top1 金额与笔数均 UNKNOWN。N010 成本比及分类 UNKNOWN。
- 主流价格用 USDC `$1`、SUI 小时 close proxy；close 均值不称 VWAP。gas owner 与 sender 不同 6,858 笔；gas/tips 不从上界扣，storage rebate 仅在 gas 审计净额中抵扣。
- 三笔原始交易断言复跑 PASS；明确负例 `cetus_repay_flash_swap` 未计为 DEX。命令输出与 gzip SHA 见 SUI-row.json 和 derived cache `n012_20261009T204300Z`。
- 三笔正候选复核无法满足：本轮没有严格通过案例；三笔抽查是针对旧候选判定的逐笔反证/UNKNOWN审计样本，避免伪造正例。
