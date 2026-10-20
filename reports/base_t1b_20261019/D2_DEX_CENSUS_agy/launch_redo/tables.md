## A 集（规格集：0–6h swap 数前 50）

- 池数 50；swap 日志数 0–6h = 128,623（124,548 个 tx）、24–30h = 8,837（8,837 个 tx）（top_pools.json）
- 实际取回执并判定的 tx（缩样后，targets.json）：0–6h = 5,000，24–30h = 748；每池每窗口上限 = 100
- 判定总览（classify_summary.json）：已分析 tx 5,748；status=0 0；近似未中 {'single_swap_or_less': 5618, 'venue_unbalanced': 98, 'v4_unexplained': 15, 'neg_token': 17}；循环 tx（native-in 过滤前）0，native-in 剔除 0，最终 0

| 指标 | 0–6 h | 24–30 h |
|---|---|---|
| 循环套利笔数（唯一 tx） | 0 | 0 |
|   其中已定价 | 0 | 0 |
|   其中 suspect/lp_op 剔除 | 0 | 0 |
|   其中未定价 | 0 | 0 |
| 计入统计笔数 (priced 且非 suspect) | 0 | 0 |
| 毛利合计 USD | 0.00 | 0.00 |
| gas 合计 USD | 0.00 | 0.00 |
| 净利合计 USD (剔除 suspect/lp_op) | 0.00 | 0.00 |
| 净利>0 笔数 | 0 | 0 |
| 优先费/毛利 中位 | n/a | n/a |
| 优先费/毛利 p25 | n/a | n/a |
| 优先费/毛利 p75 | n/a | n/a |
| 同块比例 (分母=全部循环 tx) | n/a | n/a |
| 不同 bot 合约数 (计入统计) | 0 | 0 |
| 不同 bot 合约数 (全部循环 tx) | 0 | 0 |
| 不同 EOA 数 (全部循环 tx) | 0 | 0 |
| 头号 bot 毛利份额 | n/a | n/a |
| 头号 bot 笔数份额 | n/a | n/a |

- 同时落入两个窗口的 tx 数：0

补充派生量（直接由逐笔文件 launch_rows.jsonl 与 targets.json 算术得出）：

| 指标 | 0–6 h | 24–30 h |
|---|---|---|
| 实际取回执并判定的 tx 数 | 5,000 | 748 |
| 循环套利笔数 / 已判定 tx 数 | 0.00% | 0.00% |
| 毛利中位 USD/笔（计入统计） | n/a | n/a |
| 净利中位 USD/笔 | n/a | n/a |
| 净利 p90 USD/笔 | n/a | n/a |
| 净利最大 USD/笔 | n/a | n/a |
| 毛利 < 0.01 USD 的笔数 | n/a | n/a |
| 出现循环套利的池数 | 0 | 0 |

## S 集（补充集：创建时已有同对兄弟池的池，≥10 swaps）

- 池数 50；swap 日志数 0–6h = 3,717（3,348 个 tx）、24–30h = 2,068（2,025 个 tx）（top_pools_S.json）
- 实际取回执并判定的 tx（缩样后，targets_S.json）：0–6h = 2,676，24–30h = 1,013；每池每窗口上限 = 300
- 判定总览（classify_summary_S.json）：已分析 tx 3,509；status=0 0；近似未中 {'single_swap_or_less': 1000, 'venue_unbalanced': 264, 'neg_token': 620, 'no_positive': 482, 'v4_unexplained': 694, 'positive_not_funded_by_venues': 1}；循环 tx（native-in 过滤前）448，native-in 剔除 13，最终 435

| 指标 | 0–6 h | 24–30 h |
|---|---|---|
| 循环套利笔数（唯一 tx） | 251 | 184 |
|   其中已定价 | 251 | 184 |
|   其中 suspect/lp_op 剔除 | 2 | 1 |
|   其中未定价 | 0 | 0 |
| 计入统计笔数 (priced 且非 suspect) | 249 | 183 |
| 毛利合计 USD | 158.60 | 1.83 |
| gas 合计 USD | 25.52 | 1.37 |
| 净利合计 USD (剔除 suspect/lp_op) | 133.08 | 0.46 |
| 净利>0 笔数 | 239 | 169 |
| 优先费/毛利 中位 | 25.8% | 34.3% |
| 优先费/毛利 p25 | 1.9% | 3.0% |
| 优先费/毛利 p75 | 48.9% | 50.8% |
| 同块比例 (分母=全部循环 tx) | 88.8% | 83.7% |
| 不同 bot 合约数 (计入统计) | 23 | 12 |
| 不同 bot 合约数 (全部循环 tx) | 23 | 12 |
| 不同 EOA 数 (全部循环 tx) | 102 | 55 |
| 头号 bot 毛利份额 | 73.5% | 39.2% |
| 头号 bot 笔数份额 | 43.0% | 47.5% |

- 同时落入两个窗口的 tx 数：0

补充派生量（直接由逐笔文件 launch_rows_S.jsonl 与 targets_S.json 算术得出）：

| 指标 | 0–6 h | 24–30 h |
|---|---|---|
| 实际取回执并判定的 tx 数 | 2,676 | 1,013 |
| 循环套利笔数 / 已判定 tx 数 | 9.38% | 18.16% |
| 毛利中位 USD/笔（计入统计） | 0.0077 | 0.0059 |
| 净利中位 USD/笔 | 0.0015 | 0.0006 |
| 净利 p90 USD/笔 | 1.4963 | 0.0049 |
| 净利最大 USD/笔 | 41.78 | 0.17 |
| 毛利 < 0.01 USD 的笔数 | 138 | 135 |
| 出现循环套利的池数 | 31 | 10 |

## B 集（补充：跨新池多腿 tx 全量普查，仅 0–6h）

- bset_proxy.json：不同 swap 日志 1,191,796；含 swap 的 tx 959,961；≥2 swap 的 tx 33,338；跨 ≥2 个不同新池的 tx 737
- 判定（classify_summary_B.json）：已分析 737，近似未中 {'neg_token': 146, 'no_positive': 43, 'v4_unexplained': 377, 'venue_unbalanced': 146}，循环（native-in 前）25，native-in 剔除 5，最终 20

| 指标 | B 集 |
|---|---|
| 循环套利笔数（唯一 tx） | 20 |
|   其中已定价 | 20 |
|   其中 suspect/lp_op 剔除 | 1 |
|   其中未定价 | 0 |
| 计入统计笔数 (priced 且非 suspect) | 19 |
| 毛利合计 USD | 61.89 |
| gas 合计 USD | 0.86 |
| 净利合计 USD (剔除 suspect/lp_op) | 61.03 |
| 净利>0 笔数 | 19 |
| 优先费/毛利 中位 | 0.4% |
| 优先费/毛利 p25 | 0.0% |
| 优先费/毛利 p75 | 0.8% |
| 同块比例 (分母=全部循环 tx) | 80.0% |
| 不同 bot 合约数 (计入统计) | 6 |
| 不同 bot 合约数 (全部循环 tx) | 7 |
| 不同 EOA 数 (全部循环 tx) | 17 |
| 头号 bot 毛利份额 | 67.0% |
| 头号 bot 笔数份额 | 36.8% |

B 集逐笔（launch_rows_B.jsonl）：

| block | tx | 腿数 | 毛利 USD | 净利 USD | 优先费/毛利 | 同块 | suspect | 触及新池最小年龄(块) |
|---|---|---|---|---|---|---|---|---|
| 52508970 | `0xd16e966e1e24…` | 2 | 0.0082 | 0.0059 | 4.9% | False | False | 18 |
| 52518686 | `0x48d506809eac…` | 2 | 0.0066 | 0.0019 | 37.3% | False | False | 9876 |
| 52519109 | `0x429c69a9e64f…` | 2 | 0.0156 | 0.0129 | 0.0% | True | False | 0 |
| 52519109 | `0xc9bb2eb52a06…` | 2 | 0.9077 | 0.9050 | 0.0% | True | False | 0 |
| 52519236 | `0xcb6890aeb9ec…` | 8 | 41.4431 | 41.4101 | 0.0% | False | False | 0 |
| 52519325 | `0x54c74a85c549…` | 2 | 0.8402 | 0.1843 | 77.8% | True | False | 10515 |
| 52519325 | `0x9b7ab4eca3d9…` | 2 | 0.0103 | 0.0023 | 56.9% | True | False | 10515 |
| 52579980 | `0x1bb7d0b796f6…` | 3 | 0.0035 | 0.0008 | 0.8% | True | False | 16 |
| 52585395 | `0x041d86dc76ba…` | 3 | 0.0034 | 0.0002 | 0.8% | False | False | 5431 |
| 52619871 | `0xacac88394cd6…` | 3 | 0.9888 | 0.9841 | 0.0% | True | False | 5080 |
| 52627206 | `0x87ae6927b35e…` | 2 | 0.6219 | 0.0852 | 85.3% | True | True | 217 |
| 52696668 | `0x8630f1c95cae…` | 4 | 1.5978 | 1.5893 | 0.3% | True | False | 19 |
| 52696690 | `0xf42494df8ad6…` | 4 | 1.5183 | 1.5099 | 0.3% | True | False | 41 |
| 52696733 | `0x76b9f1f7dfbf…` | 2 | 0.3130 | 0.3105 | 0.0% | True | False | 0 |
| 52696796 | `0x31dfd924cea4…` | 22 | 2.9692 | 2.9302 | 0.7% | True | False | 58 |
| 52696813 | `0x4277d1550aa4…` | 12 | 3.2346 | 3.2103 | 0.4% | True | False | 164 |
| 52696892 | `0x15807a6460fa…` | 4 | 2.7952 | 2.7863 | 0.2% | True | False | 243 |
| 52696906 | `0x94c4006fb456…` | 6 | 1.1687 | 1.1569 | 0.5% | True | False | 168 |
| 52696939 | `0x2de01b44713c…` | 14 | 4.0589 | 4.0284 | 0.4% | True | False | 201 |
| 52696999 | `0xea46e90b695b…` | 2 | 0.0035 | 0.0009 | 0.0% | True | False | 390 |

## 价差漏斗（A 集，spread_funnel.json）

- top_pools: 50
- pools_with_reference: 0
- pools_without_reference: 50
- 参数: {'coarse_blocks': 150, 'fine_blocks': 30, 'deviation_threshold': 0.01}
- refs.json：50 个池中 0 个找到参考池

### 未捕获价差样本（A 集，spread_samples.jsonl，共 0 条）


## 价差漏斗（S 集，spread_funnel_S.json）

- top_pools: 50
- pools_with_reference: 50
- pools_without_reference: 0
- coarse_points: 3600
- runs_ge2_coarse_points: 135
- coarse_points_dev_gt_1pct: 2107
- runs_fine_not_confirmed: 4
- runs_fine_confirmed: 131
- runs_unverifiable_missing_receipts: 4
- samples: 102
- runs_excluded_arb_touched: 25
- coarse_points_invalid: 1
- 参数: {'coarse_blocks': 150, 'fine_blocks': 30, 'deviation_threshold': 0.01}
- refs_S.json：50 个池中 50 个找到参考池

### 未捕获价差样本（S 集，spread_samples_S.jsonl，共 102 条）

深度图例：V = 新池 in-range 虚拟 quote 储备（L·√P 推出，USD）；B = 池合约持有的 quote 代币余额（所有区间，USD）；2R = 2×quote 侧储备（V2/Aerodrome，USD）。费率 = PoolKey/PoolCreated 中的 fee 字段（百万分之一）；n/a = 无法从已存字段得出。

| # | 交易对 | 新池 (类型/地址/fee) | 参考池 (类型/地址) | 采样块 A / B | 偏离 A / B | 持续块数 | 区间内新池 swap tx 数 | 新池 L>0 | 新池深度 USD | 参考池深度 USD | 毛利估算 USD（非实测） |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | ILY/USDC | uniswap_v4 `0x72f317da…` fee=70000 | pancake_v3 `0xde6f49cd…` | 52697959 / 52697989 | -1.47% / -1.47% | 150 | 0 | 是 | V 447.90 | V 69.59 / B 82.80 | 0.003 |
| 2 | ILY/USDC | uniswap_v4 `0x72f317da…` fee=70000 | pancake_v3 `0xde6f49cd…` | 52700209 / 52700239 | -1.84% / -3.20% | 300 | 0 | 是 | V 90.69 | V 60.91 / B 74.19 | 0.003 |
| 3 | ILY/USDC | uniswap_v4 `0x72f317da…` fee=70000 | pancake_v3 `0xde6f49cd…` | 52703359 / 52703389 | +6.04% / +6.04% | 3150 | 3 | 是 | V 1,019.91 | V 60.11 / B 69.59 | 0.047 |
| 4 | AERO/USDC | uniswap_v4 `0xc31e7f86…` fee=1000 | aerodrome_v1 `0x6cdcb1c4…` | 52670792 / 52670822 | -1.35% / -1.51% | 600 | 0 | 是 | V 10,719.00 | 2R 47,336,713.28 | 0.496 |
| 5 | AERO/USDC | uniswap_v4 `0xc31e7f86…` fee=1000 | aerodrome_v1 `0x6cdcb1c4…` | 52671842 / 52671872 | -1.58% / -1.79% | 300 | 1 | 是 | V 10,721.78 | 2R 47,893,012.75 | 0.687 |
| 6 | AERO/USDC | uniswap_v4 `0xc31e7f86…` fee=1000 | aerodrome_v1 `0x6cdcb1c4…` | 52674992 / 52675022 | +1.57% / +1.57% | 900 | 1 | 是 | V 10,711.19 | 2R 47,658,505.87 | 0.646 |
| 7 | AERO/USDC | uniswap_v4 `0xc31e7f86…` fee=1000 | aerodrome_v1 `0x6cdcb1c4…` | 52676942 / 52676972 | +1.03% / +1.03% | 1050 | 6 | 是 | V 10,710.12 | 2R 47,292,475.34 | 0.282 |
| 8 | ILY/USDC | uniswap_v4 `0xa0eb27da…` fee=49900 | pancake_v3 `0xde6f49cd…` | 52697938 / 52697968 | -4.86% / -1.20% | 150 | 0 | 是 | V 96.66 | V 70.91 / B 84.12 | 0.026 |
| 9 | ILY/USDC | uniswap_v4 `0xa0eb27da…` fee=49900 | pancake_v3 `0xde6f49cd…` | 52699288 / 52699318 | +1.31% / +1.31% | 900 | 9 | 是 | V 88.81 | V 63.14 / B 76.40 | 0.002 |
| 10 | ILY/USDC | uniswap_v4 `0xa0eb27da…` fee=49900 | pancake_v3 `0xde6f49cd…` | 52700188 / 52700218 | -3.93% / -3.93% | 300 | 0 | 是 | V 83.43 | V 60.91 / B 74.19 | 0.014 |
| 11 | ILY/USDC | uniswap_v4 `0xa0eb27da…` fee=49900 | pancake_v3 `0xde6f49cd…` | 52700638 / 52700668 | +3.74% / +5.05% | 300 | 6 | 是 | V 84.87 | V 59.62 / B 72.96 | 0.012 |
| 12 | ILY/USDC | uniswap_v4 `0xa0eb27da…` fee=49900 | pancake_v3 `0xde6f49cd…` | 52701088 / 52701118 | -3.58% / -3.58% | 600 | 1 | 是 | V 81.49 | V 59.38 / B 72.74 | 0.012 |
| 13 | ILY/USDC | uniswap_v4 `0xa0eb27da…` fee=49900 | pancake_v3 `0xde6f49cd…` | 52702138 / 52702168 | -1.84% / -1.84% | 600 | 1 | 是 | V 81.96 | V 59.19 / B 72.56 | 0.003 |
| 14 | ILY/USDC | uniswap_v4 `0xa0eb27da…` fee=49900 | pancake_v3 `0xde6f49cd…` | 52703338 / 52703368 | +4.11% / +4.11% | 3000 | 2 | 是 | V 85.72 | V 60.11 / B 69.59 | 0.014 |
| 15 | ILY/USDC | uniswap_v4 `0xa0eb27da…` fee=49900 | pancake_v3 `0xde6f49cd…` | 52706638 / 52706668 | -3.40% / -4.14% | 750 | 6 | 是 | V 83.19 | V 60.57 / B 70.07 | 0.011 |
| 16 | ILY/USDC | uniswap_v4 `0x9c1dfbfc…` fee=20000 | pancake_v3 `0xde6f49cd…` | 52697249 / 52697279 | +95.53% / +99.77% | 10050 | 0 | 否 | V 0.00 | V 68.54 / B 81.36 | 0.000 |
| 17 | ILY/USDC | uniswap_v4 `0x1bf703c1…` fee=50000 | pancake_v3 `0xde6f49cd…` | 52697336 / 52697366 | +78.37% / +77.11% | 9750 | 0 | 否 | V 0.00 | V 68.03 / B 80.98 | 0.000 |
| 18 | ILY/USDC | uniswap_v4 `0x5ce3100f…` fee=41200 | pancake_v3 `0xde6f49cd…` | 52697580 / 52697610 | +2.67% / +5.57% | 150 | 5 | 是 | V 40.21 | V 69.19 / B 82.35 | 0.004 |
| 19 | ILY/USDC | uniswap_v4 `0x5ce3100f…` fee=41200 | pancake_v3 `0xde6f49cd…` | 52698930 / 52698960 | +2.37% / +2.37% | 150 | 5 | 是 | V 37.20 | V 64.10 / B 77.34 | 0.003 |
| 20 | ILY/USDC | uniswap_v4 `0x5ce3100f…` fee=41200 | pancake_v3 `0xde6f49cd…` | 52699530 / 52699560 | +1.63% / +4.72% | 450 | 4 | 是 | V 35.79 | V 61.91 / B 75.18 | 0.001 |
| 21 | ILY/USDC | uniswap_v4 `0x5ce3100f…` fee=41200 | pancake_v3 `0xde6f49cd…` | 52700280 / 52700310 | -4.57% / -4.57% | 300 | 2 | 是 | V 34.37 | V 61.34 / B 74.62 | 0.012 |
| 22 | ILY/USDC | uniswap_v4 `0x5ce3100f…` fee=41200 | pancake_v3 `0xde6f49cd…` | 52700730 / 52700760 | +6.02% / +6.02% | 150 | 1 | 是 | V 33.94 | V 57.48 / B 70.81 | 0.018 |
| 23 | ILY/USDC | uniswap_v4 `0x5ce3100f…` fee=41200 | pancake_v3 `0xde6f49cd…` | 52701180 / 52701210 | -2.88% / -2.88% | 600 | 1 | 是 | V 33.56 | V 59.38 / B 72.74 | 0.005 |
| 24 | ILY/USDC | uniswap_v4 `0x0acbba3a…` fee=200000 | pancake_v3 `0xde6f49cd…` | 52697999 / 52698029 | -3.37% / -3.37% | 150 | 0 | 是 | V 316.10 | V 69.59 / B 82.80 | 0.017 |
| 25 | ILY/USDC | uniswap_v4 `0x0acbba3a…` fee=200000 | pancake_v3 `0xde6f49cd…` | 52698299 / 52698329 | +1.15% / +1.15% | 300 | 0 | 是 | V 316.10 | V 68.01 / B 81.24 | 0.002 |
| 26 | ILY/USDC | uniswap_v4 `0x0acbba3a…` fee=200000 | pancake_v3 `0xde6f49cd…` | 52698899 / 52698929 | +13.86% / +13.86% | 1650 | 9 | 是 | V 316.10 | V 64.10 / B 77.34 | 0.210 |
| 27 | ILY/USDC | uniswap_v4 `0x0acbba3a…` fee=200000 | pancake_v3 `0xde6f49cd…` | 52700699 / 52700729 | -10.87% / -5.44% | 5550 | 2 | 是 | V 258.29 | V 59.20 / B 72.54 | 0.169 |
| 28 | ILY/USDC | uniswap_v4 `0x0acbba3a…` fee=200000 | pancake_v3 `0xde6f49cd…` | 52706699 / 52706729 | -9.06% / -9.06% | 450 | 0 | 是 | V 270.07 | V 61.28 / B 70.79 | 0.118 |
| 29 | ICNT/USDC | uniswap_v4 `0xe86aa650…` fee=44440 | uniswap_v3 `0x9331f571…` | 52713143 / 52713173 | +4.01% / +2.52% | 150 | 0 | 是 | V 2,710.94 | V 158,506.11 / B 26,272.75 | 1.011 |
| 30 | ICNT/USDC | uniswap_v4 `0xe86aa650…` fee=44440 | uniswap_v3 `0x9331f571…` | 52713593 / 52713623 | +1.88% / +3.81% | 150 | 0 | 是 | V 2,640.13 | V 155,969.32 / B 23,741.85 | 0.224 |
| 31 | ICNT/USDC | uniswap_v4 `0xe86aa650…` fee=44440 | uniswap_v3 `0x9331f571…` | 52715693 / 52715723 | -3.63% / -3.08% | 750 | 2 | 是 | V 2,667.97 | V 162,056.89 / B 29,861.11 | 0.912 |
| 32 | ICNT/USDC | uniswap_v4 `0xe86aa650…` fee=44440 | uniswap_v3 `0x9331f571…` | 52720493 / 52720523 | -1.57% / -2.01% | 150 | 0 | 是 | V 2,631.52 | V 158,163.11 / B 26,015.62 | 0.163 |
| 33 | ICNT/USDC | uniswap_v4 `0xe86aa650…` fee=44440 | uniswap_v3 `0x9331f571…` | 52720943 / 52720973 | -2.19% / -2.55% | 600 | 0 | 是 | V 2,631.42 | V 158,658.79 / B 26,518.82 | 0.321 |
| 34 | Surplus/WETH | uniswap_v4 `0x4e7b293b…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52697052 / 52697082 | -1.04% / -1.04% | 150 | 0 | 是 | V 4,940.42 | V 55,020.76 / B 26,491.63 | 0.125 |
| 35 | Surplus/WETH | uniswap_v4 `0x4e7b293b…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52698702 / 52698732 | +1.56% / +1.56% | 450 | 2 | 是 | V 4,947.68 | V 66,996.73 / B 23,584.77 | 0.272 |
| 36 | Surplus/WETH | uniswap_v4 `0x4e7b293b…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52700202 / 52700232 | -1.58% / -1.58% | 600 | 0 | 是 | V 4,950.77 | V 76,420.17 / B 19,512.00 | 0.296 |
| 37 | Surplus/WETH | uniswap_v4 `0x4e7b293b…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52701252 / 52701282 | +1.70% / +1.70% | 300 | 2 | 是 | V 4,966.64 | V 75,390.34 / B 18,273.81 | 0.327 |
| 38 | Surplus/WETH | uniswap_v4 `0x4e7b293b…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52702302 / 52702332 | +1.58% / +1.58% | 150 | 0 | 是 | V 4,961.53 | V 74,069.54 / B 16,678.68 | 0.285 |
| 39 | Surplus/WETH | uniswap_v4 `0x4e7b293b…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52702902 / 52702932 | +1.83% / +1.83% | 1350 | 0 | 是 | V 4,961.53 | V 73,980.62 / B 16,592.43 | 0.378 |
| 40 | Surplus/WETH | uniswap_v4 `0x4e7b293b…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52705002 / 52705032 | -1.26% / -1.34% | 450 | 1 | 是 | V 4,960.07 | V 75,891.90 / B 17,756.98 | 0.188 |
| 41 | ILY/USDC | uniswap_v4 `0xcd2db302…` fee=42500 | pancake_v3 `0xde6f49cd…` | 52698385 / 52698415 | -3.53% / -1.12% | 150 | 0 | 是 | V 6,539.80 | V 68.90 / B 82.13 | 0.022 |
| 42 | ILY/USDC | uniswap_v4 `0xcd2db302…` fee=42500 | pancake_v3 `0xde6f49cd…` | 52699585 / 52699615 | +4.26% / +4.27% | 450 | 5 | 是 | V 78.44 | V 60.61 / B 73.88 | 0.015 |
| 43 | ILY/USDC | uniswap_v4 `0xcd2db302…` fee=42500 | pancake_v3 `0xde6f49cd…` | 52700185 / 52700215 | -2.79% / -2.79% | 300 | 0 | 是 | V 76.11 | V 60.91 / B 74.19 | 0.007 |
| 44 | ILY/USDC | uniswap_v4 `0xcd2db302…` fee=42500 | pancake_v3 `0xde6f49cd…` | 52700635 / 52700665 | +1.45% / +7.29% | 750 | 0 | 是 | V 76.11 | V 59.62 / B 72.96 | 0.002 |
| 45 | ILY/USDC | uniswap_v4 `0xcd2db302…` fee=42500 | pancake_v3 `0xde6f49cd…` | 52701835 / 52701865 | +4.46% / +4.46% | 750 | 0 | 是 | V 76.11 | V 58.76 / B 72.12 | 0.015 |
| 46 | ILY/USDC | uniswap_v4 `0xcd2db302…` fee=42500 | pancake_v3 `0xde6f49cd…` | 52702885 / 52702915 | +1.76% / +1.76% | 150 | 0 | 是 | V 76.11 | V 59.53 / B 68.99 | 0.003 |
| 47 | ILY/USDC | uniswap_v4 `0xcd2db302…` fee=42500 | pancake_v3 `0xde6f49cd…` | 52703335 / 52703365 | +3.55% / +3.55% | 3150 | 2 | 是 | V 77.53 | V 60.11 / B 69.59 | 0.010 |
| 48 | ILY/USDC | uniswap_v4 `0xcd2db302…` fee=42500 | pancake_v3 `0xde6f49cd…` | 52706635 / 52706665 | -1.68% / -2.43% | 750 | 7 | 是 | V 76.12 | V 60.57 / B 70.07 | 0.002 |
| 49 | ILY/USDC | uniswap_v4 `0xc401f968…` fee=40000 | pancake_v3 `0xde6f49cd…` | 52697001 / 52697031 | -100.00% / -100.00% | 10500 | 14 | 否 | V 0.00 | V 82.50 / B 94.69 | n/a |
| 50 | AERO/WETH | uniswap_v4 `0x775f43bd…` fee=200 | aerodrome_v1 `0x7f670f78…` | 52683983 / 52684013 | +1.06% / +1.14% | 1200 | 3 | 是 | V 10,838.68 | 2R 3,567,485.56 | 0.301 |
| 51 | BTN/USDC | uniswap_v4 `0xe6d89500…` fee=200000 | uniswap_v3 `0xc069bb46…` | 52504118 / 52504148 | +8.12% / +9.29% | 600 | 2 | 是 | V 17.68 | V 43,627.09 / B 44,646.15 | 0.026 |
| 52 | BTN/USDC | uniswap_v4 `0xe6d89500…` fee=200000 | uniswap_v3 `0xc069bb46…` | 52504868 / 52504898 | -2.85% / -3.30% | 300 | 0 | 是 | V 16.38 | V 42,637.69 / B 43,663.21 | 0.003 |
| 53 | BTN/USDC | uniswap_v4 `0xe6d89500…` fee=200000 | uniswap_v3 `0xc069bb46…` | 52505318 / 52505348 | +1.16% / +1.33% | 300 | 0 | 是 | V 16.37 | V 41,782.45 / B 42,813.12 | 0.001 |
| 54 | BTN/USDC | uniswap_v4 `0xe6d89500…` fee=200000 | uniswap_v3 `0xc069bb46…` | 52505768 / 52505798 | -4.13% / -4.19% | 4500 | 0 | 是 | V 16.37 | V 42,920.55 / B 43,958.75 | 0.007 |
| 55 | Surplus/WETH | uniswap_v4 `0xb1f4f5b1…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52588919 / 52588949 | +1.88% / +1.90% | 1350 | 0 | 是 | V 11,895.08 | V 55,706.51 / B 26,505.08 | 0.839 |
| 56 | Surplus/WETH | uniswap_v4 `0xb1f4f5b1…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52591019 / 52591049 | -1.03% / -1.11% | 450 | 1 | 是 | V 11,875.34 | V 45,181.21 / B 29,751.84 | 0.251 |
| 57 | Surplus/WETH | uniswap_v4 `0xb1f4f5b1…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52595969 / 52595999 | +7.28% / +7.28% | 150 | 1 | 是 | V 11,860.73 | V 69,242.84 / B 27,840.52 | 12.059 |
| 58 | Surplus/WETH | uniswap_v4 `0xb1f4f5b1…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52597319 / 52597349 | -1.27% / -1.27% | 900 | 0 | 是 | V 11,748.12 | V 68,515.42 / B 27,513.94 | 0.410 |
| 59 | Surplus/WETH | uniswap_v4 `0xb1f4f5b1…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52598819 / 52598849 | +1.63% / +1.71% | 300 | 1 | 是 | V 11,644.85 | V 84,684.16 / B 26,218.69 | 0.668 |
| 60 | VVV/WETH | uniswap_v4 `0xab231513…` fee=1000 | aerodrome_v1 `0x01784ef3…` | 52685271 / 52685301 | +1.86% / +1.86% | 1350 | 3 | 是 | V 8,321.98 | 2R 16,425,526.41 | 0.702 |
| 61 | VVV/WETH | uniswap_v4 `0xab231513…` fee=1000 | aerodrome_v1 `0x01784ef3…` | 52689321 / 52689351 | +1.02% / +1.02% | 150 | 0 | 是 | V 8,222.90 | 2R 16,139,787.32 | 0.210 |
| 62 | Basecat/USDC | uniswap_v4 `0xa38a3884…` fee=1000 | uniswap_v3 `0x22906596…` | 52649149 / 52649179 | +1.23% / +1.19% | 150 | 1 | 是 | V 4,124.73 | V 83,204.68 / B 38,230.02 | 0.146 |
| 63 | Basecat/USDC | uniswap_v4 `0xa38a3884…` fee=1000 | uniswap_v3 `0x22906596…` | 52650049 / 52650079 | +1.81% / +1.65% | 150 | 1 | 是 | V 4,658.52 | V 82,583.88 / B 37,515.43 | 0.352 |
| 64 | Basecat/USDC | uniswap_v4 `0xa38a3884…` fee=1000 | uniswap_v3 `0x22906596…` | 52651099 / 52651129 | -1.42% / -1.42% | 450 | 0 | 是 | V 4,674.68 | V 82,977.29 / B 38,041.46 | 0.228 |
| 65 | Basecat/USDC | uniswap_v4 `0xa38a3884…` fee=1000 | uniswap_v3 `0x22906596…` | 52652899 / 52652929 | -1.42% / -1.42% | 300 | 0 | 是 | V 4,668.32 | V 151,504.48 / B 39,031.47 | 0.235 |
| 66 | Basecat/USDC | uniswap_v4 `0xa38a3884…` fee=1000 | uniswap_v3 `0x22906596…` | 52657099 / 52657129 | +1.04% / +1.04% | 150 | 0 | 是 | V 4,674.38 | V 550,775.84 / B 39,075.46 | 0.123 |
| 67 | Basecat/USDC | uniswap_v4 `0xa38a3884…` fee=1000 | uniswap_v3 `0x22906596…` | 52658749 / 52658779 | +1.19% / +1.18% | 150 | 0 | 是 | V 4,674.30 | V 361,100.05 / B 39,023.62 | 0.161 |
| 68 | Surplus/WETH | uniswap_v4 `0x19e2c0b2…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52604578 / 52604608 | -2.53% / -2.53% | 2250 | 1 | 是 | V 10,769.72 | V 83,084.06 / B 25,849.53 | 1.586 |
| 69 | Surplus/WETH | uniswap_v4 `0x19e2c0b2…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52607128 / 52607158 | -1.71% / -1.71% | 1950 | 1 | 是 | V 10,727.47 | V 82,456.25 / B 25,100.38 | 0.709 |
| 70 | Surplus/WETH | uniswap_v4 `0x19e2c0b2…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52609678 / 52609708 | -1.21% / -1.03% | 150 | 0 | 是 | V 10,696.06 | V 82,279.24 / B 24,860.26 | 0.350 |
| 71 | Surplus/WETH | uniswap_v4 `0x19e2c0b2…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52609978 / 52610008 | +1.46% / +1.10% | 150 | 2 | 是 | V 10,696.06 | V 79,858.38 / B 23,782.90 | 0.489 |
| 72 | boar/USDC | uniswap_v4 `0xd0dbcca3…` fee=22200 | aerodrome_v1 `0x061689ef…` | 52769434 / 52769464 | +2.34% / +2.34% | 750 | 0 | 是 | V 684.76 | 2R 97.62 | 0.006 |
| 73 | boar/USDC | uniswap_v4 `0xd0dbcca3…` fee=22200 | aerodrome_v1 `0x061689ef…` | 52770334 / 52770364 | -3.12% / -3.12% | 1650 | 2 | 是 | V 666.21 | 2R 97.62 | 0.012 |
| 74 | boar/USDC | uniswap_v4 `0xd0dbcca3…` fee=22200 | aerodrome_v1 `0x061689ef…` | 52774234 / 52774264 | +1.05% / +1.05% | 450 | 0 | 是 | V 692.24 | 2R 99.31 | 0.001 |
| 75 | boar/USDC | uniswap_v4 `0xd0dbcca3…` fee=22200 | aerodrome_v1 `0x061689ef…` | 52775284 / 52775314 | -4.19% / -4.19% | 600 | 0 | 是 | V 693.91 | 2R 102.24 | 0.022 |
| 76 | boar/USDC | uniswap_v4 `0xd0dbcca3…` fee=22200 | aerodrome_v1 `0x061689ef…` | 52779334 / 52779364 | -2.61% / -2.61% | 600 | 0 | 是 | V 636.29 | 2R 92.99 | 0.008 |
| 77 | SOL/USDC | uniswap_v4 `0x2e58afd0…` fee=75 | pancake_v3 `0x04d25d8f…` | 52571832 / 52571862 | +1.07% / +1.07% | 750 | 0 | 是 | V 160,805.67 | V 1,002,139.21 / B 35,643.17 | 3.895 |
| 78 | ILY/USDC | uniswap_v4 `0xa36ff507…` fee=89990 | pancake_v3 `0xde6f49cd…` | 52707822 / 52707852 | +202.12% / +202.12% | 7050 | 0 | 否 | V 0.00 | V 66.68 / B 76.24 | 0.000 |
| 79 | ILY/USDC | uniswap_v4 `0xa36ff507…` fee=89990 | pancake_v3 `0xde6f49cd…` | 52715022 / 52715052 | -14.34% / -14.34% | 3450 | 0 | 是 | V 999.65 | V 68.03 / B 77.76 | 0.413 |
| 80 | XDP/USDC | uniswap_v4 `0xc9165922…` fee=1000 | uniswap_v3 `0x2df38054…` | 52620718 / 52620748 | +1.52% / +1.78% | 9300 | 5 | 是 | V 4,086.64 | V 4,267,902.67 / B 790,652.86 | 0.231 |
| 81 | Basecat/WETH | uniswap_v4 `0xeff70534…` fee=1000 | uniswap_v3 `0xf79478d5…` | 52652864 / 52652894 | -1.58% / -1.58% | 150 | 1 | 是 | V 8,721.87 | V 176,100.61 / B 18,658.99 | 0.534 |
| 82 | Basecat/WETH | uniswap_v4 `0xeff70534…` fee=1000 | uniswap_v3 `0xf79478d5…` | 52653614 / 52653644 | -1.55% / -1.55% | 1200 | 0 | 是 | V 8,717.87 | V 390,800.01 / B 20,811.76 | 0.526 |
| 83 | Basecat/WETH | uniswap_v4 `0xeff70534…` fee=1000 | uniswap_v3 `0xf79478d5…` | 52655264 / 52655294 | +1.34% / +1.36% | 150 | 0 | 是 | V 8,712.12 | V 177,086.06 / B 18,083.95 | 0.364 |
| 84 | ILY/USDC | uniswap_v4 `0x5e2a0f9d…` fee=69770 | pancake_v3 `0xde6f49cd…` | 52697257 / 52697287 | +130.29% / +121.96% | 10350 | 0 | 否 | V 0.00 | V 66.72 / B 79.57 | 0.000 |
| 85 | ILY/USDC | uniswap_v4 `0xd92138af…` fee=300000 | pancake_v3 `0xde6f49cd…` | 52696665 / 52696695 | +2.14% / +1.86% | 300 | 0 | 否 | V 0.00 | V 123.93 / B 135.34 | 0.000 |
| 86 | ILY/USDC | uniswap_v4 `0xd92138af…` fee=300000 | pancake_v3 `0xde6f49cd…` | 52701915 / 52701945 | +5.07% / +5.07% | 750 | 0 | 是 | V 0.52 | V 58.76 / B 72.12 | 0.000 |
| 87 | ILY/USDC | uniswap_v4 `0xd92138af…` fee=300000 | pancake_v3 `0xde6f49cd…` | 52702965 / 52702995 | +2.36% / +2.36% | 150 | 0 | 是 | V 0.52 | V 59.54 / B 69.00 | 0.000 |
| 88 | ILY/USDC | uniswap_v4 `0xd92138af…` fee=300000 | pancake_v3 `0xde6f49cd…` | 52705665 / 52705695 | +4.61% / +4.61% | 900 | 0 | 是 | V 0.52 | V 58.88 / B 68.37 | 0.000 |
| 89 | ILY/USDC | uniswap_v4 `0xd92138af…` fee=300000 | pancake_v3 `0xde6f49cd…` | 52706715 / 52706745 | -3.41% / -3.41% | 450 | 0 | 是 | V 0.52 | V 61.28 / B 70.79 | 0.000 |
| 90 | MOVR/USDC | uniswap_v4 `0xe6c59b54…` fee=59999 | pancake_v3 `0x9f4f159a…` | 52510904 / 52510934 | -1.19% / -1.19% | 900 | 1 | 是 | V 4,009.91 | V 6.95 / B 2.21 | 0.000 |
| 91 | Surplus/WETH | uniswap_v4 `0xae9cdf7e…` fee=900 | uniswap_v3 `0xbcf23f30…` | 52740439 / 52740469 | -1.41% / -1.41% | 2700 | 0 | 是 | V 24,546.56 | V 77,795.90 / B 20,384.02 | 0.948 |
| 92 | MOCK/WETH | uniswap_v3 `0x80846832…` fee=500 | uniswap_v3 `0x4c0db0d5…` | 52509110 / 52509140 | -11.79% / -11.79% | 9450 | 0 | 是 | V 1.11 / B 1.11 | V 0.84 / B 0.84 | 0.002 |
| 93 | TEST/WETH | uniswap_v3 `0xc5f787a4…` fee=3000 | uniswap_v3 `0x77e5416e…` | 52738776 / 52738806 | +32825525781642414239567325914860467891623428096.00% / +32825525781642414239567325914860467891623428096.00% | 300 | 0 | 否 | V 0.00 / B 2.50 | V 7.61 / B 0.88 | n/a |
| 94 | TEST/WETH | uniswap_v3 `0xc5f787a4…` fee=3000 | uniswap_v3 `0x77e5416e…` | 52739376 / 52739406 | -100.00% / -100.00% | 9750 | 0 | 否 | V 0.00 / B 0.01 | V 7.23 / B 0.51 | n/a |
| 95 | ILY/USDC | uniswap_v4 `0xc777f0a5…` fee=604700 | pancake_v3 `0xde6f49cd…` | 52696459 / 52696489 | -61.72% / -43.72% | 450 | 10 | 是 | V 0.53 | V 64.25 / B 73.22 | 0.201 |
| 96 | ILY/USDC | uniswap_v4 `0x2713be27…` fee=197870 | pancake_v3 `0xde6f49cd…` | 52697689 / 52697719 | +7.24% / +23.51% | 2850 | 6 | 否 | V 0.00 | V 67.81 / B 80.97 | 0.000 |
| 97 | ILY/USDC | uniswap_v4 `0x2713be27…` fee=197870 | pancake_v3 `0xde6f49cd…` | 52700689 / 52700719 | -10.17% / -10.17% | 5550 | 2 | 是 | V 23.96 | V 59.20 / B 72.54 | 0.052 |
| 98 | ILY/USDC | uniswap_v4 `0x2713be27…` fee=197870 | pancake_v3 `0xde6f49cd…` | 52706689 / 52706719 | -8.89% / -8.89% | 1650 | 1 | 是 | V 25.91 | V 61.28 / B 70.79 | 0.041 |
| 99 | Surplus/WETH | uniswap_v4 `0xb7c6f05f…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52763701 / 52763731 | -8.36% / -8.36% | 450 | 1 | 是 | V 279,976.02 | V 79,489.80 / B 22,015.23 | 123.399 |
| 100 | Surplus/WETH | uniswap_v4 `0xb7c6f05f…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52764901 / 52764931 | +4.26% / +4.25% | 3300 | 0 | 否 | V 0.00 | V 78,450.18 / B 20,683.13 | 0.000 |
| 101 | Surplus/WETH | uniswap_v4 `0xb7c6f05f…` fee=1000 | uniswap_v3 `0xbcf23f30…` | 52768651 / 52768681 | -2.53% / -1.95% | 3900 | 0 | 否 | V 0.00 | V 74,552.18 / B 23,293.63 | 0.000 |
| 102 | Basecat/WETH | uniswap_v4 `0xafbc1a49…` fee=1000 | uniswap_v3 `0xf79478d5…` | 52696785 / 52696815 | +1.36% / +1.36% | 3600 | 0 | 是 | V 8,574.07 | V 142,762.44 / B 21,142.35 | 0.368 |

## 样本完整地址与证据定位（spread_samples_S.jsonl 每行 = 一条样本，按 sample_id 顺序）

| # | 新池地址（V4 为 poolId） | 参考池地址 | 区间块（arb_check.interval_blocks） | 服务端点 A |
|---|---|---|---|---|
| 1 | `0x72f317dac652927da5bf4d972ffa66ccbdee6b3b2d5624b4a7f5c57e37cbf7a1` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52697959–52698139 | base_drpc |
| 2 | `0x72f317dac652927da5bf4d972ffa66ccbdee6b3b2d5624b4a7f5c57e37cbf7a1` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52700209–52700539 | base_drpc |
| 3 | `0x72f317dac652927da5bf4d972ffa66ccbdee6b3b2d5624b4a7f5c57e37cbf7a1` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52703359–52706539 | base_blast |
| 4 | `0xc31e7f86c51f09642d42dc43ca9be10f4d96b15d2c47b2723b151cf130a7d16f` | `0x6cdcb1c4a4d1c3c6d054b27ac5b77e89eafb971d` | 52670792–52671422 | base_blast |
| 5 | `0xc31e7f86c51f09642d42dc43ca9be10f4d96b15d2c47b2723b151cf130a7d16f` | `0x6cdcb1c4a4d1c3c6d054b27ac5b77e89eafb971d` | 52671842–52672172 | base_tenderly |
| 6 | `0xc31e7f86c51f09642d42dc43ca9be10f4d96b15d2c47b2723b151cf130a7d16f` | `0x6cdcb1c4a4d1c3c6d054b27ac5b77e89eafb971d` | 52674992–52675922 | base_official |
| 7 | `0xc31e7f86c51f09642d42dc43ca9be10f4d96b15d2c47b2723b151cf130a7d16f` | `0x6cdcb1c4a4d1c3c6d054b27ac5b77e89eafb971d` | 52676942–52678022 | base_pocket |
| 8 | `0xa0eb27dab0d620221aafb2e50a759ddc2b29df35ad7fd72f130214e0515c538a` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52697938–52698118 | base_tenderly |
| 9 | `0xa0eb27dab0d620221aafb2e50a759ddc2b29df35ad7fd72f130214e0515c538a` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52699138–52700068 | base_pocket |
| 10 | `0xa0eb27dab0d620221aafb2e50a759ddc2b29df35ad7fd72f130214e0515c538a` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52700188–52700518 | base_tenderly |
| 11 | `0xa0eb27dab0d620221aafb2e50a759ddc2b29df35ad7fd72f130214e0515c538a` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52700638–52700968 | base_blast |
| 12 | `0xa0eb27dab0d620221aafb2e50a759ddc2b29df35ad7fd72f130214e0515c538a` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52701088–52701718 | base_official |
| 13 | `0xa0eb27dab0d620221aafb2e50a759ddc2b29df35ad7fd72f130214e0515c538a` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52702138–52702768 | base_blast |
| 14 | `0xa0eb27dab0d620221aafb2e50a759ddc2b29df35ad7fd72f130214e0515c538a` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52703338–52706368 | base_official |
| 15 | `0xa0eb27dab0d620221aafb2e50a759ddc2b29df35ad7fd72f130214e0515c538a` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52706638–52707418 | base_blast |
| 16 | `0x9c1dfbfc7ee701b2e582180e66024a98973a083b4f90db472be1d78994bd2ba5` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52697249–52707329 | base_tenderly |
| 17 | `0x1bf703c10e73be387c261d149d5f0e2edbfd9dc06d1eb2d15e6804b9bc475c6d` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52697336–52707116 | base_pocket |
| 18 | `0x5ce3100f32d75d71145b2a24bb9d79a7c7cc4ff49078654a91160925df34ada1` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52697580–52697760 | base_blast |
| 19 | `0x5ce3100f32d75d71145b2a24bb9d79a7c7cc4ff49078654a91160925df34ada1` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52698930–52699110 | base_drpc |
| 20 | `0x5ce3100f32d75d71145b2a24bb9d79a7c7cc4ff49078654a91160925df34ada1` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52699530–52700010 | base_official |
| 21 | `0x5ce3100f32d75d71145b2a24bb9d79a7c7cc4ff49078654a91160925df34ada1` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52700280–52700610 | base_official |
| 22 | `0x5ce3100f32d75d71145b2a24bb9d79a7c7cc4ff49078654a91160925df34ada1` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52700730–52700910 | base_pocket |
| 23 | `0x5ce3100f32d75d71145b2a24bb9d79a7c7cc4ff49078654a91160925df34ada1` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52701180–52701810 | base_drpc |
| 24 | `0x0acbba3a33a584a04050f82a16f8219343f997c8b55777bad1dfabc0053caeda` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52697999–52698179 | base_drpc |
| 25 | `0x0acbba3a33a584a04050f82a16f8219343f997c8b55777bad1dfabc0053caeda` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52698299–52698629 | base_pocket |
| 26 | `0x0acbba3a33a584a04050f82a16f8219343f997c8b55777bad1dfabc0053caeda` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52698899–52700579 | base_blast |
| 27 | `0x0acbba3a33a584a04050f82a16f8219343f997c8b55777bad1dfabc0053caeda` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52700699–52706279 | base_tenderly |
| 28 | `0x0acbba3a33a584a04050f82a16f8219343f997c8b55777bad1dfabc0053caeda` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52706699–52707179 | base_tenderly |
| 29 | `0xe86aa65071b704c83720384427d8c19c64193e7685c331002e8edfa70f317d50` | `0x9331f571f79d1e186a095c93756b5680a43932ac` | 52713143–52713323 | base_pocket |
| 30 | `0xe86aa65071b704c83720384427d8c19c64193e7685c331002e8edfa70f317d50` | `0x9331f571f79d1e186a095c93756b5680a43932ac` | 52713593–52713773 | base_drpc |
| 31 | `0xe86aa65071b704c83720384427d8c19c64193e7685c331002e8edfa70f317d50` | `0x9331f571f79d1e186a095c93756b5680a43932ac` | 52715693–52716473 | base_official |
| 32 | `0xe86aa65071b704c83720384427d8c19c64193e7685c331002e8edfa70f317d50` | `0x9331f571f79d1e186a095c93756b5680a43932ac` | 52720493–52720673 | base_blast |
| 33 | `0xe86aa65071b704c83720384427d8c19c64193e7685c331002e8edfa70f317d50` | `0x9331f571f79d1e186a095c93756b5680a43932ac` | 52720943–52721573 | base_official |
| 34 | `0x4e7b293bbae1581bb699f25bf1e217bf193c39a77db78dba4abe07c6ab336683` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52697052–52697232 | base_blast |
| 35 | `0x4e7b293bbae1581bb699f25bf1e217bf193c39a77db78dba4abe07c6ab336683` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52698552–52699032 | base_pocket |
| 36 | `0x4e7b293bbae1581bb699f25bf1e217bf193c39a77db78dba4abe07c6ab336683` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52700202–52700832 | base_pocket |
| 37 | `0x4e7b293bbae1581bb699f25bf1e217bf193c39a77db78dba4abe07c6ab336683` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52701252–52701582 | base_official |
| 38 | `0x4e7b293bbae1581bb699f25bf1e217bf193c39a77db78dba4abe07c6ab336683` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52702302–52702482 | base_blast |
| 39 | `0x4e7b293bbae1581bb699f25bf1e217bf193c39a77db78dba4abe07c6ab336683` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52702902–52704282 | base_drpc |
| 40 | `0x4e7b293bbae1581bb699f25bf1e217bf193c39a77db78dba4abe07c6ab336683` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52705002–52705482 | base_official |
| 41 | `0xcd2db302fb090ecddca091ee8b7224700b28413dfb7147a8d9b8365ae9ad0666` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52698385–52698565 | base_drpc |
| 42 | `0xcd2db302fb090ecddca091ee8b7224700b28413dfb7147a8d9b8365ae9ad0666` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52699585–52700065 | base_tenderly |
| 43 | `0xcd2db302fb090ecddca091ee8b7224700b28413dfb7147a8d9b8365ae9ad0666` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52700185–52700515 | base_pocket |
| 44 | `0xcd2db302fb090ecddca091ee8b7224700b28413dfb7147a8d9b8365ae9ad0666` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52700635–52701415 | base_drpc |
| 45 | `0xcd2db302fb090ecddca091ee8b7224700b28413dfb7147a8d9b8365ae9ad0666` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52701835–52702615 | base_tenderly |
| 46 | `0xcd2db302fb090ecddca091ee8b7224700b28413dfb7147a8d9b8365ae9ad0666` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52702885–52703065 | base_drpc |
| 47 | `0xcd2db302fb090ecddca091ee8b7224700b28413dfb7147a8d9b8365ae9ad0666` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52703335–52706515 | base_tenderly |
| 48 | `0xcd2db302fb090ecddca091ee8b7224700b28413dfb7147a8d9b8365ae9ad0666` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52706635–52707415 | base_drpc |
| 49 | `0xc401f9680041c92c3c99e0a53637d704aa236bd423c1061999663933a838d133` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52696851–52707381 | base_drpc |
| 50 | `0x775f43bd181e8abeeaf1ba3146cc7bf52ed4401cdfc93ae5e17279d478bc627b` | `0x7f670f78b17dec44d5ef68a48740b6f8849cc2e6` | 52683983–52685213 | base_pocket |
| 51 | `0xe6d895006b753a23c703f4faa3b6c578e6c985fb7c993f87f662820c54e713fd` | `0xc069bb46ba971c3bf5424fb505525db3006d8091` | 52504118–52504748 | base_official |
| 52 | `0xe6d895006b753a23c703f4faa3b6c578e6c985fb7c993f87f662820c54e713fd` | `0xc069bb46ba971c3bf5424fb505525db3006d8091` | 52504868–52505198 | base_official |
| 53 | `0xe6d895006b753a23c703f4faa3b6c578e6c985fb7c993f87f662820c54e713fd` | `0xc069bb46ba971c3bf5424fb505525db3006d8091` | 52505318–52505648 | base_pocket |
| 54 | `0xe6d895006b753a23c703f4faa3b6c578e6c985fb7c993f87f662820c54e713fd` | `0xc069bb46ba971c3bf5424fb505525db3006d8091` | 52505768–52510298 | base_drpc |
| 55 | `0xb1f4f5b1f144cbdc7bbb1cd27228041f7c0fc39b4e82f0546a8aee3b8ddad99d` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52588919–52590299 | base_blast |
| 56 | `0xb1f4f5b1f144cbdc7bbb1cd27228041f7c0fc39b4e82f0546a8aee3b8ddad99d` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52591019–52591499 | base_drpc |
| 57 | `0xb1f4f5b1f144cbdc7bbb1cd27228041f7c0fc39b4e82f0546a8aee3b8ddad99d` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52595969–52596149 | base_tenderly |
| 58 | `0xb1f4f5b1f144cbdc7bbb1cd27228041f7c0fc39b4e82f0546a8aee3b8ddad99d` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52597319–52598249 | base_pocket |
| 59 | `0xb1f4f5b1f144cbdc7bbb1cd27228041f7c0fc39b4e82f0546a8aee3b8ddad99d` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52598819–52599149 | base_pocket |
| 60 | `0xab231513f137202578d5f73c27d0985888d09bd66cb5984536e241c7ed5d72d8` | `0x01784ef301d79e4b2df3a21ad9a536d4cf09a5ce` | 52685271–52686651 | base_drpc |
| 61 | `0xab231513f137202578d5f73c27d0985888d09bd66cb5984536e241c7ed5d72d8` | `0x01784ef301d79e4b2df3a21ad9a536d4cf09a5ce` | 52689321–52689501 | base_pocket |
| 62 | `0xa38a3884ec64d843b06102104fbae7e5d4516d0ce9fa7f071bf7b5d900d3c0c2` | `0x22906596bd81f53f01d700ddbdb3935bac2e1446` | 52649149–52649329 | base_blast |
| 63 | `0xa38a3884ec64d843b06102104fbae7e5d4516d0ce9fa7f071bf7b5d900d3c0c2` | `0x22906596bd81f53f01d700ddbdb3935bac2e1446` | 52650049–52650229 | base_pocket |
| 64 | `0xa38a3884ec64d843b06102104fbae7e5d4516d0ce9fa7f071bf7b5d900d3c0c2` | `0x22906596bd81f53f01d700ddbdb3935bac2e1446` | 52651099–52651579 | base_official |
| 65 | `0xa38a3884ec64d843b06102104fbae7e5d4516d0ce9fa7f071bf7b5d900d3c0c2` | `0x22906596bd81f53f01d700ddbdb3935bac2e1446` | 52652899–52653229 | base_blast |
| 66 | `0xa38a3884ec64d843b06102104fbae7e5d4516d0ce9fa7f071bf7b5d900d3c0c2` | `0x22906596bd81f53f01d700ddbdb3935bac2e1446` | 52657099–52657279 | base_official |
| 67 | `0xa38a3884ec64d843b06102104fbae7e5d4516d0ce9fa7f071bf7b5d900d3c0c2` | `0x22906596bd81f53f01d700ddbdb3935bac2e1446` | 52658749–52658929 | base_drpc |
| 68 | `0x19e2c0b21a6967bc1563d7eba8b80b1284c0fc4f564a30e5a93dbd0101a7b503` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52604578–52606858 | base_official |
| 69 | `0x19e2c0b21a6967bc1563d7eba8b80b1284c0fc4f564a30e5a93dbd0101a7b503` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52607128–52609108 | base_blast |
| 70 | `0x19e2c0b21a6967bc1563d7eba8b80b1284c0fc4f564a30e5a93dbd0101a7b503` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52609678–52609858 | base_tenderly |
| 71 | `0x19e2c0b21a6967bc1563d7eba8b80b1284c0fc4f564a30e5a93dbd0101a7b503` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52609978–52610158 | base_drpc |
| 72 | `0xd0dbcca321fd1c29da0e656b2a5251c084fd24614dae67b7ebbb705cecc6c7d4` | `0x061689efca81416c3ea5c9d087264a6273225bdb` | 52769434–52770214 | base_blast |
| 73 | `0xd0dbcca321fd1c29da0e656b2a5251c084fd24614dae67b7ebbb705cecc6c7d4` | `0x061689efca81416c3ea5c9d087264a6273225bdb` | 52770334–52772014 | base_official |
| 74 | `0xd0dbcca321fd1c29da0e656b2a5251c084fd24614dae67b7ebbb705cecc6c7d4` | `0x061689efca81416c3ea5c9d087264a6273225bdb` | 52774234–52774714 | base_blast |
| 75 | `0xd0dbcca321fd1c29da0e656b2a5251c084fd24614dae67b7ebbb705cecc6c7d4` | `0x061689efca81416c3ea5c9d087264a6273225bdb` | 52775284–52775914 | base_drpc |
| 76 | `0xd0dbcca321fd1c29da0e656b2a5251c084fd24614dae67b7ebbb705cecc6c7d4` | `0x061689efca81416c3ea5c9d087264a6273225bdb` | 52779334–52779964 | base_official |
| 77 | `0x2e58afd082e1c96b189385239367d59942006851785d13ca61bfec99759d3a08` | `0x04d25d8f94a2018f8ddde1e7941c625fa1a2c7ce` | 52571682–52572462 | base_drpc |
| 78 | `0xa36ff507a9b162ff267f64ab35764710b6aab7ff689cd69f1305dffceaca2ce8` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52707822–52714902 | base_drpc |
| 79 | `0xa36ff507a9b162ff267f64ab35764710b6aab7ff689cd69f1305dffceaca2ce8` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52715022–52718502 | base_drpc |
| 80 | `0xc9165922c3b1ac22fc14e810f28580140fdabe89159953c98f6aca73d25afdc3` | `0x2df380544b88adb3ad0a94100dcc45fd705aae2d` | 52620718–52630048 | base_blast |
| 81 | `0xeff705342b412da9a08471ce478c1d02c024fc8359c37dfff569bc49a7e6bb14` | `0xf79478d5a6bae4546f7e489e80b2fc690b558944` | 52652864–52653044 | base_drpc |
| 82 | `0xeff705342b412da9a08471ce478c1d02c024fc8359c37dfff569bc49a7e6bb14` | `0xf79478d5a6bae4546f7e489e80b2fc690b558944` | 52653614–52654844 | base_blast |
| 83 | `0xeff705342b412da9a08471ce478c1d02c024fc8359c37dfff569bc49a7e6bb14` | `0xf79478d5a6bae4546f7e489e80b2fc690b558944` | 52655264–52655444 | base_drpc |
| 84 | `0x5e2a0f9dbf140499e5b12c07af61765dc518a94ea7e9350fe776b58eb79d3836` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52697257–52707637 | base_tenderly |
| 85 | `0xd92138af867706514a5c06df4d3473bc3242a798a9c06d040106d7c724bb73e3` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52696665–52696995 | base_blast |
| 86 | `0xd92138af867706514a5c06df4d3473bc3242a798a9c06d040106d7c724bb73e3` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52701915–52702695 | base_drpc |
| 87 | `0xd92138af867706514a5c06df4d3473bc3242a798a9c06d040106d7c724bb73e3` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52702965–52703145 | base_official |
| 88 | `0xd92138af867706514a5c06df4d3473bc3242a798a9c06d040106d7c724bb73e3` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52705665–52706595 | base_blast |
| 89 | `0xd92138af867706514a5c06df4d3473bc3242a798a9c06d040106d7c724bb73e3` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52706715–52707195 | base_drpc |
| 90 | `0xe6c59b54dc739fe7cc21cfe7b43fba8f9f044cdea8e15a64a68b4bb0a37308d2` | `0x9f4f159aca5c6dc3d55c3bb6fb4cbf8a0e4f2ba8` | 52510904–52511834 | base_blast |
| 91 | `0xae9cdf7ead2a4967b9fe99331b86b3ee55ed96cc31cc0abb4b450f96fb8ce4c7` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52740439–52743169 | base_blast |
| 92 | `0x80846832e711c4a39efe38e260d2dc8cb3e97543` | `0x4c0db0d5ce886eb879a2f89c3b1f56f4e8dfa5dc` | 52509110–52518590 | base_tenderly |
| 93 | `0xc5f787a43fdb26ef8fbcbbe52ba076b2f17cfd31` | `0x77e5416ee05c7cee5294041bf40e99ef30692061` | 52738776–52739106 | base_tenderly |
| 94 | `0xc5f787a43fdb26ef8fbcbbe52ba076b2f17cfd31` | `0x77e5416ee05c7cee5294041bf40e99ef30692061` | 52739376–52749156 | base_tenderly |
| 95 | `0xc777f0a5f9e6a0056d59b8c6f124b572be7f9bdd143362e393bd05d124891519` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52696459–52696939 | base_drpc |
| 96 | `0x2713be27261b7ec958a7f00936b6933c8dfad60e22399c70aa43f066c6da9779` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52697689–52700569 | base_drpc |
| 97 | `0x2713be27261b7ec958a7f00936b6933c8dfad60e22399c70aa43f066c6da9779` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52700689–52706269 | base_drpc |
| 98 | `0x2713be27261b7ec958a7f00936b6933c8dfad60e22399c70aa43f066c6da9779` | `0xde6f49cd3852883747dbe7b54eaecb044f422984` | 52706689–52708369 | base_drpc |
| 99 | `0xb7c6f05fc6c37e4c7abf658dbbf3daa919318907d74b553baaaa928dc8b75ca7` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52763701–52764181 | base_drpc |
| 100 | `0xb7c6f05fc6c37e4c7abf658dbbf3daa919318907d74b553baaaa928dc8b75ca7` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52764901–52768231 | base_drpc |
| 101 | `0xb7c6f05fc6c37e4c7abf658dbbf3daa919318907d74b553baaaa928dc8b75ca7` | `0xbcf23f30a90f6d7c288facdc932ff8f8b68b0f30` | 52768651–52772581 | base_blast |
| 102 | `0xafbc1a492e64e5e51599e54cabcd5d4e329179474aaf2e26d1b16f5c5d825242` | `0xf79478d5a6bae4546f7e489e80b2fc690b558944` | 52696785–52700415 | base_blast |

## 样本独立复核与分桶（verify_samples.json）

- 独立重算（不 import 主脚本，仅用样本内原始返回值 + token_meta.json）：样本 102；价格/偏离不一致 0；采样间隔≠30 块 0；符号/阈值不符 0；持续点不符 0；套利核查不符 0

| 分桶（对 block A 的原始值做算术分组，不含原因推断） | 样本数 | 不同新池 | 不同交易对 |
|---|---|---|---|
| all_spec_samples | 102 | 32 | 15 |
| new_pool_liquidity_zero_at_block_a | 11 | 9 | 3 |
| new_pool_liquidity_gt0 | 91 | 27 | 14 |
| gt0_and_inrange_virtual_quote_ge_100usd | 57 | 20 | 12 |
| gt0_and_inrange_virtual_quote_ge_1000usd | 45 | 17 | 11 |
| gt0_and_inrange_virtual_quote_ge_10000usd | 17 | 7 | 4 |
| fees_known_both | 90 | 28 | 11 |
| gt0_and_dev_exceeds_nominal_fees_both_pools | 33 | 14 | 7 |
| gt0_depth_ge_1000usd_and_dev_exceeds_nominal_fees | 28 | 10 | 5 |

| 毛利估算分桶（**估算，非实测**：fee-less 恒定乘积模型，yeff=yA·yB/(yA+yB)，profit≈yeff·(√(1+d')−1)²，d'=ref/new−1；不计费率/gas/tick 边界） | 样本数 | 不同新池 | 不同交易对 |
|---|---|---|---|
| 估算毛利 ≥ 0.5 USD | 15 | 9 | 6 |
| 估算毛利 ≥ 1 USD | 5 | 5 | 3 |
| 估算毛利 ≥ 5 USD | 2 | 2 | 1 |
| 估算毛利 ≥ 10 USD | 2 | 2 | 1 |
| 估算毛利 ≥ 100 USD | 1 | 1 | 1 |

- 估算毛利汇总（可估算 99 条）：中位 0.0414 USD；最大 123.40 USD；合计 158.27 USD

- 各交易对样本数：ILY/USDC 45；Surplus/WETH 20；Basecat/USDC 6；ICNT/USDC 5；boar/USDC 5；AERO/USDC 4；BTN/USDC 4；Basecat/WETH 4；VVV/WETH 2；TEST/WETH 2；AERO/WETH 1；SOL/USDC 1；XDP/USDC 1；MOVR/USDC 1；MOCK/WETH 1

## RPC 用量（rpc_log.jsonl）

- 日志行数 23,573（含 llama 价格行 103）；早期版本对 HTTP-400 型 JSON-RPC 错误曾重复记一行，已折叠 372 行；RPC 请求数（折叠后，不含 llama）= 23,098 / 预算 60,000

- base_blast: {'ok': 3435, 'http_error': 5}
- base_drpc: {'ok': 3538, 'http_error': 3}
- base_nodies: {'ok': 1460, 'rpc_error': 1}
- base_official: {'ok': 3538, 'http_error': 52}
- base_pocket: {'ok': 4524, 'http_error': 369, 'rpc_error': 234}
- base_publicnode: {'ok': 2, 'http_error': 1}
- base_tenderly: {'ok': 5916}
- blockpi: {'http503': 4}
- llama: {'ok': 103}
- meowrpc: {'ok': 1, 'rpcerr': 3}
- nodies: {'ok': 2, 'rpcerr': 2}
- omniatech: {'http521': 4}
- tenderly: {'ok': 3, 'rpcerr': 1}
