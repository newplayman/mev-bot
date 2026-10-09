# N008 SUI 独立一手粗筛上界交付报告

- **工作区分支**：`nevm/n008-sui`
- **提交 SHA**：`c6fd56d356d30cade2935f9262a32b5acbc57055`
- **Git 状态**：`On branch nevm/n008-sui, working tree clean`
- **外部数据产物**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/n008_upper_20261009T195720Z`
  - 包含 `summary.json`, `psu_ledger.json`, `pertx_ledger.jsonl.gz` (591KB), `prices/price_metadata.json`, `verify_samples.py`
- **核验与重现命令**：
  ```bash
  python3 "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/n008_upper_20261009T195720Z/verify_samples.py"
  ```
- **价格体系**：Binance 1h K 线 26 根窗口内数据，均价 $1.053877 USD/SUI (SHA: `7bb565ab...`)；USDC 原生及跨链稳定币锚定 $1.00 USD。
- **核算金额与统计**：
  - 样本帧：2,500 / 377,772 Checkpoints（$\pi = 0.00661775$, $w = 151.1088$），总唯一样本交易 65,903 笔（成功 61,754 笔，失败 4,149 笔，系统交易 24,932 笔）。
  - 缺失字段：0 笔缺失字段（所有 balanceChanges owner 与 amount 确权解析，无静默假设）。
  - 主口径（SUI + 验证稳定币）：样本观察值 **$6,123,776.39 USD**（SUI 入账 3,522,529.78 枚，USDC 入账 2,416,691.66 枚），折算日均 **$925,356,501.78 USD/天**，未定价交易 645 笔。
  - 基线口径（仅 SUI 原生币）：样本观察值 **$3,707,084.73 USD**，折算日均 **$560,173,079.80 USD/天**，未定价交易 657 笔。
- **N008 裁决判定**：
  - 判定状态：**`PRECISION_REQUIRED`**（expanded_day $925,356,501.78/天 $\ge \$100.00$/天，高于关门阈值差值 +$925,356,401.78/天）。
  - 诚实定性：本指标为忽略负腿与成本的粗筛上界，普通转账、充提现及单向买入大幅拉高了数值，**绝非实际实现的套利利润**；不能上界判关，需精密会计。
