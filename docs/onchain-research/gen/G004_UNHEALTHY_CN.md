# G-004：长期不健康未清算 Morpho 仓位普查与可实现性评估

- 判定：**证据不足（INSUFFICIENT_EVIDENCE）**。单快照 HF<1.0 仅证明瞬间状态，建仓账龄与历史清算断点不等于持续不健康时长；API 名义债务尚未逐市场对照链上资产单位及可回收现金，缺乏多场所可执行深度报价，不能断言全局净收益必然为负。
- 覆盖率分母：T10 快照（2026-10-09 08:34:20 UTC）捕获 14 条 API 链中 13 条的仓位（4217 Tempo 缺失 pos 快照，捕获率 13/14=92.9%）；非 API 链（Pharos）为 UNKNOWN。
- 规模与名义债务：快照捕获 HF<1.0 仓位 4,736 个，API 名义债务标价 $19.82B，抵押品名义价值 $916.8k。其中 95.96% 集中于 2 个未列入（UNLISTED）市场（Arbitrum K/USDC $14.23B、Ethereum BONDUSD/USR $4.79B）；这些账面标价不能等同于可回收现金或实际可变现收益，原因尚未逐笔核实。

## 1. 核心未清算市场清单与地址（时长证据状态：duration UNKNOWN）
1. Arbitrum K/USDC（UNLISTED, LLTV 62.5%）：Market `0xfdb8221edcae73f73485d55c30e706906114bc2ff4634870c5c57e8fb83eae6a`，Loan: USDC `0xaf88d065e77c8cC2239327C5EDb3A432268e5831`，Col: K `0x010700AB046Dd8e92b0e3587842080Df36364ed3`，Oracle: `0x2964aB84637d4c3CAF0Fd968be1c97D9990de925`。94 仓位，名义债务 $14.23B，抵押 $0；建仓距今 514.5 天，持续不健康时长 UNKNOWN。
2. Ethereum BONDUSD/USR（UNLISTED, LLTV 94.5%）：Market `0x1dca6989b0d2b0a546530b3a739e91402eee2e1536a2d3ded4f5ce589a9cd1c2`，Loan: USR `0x66a1E37c9b0eAddca17d3662D6c05F4DECf3e110`，Col: BONDUSD `0x8413D2a624A9fA8b6D3eC7b22CF7F62E55D6Bc83`，Oracle: `0x1b4A3F92e5Fffd1d35A98751c9FE4472483579bB`。2 仓位，名义债务 $4.79B，抵押 $0；建仓距今 556.2 天，持续不健康时长 UNKNOWN。
3. HyperEVM AVLT/USD₮0（LISTED, LLTV 91.5%）：Market `0x8eecdd03f1e12e03c04abefdb3f536067e071ad2c3f63e7b04c9a034889d0ba5`，Loan: USD₮0 `0xB8CE59FC3717ada4C02eaDF9682A9e934F625ebb`，Col: AVLT `0xd0Ee0CF300DFB598270cd7F4D0c6E0D8F6e13f29`，Oracle: `0xf3fAf23D8485bC0B37e15E3CF28E178330F05b0a`。249 仓位，名义债务 $9.01M，抵押仅 $14.2k；建仓距今 126.0 天，上次清算在 14.9 天前，持续不健康时长 UNKNOWN。

## 2. 证据清单与链上归因验证（Evidence Manifest）
- **数据证据路径**：全链汇总 `summary_all_chains.json`；HyperEVM 原始调用 `fix1/hyperevm_dex_raw.json`；时长存证 `duration_evidence.json`。
- **DEX 深度排查严格范围**：只读检查 Uniswap V3 工厂（`0x2dc0ec0f0db8baf250ecccf268d7dfbf59346e5e`）AVLT/USD₮0 与 AVLT/WHYPE 全部 4 档费率（100/500/3000/10000）`getPool` 均返回 `0x0`。仅证明该特定工厂无对应池，不代表 HyperEVM 全生态 DEX 深度为 0。
- **代币与预言机状态**：AVLT 合约 `paused()=false`（仅代表 Pausable 未激活，不等于可无限制转让）；预言机最新 `price()=1.094e36` 正常（仅代表当前块未 revert，不证明历史从未 revert）。
- **协议源码核验**：[官方 Morpho.sol](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol) 含抵押归零时的坏账核销分支（`badDebtShares`/`badDebtAssets`）；各链部署对应版本及零抵押仓位具体参数/舍入路径是否可执行尚未验证，不能断言所有直接清算均下溢回滚。

## 3. 敏感性清算收益评估（非一刀切否定）
- 理论激励（LLTV 91.5%）：LIF = 1.0262，理论毛利 2.62%。分批多笔交易不能直接将单池深度作为总变现额。
- 每 100 USD 偿付的假设情境敏感性（真实费率与报价 UNKNOWN）：
  - 情境 A（低成本：申赎费 0.5%，资金成本 0.2%）：单笔净利 +$1.86（毛利可实现）；
  - 情境 B（中成本：申赎费 1.5%，资金成本 0.5%）：单笔净利 +$0.53（测试用例 +$0.48 成立）；
  - 情境 C（高成本：申赎费 2.5%，资金成本 1.0%）：单笔净利 -$1.00（毛利被侵蚀）。

## 4. 已知、未知与下一步最便宜核验
- **已知项**：单快照下大量仓位抵押品严重不足；指定 UniswapV3 工厂无对应池；Morpho 具备底层坏账核销分支。
- **未知项**：各仓位历史连续 HF 变化（是否存在间歇性恢复）；HyperEVM 其他 DEX 真实挂单深度；发行方实际 OTC 申赎费率与可用性。
- **下一步最便宜核验（$0）**：在归档节点对 AVLT/USDt0 头部仓位提取 5 个历史区块采样 HF 确认是否持续处于违约区间；或对 HyperEVM 其余常见 DEX 工厂做只读 `getPool` 检索。
