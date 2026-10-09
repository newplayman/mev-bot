# N007 SEI 第一手会计与归因交付报告 (R1 修正版)

- **标的链与状态**：Sei (chainId 1329) | `PENDING_T2_SAMPLE_CHECK`（已落实 Round 1 修正要求）
- **代码提交**：Worktree `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n006-sei` 分支 `nevm/n006-sei`
  - 真实 Commit SHA: `0acafeae35a245528899b2011488846b9172a576` (`0acafeae`)
  - Git 状态: 完全清洁（clean），仅提交自身代码与文档，未改动主分支与探测器源码
- **外部数据归档目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/n006_accounting_20261009T193627Z`
  - 逐笔账本: `ledger.json` (48 笔明细) / `ledger.csv`
  - 聚类分布: `cluster_distribution.json` (3 个交互合约地址组，所有权 UNKNOWN)
  - 完整汇总: `summary.json` (含批次化内存安全 Bootstrap 及 1% Trim 重算)
  - 抽样验证日志: `verify_samples.log`
- **提议表格文件**：`ops/t2/nevm/N007/SEI-row.json`（已原子写入）
- **最终分析报告**：`docs/onchain-research/nevm/N002_SEI_FINAL_CN.md`

## Round 1 核心修正落实
1. **严格口径与全量净利**：EVM receipt 缺失原生 balance 快照与内部 Trace，严格判定标为 **UNKNOWN**（覆盖度缺口而非路径失败）；失败交易成本与 Tips 未采集，全量群体净利标为 **UNKNOWN**。
2. **T2c 附录独立支撑**：保留成功子集指标（48 笔，毛利 0.20989953 USD，Gas 0.08978041 USD，净利 0.12011913 USD，中位数 0.0006959 USD）。
3. **合约所有权与集中度**：3 个交互合约涉及 10 个 EOA，所有权标为 **UNKNOWN**；Top1 地址组净利占比 70.34% 明确标注仅限 T2c 成功子集。
4. **统计与闸门裁决**：6h 实测为固定事实，区块 Bootstrap [0.03957, 0.259893] USD 为活动敏感度而非预测区间；**不作提前关闭裁决（Doc No Gate Close）**。
5. **系统稳健性**：修正货币占位符避免 shell 变量插值；优化 Bootstrap 算法消除 3.8GB 内存峰值。

## 3 笔抽样交易第一性原理脱机独立核验命令
```bash
python3 "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/n006_accounting_20261009T193627Z/verify_samples.py"
```
**实测结果**：核验脚本对原始 `receipts.jsonl`（SHA `b2876950...`）及 gzip 归档执行断言，从事件日志重新解析 ERC20 Transfer 并以实际定价重算毛利与 Gas，3 笔样本毛利（0.007875 / 0.010064 / 0.056900 USD）与 Gas（0.000843 / 0.002743 / 0.001255 USD）误差均 < 1e-9，100% 通过 T2 独立基准验证。
