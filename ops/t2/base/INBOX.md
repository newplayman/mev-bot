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
