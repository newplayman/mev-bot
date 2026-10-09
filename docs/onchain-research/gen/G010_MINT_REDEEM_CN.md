# G-010 公链即时铸造/赎回 (PSM / ERC-4626 / LST) 链上执行报价与 DEX 偏差实测报告

## 1. 调研范围与 RPC 规范
- **链与端点**：Ethereum Mainnet (chainId 1, `https://eth.drpc.org`)；严格共享 `pacing.db` 且 <= 2.0 rps，只读无私钥；Multicall3 同块原子采样。
- **作用域边界**：现有数据集为 8 个历史区块跨 7.03 天（~24h / 7200 块等距采样），支持被测流动性池的区间截尾统计；未测量的其他链/协议严格属于未枚举 (UNKNOWN)。

## 2. 官方机制、费率与真实执行深度核验 (Primary Verification)
- **Maker PSM-USDC-A**：GemJoin 底层 USDC 储备实测为 99,328,577 raw = 99.328577 USDC（非零），保守赎回容量上限为 99.328577 USDC（小额可执行，大额受限于储备耗尽）；Vat 内部 PSM Dai 为 0，Vat 债务上限 line=0 且当前 Art=0，依据 Vat.frob 语义强制 dart>0 时因 Art*rate>line 必触发 revert，证明新铸造容量严格为 0。
- **Maker sDAI (ERC-4626)**：官方 previewRedeem 为 1.181525 DAI/sDAI，与 convertToAssets 存在微量向下取整舍入差；因当前测试无独立 DEX 价格序列，明确从 DEX 偏离度比较中排除。
- **Lido wstETH / stETH**：wstETH 单步 unwrap 净得 ~1.2459 stETH，但换回 ETH 必须通过二级市场承兑；stETH 单向铸造为 1.0 ETH->1 stETH，但官方赎回强制经由 WithdrawalQueue (1~5天锁仓，非原子)。

## 3. 目标规模执行深度与 7 天区间截尾偏离分布
- **执行深度梯级**：Uniswap V3 slot0 与当前 tick 流动性仅为局部边际指标，超出单 tick 的深度标记为 UNKNOWN；QuoterV1 实测 10,000 DAI 可兑 9998.37 USDC (有效汇率 0.999837)，10 wstETH 可兑 12.4562 WETH (有效汇率 1.245620)；Curve stETH 实测 1/10/100 币分别输出 0.999761/9.997609/99.975564 ETH，清晰反映滑点衰减。
- **7 天偏离分布 (bps, 8 块等距区间截尾，严禁插值)**：
  1. *DAI/USDC (Uniswap 0.01% vs PSM $1.00 Par)*：min = -0.9193, max = +0.6523, mean = -0.0725 bps。
  2. *wstETH/WETH (Uniswap 0.01% vs wstETH 官方汇率)*：min = -4.1059, max = -0.9487, mean = -2.5279 bps。
  3. *stETH/ETH (Curve vs Lido 1.0 铸造汇率)*：min = -4.9723, max = -2.1201, mean = -3.3645 bps。

## 4. 原子可行性与净收益最终决策 (Decision Gate)
- **决策结论**：所测资产中**不存在任何经证明的原子净正套利 edge**。PSM 赎回深度仅残余 ~$99.33 无法承载常规套利规模，wstETH 闭环需承受 DEX 交易费与滑点导致净收益倒挂，stETH 折价无法原子兑现。严禁将模型理论价差提升为已实现 PnL。

## 5. 校验哈希与归档路径
- 历史样本：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g010/samples_7d.json` (SHA256: `804364eab55d2835d5af3a0a7a89568c934bfbd5b8b77d353dd0227f106d1b77`)
- 修复样本：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g010/repair1/sample_latest.json` (SHA256: `e7db20cd3c79d99504f24f867a3abd527f648f07bc7bfad666348435acec1d6d`)
- 源码脚本：`tools/onchain_research/gen_g010_mint_redeem.py` (SHA256: `57cfae31efde8f33c2fdac432c211e5e22b91a9bc1d0479572b35488e3b90cf9`)
