[DONE] T031-Q3-ACK：真实Gate ACK/timeout离线补证，ACK落盘失败放行缺口已复现，转T-032修补。

独占测试提交 d83d8b6451af206b76db93e4da5f0fa6f70e1a1a，父7212295799e82c098afa77e8daa623efa905bc27；自有分支r20/rust-int6-q3-ack-20261009与冻结基树均clean。只新增rh_ctl/tests/test_p4c2_ack_timeout_statemachine.rs 433行测试，不改生产/ensure/API/lock，不合候选。

AGY前台2400s实际CLI0。最终四相关套件3+10+3+6=22pass/0fail，各exit0，见T031-Q3-ACK/output/RAW_TEST_OUTPUT.log与commands.json。二级抽查新测试ACK失败关键断言、父SHA/status/diff，并精确复跑test_outcome_ack_journal_failure_clears_memory_pending_and_logs_only：1passed/0failed/5filtered，actual_exit=0，见T031-Q3-ACK/PARENT_SPOTCHECK.log。共享target三级记录18G。

六新测试直接驱动真实Gate：commit后在途槽保持；outcome落盘后释放槽但ACK pending阻止下一reserve；错误order ACK不清pending、匹配正ACK可清；负ACK halt；29.999s未超时/30.001s ExpiredUnknown落盘释放槽但pending保留；timeout journal同步失败halt并持槽；匹配ACK落盘同步失败却先清内存pending、不halt、记录失败事件且下一reserve成功。

最后一项是721的真实安全缺口，并非安全PASS：gate.rs:1641–1670先清pending再写ACK，写失败仅日志。本测试只证明进程内当前行为，未测重启/断电恢复；修补由用户T-032授权另做。commit_sent仅虚构hash，无签名、无网络发送。新六测试单线程受控时序，不替代owner/source原子性或真实控制连接证据。已有commit-recheck套件包含特定并发revoke测试，不能扩大到完整引擎竞态保证。

证据局限：commands.json记初次编译101与测试迭代101(2pass/4fail)，但交付RAW_TEST_OUTPUT.log仅有最终成功输出，早期失败原始输出未归档，历史失败原因仅作三级陈述，不计已独核证据。报告中的“永久”“任何”“彻底”不采用；匹配ACK后重启行为仍UNKNOWN。最终成功断言已有真实抽查，不因早期日志缺失抹除当前缺口实证。

产物：T031-Q3-ACK/output/{REPORT_CN.md,SCENARIO_MATRIX.md,RESULT.json,commands.json,RAW_TEST_OUTPUT.log,HANDOFF_CN.md}。原件保留，本文为验收口径。已启动T-032 int6.1修补并与P4协同；主feed解封前第三轮NO-GO。不部署、不启动、不访问节点/feed、不改LIVE_STOP/RH_LIVE_ARMED。
