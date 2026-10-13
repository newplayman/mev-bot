# N006 SEI 第一手会计与归因交付报告

- **标的链与状态**：Sei (chainId 1329) | `PENDING_T2_SAMPLE_CHECK`（待 T2 复核，未声称最终验收）
- **代码提交**：Worktree `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n006-sei` 分支 `nevm/n006-sei`
  - 真实 Commit SHA: `8929f1e7c1c193ff4a63cc39637b10eb18e6e41a` (`8929f1e7`)
  - Git 状态: 完全清洁（clean），未提交外部重数据，未改动主分支与探测器源码
- **外部数据归档目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/n006_accounting_20261009T191509Z`
  - 逐笔账本: `ledger.json` (48 笔明细) / `ledger.csv`
  - 聚类分布: `cluster_distribution.json` (3 个合约聚类)
  - 完整汇总: `summary.json` (含全量 47,476 Block PSU 的 10,000 次 Bootstrap 95% CI 与 1% Trim 重算)
  - 抽样验证日志: `verify_samples.log`
- **提议表格文件**：`ops/t2/nevm/N006/SEI-row.json`（已原子写入）
- **最终分析报告**：`docs/onchain-research/nevm/N002_SEI_FINAL_CN.md`

## 关键核算结论与闸门指标
1. **G1 市场规模（严重未通过）**：6h 观测净利 $0.1201 USD，折合日化仅 **$0.4805 USD/天**（95% CI: [$0.1583, $1.0396]）；去除最大 1% 交易后仅 **$0.2579 USD/天**，远低于 $100/天门槛。建议一级裁决**立即关闭 Sei 套利线**。
2. **G2 集中度（未通过）**：Top 1 聚类占净利 **70.34%**；全网净利 ≥ $10/天的聚类数为 **0**。
3. **双口径审计**：
   - **N-000 严格口径**：**0 笔**。EVM receipt 缺失原生 balance 变动快照；Signer 原生 gas 赤字未获补偿；24 笔利润留存合约，Signer 净变动无正项。
   - **T2c 检测器口径**：**48 笔**（41 笔净正，7 笔因 gas 产生微亏）。毛利 $0.2099 USD，Gas $0.0898 USD，净利 $0.1201 USD。
   - 失败交易与 Tips：因 `--no-competition` 运行且链上无 direct tip，均诚实标记为 **UNKNOWN**。

## 3 笔抽样交易独立脱机核验命令
```bash
python3 "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/n006_accounting_20261009T191509Z/verify_samples.py"
```
实测输出：全部 3 笔原始 gzip 文件的 SHA256、Hash、Status 0x1、Gas 费、Signer/Contract 均 100% 断言通过。
