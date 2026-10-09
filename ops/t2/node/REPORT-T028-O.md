[DONE] T028-O 默认关闭的 sender 观察 runner 候选已交付；752e6d34，本地验收通过，不合并、不部署

候选完整 SHA：752e6d348e5bd6b02720afc123c1381fe6ff34c7；直接父 2112522be11d56afe7fc7871006e23571e02d2df；基于 TTL 候选516a697aa59d8bf63178d06748d2fabefc1958db的自有分支 r20/rust-sender-observation-runner-20261008-202637z。21:07:46Z二级实际 git rev-parse / status 核对，工作区干净。正式int6-pre、TTL候选原分支及旧启动草案未改。代码/重测试由三级执行；AGY两轮实际未满足要求后按纪律升luna high，无sol。

--sender-observations-out 默认None；启用才建有界观察队列/consumer并在实际Sender调用with_observer。生产路径仅/data、create_new不覆盖，队列4096、文件20MiB/200000条上限；write/flush错误、cap/drop/超时/残留标不完整。stop仅已完成时join，超时detach；worker最终计数未知明确在ObservationSummary字段标记。重复stop不会把已知不完整改回完整。订单字段为64bit关联摘要，不反射任意字符串；txhash严格64hex，peer解析SocketAddr，结果固定分类。

实际证据：output-luna/rawlogs/17_final_test_mock.log 13 passed/0 failed/EXIT=0；default/live/test-mock check与限定clippy实际exit0，改动文件rustfmt exit0。二级抽查真实收尾和sticky summary源码，并抽跑 mock_tests::test_repeated_stop_preserves_real_consumer_residual_incompleteness：1 passed/0 failed/12 filtered，0.09s，exit0（exec chunk f4cb5d）。第一次抽跑漏模块前缀导致0 tests/exit0，不计成功；修正后仅上述1实际测试计入抽查。原始三级失败尝试、全仓fmt既有差异保留，未伪装全部检查通过。

边界：is_complete只代表consumer停止的观察窗口，producer_quiesced仅通道断开可证明，reader晚到事件仍可能存在，不能据此宣称全会话finality；fanout各端点stage尚未覆盖。超时detach线程可能仍被底层IO阻塞；轮询退出受调度与2ms轮询粒度影响。64bit摘要有碰撞可能；canonicalize与open间仍有同UID可利用TOCTOU。当前runner的stderr摘要未打印新增producer_quiesced/residual/worker_counters_unknown字段，按timed_out/complete及源码语义解读，不把timeout下零值视为实测最终计数；后续接启动包前由主脑审阅诊断字段接入。

证据归档：ops/t2/node/T028-observation-runner/output-luna/。三级工具所见artifact路径与主会话不同；经共享gitdir transfer目录复制归档，nonce 752e6d34-20261009-0500Z，实际SHA相符。原output/output-correction-2仍在，未删/覆盖。manifest保留三级原artifact_path以存原证据，本线真实归档路径以本报告为准。

唯一共享CARGO_TARGET_DIR=/Volumes/My Passport/Local-Migrations/codex-t2/cargo-target-node；第二轮manifest体积8.5GiB为当时近似记录，不声称21:07当前精确体积。未新建target目录，无Node/RPC/feed/真实发送/构建部署；待主脑复审与另行节点门，不能直接作为生产放行。下一步由主脑决定候选是否合入正式int6及启动包。

以下为两轮验收与升级依据，保留历史：

首轮标准AGY前台40min实际CLI0。实际候选27352554b00991c482e88dbe3674072c64cc1171/父516，statusclean；原报告与manifest错误记为273525547481fa6770f3f2a89304918e952676f2，不采信。原check/test/clippy有实际exit0，但测试不能证明未覆盖行为。

二级关键源码抽查阻断：stop_and_drain直接join而timeout仅事后elapsed.min(timeout)，慢/阻塞writer使stop/Drop无界；“bounded_shutdown”测试只正常写5条，不能证明阻塞场景。path只starts_with且默认允许/tmp等，未拒..或父symlink逃逸；sanitize_order_id过滤字符仍反射纯alnum/URLkey片段。不交付，不合正式int6，不部署。

有效验收失败1次（worker.log、output/manifest/源码上述行），无短超时。派标准AGY同模型前台40min第二轮明确修正spec，复用ownWT/shared cargo-target-node；原output/raw不覆盖删除，第二轮output-correction-2。若再未产要求结果再升Luna-high，不越级。

第二轮实际CLI0，SHA2112522be11d56afe7fc7871006e23571e02d2df，直接父27352554b00991c482e88dbe3674072c64cc1171，工作区干净；10项实际check/target test/clippy均exit0。已修有界join、路径解析、字符串反射及SHA元数据。但二级源码抽查发现：通道Disconnected分支忽略writer.flush失败，可能complete=true；二次stop重新以has_residual=false终结摘要，可能抹去前次残留不完整。现有测试未覆盖失败writer与重复stop；阻塞测试未断言writer实际进入阻塞区。构成第二次有效未产符合要求结果，非短超时/权限拒绝。

已派三级t028_o_completeness_luna（gpt-6-luna high），仅同一自有WT修代码/针对性测试/提交，新output-luna保留旧证据；默认关闭、无Node/部署/正式int6合并。另要求明确is_complete截止消费时刻语义（reader可能晚到事件），64bit摘要不声称无碰撞，TOCTOU限度不得夸大。
