# T6 RH（Robinhood Chain）无自建节点、不拼延迟的套利可行性

日期 2026-10-09。只读研究，未发送/签名任何交易，未连接任何 RH websocket/feed，未登录远程机器。
原始输出：`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T6/`（q1_matched_rows.json、q12_episode_rows.json、q2_clusters.json、rtt_probe.txt、cap_probe.txt）。

## 0. 结论摘要（先看这里）
- **热流（块末出现、下一块被吃）不可达**：我方 census 的 2 腿机会，被对手吃掉的部分 83.5% 在 qb+1（约 1 个块 ≈ 103 ms 内）。无节点链路的状态可见性至少晚一块，无法竞争。
- **慢持续桶很小且可信度低**：去重簇中持续 ≥3 块（约 ≥0.3 s）仅 9.2%，≥10 块（约 ≥1 s）3.5%；其中“未被对手吃”的理论值约 $6–8/h，且没有任何成交/可执行验证，**不得当收益**。
- **3 腿 / hooked / Ramses 3 腿（对手 70%/49% 利润所在）：现有数据无法回答延迟问题**（缺机会创建事件，见 Q1），也无多块持续数据，只能判“证据不足”。
- 无节点架构月成本约 $50–100（VPS 部分为未核实的量级估计），已超 CHARTER 的 ≤$50/月；且换来的是延迟更差的版本。**建议：不为 RH 搭无节点架构；等 10/15 14:33Z 解封后若要继续，只做低成本的多腿“缺口数据补采”，不投实盘基础设施。**

## 1. Q1 对手捕获延迟
**数据**：census p3as1–6（实际窗口 81,514.86 s，794,376 块，约 **102.6 ms/块**，由 window_seconds/blocks 得出，census_report.json）。归因文件 `data_final/census_p3as*/report_final/attribution.json`，我用 episodes（块末仍正的 2 池机会，去掉被排除池 146 个）关联 incumbents。区块级粒度，**无毫秒字段**（blockTimestamp 为秒；feed recv_ns 原始捕获不在 Mac 上）。

| 项目 | 数值 |
|---|---|
| 有效 episode（pair 级，非独立） | 11,988 |
| 被确认/匹配到对手 tx 的 | 1,633（13.6%） |
| 匹配对手滞后 lag=1 块 | 1,367（83.7%）；lag=2：132；3：47；4：24；≥5：63 |
| 全部匹配的 swap_count | **100% 为 2**（无 3 腿、无 hooked） |
| lag=1 对手在 N+1 块内 tx_index（排除系统 tx 0） | p25/p50/p75/p90 = 2/5/15/34；idx≤3 占 39.4%，≤10 占 68.3% |
| 同块内被抹平（lag=0，块末不可见） | 6 段 intra_block_only pair 级 7,240 条（census_report.json），其中后续 tx 关闭 6,232、同 tx 关闭 1,008 |

按池型（匹配率 / lag=1 占比）：含 Ramses 的 2217 个 episode 中 442 个被吃（377 个 lag=1，85.3%）；其余 9771 个中 1191 个（990 个 lag=1，83.1%）。标准 Uni v3/v4-plain 2657 个中 253 个被吃（222 个 lag=1）。

**缺失（必须明说）**：
1. **3 腿、4+ 腿、hooked 的 lag = UNKNOWN**。episode 由 2 池 pair 构成，hooked 信号因 `V4_HOOKS_NONZERO` 不估价，所以对手 3 腿/hooked 交易没有对应的“机会创建 tx”（T2_INCUMBENT_3LEG_CN.md 开放事项 1 同样承认）。对手 3 腿仅有块内位置：tx_index p50=5，前 5 位占 51.5%（该报告 §3），不是延迟。
2. 毫秒级：需要节点上的原始 feed 捕获（recv_ns）与 shards，Mac 上没有。
3. 同块内被抹平的 7,240 条里谁是套利者未归因，只能说明“块内竞争存在”。

## 2. Q2 持续性
**方法与口径**：
- 2 腿（census 引擎，窗口同上）：episodes → 按共享池且区间重叠合并为簇（我自己的近似，价值取簇内最大，3,028 簇、合计 $2,540.93；官方“块末仍开簇上界”为 $2,120.78，口径略有差异，见 P5_OPPORTUNITY_MAP）。这些是**理论报价，不是已实现利润**，且 pair 级峰值之和不独立。
- ms 换算：1 块≈102.6 ms；≥250 ms≈≥3 块，≥500 ms≈≥5 块，≥1 s≈≥10 块（块粒度，仅估计）。

| 簇持续（最大 episode 持续块数） | 全部簇 | 占比 | 理论 $ | 其中未被对手吃：簇数 / 理论 $ |
|---|---:|---:|---:|---|
| ≥1 块 | 3028 | 100% | 2540.9 | 1705 / 1417.5 |
| ≥2 块 | 467 | 15.4% | 794.7 | 238 / 242.7 |
| ≥3 块（≈250 ms） | 280 | 9.2% | 653.5 | 140 / 187.3 |
| ≥5 块（≈500 ms） | 183 | 6.0% | 518.0 | 93 / 153.3 |
| ≥10 块（≈1 s） | 107 | 3.5% | 231.0 | 56 / 134.7 |
（≥4、≥8 块用 episode 级：≥4 块 1,320 个/11.0%，≥8 块 635 个/5.3%，q12 输出。）

按池型（≥2/≥5/≥10 块占比）：Ramses 14.6%/4.8%/1.5%；其他 v2/v3 16.5%/7.2%/5.2%；Uni v3/v4-plain 14.0%/4.9%/2.1%。无 hooked 项（引擎排除）。

**慢持续桶的理论 $/天（仅供量级）**：窗口 22.64 h 内，未被吃且持续 ≥3 块的理论值 $187.3 → 约 $8.3/h；≥10 块 $134.7 → 约 $5.9/h。**不外推月收入；这些簇大概率包含税/蜜罐/陈旧状态伪影，未经成交验证。** 对比：同窗口对手可比 2 腿已实现仅约 $20.9/h（P5 地图）。

**OQ / TRI 下一块仍为正（bypass 摘要，T005a_bypass/segment_*_bypass_summary.json）**：
- TRI（3 腿）：seg2 648 个已知中 64.0% 保持；seg3 916 个 14.5%；seg4 793 个 0.50%；seg5 1207 个 1.08%；seg6 925 个 0.97%；seg1 无数据。P5 地图注明次块语义随 b0825f5e 变化，不可拼成总体通过率。正净报价行数仅 109–343/段，估算 gas 为 ESTIMATE。**≥2/4/8 块与 ms 级：UNKNOWN**（只有 1 块点）。
- OQ（含 hooked）：HOOKED 下一块保持 98.8–99.5%，但该桶 cluster 理论值高达 $4.8k–$190k/段，且各段带 `ONCHAIN_QUOTER_DISAGREES`（degraded=true），与对手 hooked 22.6h 已实现仅 $1,202 严重矛盾 → **判为不可信伪影，不可用于机会量化**。NOT_INIT 87.5–94.7%，CONTROL 89.5–94.9%。
- 静态存量（≥600 块 ≈60 s 不动）：OQ 12–39 项/段、理论 $11–$249（取簇内最大、段间不可相加）；TRI 仅 seg2/3 有 1–2 项、$2.4–2.6。
- tri3 前向 run1（T004）：完备行仅 9.23%，7 条正报价，最大 $2.33，无成交验证；严格固定块 fork 因 PoolManager 历史 storage 缺失失败。

## 3. Q3 第三方基础设施清单
**官方（docs.robinhood.com/chain/connecting、run-a-full-node、differences-from-ethereum）**：chainId 4663；公共 RPC `https://rpc.mainnet.chain.robinhood.com`（文档称 rate-limited、不建议生产，未给数值）；sequencer feed `wss://feed.mainnet.chain.robinhood.com`，延迟备份 feed `wss://delayed-feed.mainnet.chain.robinhood.com`（约慢 500 ms）；FCFS、无 PGA；块时间文档未写。官方文档**未写**feed 连接数限制；“解封后同 IP ≤2 并发”来自 Robinhood 邮件（HANDOFF_20261009_CN.md §0），按 2 条（主+延迟）算，**已被封 IP 18.191.158.48 在 ~10/15 14:33Z 前严禁任何 feed 连接，换 IP 视为绕过**。

**实测探针（本机，HTTP，≤1 rps，共约 50 次调用，cap_probe.txt / rtt_probe.txt）**：
- 公共 RPC：eth_chainId=0x1237(4663)；getLogs 1000 块可用，10000 块返回 429；`eth_getBalance` 于旧块返回 “historical state … not available”（**非归档、历史 eth_call 不可用**）；`debug_traceBlockByNumber`、`trace_block` 均 -32601。
- publicnode：历史/归档请求需个人 token；debug_* 不存在。
- **RTT 不可用于规划**：本机 TCP 连接仅 2–5 ms 但 TLS 约 0.4–0.5 s，说明本机走了透明代理，eth_blockNumber 总耗时 0.69–2.0 s（公共 RPC 0.73–0.76 s；publicnode 0.32–1.98 s；drpc 公共 0.69–1.10 s；BlockRazor 各区 GET 0.37–1.26 s，返回 405，未发任何交易）。真实延迟必须在目标 VPS 上测，**UNKNOWN**。
- 连续两次 blockNumber 推进约 21 块/≈1.85 s，与 ≈10 块/s 一致。

**托管商（价格来自 Dwellir 2026-07-14 对比文章，其称 9/28 核对，自家厂商文章，需到官网复核；未做付费调用）**：
| 提供商 | 免费 | 起步价 | RPS | 归档/trace | WS |
|---|---|---|---|---|---|
| Alchemy（官方推荐） | 30M CU/月 | PAYG $0.525/百万 CU | 免费 25，PAYG 300 | 归档有；debug/trace “request support”，RH 上未开 | 有 |
| QuickNode | 1 月试用 10M credits | Build $49/月 | 15→50→125→250 | 归档有；debug/trace 40 credits | HTTP+WSS |
| dRPC | 210M CU/月，仅公共节点 | Growth $6/百万请求 | 免费 100，Growth 5000 | 归档有；debug/trace Growth 内 | 有 |
| Dwellir | 10 万次响应/天，无 getLogs | $49/月 | 20→100→500→5000 | 归档有；debug 付费，trace 未开 | 有 |
| Validation Cloud | 50M CU/月 | $0.50/百万 CU | 未公布 | 归档有；debug 80 CU | 有 |
| Chainstack | Developer 计划免费（自家宣传） | Unlimited Node 附加 $149/月（25 RPS，来自对比文章） | — | RH 专属配额未查到 | 有 |
| Ankr | RH 信息：未查到 → UNKNOWN | | | | |
另：Blockdaemon、GlobalStake 官方列为支持，未取价。

**BlockRazor（发送端）**：docs.blockrazor.io 有 RH 页：Global/Frankfurt/Ohio(`us.`)/Japan/Singapore 五个 HTTPS 发送端点，带预检（nonce、余额、是否会 revert）后转官方 sequencer；RPC 页写新用户限 20 tx/s 免费；但同站一页写 RH RPC“暂不对公众开放，需 Discord 联系”→ **可用性与定价需确认，UNKNOWN**。HANDOFF 已证明自建发送本身 30/30 下一块、发出→进 feed 约 100 ms，第三方发送暂不需要。

**公共 feed 规则（解封后）**：同 IP ≤2 并发；仅 sequencer 消息（交易），不含日志/状态；best-effort 无 SLA（官方）；延迟备份约慢 500 ms，对抢先无价值。

## 4. Q4 综合：无节点架构
**架构**：一台小 VPS（靠近 sequencer；尚无 sequencer 区域的证据，只知道自建节点在 us-east-2 并且 BlockRazor 有 Ohio 端点）+ 公共 feed（≤2 连接）+ 托管 RPC（eth_call/getLogs/state）+ BlockRazor 或自发 `eth_sendRawTransaction`。
**月成本**：RPC 免费层 $0（Alchemy 25 rps/30M CU，高频 eth_call 很快用尽）或 $49（Dwellir/QuickNode）；VPS 未查价，量级估计 $30–60（待核实）；BlockRazor 价格 UNKNOWN。合计约 $50–110/月，**超 CHARTER ≤$50 上限的风险高**。
**延迟（推断，非实测）**：feed 只给交易不给状态，要判断套利必须得到执行后的池状态——无节点只能等托管 RPC 的新块/日志（HTTP 往返 + 提供商自身落后，量级至少 1 块≈103 ms，实际 UNKNOWN），而 83.7% 的对手在 qb+1 且 39% 排在块内前 3 位。自建节点本地评估 P50 为 29 ms（CHARTER），这优势在无节点下消失。hooked 池还需 eth_call（RTT 每次），公共 RPC 不支持历史块 eth_call。

| 桶 | 判定 | 依据 |
|---|---|---|
| 2 腿 plain/非标准（Ramses、其他 v2/v3）热流，lag=1 | **不可达** | 83.7% qb+1，无节点状态晚≥1 块；Q1 |
| 2 腿慢持续（≥3 块、未被吃） | **证据不足（倾向低）** | 理论 ≈$6–8/h，无成交验证、伪影风险；Q2 |
| 3 腿 plain（含 Ramses 3 腿） | **证据不足** | 对手 lag 缺机会创建事件；TRI 次块保持 0.5%–64%（版本相关）、前向仅 7 条正报价；合约仅支持两跳，需改合约 |
| hooked V4（2/3 腿） | **证据不足** | lag UNKNOWN；OQ 报价与对手实现严重矛盾（quoter disagrees）；hook 回滚/白名单限制调用方（HOOK_REVERT 每段 2–16k 行）；无历史 eth_call |
| 静态存量（≥60 s 不动） | **证据不足** | 理论 $2–250/段，疑似税/陈旧伪影 |

## 5. 风险与后续
- 所有 $ 均为理论报价，窗口为 10/6–10/7 的 p3as1–6，无月度外推。
- 若要补证据且零基础设施成本：解封后（≥10/15 14:33Z，同 IP 仅 2 连接）用自建节点或 delayed feed 补采 3 腿/hooked 的“机会创建 tx→对手 tx”配对（需 recv_ns），再决定是否值得。
- 未核实项：各托管商当前价格、BlockRazor 访问条件、VPS 价格、sequencer 地理位置。

Sources: [Robinhood connecting](https://docs.robinhood.com/chain/connecting/) · [Run a full node](https://docs.robinhood.com/chain/run-a-full-node/) · [Differences from Ethereum](https://docs.robinhood.com/chain/differences-from-ethereum/) · [Dwellir RH RPC comparison](https://www.dwellir.com/blog/best-robinhood-chain-rpc-providers) · [BlockRazor RH endpoints](https://docs.blockrazor.io/transaction-submission/transaction-sending/robinhood-chain/endpoint)
