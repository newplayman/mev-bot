# Base 研究线章程（2026-10-08 立项）

分支 `research/base-line`，工作树 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-line`。
二级指挥 `t2-base`（全新 codex 会话，不复用 RH 线的 t2-census / t2-feed / t2-node / t2-p4）。
本线与 RH 研究线**完全隔离**：不用 RH 节点、不用 U26D、不读写 `mev-bot-artifacts/ops/t2/*`、不碰 P4 / 实盘。

## 1. 为什么选 Base（以 OP 主网作同栈扩展）

约束：几乎没有资金；没有自建基础设施，也不租高价 RPC；只有若干免费 RPC 服务商的 key。

| 候选 | 结论 | 主要理由 |
|---|---|---|
| **Base（+OP）** | **选** | ①按优先费排序（Flashblocks 约 200ms），劣势基础设施可部分用"出价"弥补，而 FCFS 链只能拼共置延迟；②协议任务类机会可零本金原子闭合：PoolTogether `LiquidationPair` 闪兑回调、Morpho Blue 零费率闪电贷、UniswapX `executeWithCallback`；③免费 RPC 支持最广，gas 便宜；④OP Stack 同栈，工具可平移到 OP |
| Arbitrum | 不选 | PGA 改制后有付费 Fast Feed（门票下限 17 USD/轮，按 24h 轮次约 510 USD/月），付费方先看到数据；与 RH 同栈的复用价值主要在低延迟基础设施，而这正是我们没有的 |
| BSC | 不选 | 本仓库 10/3 的研究已发现 builder 自营套利、短路径被高度覆盖；免费端点只能回溯约 5,000 块回执 |
| HyperEVM | 不选 | 跨 Core 的价差非原子，需要库存与对冲资金 |
| Solana / Sui | 不选 | 新执行栈，接入成本高，与现有 EVM 积累不衔接 |
| Ethereum L1 | 不选 | builder / 独家订单流主导，gas 成本对小额不友好 |

依据：`/Users/bendu/Downloads/多链链上套利机会调研报告（GPT）.md`（第二、五、八节）与本仓库 `docs/bsc/EVM_CHAINS_ARB_SURVEY_20261004_CN.md`（分支 `claude/bsc-onchain-arbitrage-e4b563`）。
**注意：上述是"研究投入产出比"判断，不是盈利证据。Base 也是机器人最密集的 L2 之一，热门池通用套利明确不做。**

## 2. 研究对象（只做"协议任务型"机会）

按优先级：
1. **PoolTogether V5 收益清算**（Base / OP 的 `LiquidationPair` + 官方 `UniswapFlashLiquidation` 参考合约）：零本金、按拍卖价格衰减，竞争在"谁算得准、路径好、出价合适"。
2. **Morpho Blue 小额清算**（Base 上 Morpho 规模最大；零费率闪电贷）：只看能立即变现的抵押品。
3. **UniswapX 在 Base 上的非独占订单**（公开订单接口有缓存与 4 RPS 建议，采样缺口要记账）。
4. 其他同类：Euler v2 清算、Moonwell / Aave 小额清算、带即时 mint/redeem 的资产转换路径。新增对象须由二级写进 TASKS 并说明"为什么我们比现有参与者更适合"。

明确不做：热门池两三跳价差、三明治、新池狙击、JIT、跨链/CEX 搬砖、任何需要跨交易持仓的策略。

## 3. 14 天筛选实验（2026-10-08 → 2026-10-22）

| 阶段 | 交付 |
|---|---|
| A 入口与可达性 | 每个对象：合约地址（官方来源）、数据从哪来、何时可见、能否原子闭合、需要多少本金、现有执行者有几家 |
| B 历史普查（只读） | 历史成交逐笔：执行地址聚类、成交时点（拍卖已衰减多久 / 健康度跨线后多久）、隐含净利（扣 gas、兑换成本）、集中度 |
| C 影子回放 | 对可观察的机会，按延迟 0.2 / 0.5 / 1 / 2 / 5 s 与 B+1 / B+2 / B+5 计算剩余净利；比较自有资金 / 协议回调 / 闪电贷三种资金方式 |
| D 经济判定 | 继续 / 停止 / 证据不足；月净收益 = 成功净额 − 失败成本 − 基建费 − 其他 |

每个机会先回答六问：为什么有利润？何时能看到？哪个位置还能成交？要多少资金？失败损失什么？为什么我们比现有参与者更适合？

### 停止条件（任一命中即停该对象，写 REPORT）
1. 按乐观可达成交计算，理论上限也覆盖不了成本。
2. 只靠拿不到的信息或位置才能赚钱（记为"不可达机会"，不计入收益）。
3. 利润主要来自无法立即兑现的库存。
4. 数据不完整：写"证据不足"，不得把未知填成乐观数字，不得用短样本外推日收入。

## 4. 预算与资源硬约束
- **新增固定开支 = 0**。只用免费 RPC key 与公共端点；任何付费方案（含升级套餐、按量计费、S3 归档数据）须写 `[NEED-APPROVAL]`。
- **RPC 路由（用户 2026-10-09 定）**：免费公共 RPC 轮询池优先，Alchemy key 只作最后兜底（详见 `ops/t2/PROTOCOL_CN.md`「资源」）。
- 免费 key 集中放在 `~/.config/mev-research/base_rpc.env`（chmod 600，用户维护），代码只读环境变量；key 不进命令行、代码、日志、报告。
- 每个服务商必须有限速器 + 用量台账（`ops/t2/base/RPC_USAGE.md` 每日一行），接近免费额度 80% 时降速并告警。
- 数据目录：`/Volumes/My Passport/Local-Migrations/base-research-data/`，总量上限 20 GB；不写 Mac 主盘。
- 研究阶段**不导入私钥、不部署合约、不广播交易**。是否进入小额实盘由用户另行授权。
