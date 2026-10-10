# G-025: 未触达协议任务与清算/赎回机制有限普查评估报告 (返修版)

> 一级裁决附注（21:46Z）：G-025 系列部分接受并收口，处理状态 = 证据待齐；Maker 实际 keeper 和 take 利润、Silo / Synthetix / Euler 事件 = NOT_TESTED / UNKNOWN。今晚不再投入，旧表三档标签仅保留历史记录，不代表当前定档。

> 一级裁决附注（2026-10-10T21:25Z）：Aave 事件数 = UNKNOWN（执行器用了伪造的 topic `0xe413a321e86e6605…6a66`，正确值是 `0xe413a321e8681d83…5286`，错误过滤证据保留）；Silo / Synthetix / Euler = NOT_TESTED；部署版本和资金门槛未证 = UNKNOWN。

- **时间窗口与区块原件证据**: ETH 采样区间区块 #26159592..#26164592 (5,000块，依 block.timestamp 原件为 1791605903..1791666107，跨度 16.72h)；Arbitrum 区块 #511410201..#513624752 (2,214,551块，依 timestamp 原件为 1791060409..1791666111，跨度 7.01d)。原件仅证明给定地址与 topic 区间返回空，不作全链全协议 0 清算绝对断言。
- **外部数据存证与SHA256**: 目录 `gen/g025/repair-high-result` (补充 21 笔只读 RPC 原件至 33 笔总清单 `manifest.json`，保留原 12 笔 raw)。生产 parser 与汇总固化至 `tools/onchain_research/gen_g025*.py`。
- **旧覆盖与边界区分**: G002/G004/G005/G012 覆盖 Base Morpho/DEX/不健康仓位；G013 覆盖条件纯利息倒计时 (非所有链清算)。本任务对 8 类候选独立取样，未排除协议范围，不把扫描失败或未测当路线证伪。

### 1. 协议覆盖与链上事件实测矩阵
| 协议候选与机制类别 | 链与可验证部署合约 | 事件类型与Topic | 窗口覆盖状态与事件数 | 独立Tx/签名者(from)及Top1份额 | 角色与准入门槛 (一手合约/文档) | G015三档裁决与重评证伪条件 |
|---|---|---|---|---|---|---|
| **Liquity v2 (Redemption)** | ETH `0x7bcb...cf5a` (WETH TroveMgr) | Redemption (`0x84ec...4334`) | PARTIAL (5k块/16.72h): **41件** | 19 Tx / 7 from (Top1: `0xa07c...ab9e` 11/19 = 57.89%) | UNKNOWN（部署版本与资金门槛未证，待G025b核验） | **LOW_COST_STANDBY** (净利/专线成本UNKNOWN)；BOLD折价持续<赎回费+滑点+Gas则证伪 |
| **Liquity v2 (Liquidation)** | ETH `0x7bcb...cf5a` (WETH TroveMgr) | Liquidation (`0x7243...824e`) | PARTIAL (5k块/16.72h): **0件** | 0 Tx / 0 from | UNKNOWN（部署版本与资金门槛未证，待G025b核验） | **LOW_COST_STANDBY** (待全窗口归档)；持续0坏账或Gas补偿低于执行成本则证伪 |
| **Sky/Maker (Clip)** | ETH `0xc679...f270` (CLIP_ETH_A) | Kick (`0x7c5b...64b8`), Take (`0x05e3...86b1`) | PARTIAL (5k块/16.72h): **0件** | 0 Tx / 0 from | UNKNOWN（部署版本与资金门槛未证，待G025b核验） | **LOW_COST_STANDBY** (待补全金库)；若Kick奖励低于Gas且Take被垄断则证伪 |
| **Aave v3 (非Base)** | Arbitrum `0x794a...14aD` (Pool) | LiquidationCall (`0xe413...6a66`) | PARTIAL (7.01d错误topic查询；清算事件数 **UNKNOWN**) | UNKNOWN | UNKNOWN（部署版本与资金门槛未证，待G025b核验） | **LOW_COST_STANDBY**（待G025b正确topic核实） |
| **Fluid (Vault/Lending)** | ETH `0x0C8C...6cB3` (Vault_ETH_USDC) | LogLiquidate (`0x80fd...cb66`) | PARTIAL (5k块/16.72h，单一金库): **0件** | 0 Tx / 0 from | UNKNOWN（部署版本与资金门槛未证，待G025b核验） | **LOW_COST_STANDBY** (待多金库扫描)；若全内生套利无外部清算机会则证伪 |
| **Euler v2** | ETH `0x29a5...CC8e` (Factory), EVC | Liquidate (`0x8246...3962`) | **NOT_TESTED** | UNKNOWN | UNKNOWN（部署版本与资金门槛未证，待G025b核验） | **LOW_COST_STANDBY** (待建金库注册表)；分散子池无外部清算激励则证伪 |
| **Silo v2** | Sonic `0xa420...7170` (Factory) | AccruedInterest / Repay / Liquidate | **NOT_TESTED** (无429证据不虚构阻碍) | UNKNOWN | UNKNOWN（部署版本与资金门槛未证，待G025b核验） | **LOW_COST_STANDBY** (待公开免费RPC可用后首测) |
| **Synthetix v3 (Perp)** | Base `0x0A2A...C9Ce` (PerpsMarketProxy)| PositionLiquidated (`0xd583...1bb2`) | **NOT_TESTED** (无429证据不虚构阻碍) | UNKNOWN | UNKNOWN（部署版本与资金门槛未证，待G025b核验） | **LOW_COST_STANDBY** (待公共节点配额恢复后实测Keeper奖励与Gas盈亏) |

### 2. 真实双样本离线精确重算 (单位纠正与证据核验)
- **样本 1**: Tx `0xc31ec6a07fe9ef0e3345fb22aa7c2f31f991c58a3ffa1a9b0dc5b9bc8866b2aa` (区块 #26161792)。
  - 签名者(from): `0xa07c794f0e3bae0c423a0a270ed496217deaab9e`；交互合约(to): `0x892ac00216f9658fdf656b8607f4d785b660e68e` (CollateralRegistry)。
  - 赎回事件: Log 1097 销毁 530.8796 BOLD，发还抵押品净额 0.211778 WETH，扣除协议赎回费 0.001197 WETH (预言机价 $2492.68 计 $527.89)。守恒验证：`collSent + collFee = 0.212975 ETH`，collSent 即发给用户净额，不重复扣费。
  - 成本纠错: Gas 1,804,274，effectiveGasPrice 64,058,183 wei = **0.064058 Gwei** (前误写64.06Gwei扩大1000x)；Gas费 = **0.00011558 ETH** (前误写0.1156ETH扩大1000x)。因缺链上可核native USD价，折合USD标 **UNKNOWN**；净利标 **UNKNOWN**。
- **样本 2**: Tx `0x549feba670d8e9303de97855c08cc69d3b81394291407ada1c698aab2667fe59` (区块 **#26162638**，纠正原报告误写 #26161821)。
  - 签名者(from): `0xa12ffba99c50b3dff6d096852950d6c23f09e437`；交互合约(to): `0xb82aac6aecc9a8edf12345a3b1ec874575da97d4`。
  - 赎回事件: Log 551 销毁 1108.0885 BOLD 换 0.440648 WETH，费 0.003331 WETH (WETH价 $2495.81)；Log 557 销毁 2372.4485 BOLD 换 0.757051 wstETH，费 0.005723 wstETH (wstETH价 $3110.29)。
  - 成本纠错: Gas 1,026,114，effectiveGasPrice 73,863,624 wei = **0.073864 Gwei**；Gas费 = **0.00007579 ETH** (前误写0.0758ETH扩大1000x)。wstETH预言机价不可直接乘native ETHgas，Gas USD标 **UNKNOWN**；缺对冲成本净利标 **UNKNOWN**。

### 3. G015 经济学裁决与待命决策
- **整体裁决**: 全部候选协议评定为 **LOW_COST_STANDBY (低成本待命)**；无主观证据不写 ABANDON；因可达净利未闭合且专线设施成本标 **UNKNOWN**，无可直接上线 ADVANCE 项。
- **待命与证伪机制**:
  1. 免费数据维持只读监控，待公共RPC冷却/金库索引建全后补全 7 天全量事件；
  2. 对 Liquity v2 赎回机会，建立 BOLD 二级市场市价与面值价差跟踪，价差扣除赎回手续费与 Gas 费若为负则证伪该套利路径；
  3. 执行所需专线节点及抢跑设施成本当前维持 **UNKNOWN**，不能将免费采集断言为免费执行。
