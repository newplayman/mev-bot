# T5：Morpho Blue 新链清算竞争测量（Robinhood Chain 优先）

- 日期：2026-10-09（数据抓取 ≈05:21Z；仓位快照 05:25Z；链上 eth_call 在 ≈05:30–06:10Z）
- 状态：TASK_STATUS = DONE_WITH_CAVEATS（见 §7 风险）
- 只读：未签名/未发交易/未登录远程机器；**未连接任何 RH sequencer feed / websocket**；RH 仅 HTTP JSON-RPC，≤1.8 rps；Morpho GraphQL ≤1 rps；其他链 ≤1.8 rps；未用用户 key，未用 Alchemy。
- 原始数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T5/raw/`（约 17 MB，远低于 5 GB）
- 代码：`tools/onchain_research/t5_gql.py / t5_fetch.py / t5_analyze.py / t5_positions.py / t5_health.py / t5_rpc.py / t5_latency.py / t5_feed.py / t5_tick.py`

## 0. 口径（务必先读）

| 项 | 口径 |
|---|---|
| 事件源 | Morpho 官方 GraphQL `marketTransactions(type_in:["Liquidation"], timestamp_gte=now-90d)`，`https://api.morpho.org/graphql`，抓取时间戳存于 `liq_<chain>.json: fetched_at` |
| 窗口 | 请求 90 天；各链实际有事件的跨度见表（RH 首个清算 2026-07-16，故窗口 84.7 天） |
| repaid USD | `repaidAssets / 10^decimals × 抓取时 loanAsset.priceUsd`（**当前价，非事件时刻价**；loan 多为稳定币，WLD/WHYPE 作 loan 的行有偏差） |
| 清算人毛利（gross bonus） | **推导值** = repaid USD × (LIF−1)，`LIF = min(1.15, 1/(1−0.3×(1−LLTV)))`（Morpho 协议常量公式）。**不含**：兑换滑点、gas、L1 数据费、闪电贷费、坏账封顶。未用 seized×价格直接计算 |
| 净利 | **全部 UNKNOWN**（未逐笔核对 swap 输出）。下文凡称“毛利”均为 gross |
| 清算人地址 | API 的 `data.liquidator` = 调用 `liquidate` 的合约/账户（msg.sender）。tx.from 仅对延迟样本核对 |
| API 缺口 | World 总数 5597 / 实取 5474；Base 3225 / 3147（分页返回少于计数，约 1.5–2.4% 缺失）。RH、HyperEVM、Katana、Monad 取全（total=items） |
| 覆盖链 | API `chains` 返回：Ethereum, Base, Katana(747474), HyperEVM(999), Arbitrum, Polygon, Unichain, OP, World(480), Monad(143), Stable(988), Tempo(4217), **Robinhood Chain(4663)**, Arc(5042)。**Pharos 不在 API 内 → UNKNOWN（未测）** |

## 1. 分链表（90 天窗口内，gross）

| 链 | chainId | 事件数 | 有效窗口(天) | 事件/天 | repaid USD 合计 | 毛利 USD 合计 | 毛利 $/天 | 清算人数 | top1 占比(笔数/毛利) | top3 占比(笔数/毛利) | 坏账事件(USD) | 规模 p50/p90/max (USD) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Robinhood** | 4663 | 432 | 84.7 | 5.1 | 666,706 | 84,969 | **1,003** | **101** | 20.8% / 27.2% | 44.7% / 49.9% | 4 (23,774，其中 1 笔 NOTHING 抵押占 23,773) | 145 / 4,937 / 31,629 |
| HyperEVM | 999 | 842 | 89.1 | 9.5 | 3,474,524 | 115,666 | 1,298 | 60 | 39.0% / 48.3% | 66.9% / 83.0% | 11 (7) | 4.7 / 1,544 / 632,555 |
| World | 480 | 5,474(缺~2%) | 89.9 | 60.9 | 78,730 | 5,560 | 62 | 26 | 38.0% / 50.6% | 66.4% / 97.3% | 75 事件 (0 USD，dust) | 0.11 / 0.94 / 22,166 |
| Katana | 747474 | 63 | 89.8 | 0.7 | 659 | 29 | 0.3 | 14 | 28.6% / 28.4% | 57.1% / 69.4% | 6 (0) | 6.2 / 23 / 96 |
| Monad | 143 | 10 | 56.1 | 0.18 | 79,664 | 2,450 | 43.7（单笔 YZM 占 1,885） | 9 | 20% / 76.9% | 40% / 99.9% | 0 | 17 / 72,029 / 72,029 |
| Arc | 5042 | 2 | 0.6（仅 10-08 两笔） | n/a | 9 | 0 | 0 | 2 | — | — | 0 | 7.9 |
| Tempo | 4217 | **0** | — | 0 | 0 | 0 | 0 | 0 | — | — | — | — |
| Pharos | — | **UNKNOWN**（API 未覆盖） | | | | | | | | | | |

要点：
- 大小与 DefiLlama 的 TVL 完全脱节：RH 借款 $479M 但 90 天清算 repaid 仅 $0.67M；World 事件最多（61/天）却几乎全是 <$1 的 dust（WLD/USDC 抵押清算，毛利 $62/天）。
- RH 近期在加速：最近 7 天 61 笔/毛利 $14.6k，14 天 196 笔/$47.6k，30 天 345 笔/$78.2k（即 85 天总毛利的 92% 在最近 30 天）。**是否持续 = UNKNOWN**，不外推月度。
- HyperEVM 在衰减：最近 14 天 21 笔/毛利 $654，30 天 77 笔/$2.7k；90 天毛利的 64% 来自 AVLT/USD₮0 一个市场（$74k，其中单一清算人 0xa3f5…贡献 $55.8k）。
- RH 毛利高度集中于一个市场：wsNET/USDG 371 笔、毛利 $81.9k（占 96.4%）；前 5 个自然日占总毛利 60.2%（45 个有事件的日子）。

### RH 抵押/借出资产构成（毛利前列，repaid USD）
wsNET/USDG 371 笔 $646,077 / 毛利 $81,897；PONS/USDG 15 笔 $18,704 / $2,785；NOTHING/USDG 3 笔；Index/USDG 5 笔；CASHCAT/USDG 13 笔（$21）；SPCX、COIN 各 1 笔（$21、$3）。loan 全部为 USDG。

## 2. RH 深度

### 2.1 市场（来源：GraphQL `markets(chainId_in:[4663])`，348 个市场，快照 05:21Z）
当前 TVL 集中在 4 个稳定币/收益币市场（LLTV 91.5%，均为 USDG 借款）：

| 市场(抵押/借) | LLTV | 预言机 | supply USD | borrow USD | 90d 清算数 |
|---|---|---|---|---|---|
| USDe/USDG | 91.5% | `0xE648…055f`（主/备切换型，见 2.2） | 352.4M | 319.8M | **0** |
| syrupUSDG/USDG | 91.5% | `0x152c…Ca91` ChainlinkOracleV2 | 133.3M | 119.6M | **0** |
| mGLO/USDG | 91.5% | `0xCb6E…f650` ChainlinkOracleV2 | 32.3M | 29.2M | **0** |
| spUSDG/USDG | 91.5% | `0xe694…c531` ChainlinkOracleV2 | 9.2M | 8.3M | 1（0 USD） |
| wsNET/USDG | 62.5% | `0xCDE9…5F16`（DEX pair 现货价型，见 2.2） | 0.89M | 0.82M | **370** |
| NVDA/USDG（unlisted） | 62.5% | `0xED29…b78c` 包装 Chainlink 喂价 | 0.69M | 0.69M | 0 |
| SPCX/GOOGL/AAPL/USDG（unlisted） | 62.5% | 同型 | 0.52M/0.26M/0.20M | 同 | 0 |
| PONS/USDG ×4 | 38.5–62.5% | ChainlinkOracleV2/Unknown | 0.03–0.05M | ~0.04M | 15 |

即：**$470M 借款池（4 个稳定币市场）90 天内几乎零清算；清算流量来自 <$1M 借款的 wsNET 市场**。

### 2.2 预言机与“美股开盘跳空”假设
1. **USDe/USDG（$320M 借款）**：`0xE648…` 是 EIP-1167 代理，实现 `0x6a16…a729` 是自定义“主/备预言机”（函数 `primaryPrice/backupOracle/deviationThreshold/challenge/heal/isChallenged/isPrimary`，由 `eth_call` 与 `getStorageAt` 读出）。当前主预言机 `0x68b6…e501` 是 Morpho ChainlinkOracleV2 **无喂价、固定 1:1**（`price()=1e24`，`SCALE_FACTOR` 同值）；备预言机 `0xcee0…94b0` 用 Chainlink 喂价 `0xd9b1…6c95`，当前价约为主价的 99.9%。`deviationThreshold`=0.5%（slot2 = 0x11c37937e08000 = 5e15），slot3=0xe100(57,600)、slot4=0x15180(86,400)（单位/语义**推断为秒的挑战/恢复延迟，未读源码核实 → 不确定**）。结论：该市场只有“备价偏离>0.5% → 有人 `challenge()` → 延迟后切备价”才会因价格而清算；且 `isChallenged=false, isPrimary=true`（当前）。
2. **美股代币抵押（NVDA/SPCX/GOOGL/AAPL/TSLA…）**：喂价为 Chainlink 风格的 `RHNVDA / USD`（`0x379e…9f15`，8 位小数）。我沿 `getRoundData` 回溯 120 轮（2026-09-22 13:45Z → 10-09 05:38Z，数据 `feed_nvda.jsonl`）：更新间隔 min/中位/p90/max = 60 s / 3,841 s / 28,629 s / 197,590 s；更新时刻集中在美东工作日 09:00–13:00（9–13 时共 75/120 笔），周末仅周日晚（20:00–23:09 ET）4 笔。**结论：该喂价是“交易时段 + 周日晚重开”型，非 24/7 连续**；周一开盘与周日重开存在价格跳变窗口（跳空风险成立的前提成立）。
3. **但实际跳空敞口很小**：美股代币市场合计借款约 $2.2M（均为 unlisted），所有仓位 HF≥1.10（NVDA 2 个仓位在 1.05–1.10 但借款仅 $18）。90 天内股票抵押的清算只有 5 笔、总 repaid <$35（NVDA 2、TSLA 1、SPCX 1、COIN 1）。**“美股开盘清算潮”在 RH 目前无资金规模支撑。**
4. **wsNET 预言机**：`0xCDE9…` 用 `pair()/getReserves()/index()/treasury()`，即由 DEX 池储备（现货）× 指数定价，属 OHM 式 rebase 代币；对应池 `0x59f9…5b54`（USDG/NET，储备 USDG 184,944 / NET 897）很浅 → 价格易被单笔大额 swap 推动。借款 APY 251%（`borrowApy=2.516`）。这两点共同解释了其清算高频。

### 2.3 清算时间分布（RH，432 笔，UTC 与美东）
- 按日：45 个活跃日，最大单日 51 笔；高峰日 09-11（51）、09-28（49）、09-27（32）、10-02（32）。
- UTC 小时（笔数/毛利$）：02h 36/7.9k、13h 43/8.2k、05h 31/7.2k、18h 31/5.2k、11h 28/8.3k；22–23h、00h、07h 最少（<10 笔）。ET 小时对应 −4（EDT）：ET 09 时（=UTC13）43 笔最多；ET 18–20 时最少。**无美股时段特征**，分布近乎全天。
- 星期（UTC，笔数/毛利$）：Fri 101/16.7k、Mon 95/17.5k、Sun 68/23.9k、Thu 46/5.7k、Tue 53/3.4k、Wed 25/3.0k、Sat 44/14.8k。（ET 口径：Mon 120/18.5k、Fri 91/14.9k、Sun 65/23.8k。）周末毛利占比不低（Sat+Sun 38.7k/85.0k=45.5%）→ 与 wsNET 24/7 现货预言机一致，而非美股开盘。

### 2.4 前瞻：当前借款仓位健康度（GraphQL `marketPositions`，1115 个仓位，05:25Z 快照）
HF = API `healthFactor`（>1 安全；HF 1.02 ≈ 不利价格变动 2%）：

| HF 区间 | 仓位数 | 借款 USD | 抵押 USD |
|---|---|---|---|
| <1（可清算） | 1 | 0 | 0 |
| 1.00–1.02（2% 内） | 59 | **168.2M** | 186.3M |
| 1.02–1.05（5% 内） | 48 | 155.8M | 175.5M |
| 1.05–1.10（10% 内） | 65 | 146.6M | 170.3M |
| ≥1.10 | 922 | 8.9M | 15.6M |

其中 2% 内的 $168M 几乎全是 USDe/USDG（26 个仓位 $121.8M）、syrupUSDG（23 个 $39.2M）、spUSDG（8 个 $7.3M）。最低 HF 例：USDe 仓位 1.00183（借 $1.37M）、spUSDG 1.0025（$1.25M）、1.00299（$5.1M）、USDe 1.00676（$26.4M）。**含义**：这些是 looped 稳定币仓位；其价格触发路径 = 备价偏离/脱钩（尾部事件）；或借息累积（USDe 市场 borrowAPY 5.1%，HF 1.0018 仓位约 2 周内被利息拉到 1，除非持有人再平衡）。过去 90 天这些市场无清算 → 持有人应有主动管理/自动再平衡，**这是推断，未验证**。前瞻池很大但事件概率 **UNKNOWN**，不构成可量化收入。

## 3. RH 竞争延迟（≥20 个样本：实得 32）

方法（`t5_latency.py`）：取最近 32 笔 repaid≥$1 的清算（去重 borrower/market/block）；对 B-1 区块用 `eth_call` 模拟 `liquidate(seizedAssets=1)`（from 假地址）——回滚消息含 “position is healthy” 判为健康，否则为可清算；若 B-1 可清算则指数回退+二分找到最早可清算块。归档状态来自 **Pocket 网关 `robinhood.api.pocket.network`**（官方 `rpc.mainnet.chain.robinhood.com` 与 blxr 返回 “historical state … not available”，publicnode 403）；交易/收据来自官方 RPC。RH 出块≈0.10 s/块（块 67,108,864→83,908,596 共 16.8M 块 / 1,699,871 s ≈ 9.88 块/s，来自 `eth_getBlockByNumber`）。Morpho Blue(RH)=`0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010`（取自 Liquidate 事件日志地址）。

结果（`latency_rh.json`，32 样本；27 wsNET、5 PONS/CASHCAT/COIN 等）：
- **31/32：B-1 末状态仍健康，清算在区块 B 内第一个可清算时点完成 → 延迟 ≈ 0–1 块（≤~0.1 s 级，受秒级时间戳粒度限制，不能更细）。**
- 1/32（COIN，$3.41）：B-1 已可清算，首次可清算块 B-1，滞后 1 块（≈0 s）。
- 27/32 的清算 tx 是区块内**第 1 个用户 tx**（tx_index=1；index 0 是 Arbitrum 内部 `0xa4b05` startBlock tx），其余 index 2/3/10/18/70。
- 抽 20 个 wsNET 样本核对：15/20 的 ts(B)>ts(B-1)（block B 是新一秒的第一块，`t5_tick.py`）→ 多数是**借息按秒累积使仓位刚跨线、清算人在“第一个可清算块”的头部抢到**；其余 5/20 可能由池储备变动（现货预言机）触发，未逐一定位。
- 在 tx_index>1 的 5 个样本里，B 内先行 tx 均**不含** Chainlink `AnswerUpdated`（未发现“预言机更新后同块 backrun”模式）。
- **结论：RH 的主力市场（wsNET）清算被在位者在“首个可清算块”收割，不存在 ≥2 块/≥1 s 的延迟窗口；竞争类型为 FCFS 头位竞速。** 我们无法在此判断自身能否排到 tx_index=1（sequencer 接入延迟 = UNKNOWN，且 feed 在 10-15 前不能连）。
- 清算合约/操作者：32 笔涉及 9 个 liquidator 合约、22 个不同 tx.from（多 EOA 轮换同一合约，例如合约 `0x7251…` 13 笔来自 4+ 个 tx.from）。

### 3.1 是否同 tx 原子卖出抵押品
32 个样本中 23 个在同一 tx 内含 Uniswap-V2/V3 `Swap` 日志（另 9 个无这两类 Swap 日志，可能走其他池型/持仓不卖，**未逐笔核对 → UNKNOWN**）。Gas used 中位约 1.05M；gasPrice=0x1335f80（≈0.0202 gwei），L2 执行 gas 约 $0.02/笔量级（ETH/USD 取自 WETH/USDG 池储备比≈$1,030，**仅为数量级估计**；L1 数据费未计 → UNKNOWN）。

### 3.2 出口流动性（来自样本 tx 的 Swap 池，`eth_call` 读 token0/1、余额）
| 池 | 类型/费率 | 储备 | 被样本使用次数 |
|---|---|---|---|
| `0x59f9…5b54` | USDG/NET（V2 型，factory 0x8bce…） | USDG 184,944 / NET 897 | 16 |
| `0x52e6…71ca` | WETH/USDG fee 100（V3） | 5,693 WETH / 5.87M USDG | 4 |
| `0xed50…22ff` | WETH/PONS 0.3% | 198.7 WETH / 4.37M PONS | 2 |
| `0xf13a…7b91` | USDG/COIN 0.3% | USDG 16,347 / COIN 176 | 1 |
| `0xf896…18f6` | CASHCAT/USDG | 1.22M / 70,288 USDG | 1 |
| `0x10cc…26ba` | WETH/PONS 1% | 593 WETH / 4.82M PONS | 1 |
| `0xf2a0…db269` | PONS/USDG 0.09% | 1.73M PONS / 323,015 USDG | 1 |
→ **wsNET 退出深度仅 ~$185k USDG**，是总收入的天花板（单笔 p99 repaid $23k、max $31.6k）。

## 4. 次大链延迟：HyperEVM（≥10 样本：实得 20）

- 选取依据：毛利 $1.3k/天（90d）、842 笔，仅次于 RH。其余链（World 毛利 $62/天、Katana $0.3/天、Monad/Arc/Tempo 近零）无意义。
- Morpho(HyperEVM)=`0x68e37de8d93d3496ae143f2e900490f6280c57cd`；归档 eth_call 用 `hyperliquid.drpc.org`，tx/收据用 `rpc.hyperliquid.xyz/evm`，均 ≤1.8 rps，免费公共端点，无 key、无 Alchemy。
- 结果（`latency_hyperevm.json`，最近 20 笔 repaid≥$20）：12/20 B-1 健康→在 B 内首个可清算时点清算（延迟 ≈ 0–1 块）；3/20 为 B-1 已可清算：滞后 beHYPE 1 块/1 s、beHYPE 2 块/2 s、hbHYPE 7 块/7 s（HyperEVM 约 1 s/块）；**5/20（全是 AVLT/USD₮0）在清算前已不健康超过探测上限（>~90 万块≈10 天）**——这是“长期不健康、分批小额清算”的市场，延迟类型不是竞速而是库存/赎回约束（成因 UNKNOWN）。同 tx 含 Swap 日志 12/20。清算人 9 个（20 样本内）。
- 含义：HyperEVM 真正的竞速部分（kHYPE、WHYPE、hwHLP、beHYPE）同样 ≈0–7 块被抢；AVLT 的长期不健康头寸是唯一出现“数天窗口”的地方，但近 30 天毛利仅 $2.7k（全链），且头部清算人 0xa3f5 占 AVLT 毛利大头。

## 5. 判定（对照章程 §5 四道闸门）

闸门 1：在位者已实现净额在 ≥24h 窗口内可观测且 >我方月固定成本 3 倍（章程 §2：新增固定开支 ≤$50/月 → 阈值≈$150/月）。
闸门 2：头部 1 家占比 <60%，或捕获延迟 ≥2 块/≥1 s（我方可达）。
闸门 3：能说清“为什么我们能拿到”（四种优势之一）且有数据。
闸门 4：单笔最坏损失有界。

| 链 | 闸1 | 闸2 | 闸3 | 闸4 | 判定 |
|---|---|---|---|---|---|
| **Robinhood** | 毛利 $1.0k/天（85 天）、最近 30 天 $78k；净额 **UNKNOWN**（无滑点核算）；与 $150 阈值相比毛利远超，但全部来自单一 wsNET 市场(96%)，可持续性 UNKNOWN → **暂过（毛利口径）** | top1 20.8%/27.2%（<60%）→ **过**；延迟 ≈0–1 块（不满足 ≥2 块），所以过的是“占比”分支而非“延迟”分支 | 我们有 RH FCFS 基础设施，但章程把“纯拼延迟”列为最差优势；sequencer 接入延迟/抢到 tx_index=1 的能力 UNKNOWN；27/32 样本已被头位占据 → **证据不足** | 原子清算（Morpho 回调内 swap）失败只损 gas（~$0.02+L1 数据费）→ 结构上**过**，需影子验证 | **证据不足（insufficient evidence）**，倾向 “有机会但需验证 FCFS 排位” |
| HyperEVM | 90d 毛利 $1.3k/天，但最近 30 天仅 ~$91/天（$2.7k），其中 AVLT 64% | top1 39%/48%（<60%）→ 过 | 无明确优势；AVLT 长窗口可能是库存/赎回约束 | 同上 | **证据不足，偏 fail（衰减中）** |
| World | $62/天，事件多但 p50 $0.11（dust） | top1 38%/50.6% | — | — | **fail（gas 后无意义）** |
| Katana | $0.3/天 | — | — | — | **fail** |
| Monad | 10 笔/56 天，单笔 YZM 贡献 77% | — | — | — | **fail（样本太少，偶发大单）** |
| Arc | 2 笔 dust（窗口 0.6 天） | — | — | — | **证据不足（太新）→ 可 10-15 后复测** |
| Tempo | 0 笔 | — | — | — | **fail（无清算）** |
| Pharos | API 未覆盖 | — | — | — | **UNKNOWN** |

### 最便宜的下一步测试（$0，只读）
1. **RH 影子排位测试（首选）**：对 wsNET 市场，用只读 `eth_call`（同 `t5_latency.py` 谓词）逐块/逐秒监控“第一个可清算块”，记录 (a) 事件发生块、(b) 在位者落地块与 tx_index、(c) 用已有 FCFS 节点测得的“本机可到达 sequencer 的时间”，对比在位者落地延迟（目标：能否稳定落在 tx_index≤2）。**须等 10-15 14:33Z 解封后才能使用 feed；现阶段可先用 HTTP 轮询 ≥7 天积累样本。**
2. **净额核算**：对 32 个样本重放同 tx 的 swap 输出，把毛利→净利（含 wsNET/USDG 池 $185k 深度下的滑点，以及 L1 数据费）。
3. **持续性**：每日增量抓取 wsNET 市场 supply/borrow/清算数，确认 7 日激增是否可持续；监控 USDe/USDG 备价偏离与 `isChallenged`（尾部事件的触发信号）。
4. HyperEVM：只需再抓一次 14 日窗口确认 AVLT 市场是否已枯竭，不值得单独投入。

## 6. 复现与数据文件
`raw/liq_<chain>.json`、`markets_<chain>.json`、`positions_rh.json`、`latency_rh.json`/`latency_hyperevm.json`（及 `.log`）、`feed_nvda.jsonl`、`tick_rh.json`。运行：`python3 tools/onchain_research/t5_fetch.py` → `t5_analyze.py <chain…>` → `t5_positions.py 4663 rh` → `t5_health.py rh` → `t5_latency.py rh <archive_rpc> <tx_rpc> <morpho> 32 1`。

## 7. 开放风险 / 局限
1. 毛利为推导值（LIF 公式 × 当前价 repaid），净额 UNKNOWN；loan 为 WLD/WHYPE 的行用当前价换算，有偏差。
2. 延迟探测假设“从首次可清算到清算 tx 之间一直可清算”（单调）；借款人中途补仓会让结果偏短。B-1 状态按 B-1 区块头时间戳累息，秒级时间戳限制了亚秒判断。
3. RH 归档依赖 Pocket 去中心化网关（官方/其他端点无历史状态），稳定性未知。
4. API healthFactor 快照可能滞后于链上累息；前瞻表为 05:25Z 单点。
5. 主/备预言机语义（slot3/slot4、challenge/heal 延迟）为字节码+存储推断，未读源码。
6. RH 清算近 30 天占 92% 毛利且依赖一个借款<$1M、现货预言机、浅池的市场——可能是临时现象，也含价格被池操纵驱动的可能（本报告未判断，也不建议涉及）。
7. World/Base 的 API 分页有 ~2% 缺口；Pharos 未覆盖；Arc 窗口仅 0.6 天。
