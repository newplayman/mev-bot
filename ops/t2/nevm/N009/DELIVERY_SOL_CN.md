# N009 SOL 独立一手纠正循环候选上界交付报告

- **工作区分支与提交**：`nevm/n009-sol`，Commit `5b7b7c81`，Working tree clean
- **外部数据产物**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/n009_cycle_upper_20261009T201545Z`
  - 包含 `summary.json`, `psu.json`, `pertx.json`
- **核验与重现命令**：
  ```bash
  python3 tools/onchain_research/nevm_sol_cycle_upper_n009.py --verify-samples
  ```
- **价格与 Dust**：SOL VWAP = $109.3950 USD，USDC = $1.0000 USD；预声明 Dust: 1000 lamports / 0 代币，Exact Zero 敏感性差异为 0.0000%。
- **核算金额与统计**：
  - 样本帧：600 / 327,330 Slots（100% 覆盖，时长 24.0h，标度因子 545.55），总交易 710,063 笔（成功 611,804，失败 98,259，缺失 0）。
  - N009 循环候选交易：1,713 笔（1,434 SOL 循环 + 279 SPL 代币循环；排除普通单向兑换 3,359 笔）；未定价资产：32 笔。
  - 实测资产 A 正利：Signer 手续费加回上界 $123.2021 USD（日化 **$67,212.92 USD/天**）；扣减费与小费净额 **$64,612.71 USD/天**。
- **N009 闸门与 N010 战略裁决**：
  - G1 阈值对比：日化上界 $67,212.92/天 >= $100.00/天（高出门槛 +67,112.92 USD/天），状态为 **`PRECISION_REQUIRED`**。
  - 真实样本复核：已 100% 密码学核验 3 笔跨 DEX 闭环样本（PumpSwap/Orca/Raydium/Meteora），中间代币净变动全部严格为 0。
  - 虚增溯源事实：旧 N-008 宽候选池将单向多跳卖币计入造成严重失真，N-009 排除 3,359 笔非循环交易，仅保留闭环首尾。
  - N010 战略分类：日化净套利规模达 $6.4 万/天（146 个盈利 Signer），流动性与跨 DEX 空间充沛；战略分类为 **`推进`**。
- **Primary UNTRACKED 交付物**：`ops/t2/nevm/N009/SOL-row.json`（已原子写入）。
