# N009 SUI 纠偏循环候选上界交付报告

- **工作区分支**：`nevm/n009-sui`
- **提交 SHA**：`27378f38d3fe7ad25e247480ee2c94380eb9a341`
- **Git 状态**：`nevm/n009-sui (commit: 27378f38)`
- **外部数据产物**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/n009_cycle_upper_20261009T201444Z`
  - 包含 `summary.json`, `psu_ledger.json`, `pertx_ledger.jsonl.gz`, `prices/price_metadata.json`, `verify_samples.py`
- **核验与重现命令**：
  ```bash
  python3 "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/n009_cycle_upper_20261009T201444Z/verify_samples.py"
  ```
- **价格体系与哈希**：Binance 1h K 线 26 根均价 $1.053877 USD/SUI (SHA: `7bb565abecbc95299efb1b0bb8ecdad049c051a28558a8dcb5a6cbe59093fef3`)；USDC $1.00 USD。
- **N009 纠偏循环核心指标**：
  - 观测窗口：`2026-10-08T16:20:22Z..2026-10-09T16:19:42Z`（24h，Checkpoints 331737229..332115000）。
  - 抽样架构：2,500 / 377,772 Checkpoints（$\pi = 0.00661775, w = 151.1088$），总唯一样本交易 65,903 笔，$\ge 2$ 次 DEX Swap 交易 803 笔。
  - 签名者闭环口径（Signer-Only）：合格循环交易 201 笔（去重签名者 29 人），样本观测值 **$55.58 USD**，全网折算 **$8,399.22 USD/天**（零值 PSU 2,372 个，未定价 13 笔）。
  - 合约受益者宽松口径（Inclusive）：合格循环交易 350 笔，样本观测值 **$60.17 USD**，全网折算 **$9,091.81 USD/天**。
  - 灰尘敏感性（Dust Sensitivity）：精准 0 灰尘下为 193 笔、$55.44 USD（折算 $8,377.44 USD/天），灰尘敏感差值仅 $21.78 USD/天。
- **N008 天文数字纠偏说明**：
  - N008 粗筛因未限定循环闭环与 DEX 调用，将普通转账提现计入导致虚高 $925,356,501.78 USD/天；N009 纠偏后实际循环候选上界压降至 **$8,399.22 USD/天**。
- **闸门状态判定**：
  - 判定状态：**`PRECISION_REQUIRED`**（expanded_usd_day $8,399.22 USD/天 $\ge \$100.00$ USD/天，高于关门阈值差值 +$8,299.22 USD/天）。未触发直接判关，需进入精修会计。
