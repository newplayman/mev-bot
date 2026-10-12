[DONE] P7-CRASH-TIER：完成崩盘档闸门、分档账务与 Anvil 彩排脚本

## 实现
- 按真实 Base 10/08 liquidation fixture 支持 P7 锁停后以 `--crash-tier-ack <window-id>` 进入；配置不能覆盖档位上限。另提供 `--revoke-crash-tier <window-id>`，撤销后保持 P7 锁停。
- 固化普通档 $4、崩盘档 $6、两档合计 $10 日 gas 上限；崩盘档 repay ≤$200、minProfit=max(5×gas,$10)、路由深度≥3× repay、滚动 10 分钟最多 10 次。实现单次净亏/连续 2 次 revert 后 30 分钟冷却；冷却或清算回落 10 分钟后均回到 P7 锁停，不自动切普通档。
- 增加 crash-tier gas/PnL ledger、窗口对账、监控字段与 loopback-only `fork_rehearsal_crash.py`（真实 fixture 区块前一块 fork：成功交易后以本地 Anvil revert 触发冷却）。测试 notifier 均 mock，并断言真实通知函数未调用。

## 验证
- `cd tools/base_liq/sender && python3 -m unittest`：`Ran 102 tests in 0.627s`，`OK`。
- `bash -n tools/base_liq/sender/run_s1.sh` 与 `git diff --check` 均通过。
- 本轮未运行 crash fork 彩排脚本、未部署、未启动生产 sender、未向外部链广播；全量测试只使用测试代码中的本地 Anvil harness。

## 文件 SHA-256
- `crash_gate.py` `f8d5bd5109caec46faa10a9c9abd8b8f242487cce5751216e3e8f686faf98c1e`
- `s1_gates.py` `e5cf1a81ebafbb6c7614a417a0bf3ab908e43d8c89d1decb4b80c687ea72e8fe`
- `sender.py` `098f074a8ba4c15bc839915b889631dbb167badca73f3068c5d620940eff631e`
- `reconcile_daily.py` `848161ac41e7e35017265995b987cd66efd86d2f4d3b5772cd764a432f4d4be6`
- `s1_monitor.py` `ca174dd95eb3d6e0aaa2ae5983750834bbb29110c063a4c25abd67c6bf685998`
- `run_s1.sh` `b15e7097312787d4526ad4c2055b4f0b6dae9c2e8f2ac3e507ca6571c11c7f47`
- `fork_rehearsal_crash.py` `317585cd20dafa1ca5dd31f95d243de904f25ba4f1d3c4a847c6cccb3a9d09d6`
- `test_crash_tier.py` `c8eefa6f9aaa2d297f3d1f3ca7d0365c5e6805eb2903056005a0e26307fad1ec`
- `test_reconcile_crash_window.py` `e62e264ba7b2be972f2918a927da24f72ceddfce18f1e1f398d3da8372aa3820`
