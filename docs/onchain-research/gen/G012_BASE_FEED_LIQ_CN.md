# G012 Base 清算离线核算与设施评估

- **G015 初判**：低成本待命（待补证）；当前没有经验证的已实现净利，不因未知自动判零或放弃。
- **范围**：原始样本 616 笔交易、覆盖不完整；receipt 含 1,258 条 Liquidate 日志，165 笔交易有多条事件。与 T10 1,257 条基线相差 1 条，需核查基线口径；不得称完整 census。
- **事件证据**：事件键为 tx hash + logIndex + market ID；caller/borrower 取 Liquidate receipt topics，tx sender 不替代 caller。交易行偿债额尚非事件级拆分。
- **时延**：320 个旧 transmit 块/序号由 round 时间与 2 秒/块估算，全部拒绝为锚点；round.updatedAt 只有时间关联。真实 transmit/liquidation 时延、同块先后和可达延迟均 UNKNOWN。
- **会计**：交易行偿还 USDC 本金样本 1,011,429.962161；Top1 28.87%、Top3 67.71% 仅本金浓度，不是 gross 利润。Receipt gas 聚合只按交易一次，616/616 行有 gas 数值；费用的事件归属 UNKNOWN，ETH 历史 USD、抵押物销售、滑点、flashloan fee 与净利 UNKNOWN。
- **覆盖与竞争**：coverage_complete=false；HF 错失、历史 DEX 成交价/深度、小额资金可达份额和爆发期我方份额 UNKNOWN。无测量支持“公共 RPC 完全达不到竞速”的结论。

| 项目 | 当前值/判断 |
|---|---|
| 可达净利 | UNKNOWN；未证明任何已实现净现金利润 |
| 必要设施 / 增量与总成本 | UNKNOWN；免费采集不等于免费执行，未授权新增付费设施 |
| 覆盖比 | UNKNOWN（净利与设施成本均无可比实证） |
| 爆发期权 | 市场暴跌可能提升名义清算量；我方可达份额/净利 UNKNOWN，触发需先补历史竞争与执行延迟证据 |
| 三档初判 | 推进：证据不足；低成本待命：当前选择，有界仅离线复核；放弃：暂无充分证据 |
| 待命成本 | UNKNOWN，不记作 $0；不得把免费采集写成零运维/零执行成本 |
| 重评条件 | 补真实 oracle transmit receipt/log 锚点、覆盖完整的事件级清算账、抵押物变现与 gas/闪贷费用、竞争延迟/必要设施报价；再算净利覆盖比与爆发份额 |

- **修正结果**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g012/g022_receipt_correction/g012_net_analysis.json`（SHA256 `d99fb4c51cdb03fc459c51068843b4c681f858ff4b3e33de52fa0e1cfbeaefd4`）；schema：`schemas/g012_net_analysis.schema.json`。
- **原始 SHA256（原始文件未覆盖）**：DATA_READY `1f766e856eaf4331b04d73b4915076737591e669d7d94ac0a6f6346e980c678d`；transactions `c84a137bc0bd053fd45b88c5bd226bb16f85ef2c22815014f06b07fa225c1cff`；receipts `c3014a4f708f733543b70ce06c96bf34e0fec68204b63b6f4863e198f83db3fa`；liquidations `b5c27dd021db6bca291b0d13137f1e97b2021e1458bea2f9cee68ebb0e09b08d`。
- **边界**：仅离线使用已保存文件；未发 RPC/feed 请求；结果不构成执行建议或实盘放行。
