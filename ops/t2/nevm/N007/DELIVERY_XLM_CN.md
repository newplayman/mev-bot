# N007 XLM 一手会计核算与归因交付（第 1 轮修订版）

## 1. 交付状态与版本
- **分支与提交**：分支 `nevm/n006-xlm`，真实 Git 提交 SHA：`466ae079cf21bd8798786dbe2d1d23ded6243468`
- **Git 状态**：工作区干净（working tree clean），无未跟踪或未提交代码文件。
- **验收状态**：`PENDING_T2_SAMPLE_CHECK`（已修正 10x 金额单位与中位数统计偏差）。

## 2. 核心核算结果（24-PSU 分层随机抽样，23小时内部窗口 VWAP 代理）
- **时间窗口**：2026-10-08T16:53:47Z ~ 2026-10-09T16:53:47Z（Ledgers 64838529..64855809）
- **价格基准**：23 小时窗口内 quoteVolume/baseVolume 真 VWAP = $0.19212594 USDT/XLM
- **严格认证笔数**：3 笔成功（主体自付手续费闭环）+ 3 笔主体上链失败（手续费 600 stroops）
- **样本已测金额**：毛利 $0.00004559 USD (2373 stroops)，总成本 $0.00002306 USD (1200 stroops)，样本净利 $0.00002254 USD (1173 stroops)
- **单笔净利中位数**：492 stroops ≈ $0.00000945 USD（已更正为 492，非 419）
- **日化估计与敏感性**：已知 π 子群估计 $0.0162 USD/天 (95% CI: [-$0.0111, +$0.0496] USD/天)；去最大 1% 交易 (剔除 862 stroops) 后为 $0.0043 USD/天 ([-$0.0166, +$0.0262] USD/天)
- **范围与归因澄清**：350 笔候选含 46 笔成功，认证子集 3 笔（43 笔赞助代付未验证）；Top 1=100% 仅限认证子集，全链垄断度与总体套利额标为 UNKNOWN；原生协议非自有程序，owned_program_clusters 标为 UNKNOWN。

## 3. 产物路径
- **外部核算数据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xlm/n006_accounting_20261009T194339Z/`
  - 逐笔账本：`pertx_ledger.jsonl` | 汇总：`summary.json` | 聚类：`cluster_distribution.json`
  - 置信区间：`bootstrap_ci.json` | 证据：`samples_evidence.json` | 价格归档：`price/binance_xlmusdt_klines_1h.json.gz`
- **提议行**：`ops/t2/nevm/N007/XLM-row.json`
- **核算报告**：`docs/onchain-research/nevm/N002_XLM_FINAL_CN.md`

## 4. 三笔抽样独立复核测试与命令
- **实测输出**：解压原始 RPC 与 Effects gzip，校验 SHA-256 并断言 3 笔成功 + 3 笔失败及中位数 492 全部 PASS。
- **复核命令**：
```bash
python3 "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n006-xlm/tools/onchain_research/verify_xlm_samples.py"
```
