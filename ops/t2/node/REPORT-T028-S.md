[DONE] T028-S诊断摘要候选4f9fe87e已验收：未知计数/残留/quiesced可见，默认关闭，不部署

实际冻结SHA4f9fe87ed82f7e35fcdc041938d3631dab00efbe，直接父752e6d348e5bd6b02720afc123c1381fe6ff34c7。独占branch r20/rust-sender-observation-summary-20261008-212413z，二级git log/status实际核对：父SHA匹配、工作区干净。原752、正式int6-pre/TTL分支未改，不合正式启动包。

实际runner调用ObservationSummary::format_runner_summary，保留原SENDER_OBSERVATION_RUNNER_SUMMARY前缀及9个旧字段，追加producer_quiesced/residual_events_observed/residual_count_unknown/worker_counters_unknown/scope=consumer_window。超时零计数可伴unknown=true，不再隐藏计数未知。只格式化数值/布尔/固定scope，没有任意URL/key/path/rawtx/body输入；默认None路径不调用formatter。consumer、停止timeout、发送、风险、ledger、nonce、TTL、broadcast逻辑未改。完整性仍仅消费窗口，不推断全会话finality。

三级标准AGY前台40min：初次429原worker.log保留，用户21:16Z裁决后按PROTOCOL退避满5min于21:22:33Z后重试，worker-retry2116.log实际CLI0。mirasim技能旧阻塞解释已由用户裁决覆盖，不再适用本线。重试交付符合要求，普通真实失败计数0，未升级执行器。

实际测试：default与test-mock新增diagnostic_formatter_tests各5passed/0failed/exit0；default/live/test-mock locked check各exit0，限定clippy各exit0，改动consumer与测试文件rustfmt exit0。不是10条独立新案例，而是5个案例两profile运行；原13consumer测试未重复跑。二级抽查diff确认只有lib export、runner日志调用、格式化函数与5案例；抽跑完整限定名 diagnostic_formatter_tests::test_formatter_timeout_unknown_counters_incomplete，1passed/0failed/9filtered、测试0.00s、exit0（exec chunk f7b8f2），确实命中1条，不把filtered算通过。

产物ops/t2/node/T028-summary-log/output/{REPORT_CN.md,manifest.json,review.diff,commands.log,rawlogs/}。本轮主会话路径可直接读取，无需transfer复制；备用包保留不删除。Shared CARGO_TARGET_DIR=/Volumes/My Passport/Local-Migrations/codex-t2/cargo-target-node，21:31:37Z实际10521052KiB=10.033657GiB<40GiB，差31421988KiB；TMPDIR8994820KiB。未新建target，无Node/RPC/feed/真实发送/生产部署。源码候选待主脑复审，Linux门与集成语义测试未执行，不能直接实盘放行。

历史与21:16裁决依据如下：

用户21:10Z要求按ROLE自提下一任务。既有T028-O已验收，当前自提仅补runner诊断摘要字段：producer_quiesced、residual_events_observed、residual_count_unknown、worker_counters_unknown及consumer窗口scope，避免timeout零值误读；基于冻结752e6d34另建自有候选，默认关闭，不涉及生产。

实际前台命令使用绝对标准入口/Users/bendu/.local/bin/agy-cpa、gemini-3.8-flash-medium、--print-timeout 2400s。exec session75324实际退出3，worker.log原始错误429 RESOURCE_EXHAUSTED/Individual quota reached/model_cooldown；无output、新分支或代码产物。不是300s短超时判失败，也不是普通实现失败。upstream称Resets in 2h20m50s，wrapper称reset_seconds185/reset_time3m4s，两层时间不一致，不据此猜恢复时刻。

阻塞依据：/Users/bendu/.mirasim/skills/gemini-worker-delegation/SKILL.md明确“权限拒绝、用户停止或预算耗尽不是普通失败，不换执行者绕过，也不循环重试。”19:55Z用户裁决只把AGY403/not authenticated归基础设施故障并授权重派，本次429明确额度耗尽，不扩展为同一例外。有效普通失败计数0，未满足两次普通未产出升级条件；未重试/未改模型或账号/未部署。待一级明确执行器裁决或外部额度状态变化，独立既有验收不受影响。

已交付可续作SPEC_CN.md与实际worker.log，均在ops/t2/node/T028-summary-log/。TASKS与状态板已更新。代码与测试没有由二级接手，无Node/RPC/feed访问。T028-O候选保持752e6d348e5bd6b02720afc123c1381fe6ff34c7，主脑复审待办继续有效。

21:16Z用户新裁决覆盖以上技能适用解释：mirasim gemini-worker不适用t2，以PROTOCOL为准；AGY429归瞬时限速，主脑21:15实测AGY_OK。按要求退避5min后标准agy-cpa重试，再失败记一次真实失败。二级读时21:17:33Z UTC，保守重试不早于21:22:33Z；保持gemini-3.8-flash-medium前台40min，无换账号/模型/服务端绕过。首轮错误原件保留，旧阻塞解释为历史不再适用。

实际21:22:33Z退避结束后重派同级标准AGY，前台session74462、worker-retry2116.log，模型gemini-3.8-flash-medium与2400s保持。尚无结果，不把启动视为验收。PROTOCOL末节agy403/429处理已读；若重试仍失败记真实失败一次。
