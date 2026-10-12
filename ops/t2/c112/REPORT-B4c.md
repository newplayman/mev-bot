[DONE] B4c fork harness 收尾修复

- `tools/base_liq/sender/fork_integration.py` 仅为本集成 harness 的 Sender 配置设置 `receipt_timeout_s=600`，适配 Anvil 经限速代理加载 fork 状态较慢的情况。
- Anvil 清理阶段发送 `SIGINT` 并等待最多 60 秒；只有超时才升级强杀。集成结果 JSON 使用 `flush=True` 写到 stdout，然后 finally 才清理临时目录。
- 验证：Python AST 解析通过，`git diff --check` 通过；源码核对确认 timeout 配置只在 fork harness。当前 `BASE_FORK_URL` 未设置，未在本机运行 fork；由 c2 使用本地 counting proxy 复跑。
- 未连接主网、未 SSH、未使用 key2 或真实私钥。
