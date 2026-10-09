# N009 SEI 独立一手纠正循环候选上界交付报告

- **工作区分支与提交**：`nevm/n009-sei`，Commit `fbbb90e0`，Working tree clean
- **外部数据产物**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/n009_cycle_upper_20261009T201141Z`
  - 包含 `summary.json`, `psuledger.json`, `pertx.json`, `prices.json`
- **核验与重现命令**：
  ```bash
  python3 tools/onchain_research/nevm_sei_cycle_upper_n009.py --verify-samples
  ```
- **价格与 Dust**：wSEI = $0.065985 USD，USDC = $0.999667 USD (SHA: `fbf5d122...`)；预声明 Dust: 0 wei，敏感性差值为 0.0000。
- **核算金额与统计**：
  - 样本帧：47,476 / 47,476 区块（100% 覆盖，时长 21,599s，标度 4.000185），总候选 449 笔（成功 449，缺失 0）。
  - N009 循环候选交易：27 笔（全量审查）/ 48 笔（经证实闭环子集）；未定价资产：0 笔。
  - 实测资产 A 正利：Signer 视角 $0.1555 USD（日化 **$0.6220 USD/天**）；闭环子集 Signer **$0.4031 USD/天**，Combined **$0.8396 USD/天**。
- **N009 闸门与 N010 战略裁决**：
  - G1 阈值对比：日化上界 $0.6220/天 < $100/天（差值 -99.3780 USD/天），状态为 **`UPPER_BOUND_CLOSE`**。
  - 真实样本复核：已核验 3 笔真实循环样本（含 EOA 获利与合约留存），并排除普通单向 DEX 聚合兑换反例。
  - 虚增溯源事实：旧 N-008 宽候选池 2110.54 USD/天 因将单向兑换与合约原生解包计入而严重虚增，已被 N-009 彻底废止。
  - N010 战略分类：月度基础设施成本 $0/月（官方公共免费端点），峰值期权保留；战略分类为 **`低成本待命`**。
- **Primary UNTRACKED 交付物**：`ops/t2/nevm/N009/SEI-row.json`（已原子写入）。
