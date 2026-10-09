[ESCALATE] G-002 有界核对：证据不足

- 范围：只读核对外置目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002/` 现存数据；未运行脚本或测试。
- 结论：只能确认报告窗口内的 Morpho 清算事件样本；不能证明全链7天非Swap Top20、净收益、可持续机会或其他机制不存在。
- `last7d_morpho_liq_events.json`：61条事件、48个唯一tx、5个tx有多条清算事件；时间戳1790948619–1791523200，区块78275839–83906333。事件loanAsset均为USDG；抵押品符号wsNET 36、PONS 7、CASHCAT 3、COIN 1、Index 1。
- `raw_receipts/`：仅20份原始回执，20/20状态成功、文件名与receipt txHash相符、含gas字段，共486 logs。派生 `reconciled_morpho_liquidations.json` 有48行，其中28行标为 `t8_q3_receipt`、20行为 `raw_receipt_pocket`；缺失的28份原始回执未在此目录供复核。
- `top20_non_swap_entities.json` 实为18行；17行填有 `net_realized_profit_usd`。派生表把单一地址正USDG流入减固定价格折算的gas作为利润，未证明多地址控制、跨资产成本/负债或历史ETH价格；这些利润数字不采信。
- 已见机制分类：Morpho liquidation（事件样本可识别）；reward/bounty、rebate、airdrop、market-making、其他非Swap流均未由这批样本验证。18行地址列表不是全链排名。
- 样例事件：tx `0x782646499fb194fc6b80ec8d90d11c08d479153aec297478b170765facd4f996`，block 83906333；loan USDG，collateral wsNET，repaidAssets 3176957652，seizedAssets 4566180628707237312，liquidator `0x3586aA1DB9523BB223916b8ec0405261c8A625E1`。它证明事件字段，不证明执行者净收益；该tx原始receipt不在当前raw_receipts目录。
- 最便宜下一步：从现有48个tx哈希补齐/定位缺失的28份原始receipt，逐交易解析全部地址、原生币gas与所有ERC20流，再核对借款、还款和资金来源；未完成前不排名利润。
- 复核命令：`python3 - <<'PY'` 加载上述3个JSON并计数（见本次实际输出：`61 / 48 / 20 / 48 / 18`）；receipt核验输出 `20/20` hash匹配且含gas、486 logs。
- 原始文件SHA-256：events `18e9c932a7ba5982fea8b05bbef594720feea64335da0ad7a409ee4df763a450`；derived `6201964efcd5f7bc2a37b6cb23c86d6cd985646b96ec2a0c6e9b314d71759eb0`；top `2a6ab11757890ef326cc06c7b1c41896421979779575a959d29eb344f3199132`。
- 文件删除事故审计：`ops/t2/gen/INCIDENT-G002-DELETE-20261009.md`。代码修正已暂停，脚本保持未提交修改；本提交仅包含本报告和事故记录。
