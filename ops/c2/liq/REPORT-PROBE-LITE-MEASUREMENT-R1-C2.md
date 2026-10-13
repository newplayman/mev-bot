[BLOCKED] PROBE-LITE-MEASUREMENT首轮传输断连，零实际产物；已同medium重试，非质量升档。

- 实际worker8890已退出，WT仍1e37af76，仅RH_CURRENT_TASK.md未跟踪；无tools/probe_lite_measurement.py、无报告。
- 原外置worker.log为Remote end closed connection/error_code2 grpc/error_id31d3c83a-a8eb-4aa8-878d-9dce9c0d67ae-94；没有源码/测试，不凭退出DONE通知判通过。
- 本任务第一次断连，本线最近1h未核到第二次agy断连，依用户13:52Z/PROTOCOL同medium重试一次，不升high；若同任务再断线，直接codex luna high并TASKS注明agy断线回退。
- 旧8890退出守护9108已完成、18:25提醒9117仅对应首轮作废；新PID/新deadline另记TASKS。未跑RPC/feed/真实发送或历史抽样。
