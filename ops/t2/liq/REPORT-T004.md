[BLOCKED] T-004 C006 定时守候实现与被动部署完成；实际 dry preflight/启动受硬闸门阻断

- 全规格读取：`ops/c2/liq/specs/C006-TIMED-AUTOFIRE.md`；安全边界按本会话 AGENTS 执行，不启动真实发送。
- 提交：`f8e7f943fad850449d3e5e95d60aded9c23f9a6b`（源 `9c557235220e23d6eefbf42a6a1505ea9879b1bf`），当前分支 `liq/c006-timed-autofire`。
- 本地证据：`python3 -m pytest -q ops/c2/liq/timed_autofire/test_watcher.py` → `23 passed`；Python 编译、JSON 校验、`git diff --check` 通过。
- Ohio `18.188.1.151` 独立新目录被动部署；远端源 SHA 与本地逐项匹配，远端 py_compile PASS；accepted runner SHA 仍为 `99f9b550…`。
- PROBE_STOP 经授权 pathstat 检查为 present；停止 watcher 前不得配置/预飞。未启动 watcher、mirror、bridge，无 PID。
- Mac C109 文件缺失；AMD `100.107.67.17` 只读 SSH 认证失败；不新建/安装 SSH key。故真实 config+preflight PASS 与 dryrun 未执行。
- 全程未访问旧 IP、未读取密钥/STOP 内容、未启动官方 feed/runner/live、未执行真实签发/交易，未更改现有组件。
- 测试覆盖 fake NEW/UPDATED/CANCELLED、25min/minlead 边界、STOP、timeout、预算/20次、共用 journal/carry 分离、UNKNOWN/4xx、flock 两进程、重启去重、inode/partial tail/prefix、取消竞态及 SHA proof。
- Ohio staging：`/home/ubuntu/ohio_research/c006-timed-autofire/`；命令模板与连接速率/期限记录见 `ops/c2/liq/REPORT-C006-TIMED-AUTOFIRE.md`、`RUNBOOK_CN.md`。
- 待根复核：恢复批准的预测源读取能力并解除 STOP 后，执行真实 helper dry config + readonly preflight；在收到明确复核前保持被动。
