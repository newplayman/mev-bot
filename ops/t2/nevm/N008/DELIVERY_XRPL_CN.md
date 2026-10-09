# N008 XRPL 独立一手粗筛上界交付报告

- **工作区分支**：`nevm/n008-xrpl`
- **提交 SHA**：`ef5fa5d659a5a4da8a9039546f2266a05ae66563`
- **Git 状态**：`On branch nevm/n008-xrpl, working tree clean`
- **外部数据产物**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xrpl/n008_upper_20261009T195652Z`
  - 包含 `summary.json`, `psuledger.json`, `intdeltas.jsonl` (33MB), `prices/`
- **核验与重现命令**：
  ```bash
  python3 tools/onchain_research/nevm_xrpl_upper_n008.py --verify-samples
  ```
- **价格体系**：币安 1h K 线 23 根窗口内 K 线（剔除跨界第 24 根），VWAP = $1.37842478 USD/XRP (SHA: `a508d06d...`)；5 种验证稳定币各取 $1.00 USD。
- **核算金额与统计**：
  - 样本帧：1,200 / 22,358 账本（$\pi = 0.05367206$, $w = 18.63166667$），总交易 125,863 笔（成功 78,990 笔，失败 46,873 笔）。
  - 未支持字段：3 笔交易触碰签名者 MPToken 节点（显式列示，不隐瞒）。
  - 主口径（XRP + 验证稳定币）：样本观察值 **$448,590.68 USD**，折算日均 **$8,357,991.95 USD/天**，未定价交易 4,125 笔。
  - 基线口径（仅 XRP 原生币）：样本观察值 **$257,284.94 USD**，折算日均 **$4,793,647.31 USD/天**，未定价交易 4,737 笔。
- **N008 裁决判定**：
  - 判定状态：**`PRECISION_REQUIRED`**（expanded_day $8,357,991.95/天 $\ge \$100$/天，高于关门阈值 +$8,357,891.95/天）。
  - 诚实定性：本指标为忽略负腿与成本的粗筛上界，普通单向买入及路径兑换大幅拉高了数值，**绝非实际实现的套利利润**；不能上界判关，需精密会计。
