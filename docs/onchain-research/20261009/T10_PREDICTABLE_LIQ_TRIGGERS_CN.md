# T10：可预测触发的借贷清算市场普查（把 wsNET 模式泛化）

- 日期：2026-10-09；只读（Morpho 官方 GraphQL ≤1 rps；各链公共 RPC 只做 eth_call/getLogs/getCode；未签名、未发交易、未连 feed/ws、未用付费 key）
- 状态：TASK_STATUS = DONE_WITH_CAVEATS
- 数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T10/`（c<chain>.json 市场+90d 清算；pos_<chain>.json HF≤1.05 头寸；feeds_*.json 喂价轮次；agg.json 聚合）
- 代码（未提交）：`tools/onchain_research/t10_fetch.py / t10_fill.py / t10_agg.py / t10_pos.py / t10_feeds.py / t10_code.py / t10_periodic.py`
- 覆盖：Morpho Blue 全部 14 条 API 链（含 RH）；非 Morpho 协议（Aave/Compound/Euler/Fluid/Silo 等）**未覆盖（UNKNOWN）**。
- 口径：gross = repaid×(LIF−1)，repaid 用抓取时 loan 价；与 T5/T8 相同，**不含滑点/gas，非净利**。不做月度外推。
- 任务书在 "A. 离散定时步进" 后被截断，A 之外的分类由我自行补全（见 §0）。

## 0. 结论先行

分类（按"能否在事前知道触发时刻"）：

| 类 | 机制 | 触发时刻事前可知吗 | 90d 实现的 gross | 结论 |
|---|---|---|---|---|
| A 离散定时步进 | wsNET 的 TWAP（lastObs+1800s）；MODT 主备预言机的挑战时间锁 | wsNET 是；MODT 仅"一旦被 challenge"后 | wsNET $81.9k | **除 wsNET 外，没有发现任何已实现清算的 A 类市场** |
| B 喂价更新事件门控 | Chainlink 偏差型喂价（Base 山寨币 /USD） | 时刻不可预知，但每次触发都是一笔**公开的 transmit 交易** | Base 山寨币组 $624k | **最大的"可预测-可竞速"池**，且已有 128 个清算人 |
| C 市场时段 | RH 美股代币喂价 | 开盘/周日重开可知 | ~$0 | 规模太小，T5 已判 |
| D 纯利息倒计时 | 固定价/单调预言机 + 高 LLTV | **是（精确到头寸）** | $20k（fixed）+$53k（vault） | 有 $91M 在 HF<1.01 带内，但迄今极少真清算 |
| E 事件/脱锚 | PT-reUSD、FrxMsUSD、sNUSD、AZND 等 | 否 | $953k PT + 其余 | 单次事故，不可调度 |
| F 手动设价 | owner `setPrice` | 否（owner 交易公开） | RSS $222k 单笔 | 不可调度 |

关键数字：90d 全链 319 个有清算的市场，gross 合计 $2.38M；Ethereum $1.22M（其中 PT-reUSD 单事故 $0.92M）、Base $0.96M、HyperEVM $116k、RH $85k。

## 1. B 类：Base 山寨币喂价（最强新发现）

- 市场：cbXRP/USDC（LLTV 62.5%）、SOL/USDC、cbDOGE/USDC、cbADA/USDC、cbLTC/USDC、cbZEC/USDC（均 Base，ChainlinkOracleV2 单喂价）。
- 喂价实测（`feeds_8453_*.json`，各回溯 60 轮）：XRP/USD 间隔中位 1155 s、最大 12008 s，轮间偏差中位 0.53%；SOL 1126 s/0.53%；DOGE 673 s；ADA 600 s；LTC 1547 s；ZEC 420 s。heartbeat 型回合数 0——全部是 **~0.5% 偏差触发**。
- 证据（最强的一条）：窗口内 cbXRP 507 笔、LTC 45、SOL 102、DOGE 63、ADA 23、ZEC 8 笔清算，**100% 落在喂价 `updatedAt` 之后 2–12 s 内（1–6 个 Base 区块）**；随机基线仅 0.4–1.3%。即清算就是 transmit 交易的 backrun。ETH/cbETH 喂价样本太少（<3 笔/窗口），**未验证**。
- 规模（gross，90d，6 个市场，1860 笔）：$624k；最近 30d $429k；45 个活跃日；前 3 天占 73%（10-08 单日 $280k、09-15 $97k、08-22 $81k）——**随行情崩盘集中**，非稳定日流水。清算人 128 个，top1 25% / top3 49%。
- 与 wsNET 的差别：wsNET 是"时刻已知、先到先得"；B 类是"价格方向可由 CEX 预判、时刻由公开 transmit tx 给出"，要靠在 Base 预确认/Flashblocks 流里看到 transmit（**未验证本机能否获得该流，且本任务未连任何 feed**）。竞争对手已经按此打法在做（2–6 s 内落地）。
- 判断：这是被充分竞争的池，能否有优势取决于延迟基础设施，不是信息优势。**净利 UNKNOWN。**

## 2. A 类：定时步进——只找到 wsNET 与一个"休眠"家族

### 2.1 MODT 主备预言机（休眠，但时间表是确定的）
- 合约字节码含 `MODT:` 报错串（"Challenge timelock not passed / Healing timelock not passed / Deviation threshold…"）；接口 `challenge()/heal()/isChallenged()/isPrimary()/primaryOracle()/backupOracle()/deviationThreshold()`；存储 slot2=0.5% 偏差阈值、slot3=0xe100=57,600 s（挑战时间锁）、slot4=0x15180=86,400 s（愈合时间锁）（时间锁含义按字节码报错串与数值推断，**未读源码**）。
- 机制推断：主/备价偏离>0.5% 时任何人 `challenge()`，57,600 s 后可切到备价——**切换时刻 = challengedAt+57600，完全确定、提前 16 h 可知**。这比 wsNET 的 30 min 窗口更长。
- 覆盖：同一字节码/实现出现在大额市场——RH USDe/USDG（$320M 借款）、Base USDe/USDC（$352M）、JitoSOL/USDC、Ethereum 的 cbBTC/USDT、PT-sUSDS、wsrUSD、mHyperBTC、Arbitrum PT-USDai、Monad PT-USDat 等（Ethereum 12 个 Unknown 预言机里 5 个）。
- 历史：RH 该预言机 `eth_getLogs` 全史只有 1 条 Initialized；Ethereum 的 cbBTC/USDT、PT-sUSDS 两个实例 blockscout 日志只有 Initialized。**即从未被 challenge**（Base 实例日志 Cloudflare 拦截 → UNKNOWN）。当前 RH：`isChallenged=false, isPrimary=true`，主价 ~1.0，备价约 0.9996–0.999（备/主比 ≈99.9%）。
- 判断：潜在的 A 类大池，但目前零实现收益；可挂监控（`isChallenged` 变 true 即得到 16 h 倒计时）。**成本几乎为零，建议挂 watcher。**

### 2.2 其它
- 手动 `setPrice(owner)` 预言机：Ethereum USDT/USDT（LLTV 94.5%/98%，$316M+，`0x24CC…`）、`0xD4F4…`(rRLP)、Base RSS（`0x22E2…`，90d 一笔 $3.0M repaid/$222k gross 的单事件）、RH `0x13EA…`。触发 = owner 一笔公开交易，不可调度。
- 其它 TWAP / epoch 型 oracle：在 Unknown 类（56 个有清算的市场）里**未发现第二个类 wsNET 的离散窗口预言机**；`stakedao-FrxMsUSD`、`sNUSD` 等是单次事故（见 §4）。

## 3. D 类：纯利息倒计时（时刻最精确，但实际清算极少）

- 定义：价格不动（ChainlinkOracleV2 无喂价=固定价、MODT 主价固定 1:1）或单调上升（ERC4626 vault 份额价），则越线只能由利息引起，T*=ln(HF)/ln(1+borrowAPY)，可到头寸级别。**T8 在 wsNET 上证伪了"纯利息触发"，但在固定价市场里它是唯一触发**。
- 当前带内（HF 在 1–1.02 且 borrow≥$50 的头寸，Morpho API 的 HF，快照约 06:30Z）：Base USDe/USDC $212M、RH USDe/USDG $122M（均为 91.5% LLTV，借款 APY 4.4%）。最短倒计时（HF<1.01 且借款≥$10k，共 31 头寸 $91.5M）：
  - Ethereum ynETHx/msETH $1.55M，HF 1.00198，APY 30%，约 2.7 天（该市场 90d 已有 8 笔清算，同抵押的 ynETHx/WETH 18 笔）；
  - Base USDe/USDC $340k，HF 1.0016，约 13.5 天；RH USDe/USDG $1.37M，HF 1.00181，约 15 天；
  - RH spUSDG/USDG $1.25M，HF 1.0025，约 31 天；Ethereum USDe/DAI(fixed) $116k，约 21 天。
- 实现收益：fixed 类 90d 共 9 个市场 32 笔、gross $20.4k（AZND $11.6k、ILLIQUID_PERPDEX $6.3k）；vault 类 19 个市场 145 笔、$52.9k（sNUSD $48k，单事故）。RH USDe/USDG 与 Base USDe/USDC 90d 清算分别为 0 与 1 笔——大头寸多为自动管理的杠杆循环，**HF 逼近 1.002 时通常会被补仓/减仓**，倒计时只是上界。
- 精度警告：HF 来自 Morpho API，借款利率随利用率变动，天数估计只有天级精度，不是秒级；要用秒级需要读 `market()`+`borrowRateView` 逐头寸重算（本任务未做）。

## 4. E/F 类（不可预测，列出避免重复研究）

- Ethereum PT-reUSD-10DEC2026（USDC/USDT 两市场）：2026-08-25 04:37–04:44Z 的单次脱锚事故，33 笔、repaid $36.1M、gross $945k，3–5 个清算人；之后无。
- stakedao-FrxMsUSD/frxUSD：2026-07-30 事故，13 笔、gross $53k。
- sNUSD/USDC：4 个事故日（08-15/16、08-28、09-26），83% 在周末，gross $48k。
- AZND/USDC（固定价，$53M 借款）：07-11…07-15 聚簇，gross $11.6k；ILLIQUID_PERPDEX_COLL：3 笔。
- Ethereum/HyperEVM 的 RedStone 喂价（AVLT_FUNDAMENTAL 等）：喂价无 `getRoundData` 历史，更新节奏未测（`updatedAt` 年龄 252 s…19,689 s，HyperEVM 多喂价同批更新年龄 19,671–19,689 s，提示批量心跳，**未验证**）。AVLT/USDC(ETH) 69 笔 $114k、AVLT/USD₮0(HyperEVM) 660 笔 $74k；对突发时刻做周期性检验（Rayleigh，周期 60 s…24 h）只有 24 h 弱信号（p≈1e-4），**无整点/半点调度证据**。
- World：WLD/USDC 4963 笔但全是 <$1 粉尘，gross $5.2k；突发起点对 60 s 周期有显著性（p≈4e-9，R=0.10，幅度小），不构成可调度窗口。
- 周期性检验（`t10_periodic.py`，≥15 个突发的市场共 23 个）：wsNET 对 8 h（sNET rebase 周期）p≈7e-4、R=0.22，是唯一指向协议周期的市场，但幅度弱；其余只有 24 h 日内节律。

## 5. 罗宾汉链（RH）内部

- 17 个 borrow≥$1k 的市场里，**只有 wsNET/USDG（0xCDE9…）使用 TWAP 离散窗口**；其他：4 个稳定币市场（USDe 为 MODT，syrupUSDG/mGLO/spUSDG 为 ChainlinkOracleV2）；NVDA/SPCX/GOOGL/AAPL 的 `0xED29…` 等是包装 Chainlink 喂价的 Unknown 预言机（C 类，$2.2M 借款，T5 已判）；ORBIT（`0x4961…` asset()/vault()，ERC4626 份额价，$10.6k 借款）、STEERUV417（带 BASE/QUOTE_FEED，$7k）、PONS 等借款<$50k。
- wsNET 的 `0xf47c7a7a`（LLTV 38.5%，借款$170）与主市场同预言机，规模可忽略。
- 结论：RH 上没有第二个类 wsNET 的预言机；剩余可调度的是 D 类（USDe、spUSDG 倒计时，但头寸被管理）与 MODT 休眠家族。

## 6. 风险与未知

1. 非 Morpho 协议未覆盖（UNKNOWN）；Pharos 不在 API 内。
2. Morpho API 的 `marketTransactions` 对 Base/World 分页有 ~2% 缺口（T5 已注）。
3. gross 使用抓取时 loan 价；net 全为 UNKNOWN；B 类的 gas/竞争成本未测。
4. B 类 lag 分析的窗口只有 ~12–34 h（60 轮喂价），用于窗口内的 507+ 笔；窗口外 90d 的其余事件**未逐笔验证**（按同一机制外推）。
5. MODT 时间锁语义来自字节码报错串+存储值，未读源码、未模拟 `challenge()`；Base 实例历史未查。
6. D 类倒计时依赖 API HF 与当前利率，且有补仓行为，不应当作收益预测。

## 7. 建议（给主脑裁决，非执行）

1. 优先级 1（几乎零成本）：RH/Base/Ethereum 上 MODT 预言机挂 `isChallenged()/challengedAt` 观察器（只读轮询），一旦被挑战就有 16 h 提前量。
2. 优先级 2：Base 山寨币 /USD 喂价 backrun 的可行性只能由延迟决定；先量化"transmit→首个清算 tx"的区块间隔与 tx_index 分布（可复用 `t8_q1.py` 的区块全量抓取）与现有 128 个清算人的占比，再决定是否值得。
3. 优先级 3：D 类倒计时仅在极端高利率市场（ynETHx/msETH APY 30%）有短期窗口；规模小，建议不单独立项。
