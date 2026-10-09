[DONE] T-032：int6.1离线候选完成，供主脑复审；未部署、未启动，随后待命。

冻结提交 da242df21c25fa71830171b806fa617927b38014，父40f788fab951d2df972fde2f200addde3bcb59b2（其父7212295799e82c098afa77e8daa623efa905bc27）。分支r20/rust-int61-t032-final-20261009，自有树wt-rust-int61-t032-final-20261009；二级git cat-file/rev-parse/status/show确认对象/父SHA/clean。首AGY完整40min partial无交付、第二AGY保留source BLOCKER且报告不符raw，依强制纪律两次未齐后交gpt-6-luna high，依据FIRST/SECOND_ATTEMPT_ACCEPTANCE保留。

四项修补及证据（最终原件T032/luna-final）：
- 去重：发送机会前durable ticket成功后立即保守更新Pipeline；启动严格扫描损坏/截断/CRC并拒绝空恢复，恢复票据走生产dedup predicate阻止重复候选。runner.rs:255–264、2078–2090；journal.rs:753–816；dedup recovery测试1pass。
- ACK：先持久化匹配ACK再清pending；写失败保留pending并halt。ACK/outcome slot此前是否已释放依状态而定，不声称ACK失败会重新占槽。journal故障测试6pass。
- 源边界：node head/hash、owner canonical epoch/head/hash、invalidation写方与intent/dispatch共用短锁；canonical_batch.rs:408–419在已验证结果入队前发布，owner消费旧结果不覆盖新源。node.rs:45–101一次性Intent→Dispatch token；submitter.rs:757–776、860–905：intent前源变化拒绝commit；durable intent后、grant前变化零mock发送、halt、保留未决intent/nonce不复用。source publisher/lock测试9pass，dispatch故障2pass。
- 旧后台：同一真实Pipeline非空冷组snapshot/result，经真实Gate reserve/commit_sent(fakehash)、production Sent generation、outcome/ACK解除阻塞后，旧result仍明确命中发送代际拒绝；新鲜结果正例准入。不是以Gate callbackfalse或仅Vec长度代替实际状态转移。

split普通bool默认关闭；显式Live仅live feature+BlockFinal允许，错误quote拒绝；默认无split路径不强制canonical hash，保留旧head/stale/invalidation闸门。default/live CLI各1pass。其余nonce/税费/ACK/halt/STOP闸门保持，主脑最终复审新源协议和代码diff，不等于实盘放行。

最终必要检查均在规定共享target-node：default/live cargo check、default/live clippy --lib -D warnings各exit0；组合exact1pass、source dispatch2pass。二级按03:21Z节流只做本次集中抽查：完整SHA/父/clean与关键源锁/入队前发布/dispatch diff片段，精确复跑 review_gate_sent_ack_invalidates_background_generation_and_fresh_result_admits，1passed/0failed/21filtered/actual_exit=0；原始命令env/cwd/输出见T032/PARENT_FINAL_SPOTCHECK.log。未扩大或重复全仓矩阵。

边界必须保留：dispatch grant是不可撤销逻辑线性化点，锁随后释放并立即调用Sender，不跨网络等待持锁；grant之后source仍可推进，不能保证实际字节写出时源仍新鲜。主脑需按此语义复审，不声称锁到了物理发包。Gate+Pipeline是本地生产函数组合，非UDS/full-runner、签名/transport/真实发送全路径；物理断电和真实网络结果仍未测。探索性冷组/UDS失败、baseline fmt差异、cwd错命令均保留raw，不计通过。

磁盘纪律偏差：三级早期若干命令误用既有通用 /Volumes/My Passport/Local-Migrations/codex-t2/cargo-target（实测38G，本轮新增量未知），已停止使用且未删除；最后全部验收和父复跑使用唯一 /Volumes/My Passport/Local-Migrations/codex-t2/cargo-target-node（三级实测24G，未达40G）。不将路径误用隐去，也不在未获授权时删除通用目录。

交付：T032/luna-final/{REPORT_CN.md,RESULT.json,FAULT_MATRIX_CN.md,DIFF_SUMMARY_CN.md,HANDOFF_CN.md,commands.json,raw/}。合入diff摘要供主脑复审：继承40的durable ACK/dedup，补strict journal recovery、canonical生产者源fence、intent/dispatch单次锁协议、后台Sent代际组合实测、live显式split条件；Cargo锁改动及mock TLS dev依赖列于diff摘要，不带P4被排除诊断提交。已追加P4 INBOX候选回执。

未访问节点/官方feed/真实发送端点，未触碰真实钱包私钥、资金、LIVE_STOP/RH_LIVE_ARMED、生产服务。主feed解封前第三轮NO-GO；00:16Z之后节点测量必须标延迟feed期间，本任务没有新的节点测量。按用户02:35Z节流，不再自提/派其他三级，TASKS/状态板更新后待命。
