# G-010 公链即时铸造/赎回 (PSM / ERC-4626 / LST) 链上执行报价与 DEX 偏差实测报告

## 1. 调研范围与 RPC 规范
- **链与端点**：Ethereum Mainnet (chainId 1, `https://eth.drpc.org`)；Robinhood Chain (4663) 经查无原生即时 PSM/4626。
- **速率与退避**：严格遵守 <= 2.0 rps 硬上限，跨进程共享 SQLite Pacer (`pacing.db`)，遇 429 自动指数退避；只读无私钥。
- **同块测量**：依托 Multicall3 (`0xca11bde05977b3631167028862be2a173976ca11`) 实现官方可执行 preview 与 DEX 汇率同块（same-block）原子观测。

## 2. 官方机制、费率与真实执行深度核验 (Primary Verification)
- **Maker PSM-USDC-A (`0x89B78CfA322F6C5dE0aBcEecab66Aee45393cC5A`)**：名义 `tin=0`, `tout=0`，但链上实测连续 7 天 `Vat.ilks('PSM-USDC-A').line = 0`（治理债务上限关闭，禁止铸造），gemJoin 储备仅剩 99.32 USDC（赎回深度枯竭）。模型 $1/理论平价不可执行，链上真实可执行深度为 0，调用必 revert。
- **Maker sDAI ERC-4626 (`0x83F20F44975D03b1b09e64809B757c47f942BEeA`)**：官方净赎回由 `previewRedeem` 给出（实测 1.181525 DAI/sDAI），广告 $1 及未计滑点的 convertToAssets 不能作为净收益；无提现税与锁仓。
- **Lido wstETH (`0x7f39C581F595B53c5cb19bD0b3f8dA6c935E2Ca0`)**：官方单步即时原子 `unwrap(wstETH)` 净得 1.245938 stETH (`stEthPerToken`)；闭环换回 ETH 必须通过二级市场或提现队列。
- **Lido stETH (`0xae7ab96520DE3A18E5e111B5EaAb095312D7fE84`)**：单向即时铸造恒为 1.0 ETH -> 1 stETH；但官方赎回强制经由 `WithdrawalQueue` (`0x889edc2e...`)，提现周期 1~5 天，非原子且存在脱锚风险。

## 3. 最新 7 天连续采样偏离分布 (7-Day Distribution & Interval-Censored Persistence)
- **采样区间**：Ethereum 块 26155324 至 26104924（7.03 天，8 个等距点，步长 ~7200 块 / 24 小时）。
- **观测持久性**：严格按 ~24h (7200 块) 区间截尾（interval-censored）记录，严禁线性插值中间持续时长。
- **偏离度分布 (bps)**：
  1. *DAI/USDC (Uniswap 0.01% vs PSM $1.00 Par)*：min = -0.9193, max = +0.6523, mean = -0.0725 bps。
  2. *wstETH/WETH (Uniswap 0.01% vs wstETH 官方汇率)*：min = -4.1059, max = -0.9487, mean = -2.5279 bps。
  3. *stETH/ETH (Curve vs Lido 1.0 官方铸造价)*：min = -4.9723, max = -2.1201, mean = -3.3645 bps。

## 4. 原子可行性与净收益最终决策 (Decision Gate)
- **模型机会 vs 真实 PnL**：理论上 DEX 买入折价资产 -> 官方平价赎回看似存在微弱正偏离，但真实链上：
  1. PSM-USDC：line=0 且储备枯竭，可执行深度为 0，理论套利直接 revert；
  2. wstETH：wrap/unwrap 单步原子，但从 DEX 买入 wstETH 并将 stETH 换回 ETH 需承担 DEX 手续费（5~10 bps）与滑点，净收益倒挂；
  3. stETH：DEX 折价（~3.36 bps）无法通过官方原子赎回锁定，属于跨期锁仓暴露，非 MEV 原子套利。
- **决策结论**：所测公开公链即时铸造/赎回通道中，**不存在任何净正收益且原子闭环的套利机会**。未经验证权限/非原子队列标记为不可执行。

## 5. 校验哈希与归档路径
- 原始采样数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g010/samples_7d.json` (SHA256: `804364eab55d2835d5af3a0a7a89568c934bfbd5b8b77d353dd0227f106d1b77`)
- 采集与校验源码：`tools/onchain_research/gen_g010_mint_redeem.py` (SHA256: `c51d94da8d44a71afcc6b823b799cf1138c9af3feacea431160f671d7ac44709`)
