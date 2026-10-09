# T4B 非 EVM 原生原子套利场所与新链雷达（2026-10-09）

> 性质：只读桌面研究。未调用任何钱包、未提交交易、未输出密钥。
> 原则：每条结论附来源 URL；无法找到来源的字段写 `UNKNOWN`；不猜测日期或成交量。
> 数据窗口：DefiLlama 30d 为调研当日（2026-10-09）接口返回值，未做口径核对。
> 注意：`Haiku` 版搜索结果有噪声，部分来源为二手或论坛帖，已在表内标注。

## 一、数据采集说明

- 接口：`https://api.llama.fi/overview/dexs/{chain}`，字段 `total30d` / `total24h`，单位 USD，原值输出。
- DefiLlama chain 名称映射：XRP Ledger 用 `XRPL`；OP 用 `Optimism`（接口返回 chain 为 `OP Mainnet`）；TON 用 `TON`。
- 接口调用时间：2026-10-09，本地 `curl` 直接调用。

## 二、PART 1 非 EVM 场所表

| 场所 | 30d DEX 量 (USD) | 24h DEX 量 (USD) | 原子套利机制（来源） | 单笔手续费 | 排序策略 | 已知套利/MEV 证据（来源） | 免费 RPC/API | 工具难度 (1-5，主观) | 结论 |
|---|---|---|---|---|---|---|---|---|---|
| XRP Ledger | 201,775,056 | 8,151,397 | 同一交易内跨货币支付 + AMM/订单簿混合路径（[xrpl.org cross-currency](https://xrpl.org/cross-currency-payments.html)）；不允许 XRP→XRP 单笔循环，需两笔交易或 AMM 路径（[arXiv 2106.16158](https://arxiv.org/pdf/2106.16158)） | UNKNOWN | UNKNOWN | 订单簿时代的自成交套利研究（[arXiv 2106.16158](https://arxiv.org/pdf/2106.16158)）；AMM 段无公开套利统计，UNKNOWN | UNKNOWN | 3（推断） | 机制匹配度高，证据缺口在 AMM 段 |
| Stellar | 96,935,572 | 2,963,427 | Path Payment Strict Send/Receive，`destination_min` 作为利润底线（[Stellar Horizon 文档](https://developers.stellar.org/docs/data/horizon/api-reference/resources/operations/object/path-payment-strict-send)） | UNKNOWN | UNKNOWN | 未找到公开套利机器人或统计（搜索无结果） | UNKNOWN | 2（推断） | 机制原生，证据不足 |
| Algorand | 18,772,091 | 1,428,789 | 原子交易组（atomic group）机制：UNKNOWN（本次未抓取官方文档） | UNKNOWN | FCFS（[arXiv 2308.06513](https://arxiv.org/pdf/2308.06513) 研究的 Algorand FCFS 链） | 同上论文：约 $27,220/月 套利笔数，约 $11,250/月 利润（月均，来源：论文摘要转述） | UNKNOWN | 3（推断） | 体量小，FCFS 有实证 |
| TON | 131,049,351 | 5,759,811 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 机制未核实，暂不排序 |
| Starknet | 389,292,289 | 33,653,702 | UNKNOWN（原子多跳机制未核实） | UNKNOWN | UNKNOWN | Nethermind / Flashbots 论坛帖称 Starknet 有原子套利机会，CEX-DEX 为主（[Flashbots 论坛](https://collective.flashbots.net/t/maximal-arbitrage-value-in-starknet-nostra-v2-arbitrage-quantification/3792)，论坛帖非同行评审）；Ekubo↔Nostra 原子套利（[HackerNoon](https://hackernoon.com/understanding-maximal-extractable-value-on-starknet)） | UNKNOWN | 4（推断，Cairo） | 有证据，EVM 工具链不直接适用 |
| Aptos | 181,982,086 | 7,231,394 | UNKNOWN | UNKNOWN | UNKNOWN（无官方排序政策） | 无可靠来源；Codehawks 提交被判无效，不采纳 | UNKNOWN | 4（推断，Move） | 证据缺失 |
| Sui | 1,536,984,395 | 67,694,060 | Move 原子 PTB（programmable transaction block）机制：UNKNOWN（本次未抓取文档） | UNKNOWN | 共识内共享对象交易按序执行（二手 Medium 文章，未核实）；SIP-45 对高 gas 价交易的共识提交加速，k=5（[sui.io](https://www.sui.io/blog/mev-on-sui-current-state)） | sui.io 官方文章承认 MEV 存在并称推进治理机制（同链接） | UNKNOWN | 4（推断，Move） | 体量大，排序数据可查，套利机会待验证 |
| NEAR | 5,953,930,933 | 304,358,646 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 体量最大，但机制与证据均未找到，需核实口径 |
| Hedera | 109,915,028 | 1,582,230 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 机制未核实 |
| Tron | 1,499,829,097 | 77,960,223 | UNKNOWN（TVM 为 EVM 兼容，非本次“非 EVM”口径，需决定是否归入） | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 体量大，归类需决定 |
| Osmosis | 33,326,719 | 553,522 | ProtoRev：协议自营循环套利，回流 OSMO 质押者，每块末执行（[Skip ProtoRev 规范](https://skip-protocol.notion.site/x-protorev-Spec-3ba5cb368f314120bc514eb2d0a6a0dd)；[Polkachu 提案 357](https://polkachu.com/gov_proposals/357)） | UNKNOWN | 协议自营 | 协议捕获 MEV 已确认，外部套利者竞争空间有限 | UNKNOWN | 2（推断） | 协议自营，外部竞争不适用 |
| Injective | 371,953,737 | 5,276,127 | UNKNOWN | UNKNOWN | UNKNOWN（搜索无结果） | UNKNOWN | UNKNOWN | UNKNOWN | 体量可观，排序与证据未找到 |
| Sei | 272,510,636 | 11,869,706 | UNKNOWN（Sei 论文提及应用级排序，非确认的线上策略） | UNKNOWN | 研究性：批量拍卖、随机排序等（[Sei Labs 博客](https://blog.sei.io/how-application-specific-ordering-redistributes-mev/)）；未确认线上规则 | 研究综述，无线上套利统计 | UNKNOWN | 3（推断，EVM 兼容，需确认） | 排序研究活跃，线上证据缺口 |

### 原始 30d / 24h 数值（USD，DefiLlama 原值）

| chain | total30d | total24h |
|---|---|---|
| Stellar | 96935572 | 2963427 |
| XRPL | 201775056 | 8151397 |
| Algorand | 18772091 | 1428789 |
| TON | 131049350.78 | 5759811 |
| Starknet | 389292289 | 33653702 |
| Aptos | 181982085.87 | 7231394 |
| Sui | 1536984395.15 | 67694060 |
| NEAR | 5953930932.79 | 304358645.93 |
| Hedera | 109915028.33 | 1582230 |
| Tron | 1499829097 | 77960223 |
| Osmosis | 33326719 | 553522 |
| Injective | 371953737.24 | 5276127 |
| Sei | 272510635.72 | 11869705 |
| Optimism (OP Mainnet) | 1543230007.72 | 42528492.49 |

## 三、PART 2 新链雷达

时间窗口：主网上线 2026-07-09 至 2026-10-09；已宣布主网 2026-10-09 至 2026-12-09。

| 名称 | VM / 技术栈 | 主网状态与日期 | 排序（sequencer） | 上线 DEX | 来源 URL | 备注 |
|---|---|---|---|---|---|---|
| Robinhood Chain | **Arbitrum Orbit（Nitro）** | 公开主网 2026-07-01（[ArbitrumDAO 工厂页](https://forum.arbitrum.foundation/t/arbitrumdao-factsheet-robinhood-chain-mainnet-launch/31041)）；**不在窗口内（早于 07-09）**，仅作 Orbit 参考 | UNKNOWN | UNKNOWN | [eco.com](https://eco.com/support/en/articles/15859739-what-is-robinhood-chain-inside-robinhood-s-arbitrum-l2)、[madeonsol](https://madeonsol.com/blog/robinhood-chain-explained) | Chain ID 4663，gas ETH；10% 净收入归 AEP；测试网交易量来源冲突，未采用 |
| Bitpanda Vision Chain | OP Enterprise（OP Stack，二手列表提及） | 宣布于 2026-03（[Optimism 博客列表](https://optimism.io/blog/company)，未打开原文） | UNKNOWN | UNKNOWN | 同上 | 主网日期 UNKNOWN，不能确认落在窗口内 |
| Base（OP Stack → base/base） | 报道称迁往自研栈（[Decrypt](https://decrypt.co/358722/morning-minute-base-breaks-up-with-optimism?amp=1)，二手来源，未核实） | 非新链；Beryl 升级 2026-06-25（[Crowdfund Insider](https://www.crowdfundinsider.com/tag/beryl/)） | UNKNOWN | UNKNOWN | 同上 | 不属于新链雷达范围，仅记录栈变动 |
| Arbitrum Orbit 其他链（2026 窗口内） | Arbitrum Orbit | **UNKNOWN**（未找到 2026 名单） | UNKNOWN | UNKNOWN | 建议查 [L2BEAT](https://l2beat.com) 与 Arbitrum 文档 Orbit 目录 | 搜索仅返回 2024 年约 56 条链的旧数据，不采用 |
| OP Stack 其他链（2026-10-09 至 12-09 宣布） | OP Stack | **UNKNOWN**（未找到 11–12 月主网公告） | UNKNOWN | UNKNOWN | 建议查 Optimism 治理论坛、Superchain 公告 | 未找到，不猜测 |

## 四、Orbit 链专项标记（对应 Nitro 引擎）

- **Robinhood Chain**：Arbitrum Orbit，Nitro 栈，已于 2026-07-01 主网上线（早于窗口），是目前唯一有确认日期的 Orbit 新主网样本。
- 2026-07-09 至 2026-10-09 窗口内的 Orbit 新主网：**UNKNOWN**。
- 2026-10-09 至 2026-12-09 已宣布的 Orbit 主网：**UNKNOWN**。
- Arbitrum 主网排序器仍由 Offchain Labs 运营（Q1 2026，来源：搜索摘要，未核实原文）。

## 五、排序后的竞争核查候选（最多 5 个）

判定依据：机制可用性 × 实证强度 × 体量。Osmosis 为协议自营，不列入。

1. **XRP Ledger**：唯一同时具备 AMM 与订单簿、且明确支持同交易多路径的链；2021 年有可查的自成交套利研究（[arXiv 2106.16158](https://arxiv.org/pdf/2106.16158)）。30d $201.8M。缺口：AMM 段套利统计。
2. **Sui**：30d $1.54B，排序政策有官方文章（[sui.io](https://www.sui.io/blog/mev-on-sui-current-state)）。缺口：PTB 原子套利机制与线上统计。
3. **Starknet**：30d $389M，有 Nethermind / Flashbots 论坛研究与 Ekubo↔Nostra 原子套利记录（论坛级证据）。缺口：工具链为 Cairo，团队匹配度低。
4. **Stellar**：30d $96.9M，Path Payment 原生机制有官方文档。缺口：无套利证据。
5. **Sei**：30d $272.5M，排序研究活跃（[Sei Labs](https://blog.sei.io/how-application-specific-ordering-redistributes-mev/)）。缺口：线上规则未确认。

未入选但需关注：**Injective**（30d $372M，排序与证据均 UNKNOWN）、**NEAR**（30d $5.95B，机制与证据均 UNKNOWN，需核对口径）。

## 六、限制与未完成项

- 费用、免费 RPC、各链原子多跳文档：本次只完成 DefiLlama 与少量搜索，**未逐一抓取官方文档**，相关字段多数为 UNKNOWN。
- 工具难度为主观推断，不是证据。
- Aptos、TON、Hedera、Tron、Injective、NEAR 的机制与证据缺口较大，下一轮应定向搜索官方文档。
- Tron 为 EVM 兼容 TVM，是否归入“非 EVM”需决策。
- 未修改仓库中其他文件，未提交 git。
