[DONE] P7

## 交付

- 增加 `tools/base_liq/sender/crash_gate.py`：Base Morpho Blue 60 秒窗口内清算数严格大于 3 时锁停 S1、保留事件记录并通知 cgen；窗口回落不自动解锁，必须显式用户决策恢复。崩盘日固定关闭高 gas 档（`gas_limit >= 500000`），无配置项可重新开启。
- `sender.py` 将 crash gate 接入 S1 的信号监控和发送前闸门；S0 签名记录路径不受此闸门影响。
- 测试使用录制的真实清算事件 fixture：`tools/base_liq/sender/fixtures/morpho_liquidations_recorded.jsonl`。
- 修复本次通知误触发：`test_sender.py` 在模块级 mock `sender.t2_notify_cgen` 与 `crash_gate.t2_notify_cgen`，测试结束时断言 crash gate 的通知 mock 未被调用；锁停测试仅断言被 mock 的发送端通知函数被调用一次。测试运行不会执行真实 `t2-notify`。

## 验证

- `python3 -m unittest test_sender.MorphoCrashGateTests -v`：4/4 PASS。
- `test_sender.py` 排除会对本地 Anvil 广播交易的 `SenderAnvilTests`：27/27 PASS。
- `python3 -m unittest research.test_research -v`：17/17 PASS。
- `python3 -m py_compile ...`：PASS。
- 相关文件 `git diff --check`：PASS。
- 未运行 Anvil 发送集成测试；本任务约束为只改代码和测试、不部署、不广播。
