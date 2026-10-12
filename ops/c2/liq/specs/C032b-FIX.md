# C032b 修复 C032 被一级退回的 5 项测试失败（一级 17:05Z；执行器 codex t2-liq）

失败详情：`ops/c2/liq/C032-TIER1-TEST-FAILURES.txt`（一级实跑）。原规格：`ops/c2/liq/specs/C032-SEND-DIAG-CONN-ARM-ORDER.md`（含末尾补充）。
1. `tests/test_r011_send_prepare.py` 两项：peer-closed 重建、429 读重试 / 发送不重试——发送路径抛 GateError。修正后要求：读请求可重试；发送只尝试 1 次；连接被对端关闭时，发送前重建连接后再发那 1 次；错误信息（error_type / http_status / 响应体前 512 B）保留。
2. `ops/c2/liq/c020_controller.py:265` 引用了不存在的 `self.error`（arm 前 drain 用例）。
3. 827 回放 `codex-t2/liq/C024/replay_c024.py` KeyError：与 drain / schema 改动不兼容。修正后原夹具回放仍须 **827 触发 / 11 解析失败**。

**必须自己跑并在报告里贴尾行**（一级要求）：
- `python3 -m pytest -q tests/test_r011_send_prepare.py`
- `python3 -m pytest -q tests/test_r028_trigger_runner.py`
- `python3 -m pytest -q ops/c2/liq/tests/ -k 'not real_cadence'`
- 827 回放命令及输出。

约束不变：只改代码与测试；不运行生产入口、不连 feed、不签名、不发送、不部署。改到 SHA 钉住的文件，列旧 → 新 sha256 并更新 manifest。
交付：`ops/t2/liq/REPORT-C032b.md`（≤30 行），notify c2-liq `[DONE] C032b …`。
