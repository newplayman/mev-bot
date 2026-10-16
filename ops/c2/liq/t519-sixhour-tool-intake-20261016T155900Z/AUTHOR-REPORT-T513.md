[DONE] T513
# T513 六小时 UTC / receipt 域纠偏交付

- 新离线汇总工具：evidence-t513-20261016T154416Z/tools/sixhour_semantic_r4b.py，SHA256 6c2d3fabe34d41445bb149018f33b5f8a3effc9a5bd9f4945b5625068bf03061。
- 单次 timer：tools/scheduled_cutoff_runner_r4c.py，SHA256 291b246c659c20681754dd3622642e691f09935abbb6470d356bc86b5b9e883c；测试：tests/test_semantic_t513.py，SHA256 85252637775701c86d73ed07063748763cbcf6922bff9a4711429b8ac8dbb261。
- T508 基线校验匹配：aggregator 906e95218c7542bd6876e6b280f4193e9e59050ba07c532bae4d578fca24e4a8，runner 1ef6b4dc9c222843f8fdefb6378e9e87520e7513582c1dedd49c92470d870147；旧输出/旧 timer 未操作或复用。
- 监护源码：read-snapshot.py:6 生成远端 utc；monitor.py:42–44 SSH 收齐并解析后，:50–51 才取 Mac time.time() 算 elapsed，:118–119 同时保存。故 receipt delay 不作为 UTC 偏差或拒绝原因。
- 新规则：快照与事件窗口只按远端/事件 UTC；elapsed 只作 collector_receipt_elapsed 诊断。快照 UTC 缺失、解析错或倒退记 UNKNOWN；UTC>cutoff 排除。event.t_wall 优先，缺时可取独立 observed_utc，不要求与 receipt 相等。采样间隔未知，计数边界标 LOWER_BOUND。
- partial 捕获和输出：evidence-t513-20261016T154416Z/sources/partial、partial。snapshots 2,023,117,453 bytes SHA 55ecfa73434f90ac57a9b74cce3a877eb7f12fa18eb8c9c6d2dd1dc60789f079；would SHA 38af2c78334f268a3dbcee8718d06a6233737ab23d74486ec310eb8cd7b9284b；allowlist SHA c6e5d317ed2f2c3e6ea910bef9b4cf4bbe6a49a43c76d3e1975199729e4450ff。四项捕获均 source_changed_during_capture=false。
- partial：127 unique，UNKNOWN 0；最新窗内 UTC 15:51:35.536283Z，观测 21,148.300479s，距右界 451.699521s，monitoring 与 count boundary 均 LOWER_BOUND。截断 discovery 59157/82087=72.0662%（全节点参考 28.2972%，未稀释）。
- 127 条仅为 TRANSFER_SCREEN 税筛；独立 POSTHOC 原件/覆盖率 UNKNOWN。模型金额非已实现收益；整体 UNKNOWN_OR_FAIL_RESEARCH_ONLY，不构成生产准入。
- 测试：25/25 PASS，含原18项及专项时钟/边界测试；stdout/rc 保存在 tests/r3-run-retained-b0l_ff7c/。
- timer 已启动：PID 65005，开始 15:52:55.845768Z，target 15:59:45Z；timer/timer.pid、timer_meta.json、timer.log 排他新建。target capture/最终报告待触发，本轮不等待。
- 安全：仅 Mac 外置盘本地读写；runner/aggregator 封锁 socket，未执行网络/RPC/SSH/feed/key/账本/生产锁/服务动作。所有新文件 O_EXCL；测试 mkdtemp 保留。ROOT 另保留未执行的早期 r4 草稿；正式测试与 timer 分别使用 r4b/r4c。
- 当前 worktree 仅增加本任务 evidence 与本报告，原监护源码及数据未修改。
