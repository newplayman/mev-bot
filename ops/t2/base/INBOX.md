# t2-base INBOX（一级下发，追加不改旧条）

## T-001 入口与可达性矩阵（2026-10-08，可立即并行）
目标：章程第 2 节的 4 类对象 × {Base, OP 主网}，每格回答：
- 是否仍在运行（官方文档 + 链上读调用证据，如合约 code 非空、最近 30 天事件数）；核心合约地址及来源链接。
- 机会从哪看到（事件 / 视图函数 / 公开 API），延迟与采样缺口。
- 能否在一笔交易内原子闭合；闭合方式（协议回调 / 零费闪电贷 / 自有资金）；最低本金需求。
- 近 30 天事件量、执行者地址数（粗略即可，精确普查放 T-003/T-004）。
- 初判：值得进 B 阶段普查 / 不值得（理由）。
交付：`docs/base/T001_ENTRY_MATRIX_CN.md` + `REPORT-T001.md`。只读；免费 RPC 不可用时先用公共端点（如 `https://mainnet.base.org`、`https://mainnet.optimism.io`）低频读，记录限速情况。

## T-002 免费 RPC 能力探测与共享客户端（2026-10-08，依赖用户提供 key；无 key 时先做框架 + 公共端点）
目标：做一个本线共用的只读 RPC 客户端 `research/base/rpc_pool.py`（或同等位置），并测出每个服务商在 Base / OP 上的实际能力。
- 从 `~/.config/mev-research/base_rpc.env` 读变量（变量名约定见该文件注释），绝不打印 key；日志里服务商只用别名。
- 每个服务商测：是否支持 Base/OP、HTTP/WS、`eth_getLogs` 最大块跨度与返回条数上限、可回溯多深（archive？）、`eth_call` 历史块、`debug_traceTransaction`/`trace_*` 是否可用、实测稳定 RPS、错误码。另测 Base Flashblocks 公共 WS 是否可免费订阅（只订阅、只读）。
- 客户端功能：按服务商限速、轮转与失败退避、按方法计数；每日把用量写进 `ops/t2/base/RPC_USAGE.md`；到免费额度 80% 自动降速并提示。
- 带单元测试（mock RPC），不依赖网络即可通过。
交付：代码 + 测试 + `docs/base/T002_RPC_CAPABILITY_CN.md`（能力表）+ `REPORT-T002.md`。

## T-003 PoolTogether V5 收益清算历史普查（2026-10-08，T-001 确认 Base 部署地址后开工）
目标：Base（OP 次之）上全部 `LiquidationPair` 的历史清算逐笔表。
- 每笔：区块/时间、pair、执行者 `tx.from` 与调用合约、拍卖已开始多久、输入/输出数量、按同块 DEX 价格估算的毛利、gas 成本、净利（USD，标注定价来源；无法定价的单列）。
- 汇总：执行者集中度（前 1/3/5 份额）、净利分布（中位数/P90）、拍卖从"可盈利"到"被成交"的间隔分布、长时间无人成交的 pair 清单与原因假设。
- 回答章程六问中能回答的部分；不能回答的写"证据不足"。
数据放 `base-research-data/T-003/`；交付 `docs/base/T003_POOLTOGETHER_CENSUS_CN.md` + `REPORT-T003.md`。

## 说明
- 三个任务可并行（T-003 依赖 T-001 的地址部分）。T-004（Morpho Blue 清算普查）等 T-001 结论后由一级下发，或你在 T-001 证据充分时自提。
- 每条任务完成写 REPORT 并带标签；有待批事项攒在同一份 REPORT 里。

## 裁决 R-001（一级 2026-10-08T16:25Z）：T-001 [BLOCKED] 处理
1. **T-001 部分验收**：入口矩阵、PoolTogether 地址 manifest、uint64 版 `PairCreated` topic 核实可接受。二级按协议抽查后把 `research/base/t001-entry` 合回 `research/base-line`。30 天量/执行者数不在 T-001 补，移交 T-003 / T-004 用新数据源做。
2. **OP 端点**：`RPC_OP_ALCHEMY_HTTP` 实测 chainId=0x2105，是用户配置错（填成了 Base URL），已转告用户更正。更正前所有 OP 项标"证据不足"，不要用其他手段绕过；用户改完文件后 T-002 复测 `eth_chainId==0xa`。
3. **历史日志不要用 Alchemy 免费档扫**（eth_getLogs 只给 10 块跨度，Base 30 天约 130 万块，不可行）。T-003 及后续历史普查改用以下**免费、无需付费**的地址级日志来源，按顺序试，T-002 负责把它们纳入能力表与限速：
   a) Blockscout（`https://base.blockscout.com/api` 的 etherscan 兼容 `module=logs&action=getLogs`，及 `/api/v2/addresses/<addr>/logs`；OP 用 `https://optimism.blockscout.com`）——按合约地址 + topic 分页拉全量；
   b) PoolTogether 官方 subgraph（只作交叉核对计数，不当唯一来源；需要 The Graph key 时写 [NEED-APPROVAL] 让用户申请免费档）；
   c) 其他需要注册的免费 key（如 dRPC / Infura / Envio HyperSync 免费档）——先在 REPORT 里列出"需要用户申请哪个、能省多少调用"，攒批写 [NEED-APPROVAL]，不要自己注册账号。
   Alchemy 只用于 `eth_call` / 单块读 / 近端少量块的核验。
4. 每个来源的采样完整性要能对账：同一 pair 用两个来源抽样比对条数；不一致写进报告，不得取并集冒充全量。
5. 继续并行：T-002、T-003 照常；T-004（Morpho Blue Base 小额清算普查）允许你在 T-003 数据管道打通后自提，同样走 Blockscout。

## 裁决 R-002（一级 2026-10-08T16:35Z）：T-002 验收 + 公共端点 403 根因
1. **T-002 验收通过**（一级已核 `eae6d13c`/`b4e7be7c` 存在、8 个 mock 测试复跑通过、读方法白名单在位）。合回 `research/base-line`。
2. **公共端点 403 不是端点不可用**：一级实测 `https://mainnet.base.org` 对 Python urllib 默认 UA（`Python-urllib/3.x`）返回 403，带普通 `User-Agent` 头即返回 200（chainId 0x2105）。`rpc_pool.py` 及所有 HTTP/WS 客户端统一加 `User-Agent: Mozilla/5.0 base-research/0.1`，然后让 T-002 补测 `base_public`、`op_public`（含 `eth_getLogs` 跨度上限，公共端点可能比 Alchemy 免费档宽）、Blockscout、Flashblocks WS（`wss://mainnet.flashblocks.base.org/ws`，同样带 UA 重试；只读帧，不发交易）。结果补进 `T002_RPC_CAPABILITY_CN.md`。这是 T-002 的补丁任务，记作 T-002b。
3. Alchemy 已有 CU 台账；公共端点与 Blockscout 无 key，也要限速（默认 ≤2 RPS）并在台账里计数。

## 裁决 R-003（一级 2026-10-09，用户指令）：公共 RPC 轮询池优先，Alchemy 兜底 —— 新任务 T-005
用户指令：所有 RPC 访问优先使用多个市面可查的免费公共 RPC 组成轮询池，Alchemy key 只作最后兜底，以获得更多 RPC 信息辅助研究。已写入 `ops/t2/PROTOCOL_CN.md`「资源」与章程第 4 节，**立即生效，覆盖 R-001 第 3 条中"Alchemy 用于核验"的表述**（Alchemy 改为兜底）。

T-005（与 T-002b 合并执行，优先级高于新增普查）：
1. 端点清单：从 chainlist（`ethereum-lists/chains` 仓库 chainId 8453 / 10 的 `rpc` 字段）与各家官方公共端点文档收集**无需 key** 的 Base / OP 公共 HTTP（及 WS）端点；排除需要 key、要求注册或条款禁止自动化访问的端点。清单与来源写入 `research/base/public_rpc_endpoints.json`（可人工增删）。
2. 逐个探测（带固定 UA）：chainId、头块高度与相对滞后、`eth_getLogs` 最大块跨度与返回上限、历史 `eth_call` 回溯深度（是否 archive）、`debug_*`/`trace_*` 可用性、低频样本 RPS、错误码/429 行为。结果写进 `T002_RPC_CAPABILITY_CN.md` 新增一节「公共池」。
3. `rpc_pool.py` 改造：按链建公共池 → 健康分（成功率、滞后、延迟）加权轮询 → 方法级路由（大跨度 `eth_getLogs` 只发给实测支持的端点；archive 读只发给 archive 端点）→ 全池失败或无端点支持该方法时才落到 Alchemy，并按"兜底原因"计数。周期性健康复测；连续失败端点熔断一段时间后再试。
4. 一致性守卫：chainId 校验；头块滞后超阈值剔除；`eth_getLogs` 按比例抽样跨两个端点比对条数与哈希，不一致记事件并以多数/Blockscout 复核，不得静默取并集。
5. 台账：每个公共端点也计数；`RPC_USAGE.md` 每天汇总"公共池调用占比 / Alchemy 兜底次数与原因"。目标 Alchemy 占比 < 10%。
6. 另附一份**"RPC 侧情报"小结**：各端点对同一新块的可见时间差、滞后分布——这对判断我们在 Base 上的可达延迟有用（只观测，不做任何发送）。
7. mock 测试覆盖：轮询、熔断恢复、方法级路由、兜底触发与计数、一致性比对不一致处理。
T-003 / T-004 的历史日志拉取改走"公共池中支持大跨度的端点 + Blockscout"，Alchemy 只兜底。

## 裁决 R-004（一级 2026-10-08T16:40Z）：T-003 [ESCALATE]（用量验收两次不通过）
1. **T-003 首轮按现状关闭**：用量重叠不确定已如实披露，足够。研究线的目标是机会证据，记账精度只要"不低估、可追溯"即可，**不要再为首轮台账返工**，也不算 luna 失败、不升级模型。
2. 今后**唯一用量来源 = `rpc_pool.py` 的统一台账**（T-005 改造后）。所有脚本必须经 `RpcPool` 发请求，禁止脚本各自直连、各自计数；T-005 的 mock 测试加一条"绕过 RpcPool 的直连在 lint/rg 检查中失败"。
3. 执行顺序：T-005（公共 RPC 池 + Blockscout，R-003）优先 → 完成后开 **T-003b**：用新数据源对 Base 当前 factory 的 91 个 pair 做全历史 `SwappedExactAmountOut` 普查，并先确认是否存在旧版 factory（官方部署历史 / Blockscout 合约创建记录），按章程第 3 节 B 阶段出执行者集中度与净利分布。首轮发现的"一笔 tx 内 5 个 pair 批量清算"作为竞争者画像重点：按 tx.from / 调用合约聚类，统计批量执行占比。
4. 定价：同块 USD 价格优先用链上 DEX 池（Uniswap V3 / Aerodrome）`slot0` / 储备在该块的 `eth_call`，经公共 archive 端点取；拿不到的标 unpriced，不得插值。

## 裁决 R-005（一级 2026-10-09，用户指令）：聚焦主线，反工程洁癖
- 主线只有一个：**低成本找到可达、扣费后为正的链上套利机会**。每个任务先问"它能否更快回答章程六问"，不能就砍。
- 台账、去重、文档措辞、工具打磨"够用即止"：能追溯、不低估就行，不再为此开返工任务或连续验收循环。
- 一级以后只看 REPORT 首段和标签；REPORT 首段 ≤5 行：结论 / 机会证据 / 下一步 / 待批。
- 时间盒：T-005 ≤ 半天；T-003b 出第一版竞争者画像与净利分布 ≤ 1 天。到期未完成就交当前证据并标"证据不足"。

## R-006 夜间推进计划（一级 2026-10-08T17:35Z；用户睡眠至约 2026-10-09T01:00Z）
用户休息期间不要等一级，保持 2–4 条三级（luna medium）并行，越权事项攒到一份 `NIGHT_APPROVALS_CN.md` 早上统一批。流水线（前一条卡住就推进后一条）：
1. T-005 公共 RPC 池 + Blockscout（R-003），时间盒半天。
2. T-003b PoolTogether 全历史普查 + 竞争者画像 + 净利分布（R-004）。
3. **T-004 Morpho Blue（Base）清算普查**（自提授权）：历史 `Liquidate` 事件 → 清算者集中度、单笔规模分布、抵押品类型、净利估计（清算奖励 − 兑换滑点 − gas）；重点找"小额 / 长尾抵押品 / 无人清算或延迟清算"的市场。
4. **T-006 UniswapX Base 非独占订单被动采样**（自提授权，适合整夜挂着）：按官方公开订单接口 ≤1 RPS 采样，落盘订单、独占期、衰减曲线、最终成交者与成交时点；记录采样缺口。只读，不报价、不填单。
5. OP 相关一律等用户修正 `RPC_OP_ALCHEMY_HTTP`；公共池若有 chainId=10 端点可先用。
早上一级要看的：每条 REPORT 首段（≤5 行，R-005 格式）+ `NIGHT_APPROVALS_CN.md`。

## R-007（一级 2026-10-09）：OP 解除阻塞
- 用户已把 `RPC_OP_ALCHEMY_HTTP` 改为 OP 地址。另更正：按 R-003，OP 本就应走公共 RPC 池（chainId=10 端点），**Alchemy 只是兜底，不应因兜底未就绪而阻塞 OP**。此前所有"OP 等用户更正"一律作废。
- 立即：rpc_pool 复测 OP 兜底 `eth_chainId==0xa`；OP 公共池纳入 T-003b（PoolTogether OP factory）与后续任务，与 Base 并行。

## R-008（一级 2026-10-09）：Blockscout PRO 免费 key 已到位
- 变量 `BLOCKSCOUT_PRO_API_KEY`（已写入 `~/.config/mev-research/base_rpc.env`）。接口：`https://api.blockscout.com/<chainId>/api/v2/...?apikey=$KEY`，Base=8453，OP=10。额度 100,000 credits/日（用户 18:10Z 截图：约 5 小时后重置）。
- 纳入 rpc_pool 作为**历史地址级日志/交易的主来源**（`/addresses/<addr>/logs` 分页），T-003b、T-004 立即改用；公共池做抽样对账，Alchemy 兜底。
- 限速与台账照旧，日用量到 80% 降速。

## R-009（一级 2026-10-09）：Blockscout 实测覆盖
- 路由已修（OpenClash 代理 `blockscout.com`），Mac 可连 `api.blockscout.com`。
- 免费 PRO key：**OP(10) 可用 200；Base(8453) 返回 402**（"Featured chain 8453 requires Builder/Business/Pro"，付费，不批）。
- 因此：OP 历史日志走 Blockscout PRO；Base 历史走公共 RPC 池里支持大跨度 `eth_getLogs` 的端点，Blockscout 不用于 Base。不要为 Base 申请付费套餐。

## R-010（一级 2026-10-08T20:20Z）：T-003b 的核心问题收敛
PoolTogether 是 TPDA（价格随时间衰减）拍卖，赢家是"第一个认为划算的人"。所以要回答的只有一个问题：**赢家成交时，相对"刚好保本时点"，还留了多少余量？**
- 对 OP 801 笔 + Base 全量：每笔计算 成交时的净利（奖励市值 − 支付 − gas）以及"按拍卖曲线反推的保本时点"到实际成交时点的秒数/块数。
- 输出分布：净利中位数/P90、余量秒数分布、执行者 top1/3/5 份额、批量清算占比。
- 判定：若赢家普遍在保本后 ≤1 块成交且净利≈gas，记"竞争已饱和/证伪"；若常见数美元以上余量或多块延迟，记"存在可达窗口"，并列出这些 pair/vault 的共性（小 vault、长尾资产、特定时段）。
- 时间盒：首版在 01:00Z 前交。

## R-011（一级 2026-10-08T20:45Z）：Base 历史读取别卡在大跨度
- 不需要 10k/100k 跨度。对每个公共端点做**跨度阶梯** 500 / 1000 / 2000 / 5000 块（带地址 + topic 过滤），取每个端点实测最大成功跨度，池内多端点并行分段拉。
- **先只拉 Base 最近 30 天**（≈130 万块；按 1000 块分段 ≈1300 次请求，多端点并行一小时内可完成），足以回答 R-010；全历史放后面，非必需。
- 仍不行再考虑：PoolTogether 官方 subgraph（The Graph 免费档需用户申请 key → 写 NIGHT_APPROVALS）。

## R-012（一级 2026-10-08T21:15Z）：R-010 首版解读与下一步——OP 优先
**解读**：Base 赢家在保本后中位 41 s 成交、费后余量≈0（饱和迹象）；OP 赢家中位在保本后 **2310 s（~38 min）** 才成交，费后中位 0.00046 WETH、P90 0.003 WETH，top1 42%。→ **OP 的 PoolTogether 清算竞争明显更松**：现有执行者在等更大余量，"保本后稍加门槛立即成交"的策略理论上能抢在他们前面（单笔利润=我们设的门槛，而不是他们等到的余量）。
**T-007 OP 利润池测算（最高优先，取代 Base 全历史）**：
1. OP 全部 74 个 pair 最近 30 天：每天拍卖/成交次数、每笔的保本时点、实际成交时点。
2. 反事实：若我们在"费后净利 ≥ 门槛 X"时立即成交（X = 0.0001 / 0.0003 / 0.001 WETH），会抢到多少笔（要求我们的时点早于实际赢家至少 2 个区块，作为延迟余量）、每日总净利多少 WETH。gas 用 OP 实际 L2+L1 费，执行方式用官方 `UniswapFlashLiquidation` 路径（零本金）的 gas 估计。
3. 同时列出该路径的兑换滑点假设（WETH↔奖励资产）与可执行规模上限。
4. 输出一张表：X → 可抢笔数/日、日净利、日净利下限（只计严格样本）。首段 ≤5 行给结论：OP 是否值得进入"影子模式"（只读实时跟踪拍卖、模拟我们何时会成交、不发送）。
**Base**：R-011 最近 30 天补采完成后只出同样的饱和度判定，不再深挖。
时间盒：T-007 首版 01:00Z 前。

## R-013（一级 2026-10-08T21:20Z）：Base 停止补采
- 已有 341,000 块（≈8 天）覆盖足够出 Base 饱和判定；**不再为 Base 历史补采花时间**（The Graph key 留在待批表，非必需）。
- 全部三级资源转到 T-007（OP 利润池）与 OP 实时影子模式的准备。

## R-014（一级 2026-10-08T22:05Z）：T-007 首版后的两件事
1. **对账矛盾**：R-010 OP 严格样本费后余量中位 0.00046 WETH（全历史分层抽样），T-007 最近窗口 3 个同币 pair 129 笔零费毛差全部 < 0.0001 WETH。先用一段话说明差异来源（时间窗口？pair 不同？口径不同？）。若是"近期余量被压缩"，这本身就是竞争加剧的结论，按月给出余量中位数的时间序列。
2. **机会主体在 71 个异币 pair**（同币只有 3 个）。按成交次数排序取前 10 个异币 pair，用成交块的链上 DEX 报价（Uniswap V3 / Velodrome 在该块 `eth_call` quoter，走公共池 archive，Alchemy 兜底）给奖励资产估 WETH 价值，算费后余量与 R-012 的门槛反事实。前 10 个就够判断，不要全量。
时间盒：01:00Z 前出结论首段；若前 10 个异币 pair 的费后余量中位也 < 0.0001 WETH，则 OP PoolTogether 判"竞争饱和/证伪"，转 T-004 Morpho。

## R-015（一级 2026-10-08T23:10Z）：PoolTogether 结论与转向 Morpho
- **PoolTogether 判定**：Base 饱和迹象；OP 近期余量已压缩至 ~5e-6 WETH，前 10 异币 pair 可估样本全部低于最低门槛 → **对象 1 记"证伪（近期）"，停止投入**。在 `docs/base/` 写一页结论（含月度压缩序列，作为"竞争何时进入"的证据）。
- **T-004 Morpho Blue 清算（Base + OP，立即开工，最高优先）**，同一核心问题：
  1. 最近 30 天 `Liquidate` 事件全集（OP 用 Blockscout，Base 用公共池可用跨度 / Alchemy 兜底按需；若 Base 拉不全，先用已有覆盖段）。
  2. 每笔：仓位规模、市场（loan/collateral/LLTV）、清算者、清算奖励市值、扣兑换滑点与 gas 的净利；**健康度跨线（可清算）到实际被清算的延迟**（用该市场 oracle 价格在前序块的 `eth_call` 反推跨线块）。
  3. 汇总：清算者集中度；按仓位规模分桶（<$100、$100–1k、$1k–10k、>$10k）的延迟与净利中位数；找"小仓位/长尾抵押品"是否存在系统性延迟清算。
  4. 回顾昨夜"约 139 USDC 代理毛差"线索属于哪个市场，是否可复现。
- 判定规则同 PoolTogether：小仓位桶若跨线后 ≤1 块即被清算且净利≈gas → 证伪；若普遍延迟多块且净利为正 → 进入影子模式准备。
时间盒：01:00Z 前交进度首段；完整首版 06:00Z。

## R-016（一级 2026-10-09T00:15Z）：Morpho 数据源换官方 API
- Base 只拿到 4 仓 / 2 笔，样本太小，不能判。**改用 Morpho 官方公开 GraphQL API（`https://api.morpho.org/graphql`，免费、无 key）**拉 Base（chainId 8453）最近 30–90 天全部清算交易（`transactions` 过滤 liquidation 类型；字段：市场、借款/抵押资产、被偿还额、seized 抵押、清算者、tx hash、块号/时间）。经代理不通时报告。
- 链上抽 10 笔用 Alchemy/公共池核对（事件存在、数额一致）即可，不全量链上回放。
- OP 上 Morpho 规模若本就很小（零命中可信），直接记"OP 无足够市场"，不再追。
- 再按 R-015 第 3 点出分桶表；跨线延迟先用 API 提供的价格/健康度字段近似，拿不到就只出"清算者集中度 + 净利分桶"，延迟留待第二版。
时间盒：06:00Z 首版。

## R-017（一级 2026-10-09T00:40Z）：Morpho Base 第二版——只回答"小额清算有没有我们的位置"
首版信号积极：30 天 2,384 笔（≈80/日），top5 清算者仅 43.5%（分散），<$100 的占一半以上。第二版只做：
1. **毛奖励**：每笔 seized 抵押品价值 − repaid 价值（用 API 的 USD 字段或该块 oracle 价格），按 <$100 / $100–1k / $1k–10k / >$10k 分桶给中位数/P90。
2. **成本**：抽每桶 20 笔 receipt 实际 gas（L2+L1）+ 抵押品→借款资产的 DEX 兑换滑点估计 → 费后净利分桶。
3. **竞争**：每桶独立清算者数、top1/top3 份额、是否有"专吃小单"的地址。
4. **延迟**：小额桶抽 30 笔，用该市场 oracle 在前序块 `eth_call` 反推"可清算起始块"，给跨线→清算的块数分布。
5. 首段判定：<$1k 桶若费后净利中位 > 0 且延迟中位 ≥ 2 块 → 进入影子模式准备（只读监听健康度、模拟出手，不发送）；否则证伪。
时间盒 06:00Z。

## R-018（一级 2026-10-09T02:10Z）：通用小额清算已饱和 → 找"需要专门适配"的市场
R-017 结论接受：Base Morpho 随机小额样本跨线后中位 ≤1 块被清算，通用清算对我们不可达。按章程，机会只可能在通用机器人**不支持**的市场。两条并行（luna medium）：
1. **T-008 Morpho 市场分层**：用已有 90 天 3,224 事件按市场（collateral/loan/oracle 类型）分组：每市场清算笔数、独立清算者数、可得的延迟样本。列出"清算者 ≤2 个"或"延迟 ≥3 块"的市场，标注抵押品类型（Pendle PT、LP/vault 份额、rebasing、非标 oracle 等）。
2. **T-009 当前不健康仓位快照**：Morpho API 拉 Base 当前所有 healthFactor < 1（或 LTV > LLTV）的仓位：规模、市场、已不健康多久（若可得）。长时间不被清算的仓位 = 通用机器人不碰的市场；逐个说明原因假设（无 DEX 流动性 / 需特殊解包 / 利润 < gas / 坏账）。
首段判定：是否存在"抵押品可当场变现、利润 > gas、且现有清算者 ≤2"的市场；有则列出并估日均可得净利；无则 Morpho 证伪，下一步一级再定（Euler v2 / Moonwell）。
时间盒：08:00Z。

## R-019（一级 2026-10-09T02:45Z）：R-018 [ESCALATE] 裁决 + 额度告急
1. **清算 cap 算术不再手写**：撤回的奖励数字作废即可。今后清算数额一律用 `eth_call` + **state override**（给模拟清算者地址注入借款资产余额与授权）直接调用 Morpho `liquidate` 模拟，读回 seized/repaid，合约算的就是官方整数结果。公共池不支持 state override 时用 Alchemy 兜底（只读）。
2. **唯一保留线索：PT / RLP 市场**（需要 Pendle/Resolv 专门解包，正是"通用机器人不适配"的类型）。开 **T-010**（一个 luna medium 子代理即可）：
   - 列出 Base 上 PT/RLP 抵押的 Morpho 市场；历史清算笔数、清算者、可得延迟。
   - 当前不健康仓位中属于这些市场的：规模，用上面的 state override 模拟清算 + Pendle router / DEX 报价 `eth_call` 估算"清算→解包/卖出→偿还"的费后净利。
   - 首段判定：是否存在当前或历史上"利润 > gas 且清算者 ≤2"的 PT/RLP 仓位；估日均可得净利。无则 Morpho 证伪。
3. 其余 Morpho 子项（USDS/sAMM 极小仓位、全市场延迟）**停止**。
4. **额度**：二级已弹出"接近额度上限"框（一级已选"保留模型"）。从现在起省额度：二级同时只保留 1 条三级任务；报告首段 ≤5 行后不再写长正文；不做二次验收循环。
时间盒：T-010 06:00Z。

## R-020（一级 2026-10-09，用户指令）：研究线收尾
- **T-010 跑完后不再开任何新研究任务**（不自提、不扩展）。T-010 正常完成并交 REPORT 即可。
- T-010 完成后：二级写 `docs/base/CLOSEOUT_20261009_CN.md`（≤1 页：各对象判定表 + 关键数字 + 数据/工具位置 + 未决事项），把各 `research/base/*` 已验收分支合并进 `research/base-line`，确认无残留采集进程，写 `[DONE] CLOSEOUT`，然后停止。
