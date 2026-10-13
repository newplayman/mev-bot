# N006-STRK 第一手会计核算与归因交付

- **提交 Commit SHA**：`8ca78eaadf34ae120222d2ccd018bd1f9e4383ba`（分支 `nevm/n006-strk`）
- **Git 状态**：工作树干净（nothing to commit, working tree clean），核算脚本与报告已提交，重型链上数据未入库。
- **数据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/n006_accounting_20261009T200200Z`
- **提议行路径**：`ops/t2/nevm/N006/STRK-row.json`（原子写入完成，状态 `PENDING_T2_SAMPLE_CHECK`）
- **终报路径**：`docs/onchain-research/nevm/N002_STRK_FINAL_CN.md`
- **抽样与母体**：600/47011 块完整覆盖（覆盖率 100%，$\pi = 600/47011 \approx 0.012763$，HT 标度权重 $w \approx 78.3517$）。
- **核算结论**：
  - **严格认证子集**：48 笔（Ekubo Core 单例上 $\ge 2$ 独立 Swap 事件，三角/多跳套利）；宽松候选集 56 笔（含 8 笔跨 DEX 未经证明 Pair）。
  - **资产闭环与定价**：所有套利净收益与 gas 均为原生 STRK（FRI 结算），无未定价代币；Binance 24h 窗口 VWAP 为 **$0.068351 USD**。
  - **费用二次扣减规避**：Sequencer 手续费已包含在原生转账差分中，账本中显式分拆毛利与成本，未作重复扣减。
  - **样本实测财务**：毛利 99.0879 STRK（$6.7728 USD），成功手续费 31.7321 STRK（$2.1689 USD），仅成功净利 67.3557 STRK（$4.6038 USD）。
  - **合格参与者失败磨损**：样本块内发现套利签名者发生 131 笔 `REVERTED` 交易，手续费损耗 81.4496 STRK（$5.5672 USD），样本全成本净利为 **-$0.9633 USD**。
- **全日总体推断（Horvitz-Thompson & Bootstrap 95% CI）**：
  - 日化综合净利（含失败磨损）：点估计 **-$75.48 USD/天**（95% CI: `[-$541.78, $351.06]`）；
  - 日化仅成功净利（未扣失败）：点估计 **$360.72 USD/天**（95% CI: `[$74.50, $853.15]`）；
  - 1% 极值截断（剔除 Top 1 交易）：日化综合净利为 **-$292.71 USD/天**（95% CI: `[-$769.71, $61.35]`）。
- **聚类与集中度**：
  - 独立签名者（Signer）39 个；Top 1 签名者（`0x5d02a...`）USD 份额 **60.22%**（笔数 2.08%）；
  - 净利 $\ge \$10$/天聚类 4 个；单笔净利中位数 **$0.017184 USD**；
  - 顶层调用合约 6 个，其中 `0x6489...` 涉及 38 笔交易，但因无源码/控制权证明，维持所有权 **`UNKNOWN`**。
- **三笔代表性样本独立复核**：
  - 样本 1：`0x10f30d54c97fd7fc4aaac368f9919edb659088fa00cd24d6e3264ea81bd17f1`（3 跳 Ekubo，净 0.0508 STRK，SHA 4456bd...）
  - 样本 2：`0x44e98913a4dad707d6794d3bb67894f393ada7ede4c4c87f2e013df399cee03`（3 跳含 ETH 池，净 1.0118 STRK，SHA 6c7250...）
  - 样本 3：`0x5dd28d7515ca41c6fcbb6df3a9ccd5e2e7f2ff23e9b063bc5bec89e0c44c15d`（3 跳 Ekubo，净 0.3113 STRK，SHA 56081a...）
  - 3 笔原始 gzip 散列、交易哈希、状态、金额差分、手续费断言全部通过（3/3）。
- **独立复核命令**：
  `python3 "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/n006_accounting_20261009T200200Z/verify_samples.py"`
