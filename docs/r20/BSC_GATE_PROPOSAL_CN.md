# BSC 有效样本定义与微实盘门槛提案（R20 PROPOSAL）

制定：主脑（审计基线 mev-bot main@fcef5aa）｜日期：2026-09-28｜分支：`r20/bsc-gate-doc`  
文风与架构对齐：`docs/r18/DISPATCH_R18_CN.md` §4（有效样本定义）与 §6（微实盘门槛）  
性质：**纯文档提案（PROPOSAL）**，全篇无任何虚构假设，严守反造假原则与未授权边界。

---

## 0. 背景与核心依据说明

在推进 BSC（币安智能链）套利策略实盘化之前，必须建立清晰、客观且基于链上事实的决策门槛。历史在位者分析中，曾因池元数据过时或样本时间跨度不足导致多次判据退化（例如 `reports/BSC_REALIZED_ARB_V2.json` 因覆盖时间仅 1.3778 小时标为 `DEGENERATE`；旧版 `BSC_REALIZED_ARB_day_*.json` 因沿用 3,158 池旧元数据低估 6–8 倍）。

本提案旨在立足 2026-09-27 U26D 最新产出的 4 日连续链上重构数据，明确定义 BSC 链上的**有效样本判据**与**微实盘准入标准**，并给出零成本先行、明确区分授权边界的分阶段实施路线。

### 0.1 引用文件与数据源规范
本文档涉及的所有链上数据均来自于以下审计归档，绝无凭空捏造之数值：
1. **4 日连续实盘套利重构（v2meta 版本，核心数据源）**：
   - 存档路径：`/Users/bendu/work/mev-bot-artifacts/bsc_analysis/2026-09-27/`（U26D 端对应路径：`/home/u00/r20_artifacts/bsc_analysis/2026-09-27/`）
   - 文件清单：`BSC_REALIZED_ARB_v2meta_day_20260924.json`、`BSC_REALIZED_ARB_v2meta_day_20260925.json`、`BSC_REALIZED_ARB_v2meta_day_20260926.json`、`BSC_REALIZED_ARB_v2meta_day_20260927.json`
   - *注意：本地工作区临时输入目录 `bsc_inputs_tmp/` 仅供只读分析提取，不提交至 git 仓库。*
2. **在位者净利与延迟基线**：
   - 文件：`reports/BSC_LATENCY_CAPTURE_R15.json`（Task R15-BSCLAT，生成时间 2026-09-25T13:06:22Z）
3. **对照警告与退化样本**：
   - 旧元数据对照文件：`BSC_REALIZED_ARB_day_20260924.json` 至 `20260927.json`（使用 3,158 池旧元数据，严重低估 6–8x，仅作缺陷对比）
   - 前向分析退化文件：`BSC_FORWARD_ANALYSIS_day_20260924.json`（`overall_status: DEGENERATE`，单日退化分析）
   - 早期退化报告：`reports/BSC_REALIZED_ARB_V2.json`（`covered_hours: 1.3778 < 3.0`，`overall_status: DEGENERATE`）
4. **决策门与代码边界**：
   - `DECISION_GATE.json`（`verdict: INSUFFICIENT_EVIDENCE`，`not_authorized`: signing, broadcasting, deployment, automatic_paid_service, node_purchase）
   - `docs/HANDOVER_CN.md`、`docs/r18/DISPATCH_R18_CN.md`、`tools/bsc_realized_arb.py`

---

## 1. 现状：四日 v2meta 实盘套利基线（事实与数字）

基于 `BSC_REALIZED_ARB_v2meta_day_*.json` 提取的 4 日连续无 RPC（Zero-RPC）链上在位者重构数据如下：

### 1.1 四日连续采集统计明细表

| 交易日期 (UTC) | 区块高度范围 [Start..End] (跨度) | 连续覆盖时长 (小时) | 闭环候选总数 (`closed_loop`) | STRICT 笔数 / 计价笔数 | STRICT 毛头寸 (USD) | LOOSE 笔数 / 计价笔数 | LOOSE 毛头寸 (USD) | 路径不完整数 (`path_incomplete`) | 元数据缺失占比 (`POOL_META_MISSING`) | WBNB 撮合中位价 (USD) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **2026-09-24** | 123797708..123849165 (51,458) | 4.1434 (天真跨度 6.4325) | 1,630 | 1,359 / 1,202 | 101.541029 | 232 / 226 | 6.125164 | 109,721 | 58.83% (64,550 笔) | 777.364786 (14,620 样本) |
| **2026-09-25** | 123849166..124041106 (191,941) | 23.9997 (天真跨度 23.9997) | 13,680 | 11,350 / 10,902 | 970.148496 | 1,901 / 1,834 | 123.637270 | 1,596,995 | 68.47% (1,093,535 笔) | 775.222102 (298,424 样本) |
| **2026-09-26** | 124041107..124233058 (191,952) | 23.9997 (天真跨度 23.9997) | 11,912 | 9,700 / 9,361 | 1,937.169538 | 1,941 / 1,918 | 121.133956 | 1,979,952 | 69.00% (1,366,254 笔) | 773.747372 (221,132 样本) |
| **2026-09-27** | 124233059..124377018 (143,960) | 17.9997 (天真跨度 17.9997) | 8,778 | 6,901 / 6,626 | 1,111.827700 | 1,696 / 1,669 | 171.989867 | 1,517,781 | 74.78% (1,135,018 笔) | 776.553262 (129,331 样本) |
| **四日合计** | **123797708..124377018 (579,311)** | **70.1425** | **36,000** | **29,310 / 28,091** | **4,120.686763** | **5,770 / 5,647** | **422.886257** | **5,204,449** | **70.31% (3,659,357 笔)** | **773.75 ~ 777.36 区间** |

*注：2026-09-24 存在 1 处覆盖间隙（18:56:42 至 21:14:03 UTC，中断 8,241 秒 / 18,313 个块），实际有效覆盖小时为 4.1434 小时。其余 3 天连续覆盖比例为 100%。*

### 1.2 交易路径分布（Top Venue Paths）
四日 36,000 笔闭环套利中，排名前列的交易路径高度集中在 PancakeSwap V2、Uniswap V3、PancakeSwap V3 与 InfinityCL 之间：
- **2026-09-24 Top 5**：`V2->V2`（228 笔, 13.99%）、`V2->V2->V2`（214 笔, 13.13%）、`V2->V2->PancakeV3`（138 笔, 8.47%）、`V2->V2->UniV3`（136 笔, 8.34%）、`V2->PancakeV3`（99 笔, 6.07%）。
- **2026-09-25 Top 5**：`V2->V2->PancakeV3`（1,232 笔, 9.01%）、`V2->V2`（1,212 笔, 8.86%）、`V2->PancakeV3`（923 笔, 6.75%）、`V2->V2->V2`（860 笔, 6.29%）、`V2->V2->UniV3`（803 笔, 5.87%）。
- **2026-09-26 Top 5**：`V2->V2`（1,380 笔, 11.58%）、`V2->V2->PancakeV3`（1,162 笔, 9.75%）、`InfinityCL->InfinityCL`（991 笔, 8.32%）、`V2->PancakeV3`（972 笔, 8.16%）、`V2->V2->UniV3`（647 笔, 5.43%）。
- **2026-09-27 Top 5**：`V2->PancakeV3`（1,052 笔, 11.98%）、`V2->V2`（1,034 笔, 11.78%）、`V2->V2->PancakeV3`（840 笔, 9.57%）、`InfinityCL->UniV3`（562 笔, 6.40%）、`V2->V2->V2`（537 笔, 6.12%）。

### 1.3 这些数字“是”什么（What These Numbers ARE）
1. **在位者链上闭环执行的客观记录**：这是已被以太坊虚拟机（EVM）与 BSC 验证节点最终确认打包、状态收敛闭环的实际交易子集。
2. **未扣 Gas 的毛头寸差额（Gross Before Gas）**：数据源仅捕获 Swap 族事件日志，无交易回执与 Gas 字段，因此 `gross_profit_usd_before_gas` 仅反映各腿代币流出与流入按同窗 WBNB/USD 定价折算后的毛头寸盈余。
3. **真实市场机会的下界（Lower Bound）**：
   - 4 天共有 **5,204,449 笔交易**因无法完整连通各腿而落入 `path_incomplete`。
   - 其中 `POOL_METADATA_MISSING` 单项在各日分别占 incomplete 笔数的 58.83%、68.47%、69.00%、74.78%（整体均值 70.31%，共 3,659,357 笔）；加上 PancakeV4/InfinityCL 单例合约 `V4_OR_INFINITY_POOL_ID_UNRESOLVED`（四日共 1,327,794 笔，占 25.51%），**因元数据不全未能解析的路径合计占 path_incomplete 的 95.82%**。
   - 此外，HTTP 采集白名单目前仅监听 114 个 PancakeV3 池，链上数百个流动性池产生的交叉跳跃未被录入。因此，36,000 笔闭环套利仅是链上实际发生总量的局部下界。

### 1.4 这些数字“不是”什么（What These Numbers ARE NOT）
1. **绝不是我方可执行利润（NOT Our Executable Profit）**：在位者获利不等于我方进场能获利。在位者已占有特定物理通道或出块捆绑中继，我方后到执行将面临机会已被抹平或 Revert 的风险。
2. **绝不是净利润（NOT Net Profit After Gas）**：`tools/bsc_realized_arb.py` 内部计算的 `net_profit_usd` 字段本质是多代币净头寸市值（`NET_ACTOR_POSITION`），**未扣除任何链上 Gas 成本与转账税费**。据 `DECISION_GATE.json`（`observed_sample_facts.incumbent_gas_cost_per_tx_range_usd`，200 候选样本，评估时间 2026-09-23，**早于且独立于**本文档主用的 4 日 v2meta/R15 数据集，方法论不同，仅作方向性参考，见 §5 核验表），单笔交易 Gas 成本约在 0.05–0.22 USD 之间，大量微额毛利（<0.10 USD）扣除 Gas 后即可能转为净亏损。
3. **未扣除转账税与滑点冲击**：Swap-only 日志无法感知代币自身的 Burn/Transfer 税费，未扣税的毛利存在虚高偏乐观偏差。

### 1.5 旧版数据与退化样本的对照警告（Caveats）
- **旧元数据严重低估（Undercount 6–8x+）**：
  对比旧版 `BSC_REALIZED_ARB_day_*.json`（仅含 3,158 个早期池元数据）：
  - 2026-09-24：闭环数 1,630 vs 265（低估 6.15x），STRICT 笔数 1,359 vs 231（低估 5.88x）；
  - 2026-09-25：闭环数 13,680 vs 1,731（低估 7.90x），STRICT 笔数 11,350 vs 1,447（低估 7.84x）；
  - 2026-09-26：闭环数 11,912 vs 1,398（低估 8.52x），STRICT 笔数 9,700 vs 1,177（低估 8.24x）；
  - 2026-09-27：闭环数 8,778 vs 928（低估 9.46x），STRICT 笔数 6,901 vs 793（低估 8.70x）。
  旧版数据严重失真，在后续文档与评估中一律作废，仅作缺陷对照。
- **单日前向分析退化**：`BSC_FORWARD_ANALYSIS_day_20260924.json` 中明确标记 `overall_status: DEGENERATE`（覆盖率计算条件触发退化），严禁混入全局判定。
- **早期退化基线**：`reports/BSC_REALIZED_ARB_V2.json` 覆盖时长仅 1.3778 小时（`< 3.0h` 门槛），总毛利出现 -4254.58 USD 倒贴（早期未引入金额连续性与同池往返过滤），显式标记为 `DEGENERATE`。

---

## 2. 关键缺口分析（Gaps）

要将上述粗粒度的在位者链上事实转化为科学、可复核的准入决策，目前存在四大不可忽视的工程与数据缺口：

### 2.1 缺口 1：缺乏 BSC 影子模拟系统（No BSC Shadow Mode）
- **现状**：Robinhood（RH）链已拥有完整的 `tools/shadow/runner.py` 与 `pipeline.py`，能实时消费 WebSocket 推送，在线模拟报价，并依托 `ClosingWatch` 持续监听后续区块判定真实收敛状态（WIN/LOSE/TIE）。
- **BSC 缺口**：BSC 链目前仅有**事后离线重构**（`bsc_realized_arb.py`），完全没有在线生成模拟订单、测算竞争收敛结局的运行管道。没有影子模式，就无法获取真实反应时间下的胜率分布。

### 2.2 缺口 2：缺乏真实的 Gas 与净利核算（No Gas / Net Accounting）
- **现状**：现行采集流仅过滤 Swap 族日志，缺失 ERC20 Transfer 日志和交易回执（Receipt）。
- **BSC 缺口**：
  1. `tools/bsc_realized_arb.py` 输出的仅是毛头寸（GROSS_BEFORE_GAS），无 `gasUsed` 与 `effectiveGasPrice`；
  2. STRICT 判定仅基于 Swap 事件的 sender 与 to 地址近似（`SWAP_SENDER_RECIPIENT_ONLY`），无法验证 Swap 之外的转账、抽佣与闪电贷归还路径；
  3. 必须通过带 CU 预算管制的回填工具（`tools/bsc_strict_gas_backfill.py`）或在线订阅打通真实的净利（Net Profit After Gas）统计。

### 2.3 缺口 3：缺乏同块抢跑 vs 跨块存活的分离感知（No Same-Block vs Cross-Block Split）
- **现状**：根据 `reports/BSC_LATENCY_CAPTURE_R15.json` 对 8,366 笔严格正收益在位者交易的事后分析：
  - **Class I（同块 Backrun, gap=1）**：1,021 笔（12.20%），净利 389.5927 USD（29.78%）；
  - **Class II（同块 Backrun, gap>1）**：824 笔（9.85%），净利 266.3975 USD（20.36%）；
  - **Class I + II 合计**：1,845 笔（22.05%），净利 **655.9902 USD（占总净利 50.14%）**；
  - **Class III（跨块存活）**：5,243 笔（62.67%），净利 **602.8864 USD（占总净利 46.08%）**，中位数存活时间为 **24 个区块（11,000 毫秒 / 11秒）**；
  - **Class IV（未找到触发交易）**：1,278 笔（15.28%），净利 49.3811 USD（3.77%）。
- **BSC 缺口**：我体现有采集流（`bsc-forward-capture`）通过 PublicNode 公开节点订阅，收到区块时该块早已定序打包完成。我方**完全无法在块前看到未决交易（Pending Tx / Mempool）**，导致同块抢跑（占 50.14% 利润）在我方现有基础设施下捕获能力直接为 0。

### 2.4 缺口 4：网络延迟观测点与物理机房未决（Latency Location Unresolved）
- **实测网络路径偏差**：
  - R15 任务对采集主机 U26D 执行 `curl ifconfig.co` 实测显示：公网出口 IP 为 `27.89.107.162`，地理位置判定为**日本大阪（Osaka, Japan）**，网络服务商为 KDDI CORPORATION（AS2516）。
  - U26D 物理服务器实际位于成都（Chengdu），上述出口 IP 表明流量走过了本地代理或隧道，反映的是经代理中转后的生效路径，**不是原始物理直连路径**。
  - 实测网络延迟显示：U26D 到 PublicNode HTTP 往返耗时（RTT）约为 **570.61 毫秒**，WebSocket 区块头到达延迟中位数为 **786.25 毫秒**，综合反应延迟高达 **1,811.86 毫秒（~1.81 秒）**。
- **中继端点缺口**：BSC 主要私有交易捆绑服务商（如 48Club）的公共 Bundle 提交端点在 R15 中因缺乏公开文档证实而标为 `excluded`，未证实其实际网络连通性。

---

## 3. 有效样本定义与微实盘门槛提案（PROPOSAL）

借鉴 `docs/r18/DISPATCH_R18_CN.md` §4 与 §6 的严密规范，结合 BSC 链出块快（~0.45s–3s）、多协议并发度高的客观特征，制定如下准入标准。

### 3.1 BSC 有效样本定义（Valid-Sample Definition PROPOSAL）

一条 BSC 影子记录必须**同时满足以下 5 项条件**，方可计为“有效样本”（Valid Sample）：

1. **模拟报价成功（Quote Status == SUCCESS）**：
   - 信号触发后，本地/RPC 报价器成功计算出输出金额，且毛利润大于 0；报价因超时、403、反向滑点或 RPC 故障而丢弃的记录，计入 `signals_dropped`，不计入有效样本。
   - *数据源/依赖*：新建之 BSC Shadow Runner 报价管道。
2. **报价块号滞后受限（Lag Blocks Constraint）**：
   - 报价所用区块高度与当前最新区块头之差必须满足：`lag_blocks_at_quote <= 2`。
   - 超过 2 个区块（>1–6秒）的滞后单表明网络严重积压，该状态已过时，不得计入有效样本。
   - *数据源/依赖*：`BlockLocalTimeTable` 纳秒时钟与信号块标尺。
3. **协议手续费与转账税状态确权（Fee & Tax Status Known）**：
   - 涉及交易池的费率在 `config/v2_fee_table.toml` 或 `bsc_pool_meta.json` 中标记为 `verified = true`（即 `fee_status == VERIFIED`）；
   - 涉及代币无转账扣税，或转账税已测定录入缓存（即 `tax_status == KNOWN`）；
   - 任何 `UNVERIFIED` 或 `UNKNOWN` 的样本必须单独分桶，**严禁计入净正利润有效样本**。
   - *数据源/依赖*：`data/bsc_pool_meta.json` 及 `rh_tax_probe_cache` 机制移植。
4. **明确的收敛裁决（Definitive Closing Verdict）**：
   - 在观察窗口（Horizon，建议 10 个区块或 30 秒）内，判定为 `WIN`、`LOSE` 或 `TIE`；
   - 若为 `STILL_OPEN`，其原因代码必须严格为 `NO_CLOSE_WITHIN_HORIZON`；
   - 任何因 `DATA_GAP`（数据流中断）、`PENDING_ANCHOR_AT_SHUTDOWN`（关机挂起）或 `PAIR_NOT_WATCHED`（未纳管池）造成的裁决，均归入无效样本。
   - *数据源/依赖*：BSC ClosingWatch 状态机。
5. **已扣除链上真实 Gas 成本（Net After Gas Modeled）**：
   - 每笔样本必须基于最近 N 块链上真实中位数或动态 baseFee + priorityFee，扣除预估执行 Gas 消耗（基于 ArbExecutor 合约测算 GasUnits），计算出 `net_profit_after_gas_usd`；
   - 未扣 Gas 的毛利记录一律不得作为有效收益证据。
   - *数据源/依赖*：`tools/bsc_strict_gas_backfill.py` 逻辑在线化。

### 3.2 BSC 微实盘准入门槛（Micro-Live Gate PROPOSAL）

微实盘是真实广播签名交易的起点。在 `DECISION_GATE.json` 授权解封前，以下 **5 项硬性门槛必须全部满足**：

| 门槛序号 | 判据分类 | 具体量化要求 | 对应数据依据 / 工具 | 决策意义 |
| :--- | :--- | :--- | :--- | :--- |
| **门槛 1** | **采样充分性与稳定性** | 连续 3 个完整 Shadow 会话中，至少有 2 个会话满足：**有效样本占比 ≥ 70%**，且每个会话包含的**独立有效样本事件数 ≥ 50 个**。 | BSC Shadow 日报生成器（`daily_report.py`） | 杜绝偶发孤立样本误导，确保统计显著性。 |
| **门槛 2** | **基准延迟下的净收益与安全垫** | 在基准提交延迟假设下（本地/自建节点按 50ms，现有代理网络按 R15 实测中位 **1,811.86ms**——若重新测量以当次实测值为准），按事件统计的 **WIN 率 > 0**，且所有 WIN 事件的**预测净利润合计 > 同期总尝试 Gas 成本 × 3**（3 倍安全边际）。 | BSC 离线敏感性分析（`sensitivity.py`）；基准延迟值见 `reports/BSC_LATENCY_CAPTURE_R15.json` `scenarios.chengdu_public_rpc.reaction_latency_ms.mid` | 确保真实执行中即使发生未捕获滑点或竞争丢包，仍能覆盖链上 Gas 损耗。 |
| **门槛 3** | **延迟阶梯鲁棒性** | 在 20ms、50ms、100ms 到 200ms 的提交延迟测试阶梯下，**WIN 率与净利结论方向不发生颠覆性翻转**。 | 多延迟分桶重判报告 | 确认策略并非处于刀刃脆弱边缘，防止网络微小抖动引发亏损崩塌。 |
| **门槛 4** | **时钟与区块对齐率** | 区块到达时间（`received_ns`）与区块头 Header 时间戳对齐率 **≥ 99%**，无大规模区块回退（Reorg）引发的时序倒错。 | 类似 C6 的 BSC offset 校准冒烟 | 确保纳秒级排队与收敛锁定的时间戳真实可信。 |
| **门槛 5** | **风控闭环与执行安全** | 1. BSC 版 Governor 生命周期（`evaluate` / `reserve` / `record_outcome`）在 Shadow 中跑通且故障隔离正常；<br>2. `ArbPlan` 构建器经形式化验证或单元测试全绿；<br>3. **执行合约（`ArbExecutorV1` 或 BSC 侧实际使用的对应合约）已完成独立第三方审计，或用户书面接受合约风险**——比照 `docs/r18/DISPATCH_R18_CN.md` §6 第 5 项；当前 `contracts/ArbExecutorV1_NOTES.md` 记录的仅为仓库内部多轮审查（round 1–3），非独立第三方审计（见 `docs/HANDOVER_CN.md` "ArbExecutorV1 第三方审计"一行）；<br>4. 用户书面签署并批准微实盘资金限额（借款上限、日损上限）。 | `tools/live/governor.py` + `contracts/ArbExecutorV1_NOTES.md` + 用户书面授权文件 | **能力与权限边界**：严禁未经书面授权自动广播或动用资金；严禁在合约未过审且用户未书面接受风险前签名/广播。 |

### 3.3 东京/新加坡机房共置（Tokyo/SG Colocation）前置决策规则

是否必须在东京（Tokyo）或新加坡（SG）租赁海外机房 VPS，必须依据 R15 的在位者分类数据进行第一性原理裁决：

```
                              [微实盘目标策略定位]
                                       |
                 ---------------------------------------------
                 |                                           |
       【目标 A：仅捕获 Class III 跨块存活】        【目标 B：包含 Class I/II 同块抢跑】
                 |                                           |
    [查验现存网络 Class III 留存率]                 [必须在块前看到触发交易并竞价]
                 |                                           |
    实测 Shadow 模拟（延迟 500~1800ms）：                     物理 RTT 必须 < 10~30ms：
    - 若 WIN 事件净利 > Gas × 3 且满足门槛 2                【东京 / 新加坡机房共置为不可妥协前置】
         ==> 【机房共置非强制（可选优化项）】                   【私有 Mempool / Bundle 中继为前置】
    - 若 Class III 在前 500ms 内被低延迟在位者抢光
         ==> 【机房共置升级为必须前置】
```

- **量化依据**：
  1. R15 实测表明，在位者总利润的 **50.14%**（655.99 USD）来自 Class I/II 同块套利，这类交易的争夺发生在单块定序瞬间，成都现有经代理网络（反应延迟 ~1.8s）可捕获率**恒为 0**。若策略目标包含这 50.14% 利润，机房共置是物理前提；
  2. 剩余 **46.08%**（602.89 USD）来自 Class III 跨块存活，其中位数存活长达 11 秒（24 个块）。若策略仅针对 Class III，在 U26D 本地网络上先跑通 Shadow；若测得真实 WIN 率与净利足以达成门槛 2，则**无需提前采购海外服务器**；
  3. **重要下界提醒**：R15 已基于历史存活时间对三种网络场景做过"事后可捕获性"估算（`scenarios.*.class_iii_capturable`，假设我方是唯一竞速者，为乐观上界，非胜率保证）——当前经代理网络（`chengdu_public_rpc`，反应延迟 1,811.86ms）下 Class III 中仅 **179.76 USD（占 Class III 净利的 29.82%，占全部在位者净利的 13.74%）** 理论可捕获；U26D 本地自建节点（`chengdu_own_node`，假设延迟 585ms）与东京/新加坡机房共置（`tokyo_or_sg_colocated`，假设延迟 477.5ms）在此历史样本下**捕获额相同**（333.88 USD，占 Class III 净利的 55.38%），即机房共置相对"本地自建节点"这一步**在本样本内未展现出增量收益**，真正的增量在"是否接入私有 order flow 以吃到 Class I/II"而非机房物理位置。上述数字均为已发生历史交易的事后重演（非未来胜率预测），机房共置决策仍需 Shadow 实测复核，不可仅凭本节流程图直接拍板。

---

## 4. 分阶段实施路线（Staged Roadmap）

路线严格分为“零成本就绪项”与“需资金/生产变更项”。所有涉及资金、独立授权与生产侵入的操作，均明确隔离并标记。

```mermaid
flowchart TD
    subgraph Phase1["第一阶段：零成本就绪项（立即推进，无财务支出）"]
        P1_1["1. 分析器内存修复<br/>(PR r20/bsc-analyzer-mem，解决 14GB OOM)"]
        P1_2["2. 池元数据规范化合流<br/>(合并 12,000+ 池至 data/bsc_pool_meta.json，消除 70% 缺失)"]
        P1_3["3. 历史数据 Gas 回填<br/>(运行 bsc_strict_gas_backfill.py，按 150k CU 严格节流)"]
        P1_4["4. BSC 影子模式架构设计<br/>(复用 tools/shadow 抽象，编写 BSC 管道原型)"]
        P1_1 --> P1_2 --> P1_3 --> P1_4
    end

    subgraph Phase2["第二阶段：需资金与生产变更项（需用户单独批准）"]
        P2_1["1. 海外机房 VPS 部署<br/>【需用户批准：涉及服务器月租】"]
        P2_2["2. 私有中继 / 专线 RPC 接入<br/>【需用户批准：涉及 48Club/BlockRazor 商务协议】"]
        P2_3["3. 生产 Systemd 采集迁移<br/>【需用户批准：涉及 U26D 脏工作区与磁盘止血】"]
        P2_4["4. 真实签名与广播授权<br/>【需用户批准：解除 DECISION_GATE not_authorized 限制】"]
        P1_4 -.->|审查通过后提出申请| P2_1
        P1_4 -.->|审查通过后提出申请| P2_2
        P1_4 -.->|审查通过后提出申请| P2_3
        P1_4 -.->|门槛 1-5 全达标后申请| P2_4
    end
```

### 4.1 第一阶段：零成本就绪项（Zero-Cost Steps）
本阶段不调用任何付费外部 API，不采购硬件，不修改生产环境运行单元。

1. **分析器内存优化修复（`r20/bsc-analyzer-mem` 独立 PR）**：
   - **现状**：解析 17 个以上段文件时进程 RSS 高达 14GB，在 15GB 内存限制的主机上极易触发 OOM 崩溃。
   - **方案**：改用 Topic0 预过滤与分批加载，剔除无用的 Sync 等高频日志，确保内存平稳受控在 4GB 以内。该 PR 独立交付合入。
2. **池元数据主干规范化与合流（Pool-Meta Canonicalization）**：
   - **现状**：现行分析器中，高达 70.31% 的路径中断由 `POOL_METADATA_MISSING` 引起。
   - **方案**：将 `bsc_pool_meta_v2.json` 沉淀的 12,000+ 个池元数据增量合并到主干 `data/bsc_pool_meta.json`，并固化 V4/Infinity 单例合约的 pool_id 解析表。此项零成本，可直接将闭环重构覆盖度提升 6–8 倍。
3. **历史数据 Gas 回填与真实净利标定（Gas Backfill）**：
   - **工具**：使用已通过审查的 `tools/bsc_strict_gas_backfill.py`。
   - **RPC 预算与开销测算**：
     - 工具采用按块批量调用 `eth_getBlockReceipts` 的策略，每次处理包含合格套利的整个区块；
     - 每次执行受 `--run-cu-cap 150000`（15 万 CU）硬上限约束，达到上限自动安全退出；
     - 依据 `docs/HANDOVER_CN.md` §5，Alchemy key1 设有月度 3,000 万 CU 的 55% 保护线（1,650 万 CU）。单次 15 万 CU 回填仅消耗月度安全额度的 **0.91%**，属于绝对可控的零财务成本操作。
4. **BSC 影子模式设计大纲（BSC Shadow Design Outline）**：
   - 沿用 `tools/shadow` 的事件驱动架构：
     1. `ws_feed` 监听 PancakeV2/V3 及 UniV3 的 Swap 日志；
     2. `pipeline` 纳秒级记录到达时钟 `received_ns`，执行零网络本地报价或受控 RPC 报价；
     3. 注册 `ClosingWatch` 监听后续 10 块以内的池状态与竞对交易；
     4. 沉淀带真实输入快照的 `shadow_orders.jsonl`，完全支持离线零 RPC 敏感性测试。

### 4.2 第二阶段：需资金与生产变更项（明确标记：需用户批准）
本阶段所有事项严格遵循反越权原则，必须单独提请用户批准：

1. **海外低延迟 VPS（东京/新加坡）采购与环境部署 —— 【需用户批准】**：
   - 若第一阶段 Shadow 结果表明 Class III 需低延迟保障，或用户决定进入 Class I/II 竞争，需提请审批租赁东京（AWS ap-northeast-1）或新加坡（AWS ap-southeast-1）的 ARM64/x86 VPS；
   - 需用户确认月度服务器预算。
2. **私有交易中继与专线 RPC 接入 —— 【需用户批准】**：
   - 接入 48Club、BlockRazor 等 BSC 专用私有 Bundle 提交网络；
   - 需用户确认 API 订阅费用或质押条件。
3. **U26D 生产 Systemd 采集托管迁移与磁盘止血 —— 【需用户批准】**：
   - 解决 U26D 生产检出分叉（33 commit / 91 脏文件落后于 main）问题；
   - 解决 BSC 原始段文件每天 3GB 增长的磁盘积压，建立 14 天滚动压缩与原子落盘机制；
   - 变更前必须严格参照 `deploy/R18_RUNBOOK_CN.md` 进行 diff 审查与备份。
4. **真实签名与广播模块实现及资金限额审批 —— 【需用户批准】**：
   - 实现 `tools/live/signer.py` 与 `submitter.py`（当前仍为抽象类 `NotImplementedError`）；
   - 书面确立 Governor 风险限额（单笔借款上限、日 Gas 上限、日最大回撤、单日止损）；
   - 正式修改 `DECISION_GATE.json`，解除 `not_authorized` 禁令。

---

## 5. 反虚构核验与证据链溯源表

本文档严格遵守反虚构准则，所有数值均可溯源：

| 引用数值 / 判断 | 原始来源文件路径 | 原始字段 / 变量名 | 验证状态 | 备注说明 |
| :--- | :--- | :--- | :--- | :--- |
| **四日覆盖小时 70.14h (4.14h, 24.00h, 24.00h, 18.00h)** | `bsc_inputs_tmp/BSC_REALIZED_ARB_v2meta_day_*.json` | `coverage.covered_hours` | 已证实 | 连续时间间隔累计，排除了 9/24 的 8241s 间隙 |
| **四日闭环总数 36,000 笔 (1630, 13680, 11912, 8778)** | 同上 | `closed_loop_arbitrage.candidate_count` | 已证实 | 在位者闭环套利下界 |
| **四日 STRICT 笔数 29,310 笔 / 毛利 4,120.69 USD** | 同上 | `strict_tiers.strict.count` / `gross_profit_usd_before_gas` | 已证实 | 未扣 Gas 的毛头寸收益 |
| **元数据缺失占比 58.83% ~ 74.78% (总计 70.31%)** | 同上 | `path_incomplete.reason_breakdown.POOL_METADATA_MISSING` / `path_incomplete.count` | 已证实 | 对应 3,659,357 笔路径不完整交易 |
| **旧元数据低估 6–8x+ (6.15x, 7.90x, 8.52x, 9.46x)** | `bsc_inputs_tmp/BSC_REALIZED_ARB_day_*.json` 对比 | 两份报告 `candidate_count` 之商 | 已证实 | 证实 3,158 池旧元数据严重低估 |
| **在位者净利 Class I/II 占 50.14% (655.99 USD)** | `reports/BSC_LATENCY_CAPTURE_R15.json` | `trigger_classification.i_same_block_backrun_gap1` + `ii_same_block_gap_gt1` | 已证实 | 同块抢跑净利占比 |
| **在位者净利 Class III 占 46.08% (602.89 USD), 存活 24 块** | 同上 | `trigger_classification.iii_cross_block_survive` / `class_iii_survival_stats.median_survive_blocks` | 已证实 | 跨块存活中位数 11,000ms |
| **U26D 出口 IP 落地大阪 KDDI (27.89.107.162, AS2516)** | 同上 | `network_measurements.egress_info` | 已证实 (表象) | 实测 IP 属地，反映当时代理/隧道路径，物理直连未证实 |
| **PublicNode HTTP RTT 570.61ms / 反应延迟 1811.86ms** | 同上 | `scenarios.chengdu_public_rpc.definition.submit_rtt_ms` / `reaction_latency_ms.mid` | 已证实 | 现有网络实测反应耗时 |
| **48Club Bundle 提交端点连通性** | 同上 | `network_measurements.excluded_endpoints.48club` | **未证实** | 缺乏公开技术文档，显式标记排除，不得凭经验假设 |
| **BSC_FORWARD_ANALYSIS_day_20260924 状态** | `bsc_inputs_tmp/BSC_FORWARD_ANALYSIS_day_20260924.json` | `overall_status` | **DEGENERATE** | 单日退化报告，禁止混入总判 |
| **BSC_REALIZED_ARB_V2 状态** | `reports/BSC_REALIZED_ARB_V2.json` | `overall_status` | **DEGENERATE** | 覆盖仅 1.38h，早期退化报告 |
| **单笔 Gas 成本区间 0.05–0.22 USD**（§1.4.2） | `DECISION_GATE.json` | `observed_sample_facts.incumbent_gas_cost_per_tx_range_usd` | 已证实（但非 R15/v2meta 数据集） | 源自更早（2026-09-23）、更小（200 候选样本）的独立评估，方法论与本文档主数据集不同，仅作方向性参考，不可与 §1 的 4 日 v2meta 数字混用 |
| **Class III 当前网络下实际可捕获额 179.76 / 333.88 USD**（§3.3） | `reports/BSC_LATENCY_CAPTURE_R15.json` | `scenarios.chengdu_public_rpc/chengdu_own_node/tokyo_or_sg_colocated.class_iii_capturable.net_profit_usd_mid` | 已证实（历史重演口径，非胜率预测） | 假设我方为唯一竞速者，为乐观上界；三种延迟场景下的 `n_mid`/金额见对应字段 |
| **旧元数据池数量 "3,158 个"**（§0、§1.5） | 未提供于本次复核数据范围 | — | **未核实** | 本次复核仅收到 `BSC_REALIZED_ARB_(v2meta_)day_*.json` 等分析产出，未包含旧版 `data/bsc_pool_meta.json` 原始文件；该具体池数量本次无法独立复核，仅可确认低估倍数（6.15x~9.46x）与闭环/STRICT 笔数本身可从产出文件复现（见上方"旧元数据低估"一行） |
| **新增池元数据 "12,000+ 个"**（§4.1.2） | 未提供于本次复核数据范围 | `bsc_pool_meta_v2.json`（未随本 PR 附带） | **未核实** | 同上，`bsc_pool_meta_v2.json` 原始文件未在本次复核的数据集内，该数字待后续 PR（池元数据合流）落地时以实际 diff 复核 |
