[DONE] T-002

# T-002 交付报告

日期：2026-10-09（Asia/Shanghai）。工作树：`wt-base-T002`；分支：`research/base/t002-rpc`。本任务只做只读 RPC 探测，未使用私钥、钱包或写方法；Alchemy 请求从环境变量读取，报告未包含 key 或带 key URL。

## 交付

- 只读 RPC 客户端：[research/base/rpc_pool.py](../../../research/base/rpc_pool.py)，内置方法 allowlist、逐 endpoint 0.5 RPS 起步、轮转、失败退避、UTC 日/月估值与方法计数、共享 Alchemy Base/OP 额度组、80% 降速告警、错误码脱敏、链 ID fail closed。用户指定任务独立台账路径；同一路径第二个并发进程会被排他锁拒绝。
- Mock 测试：[tests/research_base/test_rpc_pool.py](../../../tests/research_base/test_rpc_pool.py)。
- 能力报告：[docs/base/T002_RPC_CAPABILITY_CN.md](../../../docs/base/T002_RPC_CAPABILITY_CN.md)。
- 有界探测程序：[scripts/base_rpc_capability_probe.py](../../../scripts/base_rpc_capability_probe.py)。
- 本任务用量台账：`/Volumes/My Passport/Local-Migrations/base-research-data/T-002/T002_RPC_USAGE.json`。状态续存 sidecar 也只写在该外置数据目录。
- 链能力样本：`/Volumes/My Passport/Local-Migrations/base-research-data/T-002/T002_CAPABILITY_PROBE.json`。

共享 `ops/t2/base/RPC_USAGE.md`、任务表与状态板没有修改。

台账按 UTC 桶跨日重启时保留月累计、清空日累计；跨月与长运行 rollover 会重置日/月计数及速率状态，相关时钟注入 mock 均通过。

## 关键实测与限制

- Alchemy Base endpoint 返回 chain ID 8453；head 与 WETH code 可读。WETH 日志跨度 1 块和 10 块各有成功样本，跨度 10 返回 583 条；另一次单独跨度 11 查询返回 HTTP 400。11 块错误正文未保留，不能仅凭 HTTP 400 将原因归为跨度限制，也不宣称这是经验硬上限。Alchemy 官方 `eth_getLogs` 文档列出 Free 的 Base/OP 单次范围为 10 blocks，响应限制 150 MB；样本与官方范围相符。跨度 100/1000 仅记录到 HTTPError 类型，未保留状态码。
- Alchemy Base 对距当时 head 100,000 块的历史 WETH `eth_call` 成功。此点样本不等于全历史验证。
- 一笔 head 内交易的 `debug_traceTransaction` 与 `trace_transaction` 均 HTTPError。没有跑 block trace、trace filter 或压力探测。
- `RPC_OP_ALCHEMY_HTTP` 返回 chain ID 8453，和期望 OP chain ID 10 不符；客户端将其禁用。没有把该端点返回的数据当作 OP 证据。
- 公共 Base HTTP 端点链 ID 探测报 HTTPError；公共 OP HTTP 端点报 URLError，故没有其链能力数据。
- Base 官方 `base/base` 的 `.env.mainnet` 列出可选目标 `wss://mainnet.flashblocks.base.org/ws`，`base/flashblocks-websocket-proxy` 说明该服务广播 Flashblocks。本轮做了一次只读握手，open timeout 5 秒、最大帧 4096 bytes；握手阶段 `ConnectionClosedError`，无 HTTP 状态码、未收到首帧。未发送 `eth_subscribe`：官方 proxy 说明其为原始 Flashblocks WebSocket 广播流，且该连接没有建立。公开 endpoint 的当前可用性、是否免费及是否支持 JSON-RPC `eth_subscribe` 仍证据不足。
- Alchemy 官方免费档额度为每月 30M CU；官方 CU 表列出 `debug_traceTransaction` 40 CU、`trace_transaction` / `trace_filter` 40 CU、`trace_block` 20 CU；本任务按官方方法价格估算调用量。累计 486 CU 是本轮尝试请求的方法成本估算，非供应商计量值。账户既有用量和其他并行任务用量均未知，不能据此推导账户真实余额或占用比例。公共端点没有确认配额，台账标 `unknown`。
- 速率样本为 3 次连续 Base Alchemy `eth_blockNumber`，3 次成功、8.348 秒、约 0.359 RPS。它是低频样本，不是稳定上限。官方 Alchemy 定价材料的吞吐数字存在不同口径，客户端保持 0.5 RPS 起步。

## 可复核命令与输出

执行 `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests/research_base -p 'test_*.py' -v`：`Ran 11 tests in 0.004s; OK`。测试名包括 UTC 跨日重启保留月累计、运行中跨月归零、未知 CU 方法标记 unknown 并降速、链 ID 错配 fail closed、HTTP 状态码安全输出、错误脱敏、并发台账排他、失败请求持久计数和重启恢复、80% 降速与共享预算组。

执行 `python3 -m py_compile research/base/rpc_pool.py scripts/base_rpc_capability_probe.py`：退出码 0。

跨度 11 的单独复核命令输出：`{"span": 11, "ok": false, "http_status": 400, "rpc_code": null, "error_type": "HTTPError", "head": "0x31eb1f1"}`。该次只记录状态码，不保留错误正文。

## 覆盖缺口

1. 目前只有 Alchemy Base HTTP 的链能力有正向实测；Alchemy OP 配置错链，公共 Base/OP RPC 本轮不可达。
2. 未验证全历史 archive 起点、日志最大返回条数、HTTP 稳定 RPS 上限。
3. Flashblocks 公共 WebSocket 官方地址握手失败，未收到首帧；没有进行 JSON-RPC 订阅，免费可用性仍证据不足。
4. 外部账户累计用量不能经只读 RPC 确认，额度告警依据任务独立台账，不代表账户完整用量。

## SHA 与提交

初始交付提交：`eae6d13c17062ee51673b8e1df08f8fed9aad6e9`。修复提交：`86b8261e69bcd9cd5caf7711a6665eb267595cf3`（UTC 桶 rollover、官方 trace CU、估值字段更正）。T-003 已收到客户端路径、调用接口及“按官方限制不超过 10 块分段”的建议；T-003 应为自己指定独立台账文件。
