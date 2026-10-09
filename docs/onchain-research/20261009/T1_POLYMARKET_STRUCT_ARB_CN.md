# T1：Polymarket 结构性套利实测（只读）

状态：PARTIAL（前台样本 36 个快照/约 35 分钟已完成；24h 后台采集器运行中，数据尚未纳入本报告）
采样窗口：2026-10-09 05:53:20Z – 06:27:50Z，36 个快照，中位间隔 60.3 s，无错误。
脚本：`tools/onchain_research/pm_arb_scan.py`（stdlib，只读公共端点）。数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T1/`（`fg30/` 前台样本、`fg30_analysis.json` 统计、`handcheck.txt` 手工核对、`bg24h/` 后台采集）。

## 0. 结论先行

1. 能"几分钟内回本"的结构性套利（MERGE / SPLIT / negRisk 转换 NR_CONV / NR_MINT）：本样本窗口内 **净利 >= $0.01 的次数为 0**。MERGE、SPLIT 最优顶档边际始终为负（最大 -0.001/组，即 YES+NO 价差之和 >= 1.001）。毛边际为正的仅 NR_CONV/NR_MINT 共 72 次观测（2 个事件，最大 +0.006/组），被 taker 费（0.04×p(1-p)/股/腿）完全吃掉，净值为负。
2. 唯一在费后仍为正的是 **NR_YES（买入互斥事件全部 YES，持有到结算，标注 CAPITAL_LOCK）**：只有 1 个事件（Hormuz 通航恢复月份，费率 0），36/36 快照全程存在，净 $0.1488，占用资金 $115.57（0.13%），需等事件结算，年化无意义。
3. **≤ $300 资金下，样本内没有任何"快速回本且费后为正"的结构性套利。** 唯一费后为正的是上述锁仓单（$115.57 → +$0.149，且结算时间/裁决风险未折价）。不得据此外推月收益。
4. 与用户经验吻合：本窗口观测不到可稳定捕获的结构性 edge；机器人收益更可能来自返佣/奖励（见 §1.5），但我们没有测量这部分，对其规模 UNKNOWN。

## 1. 案头核查（来源 URL）

### 1.1 费率（https://docs.polymarket.com/trading/fees）
- 公式：`fee = C × feeRate × p × (1-p)`，USDC/pUSD 计，撮合时收取；maker 不收费。taker 费率：Crypto 0.07；Sports/Economics/Culture/Weather/Other 0.05；Finance/Politics/Mentions/Tech 0.04；Geopolitics 0。
- 实测 Gamma 市场对象含 `feesEnabled`、`feeSchedule{rate,exponent,takerOnly,rebateRate}`，脚本逐市场读取（例：Lula 市场 rate 0.04，exponent 1；Hormuz 市场费率 0）。
- 文档未提及 split/merge/convert 的 Polymarket 手续费；Polygon gas 未计入。

### 1.2 CTF split/merge（https://docs.polymarket.com/trading/ctf/overview）
- 文档（Protocol V2，抵押品为 pUSD）：split = pUSD 换一对 YES+NO；merge = YES+NO 换回 pUSD；标准二元市场用 CtfCollateralAdapter，negRisk 市场用 NegRiskCtfCollateralAdapter，Router 为公共入口。文档页未写 `splitPosition/mergePositions` 函数名，也未写费用。

### 1.3 NegRiskAdapter convertPositions
- 文档页 https://docs.polymarket.com/advanced/neg-risk ：任一市场的 1 份 NO 可转换为"其他每个市场各 1 份 YES"。
- 合约源码 https://raw.githubusercontent.com/Polymarket/neg-risk-ctf-adapter/main/src/NegRiskAdapter.sol（经 WebFetch 摘要，非逐行核对）：对 indexSet 中 n 个 NO 持仓，销毁各 `_amount`；对不在 indexSet 的每个问题，转出 `amountOut` 份 YES；**n>1 时另返 (n-1)×amountOut 抵押品，n<=1 不返抵押**；`feeBips`（市场级）从抵押与 YES 中扣，默认值 UNKNOWN，本研究按 0 处理。
- 因此：买全部 n 个 NO 并转换 = 即时收 (n-1) 抵押（NR_CONV）；买 1 个 NO_i 转换 = 得到其余 n-1 个 YES，可直接挂买单卖出（NR_MINT，"YES 买价和 > 1 的即时铸造路径"，已按此验证）。n≥2 的混合子集未扫描。
- 增强型事件（negRiskAugmented / negRiskOther）带未列出的占位结果：NR_YES 不适用（集合不穷尽），NR_CONV/NR_MINT 标 `_AUG`，视为下界（占位 YES 额外价值不计）。

### 1.4 速率限制、订单类型、tick（https://docs.polymarket.com/api-reference/rate-limits ，/trading/orders/create）
- IP 限速/10 s：CLOB `/book` 1500，`/books` 500，`/prices` 500；Gamma `/events` 500，`/markets` 300，列表合计 900；超限为节流（排队）而非立即拒绝。本扫描：约 35 次 `/books`（每批 400 token）+ 约 55 次 Gamma 翻页 / 刷新周期，远低于限制，8 线程并发。
- 订单类型：GTC、GTD（到期至少 3 分钟后，提前 1 分钟失效）、FOK（要么全成要么不成，市价类）、FAK（吃可用深度，余量取消，SDK 默认）；post-only 若会立即成交则拒绝。
- tick：0.1/0.01/0.005/0.0025/0.001/0.0001，随市场变化（`tick_size_change` 事件）；最小下单量由 `min_order_size` 给出（实测普遍 5 股）。
- 其他实测：Gamma `/events` 的 offset 超过约 2000 返回 422，须用 `/events/keyset`；活跃未关闭市场共约 36.6 万个（多为无流动性死市场）；默认 Python UA 被 403，需自定义 UA。

### 1.5 返佣与奖励（补充任务）
- **Maker 返佣**（https://docs.polymarket.com/market-makers/maker-rebates）：吃单被成交的 maker 按 `C×feeRate×p(1-p)` 计"等效费"，按市场内份额瓜分当日返佣池；池占 taker 费比例：Crypto 20%、Sports 15%、其余收费类别 25%，Geopolitics 无费无池；**每日支付 pUSD，累计 < $1 不发**；比例可由平台随时调整。
- **Taker 返佣**（https://docs.polymarket.com/programs/taker-rebates ，2026-05-28 上线）：加权成交量 wV = 成交量 × (1-入场价) × 类别权重（Sports 1.0；Politics/Finance/Mentions/Tech 1.3；Economics/Culture/Weather/Other 1.7；Crypto 2.3；Geopolitics 0）；按 30 天 wV 分七档：Bronze $2k 3%，Silver $20k 8%，Gold $200k 18%，Platinum $1M 32%，Diamond $4M 44%，Obsidian $10M 50%；升档一次性奖金 $10/$50/$250/$1500/$7500/$25000；每日 UTC 午夜 pUSD 结算，$1 起付，只对升档后的交易生效，仅 taker 计入。返佣是**自己所付 taker 费的百分比**，所以不会把费后为负的套利变成正（Bronze 仅退 3%）。
- **流动性奖励**（https://docs.polymarket.com/market-makers/liquidity-rewards）：挂单 maker 自动参与；每个奖励市场自带最小挂单量与最大价差；得分 S=((v-s)/v)²·b，双边报价加成，中间价在 0.10–0.90 时单边得分除以 c=3，之外必须双边；每分钟随机采样一次，一个 epoch = UTC 日（最多 1440 样本）；按得分份额分市场奖励池；每日 UTC 午夜直接发到 maker 地址，**不足 $1 不发**。Gamma 市场字段含 `clobRewards`、`rewardsMinSize`、`rewardsMaxSpread`（例：Lula 市场 rewardsMinSize 150、maxSpread 6.5）。文档注明 8 月的 Crypto TWAP $1M 奖励计划已结束。
- 我们没有测量这些项目的实际收益规模：UNKNOWN。

### 1.6 学术估计
- arXiv 2508.03474《Unravelling the Probabilistic Forest: Arbitrage in Prediction Markets》（Saguillo 等）。摘要原文："We find a realized estimate of 40 million USD of profit extracted."（https://arxiv.org/abs/2508.03474）。摘要未给出时间区间，也未区分 Market Rebalancing 与 Combinatorial 两类；该数字是基于链上历史订单簿的估计，且时间早于现行费率体系（本报告 §1.1 的费用 / 返佣机制 2026 年才引入），不可用于今天。

## 2. 方法

- 枚举：Gamma `/events/keyset`（active、非 closed，按 24h 成交量降序，遇整页 24h 量为 0 即停），每 15 个快照刷新；市场须 `acceptingOrders`、`enableOrderBook`、`liquidityClob >= 500`。**宇宙限制：6746 个市场 / 823 个 negRisk 事件 / 13,492 本订单簿（占全部活跃市场的小部分，低流动性长尾未扫）。** 若 negRisk 事件有被过滤的兄弟市场（未关闭或 Yes 价 >= 0.01），整个事件不做 NR 类扫描。
- 订单簿：CLOB `POST /books` 每批 400 token（同事件 token 同批），单次全量约 8.4 s，故各腿之间最大时间偏差约数秒（非严格同时）。
- 计算：对每个组合做逐档深度推进，边际 = 常数 + Σ(卖：p-fee；买：-(p+fee))，边际 > 0 时继续吃档；要求总组数 >= 最大 `orderMinSize`（5）；只用挂单。报告"毛利"= 同一路径不计费的深度推进，"净利"= 计 taker 费。类型：MERGE、SPLIT、NR_YES（CAPITAL_LOCK）、NR_CONV、NR_MINT（以及 `_AUG` 下界版）。净利 >= $0.01 才计入分布。
- 费用假设：taker 费按每腿每股 `rate×(p(1-p))^exp`；split/merge/convert 的链上 gas、适配器 feeBips 未计（UNKNOWN，会让净利更差）。

## 3. 手工核对（`handcheck.txt`，2026-10-09 ~05:40Z）

1. Lula 二元市场：YES bid 0.13 / ask 0.14，NO bid 0.86 / ask 0.87 → askY+askN = 1.01，bidY+bidN = 0.99，无 MERGE/SPLIT，与扫描器一致。
2. Hormuz 事件（4 个互斥结果，费率 0）：YES ask 0.036 + 0.052 + 0.077 + 0.83 = 0.995 < 1，顶档毛边际 0.005，扫描器 `top_gross = 0.005`；深度推进 115.72 组、净 $0.1488，一致。
3. UK 首相人数事件（3 个结果，费率 0.04）：ΣNO ask = 0.12 + 0.88 + 0.998 = 1.998 < n-1 = 2，毛边际 0.002；taker 费 0.04×(0.12×0.88 + 0.88×0.12 + 0.998×0.002) = 0.00853，净 = 0.002 - 0.00853 = -0.0065，扫描器 `top_net = -0.00653`，一致，故为负。

## 4. 前台样本结果（36 个快照）

| 类型 | 净利 >= $0.01 的次数 | 毛 >0 且被费用/最小量吃掉 | 说明 |
|---|---|---|---|
| MERGE（YES+NO 卖价和 < 1） | 0 | 0 | 最优顶档边际 -0.001/组 |
| SPLIT（YES+NO 买价和 > 1） | 0 | 0 | 同上 |
| NR_YES（锁仓到结算） | 36（1 个事件） | 109 次（4 个事件，最大毛 $4.84，占资金 $555） | 见下 |
| NR_CONV（即时） | 0 | 72 次（2 个事件，最大毛 $5.15，占资金 $5141） | 费后为负 |
| NR_MINT（即时） | 0 | 72 次（同 2 事件） | 费后为负 |
| `_AUG` 版 | 0 | 0 | 顶档边际 -0.138 |

NR_YES（CAPITAL_LOCK）唯一净正者：Hormuz 通航恢复月份事件，净利 p50 = p90 = max = $0.1488（毛同），可执行 115.72 组，资金 $115.57，类别 Oil，费率 0；持续性 = 36/36 个相邻快照连续（>= 35 分钟，对延迟不敏感，因为没人去取）；前 10 名所需总资金 $115.57（仅 1 个）。
被费用吃掉的 NR_YES：Likud 席位、OpenAI IPO 市值、美联储降息次数、Waymo 城市数（顶档毛边际最大 0.027/组，但需占用 $5–$555 才得到 $0.02–$4.84 毛）。

分布（净 >= 0.01）：仅一个类型有数据，所以 p50/p90/max 同为 $0.1488。其他类型样本数为 0，分布 UNKNOWN。

## 5. ≤ $300 资金时是否费后存活
- 即时回本类（MERGE/SPLIT/NR_CONV/NR_MINT）：0 个存活（样本内）。
- 锁仓类：Hormuz 一个，$115.57 → +$0.149（0.13%），需持有到结算，且承担裁决/提前结算风险；对于做市机器人这种资金周转模式，没有实际价值。
- 返佣/奖励不会改变上面的结论：taker 返佣是自己费用的 3–50%（且在 $2k wV 才开始），maker 路径本身要求挂单被成交。

## 6. 局限
- 只有约 35 分钟、36 个快照、单一日内时段，无法推断周/月分布，也无法推出月收入；24h 采集器结果待之后补入。
- 宇宙过滤（`liquidityClob >= 500`、24h 有成交）会漏掉低流动性长尾，那里可能有更大价差但容量极小。
- 多本订单簿成交**非原子**：腿风险、部分成交（NR_CONV 要同时吃 n 本簿）；订单簿获取各腿相隔数秒；60 s 采样看不到 < 60 s 的机会（"持续 1 个快照"仅表示 >= 0 s ，不是下界）。
- 未计 Polygon gas、转换 feeBips（UNKNOWN）、结算延迟；NR_YES 假设事件集合穷尽且无争议。
- 文档与实际可能快速变化（用户经验：8/18–19 的机制 2 天内失效），本报告仅代表 2026-10-09 状态。

## 7. 后台采集器
- PID 文件：`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T1/collector.pid`（启动时 PID 21380），24 h 后自动退出，输出 `bg24h/snap_*.jsonl`（每快照约数 KB，远低于 5 GB）。
- 停止：`kill $(cat "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T1/collector.pid")`
- 分析：`python3 tools/onchain_research/pm_arb_scan.py --analyze "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T1/bg24h"`
