# BSC 低延迟服务、出价机制与 MEV 生态（2026-10-03）

本文是 [BSC_ONCHAIN_ARB_RESEARCH_20261003_CN.md](BSC_ONCHAIN_ARB_RESEARCH_20261003_CN.md) 的配套，回答三个问题：
1. 哪些服务商能让我们做到约 100ms 内投递？
2. 光靠快能不能抢到单，还是必须叠加贿赂？
3. BSC 的 MEV 生态和夹子 bot 怎么赚钱？

**证据口径**
- **厂商自测**：所有"领先 X ms"的数字都是厂商自测，基线是厂商自选的"普通节点"，没有独立第三方基准。
- **推导**：由文档参数算出，没有在主网实测。
- **原文已核**：主脑亲自核过原文，共两条：
  - builder 贿赂地址的身份（48Club、BlockRazor、JetBldr 三家的官方文档原文）；
  - 48Club 的排序公式。
- 其余内容来自 sonnet 子代理调研，来源见文末。

---

## 1. 一句话结论

1. **速度是入场券，贿赂决定输赢。**
   - bundle 必须在 builder 的打包截止点之前到达，晚了出多少钱都进不了这一块。
   - 在截止点之前到达的 bundle，按"直接转给 builder 的 BNB（加上打 9 折的 gas 费）"排序，先到不占优。
   - 套利交易的 gasPrice 都停在 0.05 gwei 的下限，真正的出价走"合约内直接转 BNB 给 builder 地址"。
2. **你的对手不只是别的搜索者，还有 builder 自己。**
   - 本次普查有 63/408 笔套利的 gasPrice 为 0，其中 55 笔在 BlockRazor 的区块里，48Club 的区块里 0 笔。区块的 builder 按"块尾交易发给哪家的贿赂地址"识别，三个地址均按官方文档核对。
   - 0 gas 交易只能经 builder 的 bundle 进块。
   - 论文 arXiv 2602.15395 称 2025-05 下旬起 builder 自营大规模套利，且搜索者的交易几乎从不排在 builder 交易之前。
3. **"100ms 投递"的瓶颈在区块何时到你手里，不在投递通道。**
   - 推导：下一块的时间戳是 T+450ms，builder 需要约 100–200ms 打包并送达 validator（BlockRazor 官方 2025-07 的说法，当时出块是 0.75s，时效存疑）。
   - 所以 bundle 要在 T+250 到 350ms 之前送到 builder。
   - 免费 RPC 的区块头中位要晚到 786ms，结构上不可能赶上。付费区块流号称领先普通节点 30–240ms，但绝对到达时刻没人公布，必须自己实测。

---

## 2. 低延迟服务商（BSC 专项为主）

| 服务 | 能做什么 | 机房 | 厂商自测领先 | 价格 | 免费 / 试用 |
|---|---|---|---|---|---|
| **BlockRazor Block Stream** | gRPC 推送新区块（头、交易列表、下一任 validator） | Frankfurt / Tokyo / Dublin / Virginia | 比普通节点平均领先 60.4 / 61.5 / 239.1 / 69.0ms（Dublin / Frankfurt / Tokyo / Virginia） | $500/月，或 $50/天 | 按天付费即可试 |
| BlockRazor Public Mempool | 公开 pending 交易流 | 同上 | 平均领先 29–136ms | $300/月，或 $30/天 | 同上 |
| BlockRazor Private Mempool | 私有订单流拍卖（OFA）的搜索者入口 | Tokyo / NY / Frankfurt / Dublin | 未公布 | $1,000/月，或 $100/天 | 同上 |
| BlockRazor Node Stream | 你自建的 geth 把它的 relay 设为 TrustedNode，经 P2P 直接收区块和状态 | 同 4 个 relay | 平均领先 32–113ms | $800/月，或 $80/天 | 同上 |
| BlockRazor Fast Submit | 到 builder 的专线投递 | builder 位于 AWS apne1-az4 / euc1-az2 / use1-az4 / euw1-az1 | 洲际约快 50ms，同洲约快 20ms | $1,000/月，或 $100/天 | 同上 |
| **BlockRazor Package** | Block Stream×2、Public Mempool×2、Node Stream×1、Fast Submit、Call Bundle、Tx Trace、Broadcast Tx | — | — | $1,250/月；单项相加为 $4,300（推导） | — |
| BlockRazor 免费账号 | 拿 auth token 后可用 `eth_sendBundle` 和私有交易提交 | — | — | $0 | 是 |
| **bloXroute** | bdnBlocks 区块流、mempool、state diff 与 trace；`blxr_submit_bundle` 可一次转发给 48club / blockrazor / jetbldr / nodereal | Virginia / London / Singapore / Germany / Tokyo | Frankfurt 7 天里 76.6% 的区块先于 BlockRazor 到达，中位领先约 4ms（2026-02，厂商自测，与 BlockRazor 的说法冲突） | Block Data $500、Mempool $300、State Diffs $1,000、Gateway $1,500 | 免费 Intro 账号可提交交易；数据流未见试用 |
| **48 Club（Puissant）** | `eth_sendBundle`、私有交易、拍卖 feed（≥48 SoulPoint）；带状态的 feed 需 ≥480 SP | Frankfurt | 未公布 | 无订阅费，按 SoulPoint 分档限速（访客档 50 笔/9s、每个 bundle 最多 5 笔） | 访客档免费 |
| NodeReal | MegaNode WS（newHeads / pending）；自有 builder | 未公布 | 未公布 | 免费档，付费 $31–399/月（年付） | 是 |
| JetBldr | builder `eth_sendBundle` | geo-DNS | 未公布 | 未见价目 | — |
| Merkle / Blink | 私有 mempool RPC | 未公布 | P95 RPC 往返 <150ms（不是区块到达） | 免费到 25 RPS | 是 |
| QuickNode / Chainstack / GetBlock / Alchemy / Ankr / dRPC / Infura | 通用 RPC 和 WS | 多区域 | 只公布 RPC 往返，不公布区块到达 | 都有免费档；QuickNode 首月试用 | 是 |

**通用 RPC 与专用流的区别**
- QuickNode 这类通用 RPC 的链路是：区块先到它的节点，导入、验证完再推给你。你多付出它的处理延迟和 TLS 往返，而且本地没有状态，模拟还要再发一次请求。
- 专用区块流（BlockRazor Block Stream、bloXroute bdnBlocks）推的是**尚未验证**的区块，所以更快，但不带状态。
- Node Stream 或 bloXroute Gateway 则是让你**自己的全节点**直接从 relay 拿区块，状态就在本地内存里。做"上一块触发、下一块落地"的套利，这种组合才有意义。

**可选的组合**（只用有出处的价格相加，标推导）
- **零成本基线**：BlockRazor 免费账号、48Club 访客档、bloXroute 免费 Intro，再加一台自建 geth（服务器费另计）。只能验证投递和出价，不能改善延迟。
- **实测档**：BlockRazor 按天买，Block Stream + Public Mempool + Node Stream = $160/天，跑 3 天约 $480（推导）。在同一台机器、同一时钟下记录 `本地接收时间 − 区块头毫秒时间戳`，拿到真实延迟后再决定要不要包月。
- **生产档**：BlockRazor Package $1,250 + bloXroute Block Data $500 = $1,750/月（推导），双源取先到；要加私有订单流再加 $1,000。

这些付费都超出当前 `DECISION_GATE.json` 的授权，必须由你单独批准。

---

## 3. 速度和贿赂：BSC 怎么决定谁进块

**一个区块的生命周期**（出块 0.45s，每个 validator 连续出 16 块）：

```
用户 / 搜索者 ──bundle──▶ builder（48Club、BlockRazor 等）
                            │ 按"得分"排序、合并 bundle，自营套利也在这里插入
                            ▼ 带出价的完整区块（BEP-322 bid；BEP-675 BidBlock）
                    validator（经 mev-sentry）
                            │ 在截止点前选出价最高的块，签名出块
                            ▼
                         上链
```

**排序规则**（各家官方文档）：

| builder | 得分 | 贿赂收款地址 |
|---|---|---|
| 48Club | 非 txpool 交易的 gas 费 ×0.9 + 直接转给 Builder Control EOA 的 BNB（原文已核） | `0x4848489f0b2BEdd788c696e2D79b6b69D7484848`（原文已核） |
| BlockRazor | 文档称偏好"转给 builder EOA 的 BNB 更多"的 bundle | `0x1266C6bE60392A8Ff346E8d5ECCd3E69dD9c5F20`（原文已核） |
| bloXroute | 私有交易 gas 费 ×0.9 + 动态费用支付，后者权重更高 | 动态费用合约 `0x6374…5f9b` |
| NodeReal | gas 费 ×(1−燃烧率) + 转给系统地址的小费 | `0xfff…fffe` |
| JetBldr | 要求直接转 BNB 给 builder 钱包；读取 builder 余额的 bundle 会被降权 | `0xe89c42BC188c993273Ab34231e12ae60c73042E4`（原文已核） |

- gas 费打 9 折是因为 BEP-95 会销毁 10% 的 gas 费，直接转账没有损耗。所以理性的出价方式是：gasPrice 填下限，利润的一部分在合约里直接转给 builder。普查里套利 gasPrice 中位数恰为 0.05 gwei，与此一致。
- 同一个机会有多个 bundle 时，按得分从高到低模拟，得分高者先吃掉价差，后面的模拟无利可图被丢弃。这一点是推导：48Club 的状态接口说明，"与其它 bundle 竞争且优先级更低"的 bundle 不会被送去 validator。
- `positionFirst=false`（默认）时，晚到的 bundle 可能被追加到块尾，但已经失去头部位置。`noMerge=false`（默认）允许 builder 把互不冲突的 bundle 合并进同一块。
- **截止点**：没有任何 builder 公布具体毫秒值。validator 侧 reth-bsc 默认预留 120ms（PR #487，2026-09）；BlockRazor 官方称打包送达需 100–200ms（2025-07，当时出块 0.75s）。
- **贿赂要给多少**：没有公开的系统性数据。搜索者在论坛自述三明治时代"贿赂最高 95% 以上"（匿名，UNVERIFIED）；Bitquery 估计头部 bot 的贿赂上界约等于其全部可测利润（UNVERIFIED）。理论上，同一机会上只要有两个以上能力相当的人竞争，第一价格拍卖会把出价推向利润的全部，剩给赢家的很少。

**对我们的含义**
1. 先解决"能不能赶上截止点"：需要自建节点加付费区块流，部署在 builder 所在的 AWS 可用区。
2. 再解决"出多少"：按落块反馈学习每类机会的出清价。在别人看不到、或算不准的机会上（长尾、特殊池型、新资产），才可能低价成交。
3. 免费额度下的实验只能做投递与出价的可行性验证（bundle 没进块不花钱），赚不到"上一块"那类机会。

---

## 4. BSC 的 MEV 生态与夹子 bot

**利益链条**：

```
用户 / 钱包 / DEX
  └─ 私有 RPC（48Club Privacy RPC、BlockRazor RPC、bloXroute、Merkle）
       ├─ 订单流拍卖：把可 backrun 的交易提示给搜索者
       │    BlockRazor 把 backrun 收益的 60% 返给用户；48Club 返现比例未公布
       └─ 搜索者：bundle = 触发交易 + 自己的套利交易 + 给 builder 的 BNB
            └─ builder（48Club + BlockRazor 占 97.8% 的块）
                 收贿赂，同时自营套利，与外部搜索者竞争
                 └─ validator：选出价最高的块；收益 = builder 让出的部分 + gas 费
                      └─ 委托人（间接分润）
```

币安钱包、Trust Wallet 经 PancakeSwap 的交易默认走 48Club 的私有池（PancakeSwap MEV Guard，2025-03）。

**夹子（三明治）bot 如何赚钱、现在还剩多少**
- **原理**：看到一笔大额、滑点设置宽的买单，在它前面先买（推高价格），让它以更差的价格成交，紧接着在它后面卖出，赚走用户的滑点。前中后三笔要放在同一块、同一 bundle 里。
- **GWA 之后**：2025-03 成立 Good Will Alliance，48Club、BlockRazor 等 builder 在打包时过滤三明治，validator 只接受加盟 builder 的块。官方称日均攻击从 14 万降到 1,000 以下（2025-07-02，官方自报）。二手转述的 Hildobby 数据称 2025-06 有反弹，口径冲突（UNVERIFIED）。2025-07 之后没有找到第三方统计。
- **残余方式**（来源指出的可能性，不是结论）：
  - 非加盟 builder 的区块；
  - 跨块三明治：官方承认难以检测；
  - 走公开广播、没有 MEV 保护的高滑点交易；
  - 私有 RPC 保护不完整：BlockRazor 曾提醒"并非所有 MEV-Protect RPC 都保证隐私"，STALE。
- **结论**：三明治已经被主流 builder 主动过滤，还涉及伦理与合规问题，不在我们的考虑范围内。

**其它 MEV 类型**
- **backrun 套利**：主战场，builder 自营占主导（稳定币路径上 48Club 约拿 99%，论文数据）。
- **清算**：单次事件里竞争很开放，2026-03 Venus THE 事件有 254 个地址抢清算，但平时池子小。
- **狙击上新**：48Club 的拍卖 feed 已把 four.meme 创建事件列为信号。
- **JIT**：BSC 上无数据。

---

## 5. 建议的下一步（需你批准的标注在后）

1. **零成本**：用 BlockRazor 免费账号和 48Club 访客档，验证"构造 bundle、提交、查询状态"整条链路。等签名器实现并获书面授权后才能发真实 bundle，当前 not_authorized。
2. **小额实测**（需批准约 $480）：在 builder 同可用区租一台临时机，用 BlockRazor 按天服务做 3 天区块到达延迟 A/B。
3. 实测延迟出来之后，再按主报告 §7 的闸门决定是否进入影子阶段。

---

## 来源

主要一手来源：
- docs.48.club（send-bundle、SoulPoint、拍卖 feed、Privacy RPC）
- docs.blockrazor.io 与 github.com/BlockRazorinc/blockrazor_docs_en（定价、Block Stream、Node Stream、Fast Submit、builder、OFA）
- docs.bloxroute.com、bloxroute.com/pricing，以及 bloXroute 对 BlockRazor 的基准测试（2026-02-27）
- docs.nodereal.io、jetbldr.xyz/api_bsc
- BEP-322、BEP-675、BEP-703
- reth-bsc PR #487
- BNB Chain 官方博客：GWA 2025-03-18、2025-07-02、2025-07-21；Pasteur 2026-08-14；2026-09-14
- arXiv 2602.15395
- BNB 论坛"MEV in BSC, Is It Still a Thing?"、bsc issue #3218（社区自述）
- 各 RPC 厂商定价页（2026-10-03 访问）

完整来源表见子代理报告存档 `~/bsc_research/session_logs/20261003/`（U26D）。
