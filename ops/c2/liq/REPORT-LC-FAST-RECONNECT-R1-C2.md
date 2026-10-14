[ESCALATE] L-C R1原11测试通过，新增政策反例失败；拒部署，唯一high R2已派。
UTC 2026-10-14T05:27Z；medium actual97117 05:06:15Z退出0，3e3ae0e7 clean。源码SHA30842f5f47cbcc97c3ebb1f86aa1ea186d2c65670f1f62b497cb6cf5720c1a74。
C2独立11PASS/exit0；AST命中2处list.remove为内存列表操作，非文件删除；没有rm/unlink/rmtree/TempDir。
真实反例：up=1800s network_close后同一时刻acquire可通过；crashed_holder/schema_error能拿30s；7不同tag同host同时间均通过。
以上分别违反首失败至少30s、合格网络失败allowlist、主机rolling hard6。不能由已有11PASS豁免。
证据外置accelerated-20261014T0440Z/LC/c2-r1-audit-0516Z/{audit.json,policy-rejections.json}，RPC0。
high唯一R2 actual30198(shell30185)/exit30788/deadline30789至05:34:20Z；spec LC-R2-20261014。
一级04:29预授权部署必须实现+测试+非作者review+生产文件绑定；条件未满足，未SSH生产、未起停/新连feed。
