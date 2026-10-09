# N007 XRPL 第一手会计与归因分析交付报告（Round 1 修订）

- **工作区分支**：`nevm/n006-xrpl`
- **最新提交 SHA**：`d1176f28c0ab2df1891ad1204b53b0500f1666ed`
- **Git 状态**：`On branch nevm/n006-xrpl, working tree clean`
- **审查与校正要点**：
  1. 机械差分修复：修正 RippleState ModifiedNode 无 Balance 变动时 delta=0（消灭虚假 final-0 增量）；DeletedNode 取清除前余额且保持 Low/High 资产方向；
  2. DEX 执行证据校正：Offer 仅对手方 TakerGets/TakerPays 实际消耗或全吃计为 fill（挂单者撤单重挂排除），Sample 3 对手方撮合严格断言为 0（actualOffer=0）；
  3. 诚实短缺（Honest Shortage）：1200 PSU（125,863 笔交易）严格合格笔数为 0，Bootstrap 退化区间 [0.0, 0.0] 明确标注样本退化（不构成全链必为 0 证明）；
  4. 叙事与边界校正：彻底移除“无合约证明不可能/立即关闭生态”等过度断言，仅报告本样本窗口实际观测范围；根表 N003 置为 UNKNOWN 等待校正后机械证明；
  5. 成本严格分离：全网 46,873 笔 tec 失败（781,841 drops / $1.08 USD，含 19,459 笔 tecPATH 失败 $0.55 USD）与合格主体失败费（$0.00）明确分离展示；
  6. 价格源验证：从 24 根 Binance 1h K 线真实文件（SHA: a508d06d...）完成对齐校验，加权均价 $1.385492 USD/XRP。
- **外部数据产物路径**：
  - 数据目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xrpl/n006_accounting_20261009T193705Z`
  - 逐笔账本：`pertx_ledger.jsonl`（125,863 笔交易完整全资产差分与 DEX 证据）
  - 聚合指标：`summary.json`、`cluster_distribution.json`、`psu_bootstrap.json`、`audit_samples.json`
  - 闸门行提案：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/nevm/N007/XRPL-row.json`
- **测试与 3 笔样本独立核验命令**：
  ```bash
  python3 tools/onchain_research/xrpl_verify_samples.py
  ```
  - **实测输出**：全部 3 笔候选淘汰样本（2 笔 Payment 单向兑换/清仓，1 笔 OfferCreate 自挂单 actualOffer=0）均对 1200 个原始 gzip RPC 账本完成 SHA256、状态、费用、全资产差分及 DEX 撮合独立断言，100% PASS。
- **状态声明**：`PENDING_T2_SAMPLE_CHECK`（等待 T2 Round 2 独立核验，绝无虚报）。
