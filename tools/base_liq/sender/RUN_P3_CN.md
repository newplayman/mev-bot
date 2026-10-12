# P3 本地 fork 彩排

运行前由 c2 启动本地 counting proxy，并将它的 loopback HTTP 地址放入 `BASE_FORK_URL`。脚本拒绝非 loopback 地址；Anvil 与 deploy/sender/reconcile 的所有 RPC 均走本机 Anvil。示例：

```sh
python3 tools/base_liq/sender/fork_rehearsal.py
```

脚本会编译合约、调用 `deploy_s1.py` 先输出源码/creation/runtime SHA-256，再将这三个值钉入部署调用；部署仅投向 `127.0.0.1` Anvil Base fork。它用 Anvil 默认测试账户、0600 临时 key 文件和 Anvil 本地 Chainlink 测试 feed，不读真实 key。成功时 stdout 输出一行 JSON，包含部署、idx128 status/profit、对账差额和三条停机证据；缺少 `BASE_FORK_URL` 或本地 fork 无法运行时输出 `BLOCKED` JSON 并退出 2。Anvil 收尾发 SIGINT 并最多等待 60 秒。

为让历史 idx128 清算覆盖 S1 sender 路径，机会的抵押品审查/repay/深度元数据是明确标注的本地集成 fixture；它不是该市场通过 §7 主网审核的依据。S0 引用也是仅用于满足 sender 关联字段的测试记录。高 fee 早退损失场景使用 fork B0−1 的实测回执成本导入临时 PnL ledger，后续 S1 循环必须写入 circuit breaker 并停止。
