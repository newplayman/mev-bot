[DONE] T026-M磁盘新/内存旧回归交付：5406a97f，新增两项实际测试exit0；不部署

AGY实际CLI0，独占r20/rust-tax-memory-refresh-20261008-191600z，SHA5406a97fe8fd67bad4a61e1ea0b3afedb16b0209存在/status空。git show实际直接父516a697aa59d8bf63178d06748d2fabefc1958db；worker manifest parent_commit_sha错填2bc，实际2bc为祖先/原int6pre基线，不采信该直接父字段。仅新增测试fixture和tax_memory_refresh_regression_test.rs，生产源码未改。

实际原日志：19:22:14至19:22:19Z，cargo --locked目标两项passed/0failed/exit0。旧内存load过期100000s条目，覆盖磁盘fresh文件并验hash变，旧对象lookup_live仍UNKNOWN；新load为KNOWN两腿zero。用真实Pipeline fixture候选、实际缓存lookup结果填税字段，再调用生产order_to_submit_input：旧对象PLAN_TAX_UNKNOWN，新对象同其余条件产出SubmitInput。是查询+adapter组合回归，不是完整engine事件流/真实签名发送E2E。

父抽样复跑同目标中的test_regression_order_adapter_tax_gate_blocks_stale_memory_passes_fresh --exact，实际exit0/1passed/0failed/1filtered，4.60s编译、0.01s测试，工具session9052。未复跑全套。新临时目录由测试在外置TMPDIR内自行创建，Drop仅删本次目录，符合测试删除例外；测试代码默认/tmp fallback只在未设置环境时，本次显式外置TMPDIR，不声称所有调用都自动外置。

完整输出ops/t2/node/T026-memory-refresh/output/，review-ready.diff、RESULT_CN.md、manifest、raw日志均存在。AGY共享target du原输出5778232KiB，测时19:23:18Z，5.51055GiB<40GiB；抽样后未重测。未合正式int6/未推main/未部署/未跑Node。
