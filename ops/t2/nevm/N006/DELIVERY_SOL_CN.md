# N006-SOL 第一手会计核算与归因交付

- **提交 Commit SHA**：`5eaf55ac67ace7f3c33d8ae53586c7d576788af3`（分支 `nevm/n006-sol`）
- **Git 状态**：工作树干净（nothing to commit, working tree clean），轻量代码/文档已提交，大文件未入库。
- **数据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/n006_accounting_20261009_192132Z`
- **提议行路径**：`ops/t2/nevm/N006/SOL-row.json`（原子写入完成，状态 `PENDING_T2_SAMPLE_CHECK`）
- **核算终报**：`docs/onchain-research/nevm/N002_SOL_FINAL_CN.md`
- **全量抽样与版本**：600/600 计划内 slot 完整覆盖（$\pi = 600/327330$）；710,063 笔交易无漂移（legacy 67.04%, v0 16.13%, v1 16.83%, UNKNOWN 0）。
- **核算结论**：严格合格套利 596 笔，签名者 125 个，自有程序聚类 144 个；合格账户失败交易 11,244 笔。样本已价毛利 $277.55，费用/小费/失败成本 $148.37，净利 $129.18。
- **总体估计（含失败成本）**：日化点估计 $70,473.79/天（95% CI: [$-17,745.68, $189,786.36]）；去最大 1% 交易敏感性点估计 $-2,854.55/天（95% CI: [$-48,678.38, $27,320.05]）。
- **集中度与长尾**：Top 1 聚类 USD 份额 68.38%（笔数 1.85%）；$\ge \$10$/天聚类 40 个；单笔净利中位数 $0.0014 USD；低竞争（0小费且基础费 $\le 5000$）19 笔（$15.28 USD）。
- **测试验证**：三笔代表性样本（4-hop 跨 DEX、2-hop PumpSwap/Whirlpool、2-hop DLMM/CLMM）独立复核通过（3/3）。
- **独立复核命令**：
  `python3 "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/n006_accounting_20261009_192132Z/verify_samples.py"`
