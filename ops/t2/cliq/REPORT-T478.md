[DONE] T478 SSH复用已实证、重复采样降并发，主监护恢复取样

UTC 2026-10-16T12:23:14.642517+00:00；原件 `ops/c2/liq/t478-ssh-multiplex-20261016T121830Z`。仅调整本地监护连接，不改影子或远端服务。

- 本地SSH配置只新增Host18.188.1.151复用段，原配置每字节保留为后缀，原件0600备份只在本地私有文件、不入git/报告。ControlMaster auto/ControlPersist7200/keepalive30s；所有仍运行的旧监护下次SSH自然复用，不重启监护/不丢内存计数。
- 首次额外-oControlPath带空格语法失败发生在本地，原stderr保留；第一master77741确活但拒复用会话，未冒称恢复。改用新唯一control socket和普通空操作会话建master后，81364 check rc0，正常监护同argv探测mux_client_request_session master session id2，rc0；旧本次master77741已仅SIGTERM，不手工删socket或任何原件。根因未把握不伪称MaxSessions/网络故障已定。
- 降并发：已完成T30/T60的本地RSS sampler47585及其guard56352仅SIGTERM；指定30–60minOLS0.46928、RSS800条件false，故其剩余功能是重复采样。主33856+守护33857保持，RSS1200/load/连接/submit/节点停线均继续；原800条件未被放宽（本次未锁定）。无远端PID信号。
- 读量收紧：read-snapshot.py仅把每stream read2097152改为131072，逐行截断/原offset不变、数据不丢；减少超时重传，不重启计数。恢复快照UTC 2026-10-16T12:22:24.772369+00:00，影子PID2463797 alive，RSS131.746MiB/load0.05615234375，9642/8548各1。
- 采样已恢复，但sample_caught_up=false，nodestate原offset123682061/size129660769，还在从断点追监护积压；不冒称已追齐。最后超时12:21:41，恢复12:22:24。累积统计/6h报告仍由原主监护续写；6h约15:59Z。
- 本轮0RPC/0key/0生产锁/0写账/0签发，未开feed、不重启影子/录制/节点、不改远端配置。
