# T2a 候选 EVM 链清单（2026-10-09）

数据：DefiLlama DEX 聚合量（protocol breakdown 按链汇总），RPC 探测 1 rps 内、单次 eth_getLogs 覆盖最近 1000 块。
UNKNOWN = 未在引用来源中找到，未推测。AMM 类型带 `(name)` 的仅由 DEX 名称推断，未经文档核实。

## 说明与限制
- 饱和参考链（不列入候选排序）：Ethereum、BSC、Base、Arbitrum One、Polygon PoS、OP Mainnet、Avalanche C。
- 排序表仅含 DefiLlama 链列表中有 chainId 的 EVM 链，以及任务指定必查项（HyperEVM / World Chain / Plume / ApeChain）。Hyperliquid L1 在 DefiLlama 中 chainId 为空，HyperEVM 的 chainId 999 来自 chainlist，属人工对应。
- 交叉核对列（DefiLlama per-chain 端点）：252 个 EVM 链中 169 个成功取到（其余 83 个报错或缺失，见 raw/per_chain_totals.json）。Robinhood 聚合 46,295M 对 per-chain 44,380M（差约 4%），Arc 1,448M 对 1,393M；其余多数一致；Hyperliquid L1 与 Flow 无 per-chain 结果。
- 上线日期：DefiLlama 与所查官网均未给出，全部 UNKNOWN，未用代理推断。最近 9 个月新主网清单（2026-01-09 至 2026-10-09）本次未能用可引用来源完成，见下表说明。
- 排序相关：仅 Robinhood Chain 文档明确写明 FCFS；其余均 UNKNOWN，未推断。
- 注意：任务书给出的 UniswapV2 Swap topic0 `0xd78ad95fb93d...` 不正确，正确值由本地 keccak256 计算为 `0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822`（已用 keccak 测试向量校验）。

## 表一：非饱和 EVM 候选（按 30d DEX 量降序）

| # | 链 | chainId | 栈 | 排序 | 出块 | 上线日 | 30d DEX($M) | 24h DEX($M) | 主要 DEX（AMM） | RPC 探测（getLogs OK/总数） |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Robinhood Chain | 4663 | Arbitrum Dedicated Blockchains (Orbit/Nitro not stated) | FCFS (arrival order at sequencer; fees do not affect ordering) | UNKNOWN | UNKNOWN | 46,295.1 | 1,244.9 | Uniswap V3（UniV3）；Uniswap V4（UniV4）；Fables（UNKNOWN） | 1/3 |
| 2 | Hyperliquid L1 | 999 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 9,896.8 | 335.7 | Hyperliquid Spot Orderbook（orderbook (not EVM AMM)）；Unit（UNKNOWN）；Project X（UNKNOWN） | 2/3 |
| 3 | Monad | 143 | EVM-compatible L1 (sub-stack not stated) | UNKNOWN | 0.3 | UNKNOWN | 3,130.8 | 52.7 | Kuru CLOB（orderbook/CLOB）；Uniswap V4（UniV4）；Hanji Protocol（UNKNOWN） | 2/3 |
| 4 | Dexalot | 432204 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 1,471.6 | 81.3 | Dexalot DEX（orderbook (name)） | 1/2 |
| 5 | Arc | 5042 | EVM L1; USDC as native gas (no sub-stack stated) | UNKNOWN | UNKNOWN | UNKNOWN | 1,448.0 | 40.4 | Uniswap V4（UniV4）；Uniswap V3（UniV3）；Aero Lite（UNKNOWN） | 0/3 |
| 6 | Unichain | 130 | Superchain (OP Stack implied, not named explicitly) | UNKNOWN | 200ms sub-blocks; full block time UNKNOWN | UNKNOWN | 345.5 | 16.7 | Uniswap V3（UniV3）；Uniswap V4（UniV4）；Velodrome V3（CL (name)） | 2/3 |
| 7 | Plasma | 9745 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 285.6 | 6.8 | Uniswap V3（UniV3）；Fluid DEX（UNKNOWN）；Curve DEX（Curve） | 1/3 |
| 8 | Doma | 97477 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 140.0 | 4.5 | Doma DEX V3（UniV3 (name)） | 1/2 |
| 9 | Gnosis | 100 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 129.2 | 6.1 | Uniswap V3（UniV3）；Curve DEX（Curve）；Gnosis Pay（non-DEX） | 1/3 |
| 10 | Hedera | 295 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 109.9 | 1.6 | SaucerSwap V2（UniV2 (name)）；SaucerSwap V1（UniV2 (name)）；HbarSuite（UNKNOWN） | 2/3 |
| 11 | Ink | 57073 | OP Stack | UNKNOWN | 1 | UNKNOWN | 102.2 | 5.2 | Velodrome V3（CL (name)）；Nado Spot（orderbook (name)）；Uniswap V3（UniV3） | 2/3 |
| 12 | Mantle | 5000 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 96.4 | 1.7 | Fluxion Network（UNKNOWN）；Agni Finance（UniV3 (name)）；Merchant Moe Liquidity Book（DLMM/LB） | 1/3 |
| 13 | Cronos | 25 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 83.1 | 3.8 | VVS Standard（UniV2 (name)）；VVS Flawless（UNKNOWN）；Fulcrom AMM（UNKNOWN） | 0/3 |
| 14 | ADI | 36900 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 75.3 | 7.0 | PredictStreet（prediction market (non-AMM)） | 1/2 |
| 15 | Celo | 42220 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 60.6 | 2.3 | Uniswap V3（UniV3）；Textile FX（UNKNOWN）；Velodrome V3（CL (name)） | 2/3 |
| 16 | Tempo | 4217 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 50.3 | 0.3 | Uniswap V4（UniV4）；Tempo Stablecoin Dex（UNKNOWN）；Uniswap V2（UniV2） | 1/2 |
| 17 | Sonic | 146 | EVM L1 (Fantom lineage / OP Stack not stated) | UNKNOWN | UNKNOWN | UNKNOWN | 47.8 | 1.6 | Shadow Exchange CLMM（CL (name)）；Metropolis DLMM（DLMM）；SwapX Algebra（Algebra） | 2/3 |
| 18 | Abstract | 2741 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 31.0 | 1.4 | UNKNOWN | 0/0 |
| 19 | Berachain | 80094 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 25.0 | 1.1 | Kodiak V3（UniV3 (name)）；BrownFi V3（UniV3 (name)）；BEX（Balancer (name)） | 1/3 |
| 20 | Ronin | 2020 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 20.2 | 0.8 | Katana DEX（UniV2 (name)）；Katana DEX V3（UniV3 (name)）；Sweep n Flip（UNKNOWN） | 0/3 |
| 21 | 0G | 16661 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 19.7 | 0.5 | Zia（UNKNOWN）；Bond（UNKNOWN）；Uniswap V3（UniV3） | 2/2 |
| 22 | Katana | 747474 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 18.2 | 1.2 | SushiSwap V3（UniV3 (name)）；Spectra V2（UNKNOWN）；NOXA DEX V3（UniV3 (name)） | 1/3 |
| 23 | MegaETH | 4326 | Settles on Ethereum (sub-stack not stated) | UNKNOWN | <0.01s (page claim) | UNKNOWN | 17.0 | 0.6 | Kumbaya（UniV3 (name)）；Monster（UNKNOWN）；Canonic（UNKNOWN） | 1/3 |
| 24 | Flow EVM | 747 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 16.7 | 0.6 | FlowSwap V3（UniV3 (name)）；KittyPunch StableKitty（StableSwap (name)）；KittyPunch PunchSwap（UniV2 (name)） | 1/2 |
| 25 | Somnia | 5031 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 15.9 | 0.5 | dreamDEX（UNKNOWN）；MEV-X Homelander（UNKNOWN）；Quickswap V4（Algebra (name)） | 2/3 |
| 26 | World Chain | 480 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 15.0 | 0.7 | Uniswap V3（UniV3）；Uniswap V4（UniV4）；X3X（UNKNOWN） | 1/3 |
| 27 | ZKsync Era | 324 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 13.8 | 0.6 | SyncSwap（UniV2-style (name)）；Maverick V1（Maverick）；Uniswap V3（UniV3） | 1/2 |
| 28 | ApeChain | 33139 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 7.2 | 0.2 | Ape Church（UNKNOWN）；Camelot V3（Algebra (name)）；Camelot V2（UniV2 (name)） | 1/2 |
| 29 | Plume Mainnet | 98866 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 2.9 | 0.0 | Dinari（UNKNOWN）；Rooster Protocol V2（UniV2 (name)）；Camelot V3（Algebra (name)） | 1/3 |

## 表二：近 9 个月新 EVM 主网（2026-01-09 至 2026-10-09）

本次未完成。DefiLlama 链列表不含上线日期；搜索结果未能确认 2026 年内新 EVM 主网上线日期。Arc 官网写 "Arc is live" 但无日期（https://www.arc.io/），因此未列入。需另行核实后补充。

## RPC 探测

topic0 = keccak256("Swap(address,uint256,uint256,uint256,uint256,address)")。每个 RPC：eth_blockNumber + eth_getLogs(最近 1000 块, topic0)。原始结果见 `T2a/rpc_probe.json`。

## 来源
- https://api.llama.fi/v2/chains
- https://api.llama.fi/overview/dexs?excludeTotalDataChart=true&excludeTotalDataChartBreakdown=true
- https://chainlist.org/rpcs.json（RPC 候选）
- 各链官网/文档 URL 见 `t2a_chains.json` 每行 `sources`。
