# N006 XLM 一手会计核算与归因交付

## 1. 交付状态与版本
- **分支与提交**：分支 `nevm/n006-xlm`，真实 Git 提交 SHA：`82343ea2e6066168ac55c84914c408719ab69797`
- **Git 工作区状态**：干净（working tree clean），无未跟踪或未提交代码文件。
- **验收状态**：`PENDING_T2_SAMPLE_CHECK`（待二级复核三笔原始 RPC 样本）。

## 2. 核心核算结果（24-PSU 分层均匀随机抽样）
- **时间窗口**：2026-10-08T16:53:47Z ~ 2026-10-09T16:53:47Z（Ledgers 64838529..64855809，N=17281）
- **严格合格套利笔数**：3 笔（单一主体 `GD77RS525...` 自付手续费同资产原生闭环），另 43 笔赞助代付单列未验证候选。
- **毛利润 / 成本 / 净利润**：毛利 $0.000456 USD（2373 stroops），总成本 $0.000230 USD（成功费 600 + 主体失败费 600 stroops），样本净利润 $0.000225 USD（1173 stroops）。
- **日化估计与 95% CI**：$0.0162 USD/天（95% Bootstrap CI: [-$0.0111, +$0.0496] USD/天）；去最大 1% 交易后为 $0.0043 USD/天（[-$0.0166, +$0.0262] USD/天）。
- **聚类与集中度**：单一主体垄断 100% 收益，>=10 USD/天聚类为 0，程序所有权 UNKNOWN（原生协议撮合）。

## 3. 产物路径
- **外部核算数据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xlm/n006_accounting_20261009T191906Z/`
  - 逐笔账本：`pertx_ledger.jsonl` | 汇总：`summary.json` | 聚类：`cluster_distribution.json`
  - 置信区间：`bootstrap_ci.json` | 证据：`samples_evidence.json` | 价格归档：`price/binance_xlmusdt_klines_1h.json.gz`
- **报告与工具**：`docs/onchain-research/nevm/N002_XLM_FINAL_CN.md`、`tools/onchain_research/xlm_accounting_n006.py`
- **提议行**：`ops/t2/nevm/N006/XLM-row.json`

## 4. 三笔抽样独立复核测试与命令
- **实测输出**：解压原始 RPC gzip 与 Effects gzip，校验 SHA-256 并断言金额与撮合数全部 PASS（耗时 <1s）。
- **复核命令**：
```bash
python3 "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n006-xlm/tools/onchain_research/verify_xlm_samples.py"
```
