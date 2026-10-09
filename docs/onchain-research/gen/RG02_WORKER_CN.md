# RG02 Worker 报告：Robinhood Chain (RH) 公共 HTTP RPC 资源池构建

## 1. 任务背景与执行范围
- **任务编号**：R-004 / R-G02
- **工作分支**：`gen/rg02-rpc-pool`（独立工作树 `wt-gen-rg02`）
- **外部持久化目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool`（含 `live_probe_raw.json`、`pacing.db`）
- **仓库限定文件**：
  1. `tools/onchain_research/rh_rpc_pool.json`
  2. `tools/onchain_research/gen_rh_rpc_pool.py`
  3. `tests/test_gen_rh_rpc_pool.py`
  4. `docs/onchain-research/gen/RG02_RPC_POOL_CN.md`
  5. `docs/onchain-research/gen/RG02_WORKER_CN.md`
- **提交分支**：`gen/rg02-rpc-pool` (HEAD commit)
- **安全约束执行**：纯只读 HTTP，无私钥/交易/签名，未连接任何 feed/WS，未修改系统与网络配置，敏感信息严格脱敏与环境变量隔离。

## 2. 候选端点发现与验证结果 (Chain ID: 4663)
对官方、Pocket、bloXroute、dRPC、PublicNode 及主流服务商（Ankr、1rpc、Dwellir、Tenderly）进行了全面探针验证：
1. **Pocket (`https://robinhood.api.pocket.network`)**：
   - 角色：科研主选（P1）；延迟：~650ms；
   - 归档状态：经 83,000,000 块及 10,000,000 块深度检验，完全支持历史状态读取；
   - getLogs：支持地址过滤查询（跨度 ≥20,000 块）。
2. **dRPC (`https://robinhood.drpc.org`)**：
   - 角色：科研备选（P2）；延迟：~650ms；
   - 归档状态：支持历史块读取；
   - getLogs：免费层严格限制单次跨度 ≤100 块（>100 报 HTTP 400 code 35 `ranges over 10000 blocks are not supported on free plan`）。
3. **官方 RPC (`https://rpc.mainnet.chain.robinhood.com`)**：
   - 角色：官方备选（P3）；延迟：~650ms；
   - 归档状态：修剪全节点，~128 块前历史状态不可读（报 `-32000: historical state ... is not available`）；
   - getLogs：支持大跨度（≥50,000 块），总匹配日志上限 10,000 条。
4. **bloXroute (`https://robinhood.rpc.blxrbdn.com`)**：
   - 角色：块头只读备选（P4）；延迟：~780ms；
   - 归档状态：修剪全节点；
   - getLogs：返回 HTTP 403 Forbidden（不提供 getLogs 服务）。
5. **PublicNode (`https://robinhood-rpc.publicnode.com`)**：
   - 角色：禁用；非 latest 块号查询要求个人 Token（报 HTTP 403 code -32602）。
6. **被拒绝服务商**：Ankr（HTTP 403）、1rpc（502）、Dwellir / Tenderly（超时 / 需 Token）。
7. **Alchemy 兜底验证**：
   - 本机环境变量及 `~/.config/mev-research/base_rpc.env` 均未配置 `RPC_RH_ALCHEMY_HTTP`；
   - 标记为 `UNCONFIGURED` 默认禁用；回退统计中记录分母与原因，禁止无凭证启用。

## 3. 节流、安全回退与并发保障
- **速率硬上限**：默认 2.0 rps，硬上限 ≤5.0 rps。实测在 2.5 rps 下各端点均稳定响应 200 OK。
- **跨进程 SQLite 节流**：使用 SQLite WAL 独占锁事务记录端点时间戳，确保多进程间协同限速。并在类属性中明确标明：若运行于纯进程内模式，**绝不声称跨进程并发安全**。
- **方法白名单**：仅放行 `eth_chainId`, `eth_blockNumber`, `eth_call`, `eth_getCode`, `eth_getLogs`, `eth_getBalance`, `eth_getTransactionReceipt`, `eth_getTransactionByHash`, `eth_estimateGas`。拦截所有状态修改与调试调用。
- **安全回退**：对 429 与 5xx 错误记录指数退避冷却（底数 5s，倍数 2.0），自动平滑切换至下一同能力端点。

## 4. 测试与验证执行记录
运行测试命令：
`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tests/test_gen_rh_rpc_pool.py -v`

测试输出：
```
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3
cachedir: .pytest_cache
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-rg02
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 7 items

tests/test_gen_rh_rpc_pool.py::test_pool_json_structure_and_chain_id PASSED [ 14%]
tests/test_gen_rh_rpc_pool.py::test_method_allowlist PASSED              [ 28%]
tests/test_gen_rh_rpc_pool.py::test_endpoint_filtering_and_priority PASSED [ 42%]
tests/test_gen_rh_rpc_pool.py::test_offline_pacing_sqlite_and_in_process PASSED [ 57%]
tests/test_gen_rh_rpc_pool.py::test_offline_fallback_and_429_cooldown PASSED [ 71%]
tests/test_gen_rh_rpc_pool.py::test_alchemy_verification_and_secret_redaction PASSED [ 85%]
tests/test_gen_rh_rpc_pool.py::test_bounded_live_smoke PASSED            [100%]

============================== 7 passed in 1.39s ===============================
```

## 5. 后台进程与状态清理
- 执行 `manage_task(list)` 确认无任何遗留后台任务。
- 外部测试数据库与探针原始文件留存于专用外部目录，未破坏任何现有运行环境。
