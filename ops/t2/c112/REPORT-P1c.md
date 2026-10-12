[DONE] P1c HTTP User-Agent 与 venv Python 小修完成。

- `common.rpc_request()` 统一给 JSON-RPC HTTP 请求设置 `User-Agent: c112p-probe/1.0`，preflight 的 `rpc()` 和 probe 的 `send_rpc()` 均使用该构造器。
- `run_probe.sh` 通过 `C112P_PYTHON` 选择解释器，缺省为 `$HOME/base/c112p/venv/bin/python`；地址读取、预飞、后台探针三处均使用该解释器。
- 新增单测实际调用 preflight `rpc` 与 probe `send_rpc`，拦截请求并分别断言 UA；测试通过。
- 验收：`python3 -m unittest -v test_probe.py` → 10 tests PASS（含 Anvil 本机冒烟）；`python3 -m py_compile ...`、`bash -n run_probe.sh` 通过；检查确认脚本不再含裸 `python3` 执行行。
- 本修订未连 Base 主网、未 SSH、未生成真实密钥。
