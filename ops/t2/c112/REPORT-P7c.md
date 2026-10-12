[DONE] P7c

- 崩盘 latch 仍需用户显式恢复；恢复后不再以 gas_limit 阻止 685k 清算。
- S1 priority fee 上限固定为 `min(利润 10%, $1.50)`；测试精确断言 $10 利润时 tip 成本为 $1、$100 利润时为 $1.50。
- S1 启动时拒绝任何含 bid/priority/tip 调节键的配置；仅保留 `priority_cap_wei`（只可收紧硬上限）与部署专用 `deployment_priority_fee_wei`。
- 使用真实 Base 回执 fixture，测试通知函数全程 mock；恢复后 685k gas 通过闸门。
- 验证：crash gate + S1 闸门定向 16/16 PASS；sender 排除本地 Anvil 广播集成后的全量 29/29 PASS；通知 mock teardown 断言通过。
