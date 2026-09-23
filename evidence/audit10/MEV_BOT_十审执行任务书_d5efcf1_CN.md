# MEV_BOT 十审执行任务书：全链错位侦测 + 节点价值事前预判

任务 ID：`ATS_OPPORTUNITY_RADAR_V1`｜基线：`codex/audit-9fc5044-fixes@d5efcf1`
依据：同目录《MEV_BOT_十审_d5efcf1_综合审计与机会侦测路线_CN.md》（下称"十审"）。

---

## 0. 先读（违反任一条，整轮视为未完成）

1. **本轮目标**：让探针系统产出三样东西。
   - (a) 全链同资产错位的**存活时间分布**；
   - (b) 在三档基础设施（成都公共 RPC / 成都自建节点 / us-east-2 同区）下的**反事实可捕获净额**；
   - (c) 若干慢速非原子路线的**侦测数据**。

   本轮不追求找到盈利。负结论、`NO_EDGE_IN_OBSERVED_SCOPE`、`INSUFFICIENT_EVIDENCE` 都是合法交付。
2. **禁止硬编码参考数字**：十审和八审文档里的任何数字（4538、288,853、62%、12 块、203 ms、0.15 USDG 等）**只供人工核对，严禁写进代码的默认值、阈值、验收条件、报告模板或测试期望值**。上一轮正是因为把 4538 写成默认值和"验收通过"而失败。测试只能用自造的固定测试数据，或者"输入变 → 输出变"的变异测试。
3. **结论句必须由数据生成**：报告里的每个结论句都要由变量拼出来；形容词后面必须紧跟数值；样本量 n 太小的档位标 `DEGENERATE`，不参与总判。缺输入时输出 `null` 加 `reason`，不得回退到任何看起来合理的默认值。
4. **完成要有证据**：每个工作包完成后汇报 commit SHA、实际运行的命令与输出原文、**同 SHA 的 GitHub CI 链接及其结论**。本地测试通过不能代替 CI；CI 为 failure 就不能说"验收通过"。
5. **硬禁止**：
   - 不签名、不广播、不部署合约、不导入钱包；
   - 对 `sequencer.mainnet.chain.robinhood.com` 只允许测 TCP/TLS 握手，**不得发送任何请求体**；
   - 不买付费 RPC 或数据服务，不注册新账号，不换 IP 或 Key 绕过限流；
   - 不删除或重置已有数据、封存段和数据库；
   - 不动与本项目无关的服务（`ats serve --config config/demo.toml` 保持运行）。
6. **公共 RPC 中心预算**：U26D 上所有访问官方 RPC 的进程合计不超过 0.25 次/秒，必须通过同一个预算器（Rust Store 或一个共享的持久令牌桶）。遇 429 遵守 Retry-After，连续 3 次 429 就停止新请求，并把已有数据封存。

---

## T0【立即】修正运行中的夜间流水线（先停后改，不删数据）

1. 等当前窗口正常结束并封存后，停止 `tools/overnight_pipeline.py`；记录 PID、停止时间和最后已完成块。
2. 修复（依据十审 2.1）：
   - `overnight_pipeline.py:96-99`：读取 capture 实际写出的 `RUN_MANIFEST.json`，以及段清单 `MANIFEST.json` 的真实位置。路径从 capture 的输出参数推导，不要硬编码。
   - **游标跨窗口持久化**：新窗口必须从上一窗口的 `last_durable_block + 1` 开始，先补积压，再追链头。禁止从当前链头开始。
   - 加单实例锁（pidfile + flock）；启动时如果已有实例在跑，拒绝启动。
   - 退出码不为 0 或 manifest 缺失的窗口计为 `FAILED`，不计入 completed，并在进度文件里单列。
   - 进度文件由当前代码重新生成，删除残留的旧判词字段（旧文件改名为 `.stale` 保留）。
3. 验收：
   - 连续 3 个窗口的 `[start, durable]` 首尾相接（后一窗口的 start = 前一窗口的 durable + 1）；
   - 每个窗口的 swap 与 Q0 计数大于 0，并能从原始段重算出同一数字；
   - 贴出进度文件，以及用 `ps` 证明只有一个实例。

## T1【P0】全链 swap / 流动性 / 建池事件采集（替代地址过滤小窗口）

依据：十审 3.1。

1. 过滤条件改为 **topic 集合，不限地址**，分三组：
   - swap 类：Uniswap V3、Pancake V3、V2、Solidly、V4 PoolManager 各自的 Swap 事件，普查中发现的 `Swap(bytes32,…,uint24,uint16)` 型事件，以及 `CurveBuy/CurveSell`；
   - 流动性类：V3 的 Mint/Burn、V4 的 `ModifyLiquidity`；
   - 建池类：PoolCreated、V4 Initialize。

   每个 topic 的签名与来源写进 `config/topics.toml`，附出处说明。
2. 区块窗口自适应：起始 200 块；成功且响应小于上限的一半时放大，最大 500 块；遇到 range、limit、size 类错误或截断就减半重试**同一区间**，最小 10 块。单响应上限 16 MiB。
3. 链头最多每 30 秒查一次，或者从日志的最大块号推断。
4. 分两条队列：热端（接近链头）优先，积压补齐次之，两者都消费中心预算；积压补齐时保留真实的迟到时间。
5. 每条日志保留完整身份：blockNumber、blockHash、txHash、txIndex、logIndex、removed，以及来源、请求参数和到达时间。
6. 验收 **G-THR**：连续 60 分钟积压不增长，且吞吐 ≥ 链速 × 1.3（链速按实测计算，不得写死）。贴出积压随时间变化的数据和请求/429 计数。

## T2【P0】Feed 常驻录制（首达时间轴）

1. 用 Rust 写只读 wss 客户端连接 `wss://feed.mainnet.chain.robinhood.com`，请求头带 `Arbitrum-Feed-Client-Version: 2`。
   - 注意：服务端会返回重复的 `server-timing` 响应头，不要把响应头转成单值 map。
   - 官方状态页公布的延迟备份 Feed 只能用于补连续性，不能当作更早到达的信息。
2. 每块保存：序号、首达的 wall/monotonic 时间、帧哈希、每笔交易的哈希/`to`/选择器/类型（解析失败要记录原因）。原文按小时 zstd 压缩，滚动保留 48 小时；摘要永久保留。
3. 用交易哈希对照 T1 的日志，核对序号到 L2 块号的映射，至少 100 条，给出映射规则和例外。
4. 验收：连续 6 小时序号无缺口（或全部缺口有记录）；映射核对报告。

## T3【P0，本轮核心】全池 Q0 错位地图与存活时间

依据：十审 3.3、5.2。

1. 池元数据来自 T1 的建池事件与链上 getter：token0/1、fee、tickSpacing、hooks、decimals；元数据不全的池只计数，不参与计算。资产身份按 `chainId:地址` 判定，原生 ETH 单独处理。
2. 每个池的块末状态取自该块最后一条 Swap 事件的 `sqrtPriceX96`；没有更新时沿用，但前提是 T1 证明该区间日志完整，否则标 `UNKNOWN`。**同一交易内部的中间状态不参与计算。**
3. 在每个块末，对每个同资产对（至少有 2 个已知池）计算池间最大错位减去费率门槛；V4 用事件里的实际 fee，V3 用 fee()。全部用整数或 Fraction 计算。
4. **Episode 追踪**：错位超过门槛即开启一个 episode，回到门槛以下即关闭。记录：开启块与开启交易（Feed 首达时间）、关闭块与关闭交易、关闭者地址、持续块数、峰值超额 bps、按池类别分类（主流 / 长尾 / V4 hook / Ramses / Pancake / Pons 毕业 / 新池）。
5. 输出 `OPPORTUNITY_RADAR.json` 与 `episodes.jsonl`：按池类别给出 episode 数、存活块数的分位（p50/p90/p99）、利润加权的存活分布（这里的利润用 Q0 超额 × 池当前 active liquidity 的一阶估计，标 `Q0_ESTIMATE`，不是可执行利润）、抹平者排名。
6. 验收：
   - 自造测试数据的变异测试：改变一个后续块的价格，只影响后续 episode；
   - 从原始日志重算，结果逐字节一致；
   - 抽 20 个 episode 人工对照链上交易，贴出交易哈希。

## T4【P1】对值得的 episode 做 Q 级精确报价

1. 实测官方 RPC 的"近期状态可读深度" N：对 `eth_call` 按 block 回退二分，记录首次报错的深度与错误信息。
2. 对 T3 中"超过门槛且存活 ≥ 2 块"的池对，在 N 以内取**固定 blockHash** 的 slot0、liquidity、tickBitmap 与 ticks 快照，应用 Mint/Burn/Swap，按两个方向 × 七档报价。
3. 与 QuoterV2 做差分：地址从 Uniswap 官方 RH 部署文档获取并记录 URL；对同一固定块的 `eth_call` 结果要求逐字节一致，至少 50 个样本，包括跨 tick 的情形。
4. 缺快照、越过未知 tick、Mint/Burn 未补齐时，拒绝报价，不得猜测。

## T5【P1】在位者账本与竞争对手画像

1. 严格分类器（把 `evidence/tools/rh_w2b_incumbent_arb.py` 的逻辑迁入仓库并由 CI 覆盖，删除对外部绝对路径的依赖）：
   - 原生 ETH 的 `tx.value`、WETH Deposit/Withdrawal、退款、借还款全部入账；
   - `tx.value > 0` 要入账，**不能作为"不是套利"的通用判据**；
   - 证据不全的标 `UNCERTIFIED`，不能当作 0。
2. 解码 `RouteRaceWon`、`RouteTrialResult(bool)`、`SolverCallExecuted`：统计每个合约的尝试数、成功率、单次 gas。
3. 对已认证的套利，与 T3 的 episode 关联，给出"开启块 → 被抹平块"的块差分布。**不得把块内 index 差换算成毫秒。**
4. 抽样必须预先定义总体与纳入概率；做不到就不做全网外推，只报告样本内结果。

## T6【P1】节点价值事前预判 `NODE_VALUE_PREASSESSMENT.json`

依据：十审 5.2。

1. 三档参数：
   - P0：成都 + 公共 RPC；
   - P1：成都节点 + Feed；
   - P2：us-east-2 同区。

   每个参数都要标 `MEASURED` 或 `ASSUMED` 并注明来源。已可测量的包括：RPC 滞后分布（T2 与 T1 对照）、成都到 sequencer 的 TCP 往返（只测握手）、成都 Feed 首达相对 us-east-2 的差。最后一项在没有同区探针时标 `UNKNOWN`；若要在 us-east-2 起一台只读探针机，需用户另行授权。
2. 对每个 episode 按第 5.2 节判定三档是否可捕获，并汇总：每档可捕获数、净额（毛利减 gas 先验减失败成本先验）、按日、按池类别；输出 P1−P0、P2−P1 的增量。成本只保留 ASSUMED 情景，由用户填写。
3. 自动生成的结论只能从以下三者中选，且必须由数据推出：`CHENGDU_NODE_RESEARCH_VALUE_ONLY`、`EXECUTION_REQUIRES_US_EAST_2`、`INSUFFICIENT_EVIDENCE`。

## T7【P1】慢速 / 非原子路线侦测（只侦测，不交易）

依据：十审第 4 节 #2、#3、#5、#6、#12。

1. **Stock Token**：
   - 每 1–5 分钟记录每个 Stock Token 的 DEX 块末价、Chainlink 预言机值、`oraclePaused()`、`uiMultiplier()`；
   - 有条件时并行记录 Hyperliquid HIP-3 与 Perpetra 同标的的只读公开行情；
   - 输出盘中、盘后、周末三个时段的偏离分布。偏离要先扣除 multiplier 漂移，**不得把漂移当作错价**。
2. **公司行动**：监听 multiplier 变化与 `oraclePaused`，记录前后 60 分钟内 DEX 价格的跳变与收敛时间。
3. **LP**：对 Top-20 池（按 T1 的 swap 数排名）按日计算手续费收入、价格路径和 LVR 近似，并单列 FablesRWA 类动态费池。
4. **清算频率**：用 topic 过滤扫描近 7 天的 Morpho `Liquidate` 事件（签名由链上合约核实），得出次数、金额和清算者。频率极低时，直接结论为"不值得"。
5. **夹子形态检测**：同一块内出现"A 买 → 受害者 → A 卖"的形态就记录下来，只作为风险情报，不执行。
6. **Ordo / BlockRazor**：只读其公开文档，整理接入条件、费用和是否需要 KYC，**不注册、不调用**。

## T8【P0，贯穿】CI 与测试修正

1. 修复 `rust/tests/audit9_regressions.rs:53` 的 Clippy 错误，改为强断言：`Err` 分支必须匹配具体错误类型，不能直接放行。
2. `test_uninitialized_pool_no_quote` 改为调用真实的 replay/初始化代码，不能用手写布尔值自证。
3. `tools/test_audit9_regression.py`：
   - `test_01` 改为读取真实 key，并做变异测试（给两份不同输入，输出必须不同）；
   - `test_02` 改为执行生成器：缺输入时必须返回 INCOMPLETE，且输出中不得出现任何默认市场计数；
   - 删除 `tools/wp2_catalog_builder.py:403,405,564,578` 中的 4538。
4. 把 Python 测试加入 CI：`requirements-dev.txt` 补 pytest，CI 增加一步 `python3 -m pytest tools/`。
5. 按 74cc027 任务书第 7 节的 10 项，逐一补上真实测试（目前只有 2 项）；每项在 PR 描述中写明对应的测试名。
6. 验收：最终 SHA 的 CI 全绿，贴出链接。

---

## 汇报格式（每次汇报按这个顺序）

1. **数据**：采集区间（首尾相接的证明）、积压曲线、T3 的 episode 统计（按池类别）、T6 三档的可捕获净额（全部带 n 与 MEASURED/ASSUMED 标注）、T7 各路线的侦测结果；
2. **结论适用范围与未知项**；
3. **代码**：SHA、改动、测试命令与输出、**CI 链接与结论**；
4. **预算**：请求数、429 次数、磁盘增量、Feed 带宽。

## 本轮不做
- 任何执行或实盘；
- 购买节点或 us-east-2 机器（只能提交方案，由用户决定）；
- 夹子、JIT、Pons 狙击的执行；
- 全历史建池扫描（T1 从当前向前覆盖即可，历史全量不作为前置条件）。
