# RG02 Robinhood Chain 公共 HTTP RPC 池

- 范围：只读 HTTP JSON-RPC，Chain ID 4663（`0x1237`）；配置默认预算 ≤2 rps/端点，硬上限 ≤5 rps；429 进入共享指数冷却。
- 实现：SQLite 独占事务保留跨进程请求间隔；取时点在锁后；DB 异常 fail closed。无 DB 模式只适合单进程。
- 路由：历史状态与 `getLogs` span 按能力过滤；无适配端点报错；所有适配端点冷却时等待（显式启用且在等待上限内）或报错，不发送请求。
- `rh_pocket`：raw 于 2026-10-09 10:15Z 验证 chainId、WETH `name()` 与 `getCode` 在区块 83,000,000 成功；`getLogs` 跨度 5,000 成功、10,000 返回 -32000。归档证据限该调用和区块。
- `rh_drpc`：同一历史调用/代码查询成功；`getLogs` 100 成功、1,000/5,000/10,000 返回 HTTP 400、code 35（响应称 free plan ranges over 10000 blocks）。最大已验证跨度为 100。
- `rh_official`：最新状态查询成功；83,000,000 历史查询返回 -32000；跨度 5,000 成功（9,139 条匹配），10,000 返回错误。不是归档端点。
- `rh_blxr`：最新状态查询成功；历史查询返回 -32000；`getLogs` 返回 HTTP 403。`rh_publicnode`：latest 成功，历史与 `getLogs` 返回 HTTP 403/code -32602，故禁用。
- 延迟：单次 raw 请求约 0.3–5.9 秒（含慢 `getLogs`）；非 `getLogs` 大多约 0.5–0.9 秒。四次连续 `eth_blockNumber`/端点均成功，间隔约 1.05–1.42 秒；只是本次样本，不代表服务商上限或长期稳定性。
- Alchemy 保持 UNKNOWN 且默认关闭；只有显式 opt-in 并由 `eth_chainId` 验证为 4663 后才启用。未检查任意凭据文件。
- 原始证据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/fix1/live_probe_raw.json`；包含请求、响应、UTC 时间、地址、blockTag 与 latency。拒绝/未探测候选不作支持能力声明。
- 验证命令：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider tests/test_gen_rh_rpc_pool.py -v`；测试 run 与外置 stdout 路径见 `RG02_WORKER_CN.md`。
