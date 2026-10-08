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
