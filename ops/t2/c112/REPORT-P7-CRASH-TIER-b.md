[DONE] P7-CRASH-TIER-b

## 修复

- `tools/base_liq/sender/sender.py` 增加标准库 `subprocess` 导入；确认 `sys` 已导入并继续用于 `sys.executable` 回退。
- `reconcile_crash_window` 增加可选对账脚本路径，默认仍使用同目录的 `reconcile_daily.py`。
- 新增测试以真实 Python 子进程运行临时 JSON stub，没有 mock `subprocess.run`；验证返回 JSON、写入对账事件并发出预期通知。测试内通知 mock 隔离了真实 `t2-notify`。

## 验证

在 `tools/base_liq/sender` 执行：

```text
python3 -m unittest
Ran 103 tests in 2.342s
OK
```

测试进程另有既有 prelaunch fixture 的 JSON 输出；unittest 最终结果为全绿。未运行 fork 彩排、未部署、未启动发送端、未广播。请 c2 重跑 P7-CRASH-TIER fork 彩排。
