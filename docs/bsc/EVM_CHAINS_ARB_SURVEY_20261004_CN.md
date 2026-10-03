# EVM 链套利机会横向调研（BSC 以外，2026-10-04）

**来源与核实**

- 调研由 sonnet 子代理完成，覆盖 25 条以上的链，其中 4 组由它再派下级子代理完成。完整报告和来源表存档在 U26D：`~/bsc_research/session_logs/20261004/`。
- 主脑亲自核实的只有两篇论文的摘要原文：
  - arXiv 2509.22143（Arbitrum Timeboost）
  - arXiv 2606.00720（Base 套利与 spam）
- 其余数字均为子代理引用，原有的 UNVERIFIED / STALE / CONFLICT 标记保留不动。
- 公开实证（套利净利、集中度、时延）只有 Arbitrum、Base、Polygon（Rio 升级之前）、Ethereum 有，其中 Ethereum 和 Polygon 的数据偏旧。其它 20 多条链没有任何公开的套利利润数据，评分只依据排序机制和规模，置信度低。

## 1. 先按排序机制分类

| 类型 | 代表链 | 竞争本质 | 出块方自营风险 |
|---|---|---|---|
| PBS 拍卖，builder 可自营 | Ethereum L1、BSC | 拼贿赂 | 高，已知：Ethereum 头部 builder 垂直整合 CEX-DEX 搜索者；BSC 见本目录主报告 |
| priority fee 排序 + Flashblocks | Base、OP、Unichain、World Chain | 拼 gas 费，加上大量 spam 探测 | 中：单一 sequencer，政策多未公开；Unichain 运营方 Uniswap 计划把 MEV 内部化 |
| FCFS / 快速通道拍卖 | Arbitrum（Timeboost）、Robinhood Chain、Mantle（FIFO） | 拼延迟，需要与 sequencer 共置 | 中：单一 sequencer；Arbitrum 文档对 MEV 政策没有说明 |
| 新兴高性能 EVM | Monad（PGA + FastLane）、HyperEVM（priority fee 被销毁）、MegaETH（单 sequencer，计划出售"邻近席位"） | 结构未固化 | MegaETH 高；其余未查到 |

## 2. 关键事实（已核或有一手来源）

- **Arbitrum**（arXiv 2509.22143，摘要已核）
  - 3 个实体赢下 99.74% 的 express lane 拍卖。
  - 约 30% 的加速交易回滚。
  - 有利可图的 MEV 集中在块尾，优先权价值有限；DAO 拍卖收入持续下降。
  - 以下正文数字由子代理引用，未核：一段窗口内 715,450 笔原子套利、73 个套利者；常规通道平均每笔 $0.78；全链合计约 $4.7k/日；约 90% 的套利不走 express 通道。
- **Base**（arXiv 2606.00720，摘要已核）
  - 链上盲试型（probabilistic）搜索只占 23% 的套利，却产生 95% 的 spam、消耗 20% 的 gas。
  - Flashblocks 上线和最低 base fee 上调后，这类 bot 被淘汰。
  - 以下正文数字由子代理引用：4,365 个套利 bot 地址。
- **Ethereum L1**（relayscan，2026-10-03 当日 24h）：builder 份额 Titan 51.5%、Quasar 23.7%、BuilderNet 13.5%。另据论文，接入 builder 的 CEX-DEX 搜索者只能留住 10–15% 的利润。
- **HyperEVM**（官方文档）
  - priority fee 被销毁。
  - CoreWriter 写入 HyperCore 被刻意延迟数秒，precompile 读取则是同块的。
  - 唯一的盈利证据是团队自述："6 个月赚 $500 万"（UNVERIFIED）。
- **Monad**：单人自测 7 天（UNVERIFIED），全链 priority fee 约 $3.3k/日，FastLane 出价约 $1.5k/日，backrun bundle 为 0，前 5 个地址占 46%。
- **Polygon PoS**
  - Rio 升级（2025-10）后，每个 span 由单一 producer 出块，producer 是 Polygon 运营的已知集合。
  - 升级前的原子套利约 $1.8 万/日，其中 spam 占 94.7%。
  - 升级后无数据。
- **Robinhood Chain**
  - DefiLlama 记录的 30 天成交 $53.9B，与 TVL $1.05B 之比约 51 倍，远高于 Base 的 4.6 倍和 Arbitrum 的 4.3 倍，可能存在刷量或重复计量，需用己方 radar 数据校准。
  - 二手来源称"预计会上 Timeboost"（UNVERIFIED）。若上线，排序规则会改变，需要盯住。
- **Blast**：2026-10-02 宣布关停（三家二手来源一致报道），排除。

## 3. 主脑判断：优先级

**"公平"不等于"有钱"。** 在 FCFS 的链上不用和裁判竞争，但要和共置在 sequencer 旁边的专业团队拼延迟，而且利润池可能很小（Arbitrum 原子套利全链约 $4.7k/日）。所以排序依据是：协同程度 × 验证成本 × 机制，而不是只看公平性。

| 优先级 | 链 | 理由 | 最便宜的验证 |
|---|---|---|---|
| 0（进行中） | Robinhood Chain | 隔壁会话正在推进 micro-live；同样是 FCFS 加公开 sequencer feed | 以己方 shadow 数据为准 |
| **1** | **Arbitrum One** | 与 RH 同为 Nitro 栈，sequencer feed 解码、本地报价、Governor 可直接复用；Ohio（AWS us-east-2）已有机器；有公开的学术基线可以对照 | 把 BSC 普查工具移植到 Arbitrum（换地址和 topic，加 express lane 识别），用免费 RPC 抽样统计每笔净利中位数、集中度、触发时延、express 占比 |
| **2** | **HyperEVM** | 与你的 Hyperliquid 永续业务协同最强；没有"贿赂出块方"这条通道；做非原子的 Core↔EVM 价差，用你已有的 Core 交易链路对冲 | 用已有的 Hyperliquid Core 行情，加上 HyperEVM 区块（公共 RPC 限 100 次/分钟/IP；S3 按请求付费，需另批预算），统计 AMM 相对 Core mid 的偏离幅度与持续时间，对照手续费与约 0.04% 的阈值 |
| 3 | Polygon PoS | AMM 规模约 $4.7B/30d；Rio 之后结构未知 | 抓 24h 区块，按 producer 分组做与 BSC 同样的"0 gas 自营"检验 |
| 观察 | Monad、Avalanche | Monad 利润池小但结构新；Avalanche 是公开 mempool 加 priority fee，但零数据 | 暂不投入 |
| 不投入 | Ethereum L1、Base、OP、Unichain、Linea、Scroll、zkSync、Mantle、Ink、Soneium、World Chain、Berachain、Sonic、MegaETH、Blast、Arc、Tempo、Katana、Abstract、Sei、Plasma | 被拍卖吃掉利润，或 bot 已经过密，或规模太小，或运营方自营或设限，或正在关停 | — |

## 4. 需要跟踪的变量
- Robinhood Chain 是否上 Timeboost。
- Polygon Rio 之后的 MEV 结构。
- Sei Giga 共识启用。
- OP Stack 的 Flashblocks 迁移到 Subblocks。
- Ethereum Glamsterdam / ePBS 主网日期。
