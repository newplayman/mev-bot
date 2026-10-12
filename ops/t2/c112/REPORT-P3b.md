[DONE] P3b：Anvil 彩排 RPC 与回执等待放宽到 600 秒，生产默认超时保持不变。

## 改动

- `tools/base_liq/sender/deploy_s1.py`：`rpc()` 增加可覆盖 timeout；仅 `--anvil-rehearsal` 传入 600 秒，普通部署仍是 12 秒。部署回执轮询窗口维持原有 600 秒。
- `tools/base_liq/sender/sender.py`：仅配置 `anvil_rehearsal=true` 时 RPC timeout 为 600 秒；其他模式继续沿用原调用和 8 秒默认值。sender 回执等待沿用彩排配置的 `receipt_timeout_s=600`。
- `tools/base_liq/sender/reconcile_daily.py`：仅彩排配置下 RPC timeout 为 600 秒；非彩排继续 15 秒。
- `tools/base_liq/sender/fork_rehearsal.py`：本地 Anvil JSON-RPC timeout 和 readiness / 回执等待窗口设为 600 秒；`base_config` 中 sender `receipt_timeout_s` 已为 600 秒。
- 保留 `fork_rehearsal.py` 部署失败信息中的 `stderr tail`（最多 600 字符）。

## 核验

- `python3` AST 解析通过：deploy_s1.py、sender.py、reconcile_daily.py、fork_rehearsal.py。
- 未执行 fork 彩排；此工作区未设置 `BASE_FORK_URL`，按派单由 c2 重跑验证慢代理场景。
- 未运行单元测试；本任务要求 c2 复跑 fork 彩排验收。
