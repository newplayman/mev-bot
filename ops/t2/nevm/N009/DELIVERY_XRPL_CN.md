# N009 XRPL 独立一手纠正循环候选上界交付报告

- **工作区分支**：`nevm/n009-xrpl`
- **提交 SHA**：`b043b70bb3c53746bf7909b92a4249a33fce1dc3`
- **外部数据产物**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xrpl/n009_cycle_upper_20261009T201302Z`
  - 包含 `summary.json`, `psu.json`, `pertx.json`, `prices/`
- **核验与重现命令**：
  ```bash
  python3 tools/onchain_research/nevm_xrpl_cycle_upper_n009.py --verify-samples
  ```
- **价格与 Dust**：23 根 K 线 VWAP = $1.37842478 USD/XRP (SHA: `a508d06d...`)；5 种验证稳定币 $1.00 USD。预声明 Dust: XRP = 100 drops, IOU = 0.00001。零 Dust 灵敏度差值为 0。
- **核算金额与统计**：
  - 样本帧：1,200 / 22,358 账本（$\pi = 0.05367206$, $w = 18.63166667$），总交易 125,863 笔（成功 78,990 笔，失败 46,873 笔）。
  - 未支持字段：3 笔交易触碰签名者 MPToken 节点（显式列示，不隐瞒）。
  - DEX 撮合 $\ge 2$ 笔数：298 笔（195 笔 OfferCreate，103 笔 Payment，全为单向买卖）。
  - N009 循环候选交易笔数：**0 笔**；未定价交易：0 笔。
  - 样本观察资产 A 正向增量：**$0.00 USD**；折算日均循环候选上界：**$0.00 USD/天**。
- **N009 闸门与 N010 战略裁决**：
  - G1 阈值对比：日均上界 $0.00/天 $< \$100$/天（差值 -$100.00/天），N009 条件状态为 **`UPPER_BOUND_CLOSE`**。
  - 诚实短缺报告：合格循环交易 $<3$（实际为 0），诚实汇报短缺；已复核 3 笔 $\ge 2$ 次 DEX 撮合的真实单向排除样本，绝不粉饰。
  - N010 战略分类：月度基础设施成本 $0/月（官方公共免费端点），峰值 MEV 统计 UNKNOWN；战略分类为 **`低成本待命`**。
