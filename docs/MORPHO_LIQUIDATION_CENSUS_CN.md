# Morpho Blue 清算机会普查与资金容量数据证明（R14 第 2 轮修正版）

- 生成时间（UTC）：`2026-09-24T10:11:23.934820+00:00`
- 链 ID：`4663`（Robinhood Mainnet）
- Morpho Blue 合约：`0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010`
- 运行模式：`online`

## 1. 签名与 Topic 逐字节比对校验

所有 Morpho 事件签名及 ERC20/Morpho 函数选择器由 `keccak256` 动态计算，并与 `config/topics.toml` 及 `reports/audit8/MORPHO_SCAN_SUMMARY.json` 逐字节比对，比对一致：

| 事件名称 | 规范签名 | Keccak-256 Topic0 | 校验状态 |
| :--- | :--- | :--- | :--- |
| CreateMarket | `CreateMarket(bytes32,(address,address,address,address,uint256))` | `0xac4b2400f169220b0c0afdde7a0b32e775ba727ea1cb30b35f935cdaab8683ac` | PASS |
| Supply | `Supply(bytes32,address,address,uint256,uint256)` | `0xedf8870433c83823eb071d3df1caa8d008f12f6440918c20d75a3602cda30fe0` | PASS |
| Withdraw | `Withdraw(bytes32,address,address,address,uint256,uint256)` | `0xa56fc0ad5702ec05ce63666221f796fb62437c32db1aa1aa075fc6484cf58fbf` | PASS |
| Borrow | `Borrow(bytes32,address,address,address,uint256,uint256)` | `0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43` | PASS |
| Repay | `Repay(bytes32,address,address,uint256,uint256)` | `0x52acb05cebbd3cd39715469f22afbf5a17496295ef3bc9bb5944056c63ccaa09` | PASS |
| SupplyCollateral | `SupplyCollateral(bytes32,address,address,uint256)` | `0xa3b9472a1399e17e123f3c2e6586c23e504184d504de59cdaa2b375e880c6184` | PASS |
| WithdrawCollateral | `WithdrawCollateral(bytes32,address,address,address,uint256)` | `0xe80ebd7cc9223d7382aab2e0d1d6155c65651f83d53c8b9b06901d167e321142` | PASS |
| Liquidate | `Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)` | `0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41` | PASS |
| AccrueInterest | `AccrueInterest(bytes32,uint256,uint256,uint256)` | `0x9d9bd501d0657d7dfe415f779a620a62b78bc508ddc0891fbbd8b7ac0f8fce87` | PASS |
| FlashLoan | `FlashLoan(address,address,uint256)` | `0xc76f1b4fe4396ac07a9fa55a415d4ca430e72651d37d3401f3bed7cb13fc4f12` | PASS |

## 2. 离线原始日志扫描结果（Part A）

- 扫描原始日志段数：832
- 扫描原始记录行数：14295
- 发现 Morpho Blue 日志总数：9492
- 识别唯一市场数：18
- 识别唯一借款人地址数：157

> [!IMPORTANT]
> **借款人账本不完整性声明**：
> 只从前向采集起点开始的账本是不完整的（起点之前的存量仓位缺失），所以离线账本只用来「发现借款人地址」，仓位数值以 B 部分链上读数为准。

### 事件分布明细

| 事件类型 | 捕获次数 |
| :--- | :--- |
| CreateMarket | 0 |
| Supply | 2044 |
| Withdraw | 371 |
| Borrow | 111 |
| Repay | 101 |
| SupplyCollateral | 201 |
| WithdrawCollateral | 81 |
| Liquidate | 7 |
| AccrueInterest | 8 |
| FlashLoan | 6568 |

## 3. 市场参数表与相关资产高 LLTV 分类（idToMarketParams & ERC20 元数据）

- **判定规则说明**：判定规则：当市场 lltv >= 0.86 (86% WAD) 且借贷币 (loanToken) 与抵押币 (collateralToken) 的 symbol 同属稳定币族 (STABLECOIN_FAMILY: 含 USDG/USDC/USDT/DAI/USDe/USDS/FRAX 等或包含 USD/DAI 子串) 或同属 ETH 衍生族 (ETH_DERIVATIVE_FAMILY: 含 ETH/WETH/wstETH/stETH/cbETH/rETH/weETH/ezETH 等或包含 ETH 子串) 时，标记为 CORRELATED_HIGH_LLTV。此类市场系同族相关资产循环加杠杆场景，HF ≈ 1.02 属于正常持仓稳态，只有预言机价格偏离时才可能被清算。
- **相关资产高 LLTV 市场数 (`CORRELATED_HIGH_LLTV`)**：4
- **标准市场数 (`STANDARD`)**：14

> [!WARNING]
> **相关资产高 LLTV 市场 (`CORRELATED_HIGH_LLTV`) 特别说明**：
> 当市场 `lltv >= 0.86`（例如 `lltv = 0.915` 对应 `LIF = 1.026167`）且借贷双币同属稳定币族或同属 ETH 衍生族时，借款人普遍采用循环借贷加杠杆，健康因子 `HF ≈ 1.02` 是正常稳态持仓而非「即将清算」；**只有预言机价格偏离时才可能被清算**。

| 市场 ID | 借款币 (Decimals) | 抵押币 (Decimals) | LLTV | LIF | 市场分类 | 已定价债务 (USDG) | 未定价仓位数 | 备注 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0x919a9b6b94da…` | `USDG` (6) | `syrupUSDG` (6) | 91.50% | 1.026167 | `CORRELATED_HIGH_LLTV` | 0.00 | 4 | 只有预言机价格偏离时才可能被清算 |
| `0x0309c02dabf0…` | `USDG` (6) | `spUSDG` (6) | 91.50% | 1.026167 | `CORRELATED_HIGH_LLTV` | 0.00 | 0 | 只有预言机价格偏离时才可能被清算 |
| `0x127353ba63e0…` | `USDG` (6) | `WETH` (18) | 86.00% | 1.043841 | `STANDARD` | 0.00 | 0 | 标准市场 |
| `0xc845da65a020…` | `USDG` (6) | `USDe` (18) | 91.50% | 1.026167 | `CORRELATED_HIGH_LLTV` | 36865274.74 | 0 | 只有预言机价格偏离时才可能被清算 |
| `0x1efd13a2d1dc…` | `USDG` (6) | `mGLO` (18) | 91.50% | 1.026167 | `STANDARD` | 0.00 | 0 | 标准市场 |
| `0xaa586d26a6fe…` | `USDG` (6) | `wsNET` (18) | 62.50% | 1.126761 | `STANDARD` | 0.00 | 100 | 标准市场 |
| `0xdeb4782d012d…` | `USDG` (6) | `AAPL` (18) | 62.50% | 1.126761 | `STANDARD` | 0.00 | 0 | 标准市场 |
| `0x9b4b47cdf7e2…` | `USDG` (6) | `SPCX` (18) | 62.50% | 1.126761 | `STANDARD` | 18.00 | 0 | 标准市场 |
| `0x8b16891f032a…` | `USDG` (6) | `NVDA` (18) | 62.50% | 1.126761 | `STANDARD` | 0.00 | 0 | 标准市场 |
| `0x9eb061674020…` | `USDG` (6) | `STEERUV417` (18) | 38.50% | 1.150000 | `STANDARD` | 0.00 | 5 | 标准市场 |
| `0xedc213c29e11…` | `USDG` (6) | `BIGTECH` (18) | 38.50% | 1.150000 | `STANDARD` | 0.00 | 3 | 标准市场 |
| `0xaba3ac501ce4…` | `USDG` (6) | `PONS` (18) | 38.50% | 1.150000 | `STANDARD` | 2191.85 | 0 | 标准市场 |
| `0x7fa81b10e5d2…` | `USDG` (6) | `GOOGL` (18) | 62.50% | 1.126761 | `STANDARD` | 0.00 | 0 | 标准市场 |
| `0x0b6969a5312a…` | `USDG` (6) | `PONS` (18) | 38.50% | 1.150000 | `STANDARD` | 659.52 | 0 | 标准市场 |
| `0x2e1859aa8f14…` | `USDG` (6) | `MSFT` (18) | 62.50% | 1.126761 | `STANDARD` | 0.00 | 0 | 标准市场 |
| `0x7c820d6a0950…` | `USDG` (6) | `WETH` (18) | 77.00% | 1.074114 | `STANDARD` | 8941.11 | 0 | 标准市场 |
| `0xd255e25cbab1…` | `USDG` (6) | `pSPY-DEC27` (18) | 62.50% | 1.126761 | `STANDARD` | 0.00 | 1 | 标准市场 |
| `0x010141ba8b3c…` | `USDG` (6) | `scV4-ETH-USDG-FR` (18) | 86.00% | 1.043841 | `CORRELATED_HIGH_LLTV` | 0.00 | 2 | 只有预言机价格偏离时才可能被清算 |

## 4. 历史清算与毛利折算（Part A.4 & Part B.5）

- 历史清算事件总笔数：7
- 已定价笔数：0
- 未定价笔数：7
- 清算人总毛利：None USDG（UNPRICED 不进入合计）
- 裁决判定：历史清算频次为 7 笔：其中已定价 0 笔，毛利合计 无法折算（原因是缺失市场代币精度或DEX池价格数据，全部标记为UNPRICED）；未定价 7 笔排除出总计（UNPRICED 不进入合计）。

| 区块号 | 市场 ID | 偿还数量 (Tokens) | 罚没抵押 (Tokens) | 借款币价 (USD) | 抵押币价 (USD) | 毛利 (USDG) | 价格来源 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 70917602 | `0xaa586d26a6…` | 30.977007 | 0.01715822 | 1.0 | None | UNPRICED | `UNPRICED (collateral: UNPRICED:no_pool_in_registry(0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea); loan: canonical_stablecoin:USDG(0x5fc5360d0400a0fd4f2af552add042d716f1d168))` |
| 70979973 | `0xaa586d26a6…` | 2119.357053 | 1.22944438 | 1.0 | None | UNPRICED | `UNPRICED (collateral: UNPRICED:no_pool_in_registry(0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea); loan: canonical_stablecoin:USDG(0x5fc5360d0400a0fd4f2af552add042d716f1d168))` |
| 70994249 | `0xaa586d26a6…` | 55.665883 | 0.03231466 | 1.0 | None | UNPRICED | `UNPRICED (collateral: UNPRICED:no_pool_in_registry(0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea); loan: canonical_stablecoin:USDG(0x5fc5360d0400a0fd4f2af552add042d716f1d168))` |
| 70995597 | `0xaa586d26a6…` | 138.934924 | 0.08082159 | 1.0 | None | UNPRICED | `UNPRICED (collateral: UNPRICED:no_pool_in_registry(0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea); loan: canonical_stablecoin:USDG(0x5fc5360d0400a0fd4f2af552add042d716f1d168))` |
| 71000188 | `0xaa586d26a6…` | 551.021611 | 0.32826748 | 1.0 | None | UNPRICED | `UNPRICED (collateral: UNPRICED:no_pool_in_registry(0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea); loan: canonical_stablecoin:USDG(0x5fc5360d0400a0fd4f2af552add042d716f1d168))` |
| 71016277 | `0xaa586d26a6…` | 36.639204 | 0.02205904 | 1.0 | None | UNPRICED | `UNPRICED (collateral: UNPRICED:no_pool_in_registry(0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea); loan: canonical_stablecoin:USDG(0x5fc5360d0400a0fd4f2af552add042d716f1d168))` |
| 71016277 | `0xaa586d26a6…` | 23064.379979 | 13.88616751 | 1.0 | None | UNPRICED | `UNPRICED (collateral: UNPRICED:no_pool_in_registry(0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea); loan: canonical_stablecoin:USDG(0x5fc5360d0400a0fd4f2af552add042d716f1d168))` |

## 5. 在线资金容量与健康因子分档（Part B）

- 运行状态：`EVALUATED`
- Multicall3 支持：`False`
- RPC 调用消耗：`250` / 上限 `400`
- 调用分类统计：`{"idToMarketParams": 18, "erc20_decimals": 15, "erc20_symbol": 15, "market_totals": 18, "oracle_price": 18, "position": 157, "dex_pool_latest_price": 9, "historical_liquidation_dex_price": 0}`
- 评估仓位数：`157`

> [!NOTE]
> **Morpho Blue 清算激励因子（LIF）与美元折算规范**：
> - 源码出处：`src/Morpho.sol` lines 384-387 与 `src/libraries/ConstantsLib.sol`
> - 数学公式：`LIF = min(1.15, 1 / (0.3 * lltv + 0.7))`
> - 美元折算规范：先按各代币 `decimals()` 转为代币单位（`debt_tokens`、`collateral_tokens`），再经 `data/pool_registry.json` DEX 池（`slot0()`/`getReserves()`）或 `config/contracts.toml` 标准稳定币折算为 USD。取不到价格时 USD 字段为 `null` 并标 `UNPRICED`，绝不按 `1e6` 或 `1:1` 猜测。分档汇总只累加已定价 USD，未定价仓位单独计数。

### 资金容量分档表（仅累加已定价 USD，未定价单独计数）

| HF 档位 | 总仓位数 | 已定价仓位数 | 未定价仓位数 | 相关高LLTV仓位数 | 标准市场仓位数 | 已定价债务总额 (USDG) | 已定价抵押总额 (USDG) | 理论奖励上界 (USDG) | 判据状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| <1.0 | 1 | 0 | 1 | 1 | 0 | 0.00 | 0.00 | 0.00 | 仓位数=1（已定价=0，未定价=1笔无法折算USD；CORRELATED_HIGH_LLTV=1笔，STANDARD=0笔） |
| 1.0–1.02 | 4 | 2 | 2 | 4 | 0 | 33120846.83 | 36886878.86 | 866681.98 | 仓位数=4（已定价=2笔，债务=33120846.83 USDG，理论奖励上界=866681.98 USDG；未定价=2笔；CORRELATED_HIGH_LLTV=4笔，STANDARD=0笔） |
| 1.02–1.05 | 1 | 1 | 0 | 1 | 0 | 1914252.22 | 2153629.61 | 50090.75 | 仓位数=1（已定价=1笔，债务=1914252.22 USDG，理论奖励上界=50090.75 USDG；未定价=0笔；CORRELATED_HIGH_LLTV=1笔，STANDARD=0笔） |
| 1.05–1.10 | 3 | 1 | 2 | 1 | 2 | 0.01 | 0.02 | 0.00 | 仓位数=3（已定价=1笔，债务=0.01 USDG，理论奖励上界=0.00 USDG；未定价=2笔；CORRELATED_HIGH_LLTV=1笔，STANDARD=2笔） |
| >1.10 | 93 | 11 | 82 | 5 | 88 | 1841986.16 | 2369680.80 | 48983.34 | 仓位数=93（已定价=11笔，债务=1841986.16 USDG，理论奖励上界=48983.34 USDG；未定价=82笔；CORRELATED_HIGH_LLTV=5笔，STANDARD=88笔） |
| degenerate_zero_debt | 55 | 27 | 28 | 10 | 45 | 0.00 | 63810.37 | 0.00 | DEGENERATE (分母为0，无债务仓位，排除出总判) |

## 6. 总裁决与反造假审核说明

- **结论**：在线普查完成（消耗 250/400 次调用）：共解析 18 个市场、评估 157 个仓位。HF < 1.0 可立即清算档共 1 笔（已定价 0 笔，债务 0.00 USDG；未定价 1 笔）。HF 1.0–1.02 档共 4 笔（其中 4 笔属于 CORRELATED_HIGH_LLTV 相关资产高LLTV市场，只有预言机价格偏离时才可能被清算；0 笔属于标准市场；已定价债务 33120846.83 USDG，未定价 2 笔）。历史清算共 7 笔（已定价 0 笔，毛利合计 无法折算(UNPRICED)；未定价 7 笔）。
- **反造假三条落实**：
  1. 结论句由判定变量动态拼装，能随数据翻转；当无清算机会或全部属于高LLTV相关资产稳态时如实报告结论为负，不粉饰。
  2. 零形容词替代计算，任何指标均展示绝对计数值、差值与价格来源；无法折算时显式标 `UNPRICED` 并写明原因。
  3. 样本量为 0 或分母为 0 的档位显式标为 `DEGENERATE`，排除出总裁决统计。
