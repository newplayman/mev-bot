# BSC 链上套利落地研究：怎么竞争、还缺什么、竞争区外有什么（2026-10-03）

分支：`claude/bsc-onchain-arbitrage-e4b563`（基线 `main@24c2c21`）｜性质：只读研究，未签名、未广播、未动用资金，未改动任何生产主机。
本文所有数字都附来源。本次新测的数据在 `reports/bsc_census/20261003/`，外部来源编号见附录 A。标注约定：
- **推导**：由引用数字算出。
- **外部知识**：未在本次核验。
- **UNVERIFIED**：仅有单一二手来源，或口径不明。

---

## 0. 一页结论

1. **头部套利区是两家 builder 主导的拍卖，小团队没有"可预期地赢"的证据。**
   - 48Club 与 BlockRazor 在 2026-09 的三天窗口内构建了 97.8% 的区块（[S8]，已核原文）。
   - 论文《MEV in Binance Builder》（2025-04 至 2026-02）确认两家生产了 87% 以上的区块、拿走约 90% 以上的 MEV 利润，且自营套利（[S15]，已核摘要）。
   - 排序规则是"gas 费 ×0.9 加直接转给 builder 的 BNB"（48Club 文档原文，[S22]），本质是第一价格贿赂拍卖。
2. **本次区块普查（1,996 块，899 秒，见 §3）给出三条硬事实。**
   - **主体利润近零**：已计价套利扣 gas 后的净利中位数为 $0.0032。
   - **利润集中在尾部**：前 5 笔占计价净利的 88.8%。
   - **钱在"下一块"**：94.6% 的计价净利来自"触发发生在上一块（gap=1）"的套利。同块 backrun 只占 3.4%。慢存活机会（gap≥2 或 40 块内找不到触发）笔数占 33%，净利只占 2.0%。
   - 因此"靠公共网络抓慢速跨块机会起步"这条路线，本次数据不支持（与 R15 的口径差异见 §3.4）。
3. **现有仓库离"在 BSC 上发出第一笔 bundle"还缺完整的执行链路。**
   - 缺的环节：执行合约（`ArbExecutorV1` 调用 Arbitrum ArbSys，写死了 RH 常量）、签名器、bundle 提交器、本地状态与 EVM 模拟、低延迟数据面、BSC 版 shadow 与风控。
   - 可直接复用的只有：采集与分析工具链、AMM 数学、Governor 框架、RH 分支上的实盘代码模式。
   - 逐项清单见 §5。
4. **竞争区外，按证据强度排序的候选（§4）：**
   - (a) **与你现有业务协同的非原子场景**：Predict.fun/Opinion 对 Polymarket 跨场做市；Aster 对 Hyperliquid/Binance 的资金费。
   - (b) **长尾代币与股票代币的原子套利**：普查里 38% 的合格套利利润在未计价的长尾代币上；你方在 RH 股票代币上已有工具。
   - (c) **清算**：只作为引擎的附加模块，不作为独立业务。
   - **hook 池（V4/Infinity）不是空白**：V4 在套利里的出现率是它在全网 swap 中占比的 2.50 倍，说明已有人在做。
5. **建议路线：先做零成本的多时段普查，再按预注册闸门决定是否花钱上机房（§6）。**
   - 第一个闸门由数据决定：本次只有一个 15 分钟窗口（周六 06:25–06:40 UTC），一笔 $32 的离群交易就占了计价净利的 65%。在多时段复测之前，**不建议采购机房、订阅或解除 `DECISION_GATE.json` 的 not_authorized**。

---

## 1. 研究范围、样本与证据边界

| 证据 | 内容 | 范围 / 局限 |
|---|---|---|
| **E1 本次区块普查** | `tools/bsc_block_census.py`。块 125,435,981–125,437,980，实际分析 1,996 块（4 次请求失败），899 秒，实测平均出块 0.451s，176,902 笔交易。数据源为 PublicNode 免费端点的完整区块与回执。 | 单窗口；周六时段；只对利润代币为 WBNB/USDT/USDC/BUSD/FDUSD/USD1 的套利计价；看不到内部 BNB 转账（无 trace），所以真实贿赂测不到。另有"利润解包成原生 BNB"的套利会被漏判：冒烟样本里约 4 笔，同期合格套利 10 笔，因此笔数是下界。 |
| **E2 离线深挖** | `tools/bsc_census_deepdive.py`。在 E1 的原始数据上做零网络重算：venue 构成、显式贿赂交易、非闭环桶。 | 同 E1。 |
| **E3 R15 延迟分类** | `reports/BSC_LATENCY_CAPTURE_R15.json`。14.47h，8,366 笔严格正收益，扣 gas 后净利 $1,308.26。 | 只有 Swap 日志与白名单池；"严格"口径由 Swap 事件的 sender/to 近似判定。 |
| **E4 四日 v2meta 重构** | `docs/r20/BSC_GATE_PROPOSAL_CN.md` §1。70.14h，36,000 笔闭环，STRICT 毛利 $4,120.69。 | 毛利未扣 gas；70.31% 的 path_incomplete 源于元数据缺失，所以是下界。 |
| **E5 外部调研** | 两份 sonnet 子代理报告，来源见附录 A。 | 关键三条（97.8%、论文摘要、48Club 排序公式）由主脑亲自核原文。论文正文数字（如 9.63M 笔）只核到摘要层面。BlockRazor"失败 bundle 无链上费用"的原文未能复核，按逻辑推论处理。 |
| **E6 仓库盘点** | sonnet 子代理逐环节盘点，附 file:line。 | 主脑抽查 5 条全部属实：ArbSys 在 `contracts/ArbExecutorV1.sol:304`，常量在 `:91-101`；`tools/live/signer.py` 为抽象类；git `35659fe` 的 `BSC_PHASE0_DECISION.json` 判词为 `NOT_COMPETITIVE_WITH_FREE_INFRA`；`tools/bsc_forward_analyze.py:735-736` 有费率单位 bug；r20 分支上有 RH 实盘代码。 |

**本次实测的基础设施约束**：PublicNode 对约 5,000–10,000 块以前（约 37–75 分钟）的 `eth_getBlockReceipts` 返回 HTTP 403，错误信息为 "Archive requests require a personal token"。所以免费端点只能做"近 1 小时"的区块普查，多时段样本必须定时采集。

---

## 2. BSC 战场结构（2026-10）

### 2.1 链参数

| 项 | 数值 | 来源 |
|---|---|---|
| 出块时间 | 0.45s（Fermi 2026-01-14 起；之后的 Osaka/Mendel 2026-04-28、Pasteur 2026-08-25 未改出块时间）；本次实测平均 0.451s | [S1][S6][S7]，E1 |
| 验证者 | 45 个（每 epoch 选 21 个出块）；turnLength=16，单个验证者连续出块约 7.2s（推导） | [S2][S5][S10] |
| 最低 gas price | 0.05 gwei；本次普查中套利交易 gasPrice 的中位数正好是 0.05 gwei | [S11][S29]，E1 |
| 区块 gas | 55M，利用率超过 95%，目标 70M（是否已全网完成：UNVERIFIED） | [S8] |
| 硬分叉频率 | 近 5 次平均约 121 天一次（推导）；Pasteur 曾要求删除配置项，否则节点无法启动 | [S7] |

### 2.2 builder 与排序：拍卖的规则

- **份额**：
  - 官方数据：48Club + BlockRazor 占 97.8%（三天窗口，截至 2026-09-01，[S8]，主脑已核原文）。
  - 本次普查：按"块内倒数第一笔非系统交易的 from"分组，`0x1266c6be…5f20` 占 41.68%，`0x4848489f…4848` 占 41.63%，合计 83.3%。**身份已核（2026-10-03 增补）**：`0x1266C6bE…5F20` 是 BlockRazor 文档写明的 builder EOA，`0x4848489f…4848` 是 48Club 文档写明的 Builder Control EOA，`0xe89c42BC…42E4`（占 0.75%）是 JetBldr 的 builder 钱包。三处均由主脑核对官方文档原文。由于分组键取的是块尾交易的 from，83.3% 是这两家份额的下界。
- **排序公式**：
  - 48Club 原文为 `sum(非 txpool 交易的 GasFee)×0.9 + 直接转给 Builder Control EOA 的 BNB`，直转优先（[S22]，已核）。
  - BlockRazor 偏好直转 BNB 多的 bundle（[S29]）。
  - JetBldr 明确要求直接转账贿赂，"不要依赖 gasPrice"（[S42]）。
- **本次普查的佐证**：
  - 套利 gasPrice 中位数 0.05 gwei，块中位数 0.0664 gwei，说明套利者不在 gasPrice 上出价。
  - 套利后紧跟显式贿赂交易的只有 16/408（3.9%），合计 $0.0375。
  - 由此推断，贿赂主要走合约内部转账（无 trace 看不到），**真实贿赂率本次未测得**。
  - Bitquery 给出的上界是"最活跃 bot 付给单一 relay 的款项与其可测利润大致相同"（[S49]，UNVERIFIED）。
- **builder 自营**：
  - 论文称 2025-05 下旬起 builder 自己部署大规模套利合约（[S15]）。
  - 本次普查中 63/408（15.4%）的套利 gasPrice 为 0，其中 55 笔在 `0x1266…` 分组的块里，`0x4848…` 分组为 0 笔。0 gas 交易只能借助 builder 的 bundle 进块（48Club 文档允许 0 gas 交易，只要 bundle 里其它交易付足费用，[S27]）。按上面核对的 EOA，这 55 笔都在 BlockRazor 的块里。这与"builder 侧或其合作方在套利"一致，但具体执行者是谁仍未证实。

### 2.3 私有流与 mempool

- **公开与私有交易占比：无法量化**（无来源）。旧探针测得 PublicNode 对已上链交易 hash 的 pending 可见率为 64.93%（git `35659fe:reports/BSC_PENDING_VISIBILITY.json`，2026-09-23，600s 窗口）。
- **看到触发交易的付费通路**：
  - BlockRazor Private Mempool $1,000/月，BSC 默认把 backrun 收益的 60% 返还用户（[S30][S31]）。
  - 48Club 拍卖 feed 需要 ≥48 SoulPoint（[S25]）。
  - bloXroute BackRunMe 需联系开通（[S39]）。
- 币安钱包、Trust Wallet 经 PancakeSwap 的交易默认走 48Club 私有池（[S45]）。
- 三明治在 GWA 之后从日均 14 万降到 1,000 以下（2025-07 数据，[S14]）。

### 2.4 利润规模（全链口径，均非我方可得）

| 口径 | 数值 | 来源 |
|---|---|---|
| Bitquery | 2026 年前 8 个月 credible 套利利润 $21.8M，均值 $0.35/笔；2025-12-19 前 100 笔占当日 99.5% | [S49]，UNVERIFIED |
| 论文 | 两家 builder 自营套利净利约 $2.23M（11 个月）；USDT 池 48Club 约 99% | [S15]，正文数字未核，论文有内部口径矛盾 |
| E3（我方，扣 gas 后） | 14.47h 内 $1,308（只覆盖白名单池） | E3 |

---

## 3. 本次实证：区块级套利普查

### 3.1 方法

- **合格 ARB 的判定**：
  - status=1，含 ≥2 条 Swap 日志且涉及 ≥2 个池；
  - tx.value=0；
  - 主体（先试 tx.to，再试 tx.from）所有代币净变化 ≥0，且存在"既转出又转入、净值为正"的闭环代币；
  - 若主体不是 tx.from，则 tx.from 不得有代币净流出。
- **修订过程**：第一版判定把 57 笔里的 49 笔路由买币误判为套利（tx.value>0、主体不闭环），主脑验收时发现，第二版修正。
- 评估了 16,047 笔多池 swap 交易，判出 408 笔合格 ARB（2.54%），其中已计价 251 笔、未计价 157 笔。
- 被排除的：带 value 的 4,728 笔、用户出币的 6,560 笔、不闭环的 4,351 笔。

### 3.2 利润与成本（已计价 251 笔）

| 指标 | p10 | p50 | p90 | 合计 |
|---|---|---|---|---|
| 毛利 USD | 0.0030 | 0.0121 | 0.0775 | 51.70 |
| gas USD | 0.0000 | 0.0101 | 0.0191 | 2.59 |
| 净利 USD（扣 gas，未扣内部贿赂） | 0.0003 | 0.0032 | 0.0622 | 49.11 |

- gas 占毛利比例：p50 0.49，p90 0.98。最大值因毛利接近 0 出现 1e16 的退化值，不采用。
- 净利为负的占 4.38%。
- **尾部集中度**：
  - 第 1 笔为 $32.13，占 65.4%（tx `0x9607de09…`，tx.to `0xfeed0014…`）。
  - 前 5 笔合计 $43.59（88.8%）。
  - 去掉前 5 笔后剩余 245 笔合计 $5.52，平均每笔 $0.0225。
- 一个计数口径注记：主脑按 jsonl 复算得 250 笔已计价，比工具少 1 笔，原因是有一笔毛利不到 5e-7 美元，在 JSON 里四舍五入成 0。

### 3.3 触发关系：钱在哪个时间尺度

| 触发类别 | 笔数（占 408） | 计价净利 USD |
|---|---|---|
| 同块，紧邻（gap=1 笔） | 39（9.6%） | 0.47 |
| 同块，非紧邻 | 92（22.6%） | 1.21 |
| **跨块，上一块（块差 1）** | **138（33.8%）** | **46.46** |
| 跨块，块差 2–5 | 15（3.7%） | 0.79 |
| 跨块，块差 6–20 | 20（4.9%） | 0.04 |
| 跨块，块差 21–40 | 12（2.9%） | 0.03 |
| 40 块内找不到触发 | 90（22.1%） | 0.10 |
| 回溯截断 | 2（0.5%） | 0.00 |

- 去掉 $32 的离群交易后，"上一块"类仍占剩余计价净利的 84%（$14.33 / $16.99，推导）。
- 在区块中的位置：前 10% 有 85 笔，中段 310 笔，后 10% 有 13 笔。

### 3.4 与 R15 结论的关系（修正一项早先的推断）

- **R15 的结论**：Class III（跨块存活）占净利的 46.08%，存活中位数 24 块（11s）。门槛提案据此认为"只做 Class III 时，公共网络也许够用"（`docs/r20/BSC_GATE_PROPOSAL_CN.md` §3.3）。
- **本次普查的发现**：跨块利润几乎全部集中在"上一块"这一档。块差 ≥2 加上"找不到触发"的笔数占 33%，净利却只占 2%。慢存活机会多是"小到不值得抢"的机会。
- **两者口径不同，不能直接否定 R15**：
  - R15 的样本是白名单池加 Swap 日志近似；本次是完整区块加回执的闭环判定。
  - R15 的存活时长按笔数取中位数；本次按利润加权。
- **结论**：在用同一工具做多时段复测之前，应把"Class III 可用公共网络捕获"标为**未证实**，不能作为路线依据。

### 3.5 venue 与竞争者

- **venue 倾斜**（ARB 内占比 ÷ 全网 swap 占比）：

  | venue | 倾斜倍数 |
  |---|---|
  | Uniswap V4 | 2.50x |
  | Uniswap V3 | 1.47x |
  | V2 | 1.10x |
  | Infinity CL | 0.91x |
  | PancakeV3 | 0.54x |

  - 44.4% 的合格 ARB 含 V4 或 Infinity 腿，这些 ARB 的计价净利为 $44.24（含离群交易）。
  - 窗口内活跃的 V4/Infinity poolId 有 450 个，其中 102 个（22.7%）至少被 1 笔 ARB 触及。
- **集中度**：
  - tx.to 的 HHI 为 609，有 230 个不同的 tx.from。
  - 按笔数第一的 tx.to 是 `0x45f260ad…`（55 笔，13.5%）。按净利，`0xfeed0014…`（$32.13）和 `0x3b0aeff1…`（$9.69）两个地址合计占 85%。
  - 主体中有 PancakeSwap V2 Router（`0x10ed43c7…`，48 笔，这类是 EOA 经路由做闭环）和 `0x9008d19f…`（23 笔，与 CoW Protocol GPv2Settlement 的跨链统一地址相同，属外部知识，未核 BSC 字节码）。后者属于批量结算的盈余，不是套利 bot。
- **未计价套利**：157 笔（38%）的利润在长尾代币上，前 4 个代币占 67%（`0xb1939843…6666` 46 笔、`0xce24439f…6666` 24 笔、`0x000ae314…556a` 22 笔、`0xfe60d057…5555` 13 笔）。长尾代币套利频繁且真实存在，但价值未知。

---

## 4. 问题一：如何与其他 bot 竞争

### 4.1 竞争的本质

- **对手**：每个机会上都有两类对手：
  - 两家 builder 的自营搜索者。他们离出块零距离，看得到所有 bundle。
  - 若干在机房共置的专业搜索者。
- **货币**：竞争的货币是**直接转给 builder 的贿赂**，不是 gasPrice。
- **结局**：同一机会上只要有 N≥2 个能力相当的竞争者，第一价格拍卖会把贿赂推向利润的全部，对应 Bitquery 的上界。

**推论**：小团队的超额利润只可能来自"有能力定价、且能及时投递的竞争者 ≤1"的机会。这只有两种来源：
1. **时延护城河**：抢"上一块触发、本块顶部"的机会，需要在区块 N 到达后约 100–200ms 内完成投递。论文估计主路由的价差持续 150–400ms（[S15]，UNVERIFIED）。
2. **定价能力护城河**：别人没建模的池型或代币，例如特殊 hook、税币、新资产类。

### 4.2 竞争杠杆（按对我方的边际价值排序）

| # | 杠杆 | 要做什么 | 依据 |
|---|---|---|---|
| 1 | **选战场** | 避开 WBNB/稳定币 2–3 跳主路由，那里 builder 自营拿走 USDT 池约 99% 的利润 | [S15]；E1 主体净利中位 $0.0032 |
| 2 | **定价广度** | revm 本地模拟，支持 V4/Infinity hook、Infinity Bin、税币（买卖税不对称、maxTx）、多跳（>3）与 V2 分叉费率表 | E1：V4 倾斜 2.50x，38% 的利润在长尾代币上；E6：现在只有两池同对检测 |
| 3 | **时延**（只在决定争"上一块"段时） | 在 builder 所在 AWS AZ 自建全节点（BlockRazor 列出 Tokyo apne1-az4、Frankfurt euc1-az2、Virginia use1-az4、Dublin euw1-az1），加加速流，本地状态增量更新，从收到区块到投递的预算按 100ms 量级设计 | [S29][S33][S34]；现状反应 1,811.86ms（E3），差 1–2 个数量级 |
| 4 | **出价策略** | 合约内按利润比例直转 BNB 给 builder 的 control EOA；按落块反馈学习每类机会的出清价；独占机会上低出价 | [S22][S29][S42] |
| 5 | **投递覆盖** | 同时接 48Club 与 BlockRazor（合计 97.8%）；bloXroute `mev_builders` 可一次转发多家 | [S8][S37] |
| 6 | **风控即试错成本** | 只走 bundle、不进公开 mempool；合约内利润断言，未入块的 bundle 不上链（逻辑推论）；不设 revertingTxHashes 就不会出现"进块并 revert 付 gas" | [S26][S29] |
| 7 | **防泄露** | builder 能看到你的 bundle 并自营同类机会；小众策略要监测"提交后被同类合约抢走"的比例，必要时分散投递 | [S15] |
| 8 | gas 效率 | 在 48Club 的排序里，gas 费只是按 0.9 折算计入的一项，直转优先；gas 效率主要影响净额，不是排序的胜负手 | [S22] |

### 4.3 不该去的地方

- 主路由同块 backrun：E1 中只值 $1.68，排序还受 builder 自营挤压。
- 三明治：GWA 过滤，加上伦理与合规问题。
- skim/sync 抽池：攻击性质，有法律风险（[R34][R35]）。

### 4.4 竞争所需的最小栈与已知价格

| 项 | 已知价格 | 来源 |
|---|---|---|
| BlockRazor 栈（Public Mempool $300 + Private Mempool $1,000 + Block Stream $500 + Node Stream $800） | 合计 $2,600/月（推导） | [S31] |
| bloXroute 同类栈 | 合计约 $2,300/月（推导） | [S38] |
| 48Club | 按 SoulPoint 分档，无订阅价；KOGE/NFT 价格未查到 | [S23][S24] |
| 机房与自建节点 | **待询价**（本研究不编造价格）；节点按官方 pruned 快照约 1.7TB 加余量规划 | [S51] |

---

## 5. 还缺什么：基础设施与代码工程清单

"阻断"指没有它就发不出第一笔 bundle；"竞争力"指影响能否赢。证据来自仓库盘点（E6），主脑已抽查。

| 层 | 需要 | 现状（证据） | 可复用 | 级别 |
|---|---|---|---|---|
| L0 数据面 | 自建 BSC 全节点（Geth 或 Reth；Erigon 已于 2025-12-31 停止支持，[S54]）部署在 builder AZ；加速块流；（可选）私有流 | 只有 PublicNode WS（只推 V2/UniV3）与 HTTP 白名单轮询（60–300s，全局 0.2 req/s，`tools/bsc_forward_capture.py:150,181`）；头延迟中位 0.786s；无 pending 常驻订阅 | 采集、封段、看门狗工具 | 竞争力（"上一块"段为阻断） |
| L1 池宇宙与状态 | 全量池注册（V2 分叉费率表、V3、Infinity CL/Bin、Uni V4 poolKey）；本地状态缓存（V2 储备、V3 tick、V4/Infinity extsload 布局） | 元数据文件不在仓库（`.gitignore` 含 `data/`）；V2 费率一律写 2500（`tools/bsc_pool_meta_fetch.py:505,680`）；Uni V4 poolKey 0/245 解析成功、Infinity 238/238（`reports/audit8/BSC_V4_INFINITY_POOLKEY_PROBE.json`）；无 Infinity Bin；所谓"PancakeV4" `0x28e2…` 疑为 Uniswap V4 PoolManager（外部知识，待核） | `tools/bsc_pool_meta_v2_fetch.py`、`tools/shadow/local_state.py` 思路 | 阻断 |
| L2 定价与搜索 | revm 本地模拟（hook、税币）；多跳与负环搜索；规模优化 | 只有两池同对检测（`tools/shadow/detect.py:78-144`）；三角环仅离线；Rust crate 拒绝 chain_id≠4663（`rust/src/config.rs:73`）；无 revm | AMM 整数数学（`tools/shadow/amm_math/*`）、二分加黄金分割（`tools/shadow/local_quote.py:274-358`） | 阻断 |
| L3 执行 | BSC 执行合约；签名器；多 builder 提交器；出价器 | 执行合约要求：无 ArbSys、无 RH 常量、支持 V2 flash swap / V3 / Infinity lock / V4 unlock 回调、支持自有库存、带利润断言、按比例直转贿赂。现状：`ArbExecutorV1` 调用 ArbSys（`:304`），RH 常量为 constant（`:91-101`），资金源只有 Morpho（`:314`），只支持两腿；签名器/提交器为抽象类（`tools/live/signer.py:6-21`）；代码中无 eth_sendBundle | 利润断言逻辑（`:302-329`）；r20 分支的 `executor_signer.py`、`live_submitter.py`、`receipt_ledger.py`、`tax_gate.py`、`ArbExecutorV2.sol` 与 Foundry 测试（RH 绑定，可借鉴模式） | 阻断 |
| L4 反馈与风控 | 落块追踪（谁赢、出价多少）；trace 级贿赂测量；PnL 账本；Governor BSC 化；代币风险门（蜜罐、卖出模拟） | Governor 链无关，但资产表只有 RH 三资产，BSC 单子会被 UNKNOWN_ASSET 拒绝（`tools/live/governor.py:83-110`）；无蜜罐检测；税探针依赖 stateOverride，BSC 提供商是否支持未验证 | Governor 生命周期、税探针缓存（`tools/rh_tax_probe_cache.py`）、本次的 census/deepdive 工具 | 阻断（风控）+ 竞争力 |
| L5 运维 | 多区域时延探针；告警推送；硬分叉升级流程；数据保留与压缩 | 告警只写文件不推送；U26D 生产检出落后 main（`docs/HANDOVER_CN.md` §9） | 现有 systemd 单元与 runbook | 竞争力 |

附带发现：`tools/bsc_forward_analyze.py:735-736` 把 PancakeV3 的 100 档（1bp）读成了 100bp。这不影响本研究，已单独开任务卡片处理。

---

## 6. 问题二：竞争激烈区之外的场景

评分口径：1 = 证据显示不可行或封闭；2 = 未证伪，需要自测；3 = 有结构性优势且利润池可量化，但未验证；4–5 = 有正期望的直接证据，本次无。

### 6.1 原子类（与套利引擎共用一套基础设施）

| 场景 | 证据 | 分 | 下一步（零成本优先） |
|---|---|---|---|
| 长尾代币路由套利（合规部分，不做抽池） | E1：未计价 ARB 157 笔（38%），前 4 个代币占 67%；价值未知 | 2 | 用池价给这批利润估值（标明估值法），加税率探测；按"每池套利者数"找单一 bot 池 |
| 股票代币（bStocks / Ondo GM / xStocks）跨池与休市价差 | BSC 上 Ondo GM 30d 成交 $317.6M（[R1]）；你方 RH 已有 `stock_arb` 工具链；Solana 研究显示休市区间价差中位数 1.0–2.5%，但"收盘买、开盘卖"在 0.3% 成本下不盈利（[R24]，不是 BSC 数据）；bStocks 1:1 转换需要资格（[R30]†） | 2（与现有能力协同） | 用现有采集统计同一股票代币在 PCS V3 / Infinity / Uni V4 之间的价差分布，分盘中与休市 |
| V4 / Infinity hook 池 | E1：V4 倾斜 2.50x、22.7% 的活跃 poolId 被触及，说明有人在做；Infinity 30d 成交 $7.2B、Uni V4 $3.0B（[R1]）；动态费 hook 会在波动时提费（[R63]†） | 2 | 按 poolId 统计竞争者数与未被套的价差；先补 V4 poolKey 解析（现为 0/245） |
| 尾部事件专用（脱锚、清算瀑布、大幅波动） | E1 前 5 笔占 88.8%；Bitquery 前 100 笔占 99.5%（[S49]） | 2 | 本质仍是时延加出价游戏；订阅按月计费，无法只在事件期付费；先用多时段普查测尾部事件的频率与赢家集中度 |
| 新池 / launchpad 毕业 | Flap 30d $605M、four.meme $35.6M（[R1]）；狙击工具已商品化，无利润实证；有预建池攻击史（[R33]） | 2 | 只读回测毕业后 N 块的含税价格路径 |

### 6.2 事件 / 拍卖类

| 场景 | 证据 | 分 | 建议 |
|---|---|---|---|
| 清算（Venus / Lista Moolah / Aave V3） | Venus 基线约 $14k/月（全体清算人，推导），利润集中在鲸鱼日（8/20 单笔 $2.84M 抵押品）；Chainlink SVR 已回收清算奖励的 29.04%，8 个实体参与（[R12][R68]）；Moolah 7.3 天只有 4 笔（[R17]） | 2 | 作为引擎的附加模块（复用状态引擎与 bundle 提交），不做独立业务 |
| 预言机驱动 / Prop AMM 过期报价 | Prop AMM 约占 BSC 成交的 6.2%，但做市商约每 100ms 更新报价、自带防御（[R60]） | 1 | 不做 |

### 6.3 非原子类：与你现有业务协同（我方的差异化）

| 场景 | 证据 | 分 | 下一步 |
|---|---|---|---|
| Predict.fun / Opinion 对 Polymarket 跨场做市 | Predict.fun 30d $303.5M、Opinion $296.7M（[R1]）；Predict.fun maker 零费，并拿 25% 的 taker 费返佣（[R55]†）；盘口比 Polymarket 薄、价差更宽（[R56]）；你已有 Polymarket 做市体系 | 3（UNVERIFIED，利润无实证） | 采集两边盘口快照 7 天，按"Predict 做 maker、Polymarket 做 taker 对冲"回放净 ROI（含结算规则差异与资金占用） |
| Aster 对 Hyperliquid / Binance 资金费与基差 | Aster TVL $786.5M（[R50]）；未查到 Aster 对 Binance 的实测价差；属于 carry，不是 MEV | 2 | 用你的 Hyperliquid 栈采集两边资金费 30 天，算扣费净年化 |
| CEX-DEX 长尾（Binance Alpha 代币） | 以太坊研究显示前三家占 73–90%（[R49]，STALE）；BSC 无数据；需要双边库存 | 2 | 只有在已有 CEX 账户与库存时才值得测 |
| 意图填单（UniswapX 非独占 filler、Across、deBridge DLN、CoW solver） | E1 中 CoW 结算地址出现 23 次；CoW solver 门槛高（[R44]†）；UniswapX 非独占 filler 无需许可（[R41]） | 2 | 先测 BSC 上 UniswapX / DLN 的订单量 |

### 6.4 排除项

- 三明治：GWA，加上合规问题。
- skim/sync 抽池与复制攻击：攻击性质。
- 稳定币 mint/redeem：需要 KYC 或机构身份。
- LST 铸赎：slisBNB 主池 24h 约 $39.7k（[R71]†）。
- keeper 赏金：池子小于成本。
- JIT：需要私有流，且以太坊上的平均 ROI 约 0.007%。
- 废弃小 DEX：流动性封顶。

---

## 7. 路线与预注册闸门

### 阶段 0：零成本只读（不花钱、不动生产）

1. **多时段区块普查**：免费端点只能回溯约 1 小时，所以每 4 小时采最近 2,000 块，连续 3 天（约 18 个窗口），覆盖工作日与周末、亚欧美各时段。复用 `tools/bsc_block_census.py` 与 `tools/bsc_census_deepdive.py`。
   - **已部署（2026-10-03，用户批准）**：在 Mac mini 的用户 crontab 里加了 `0 */4 * * *`，运行 `/Users/bendu/work/mev-bot-artifacts/bsc_block_census/run_periodic_census.sh`。
   - 运行的是固定拷贝 `bsc_block_census/pinned/tools/`（sha256 见 `pinned/SHA256SUMS`），不依赖任何 worktree。
   - 只读、无密钥、只用 PublicNode 免费端点；带互斥锁，过了 `STOP_AFTER=20261006T2330`（本地时间）后自动跳过。
   - 产物在 `bsc_block_census/periodic/<UTC 时间戳>/`，日志在 `periodic.log`。到期后请从 crontab 删掉这一行。
2. **每池竞争度**：每个池子的不同套利合约数，以及"有价差但无人套"的池子（需要本地价格重算）。
3. **长尾代币估值与税率**：给 157 笔未计价利润用池价估值；先验证 BSC 提供商是否支持 stateOverride，再做税探测。
4. **股票代币跨池价差**：复用 RH 的 stock_arb 工具。
5. （若你想走 6.3 第一项）Predict.fun 对 Polymarket 的盘口 7 天采样。

**闸门 G0**：主脑提议的预注册阈值，由你拍板。任一细分段同时满足以下三条，才进入阶段 1：
- (a) 3 天多时段样本中，该段去掉前 5 笔后的计价净利（扣 gas），折成月额 ≥ 该段所需订阅加机房月成本的 3 倍；
- (b) 该段每个机会的竞争者数（不同套利合约）中位数 ≤2；
- (c) 若该段属于"上一块"类，需在阶段 1 用实测时延复核。

都不满足，就把 BSC 原子套利标为"本轮暂停"，资源转向 6.3。

### 阶段 1：低成本影子（需你批准月度支出）

- 单机房（按多区域探针实测结果选 AZ）、自建节点、1 个加速流。
- 跑 BSC 版 shadow：每块生成"我方会提交的 bundle"，与实际落块对照，产出机会保留率、漏利率、误滤率、扣贿赂后净值，以及端到端时延分布。
- **闸门 G1**：目标段的机会保留率与扣贿赂后净值（按观测到的出清价出价）≥ 3 倍月成本，并且结论在 3 档时延假设下方向不翻转。

### 阶段 2：微实盘（需按 live-trading-gate 书面授权）

- 新的 BSC 执行合约，加签名器、双 builder 提交器、Governor BSC 化。
- 只走 bundle；用小额自有库存，不借贷；设止损与日亏上限。
- 解除 `DECISION_GATE.json` 的 not_authorized 必须由你本人书面确认。

---

## 8. 未知项：能改变判定的下一项验证

| 未知 | 影响 | 怎么补 |
|---|---|---|
| 时段稳定性：只有 1 个 15 分钟窗口，周六，离群交易占 65% | 所有分布 | 阶段 0 第 1 项 |
| 真实贿赂率（内部转账看不到） | 搜索者真实毛利空间 | trace 节点，或 BlockRazor Bundle Tracing $1,500/月（[S31]）；或阶段 1 自建节点开 trace |
| 0 gas 套利的执行者 | 自营行为归属 | builder EOA 已核（BlockRazor / 48Club / JetBldr）；执行合约与 builder 的关系仍需链上追踪 |
| 漏判：利润解包为原生 BNB 的套利 | 笔数下界，冒烟样本里可能漏数十% | 需要 trace |
| 未计价长尾利润的价值 | 长尾路线的规模 | 阶段 0 第 3 项 |
| R15 Class III 与本次 gap 分档的口径差异 | "慢机会"路线的真伪 | 用同一工具做多时段复测 |
| 各 AZ 真实时延 | 机房选址与"上一块"段可行性 | 多区域探针 |

---

## 附录 A：外部来源

S 编号来自基础设施调研，R 编号来自利基调研。† 表示只有搜索摘要、未抓到原文。

- [S1] https://www.bnbchain.org/en/blog/fermi-hard-fork-accelerates-bsc-to-0-45-second-block-times （2026-01-07）
- [S2] https://docs.bnbchain.org/bnb-smart-chain/introduction/ （2026-03-16）
- [S5] https://raw.githubusercontent.com/bnb-chain/BEPs/master/BEPs/BEP-619.md
- [S6] https://www.bnbchain.org/en/blog/osaka-mendel-hard-fork-strengthening-bnb-chain-after-sub-second-speed-gains （2026-04-16）
- [S7] https://www.bnbchain.org/en/blog/pasteur-hardfork-arrives-on-bsc-mainnet-on-august-25 （2026-08-14）
- [S8] https://www.bnbchain.org/en/blog/post-pasteur-hard-fork-bsc-packs-28-more-gas-per-block-with-more-scale-ahead （2026-09-14，主脑已核"97.8%"原文）
- [S10] https://docs.bnbchain.org/bnb-smart-chain/validator/overview/
- [S11] https://www.bitget.com/news/detail/12560604996708 （二手，转述官方 0.05 gwei）
- [S14] https://www.bnbchain.org/en/blog/how-the-goodwill-alliance-slashed-sandwich-attacks-by-95 （2025-07-02）
- [S15] https://arxiv.org/abs/2602.15395 《MEV in Binance Builder》，Wang、Li、Yu、Gramoli、Chen（2026-02-17，主脑已核摘要）
- [S22] https://docs.48.club/puissant-builder/send-bundle.md （主脑已核排序公式原文）
- [S23][S24][S25][S26][S27] https://docs.48.club/ （SoulPoint、拍卖 feed、bundle 状态、FAQ）
- [S29] https://docs.blockrazor.io/transaction-submission/block-builder/send-bundle.md
- [S30][S31] https://docs.blockrazor.io/transaction-submission/rpc/bsc.md ；https://docs.blockrazor.io/get-started/pricing.md
- [S33][S34] https://docs.blockrazor.io/get-started/blockchain-edge-fabric.md ；https://docs.blockrazor.io/streams/node-stream/bsc/full-node-synchronization （厂商自测）
- [S37][S38][S39] https://docs.bloxroute.com/bsc/submit-bundles/bsc-bundle-submission ；https://bloxroute.com/pricing/ ；https://docs.bloxroute.com/backrunme-program/overview
- [S42] https://jetbldr.xyz/api_bsc/eth_sendbundle/
- [S45] https://blog.pancakeswap.finance/articles/introducing-pancake-swap-mev-guard-on-bnb-chain-better-rates-and-safer-swaps-with-one-click （2025-03-13）
- [S49] https://bitquery.io/investigations/crypto-arbitrage-69-cents （2026-08-31，厂商，UNVERIFIED）
- [S51] https://github.com/bnb-chain/bsc-snapshots
- [S54] https://www.bnbchain.org/en/blog/important-update-bnb-chain-client-support-and-erigon-sunset （2025-11-25）
- [R1][R2][R3] DefiLlama API：https://api.llama.fi/overview/dexs/bsc 、/overview/fees/bsc 、/protocols （2026-10-03 取数）
- [R12] https://community.venus.io/t/vrc-venus-dual-vendor-oev-trial-chainlink-svr-performance-report/5776 （2026-05-05）
- [R17] https://github.com/DefiLlama/dimension-adapters/pull/9844
- [R24] https://github.com/Amirhouschang/tokenized-vs-nasdaq-stocks-after-hours （Solana 数据）
- [R30] bStocks 转换规则（PRNewswire，†）
- [R33] https://www.chaincatcher.com/en/article/2166867 （2025-02-11，STALE）
- [R34] https://www.darknavy.org/web3/exploits/fee-token-skim-exploit/ ；[R35] https://www.certik.com/blog/sof-laxo-incident-analysis
- [R41] UniswapX filler 文档；[R44] CoW solver onboarding（†）
- [R49] https://drops.dagstuhl.de/storage/00lipics/lipics-vol354-aft2025/html/LIPIcs.AFT.2025.26/LIPIcs.AFT.2025.26.html （以太坊，STALE）
- [R50] https://www.coingecko.com/en/exchanges/aster-futures
- [R55] https://docs.predict.fun/knowledge-base/maker-rebates （†）；[R56] https://www.crypticorn.com/predict-fun-vs-polymarket/
- [R60] https://0x.org/post/propamm-shenanigans ；[R63] https://docs.pancakeswap.finance/trade/pancakeswap-infinity/hooks （†）
- [R68] https://community.venus.io/t/venus-monthly-report-august-2026/5941 ；[R71] CoinGecko slisBNB / asBNB（†）

## 附录 B：本次产物位置

- 工具（含测试，已过 `tools/check_no_synthetic.py`）：`tools/bsc_block_census.py`、`tools/test_bsc_block_census.py`、`tools/bsc_census_deepdive.py`、`tools/test_bsc_census_deepdive.py`。新增的 BSC 常量登记在 `tools/protocol_constants_allowlist.toml`，代币 symbol 已链上核验。
- 摘要（进仓库）：`reports/bsc_census/20261003/{census_report,deepdive_report}.{md,json}`、`token_meta.json`。
- 原始数据（不进仓库）：`/Users/bendu/work/mev-bot-artifacts/bsc_block_census/full_20261003b/`，其中 `raw/` 177MB，另有 `arbs.jsonl`。
