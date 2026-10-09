[DONE] 收工交接：t2-node，2026-10-09；本线无在跑三级，停止派活并待命。

## 0. 最新裁决与接手约束
用户本会话及INBOX末节03:31Z决定安全收工：官方feed封禁约至10/15 14:33Z；nitro已于03:30Z停止，节点即将关机，/data会清空、根盘保留。这些是一级/用户通知，本线本次没有SSH复核或操作节点。此前“禁止重启以保住连接”的现场条件已变化，但本线依然没有重启/开机授权。不得依据旧报告的P4窗口、feed连接数、nonce、余额、进程快照放行。

本线使命：RH链4663 Rust热路径到实盘放行前的工程/集成/节点闸门/mock验收，真钱放行归用户/主脑。最新命令是收工：不再派三级，不杀在跑任务，不自提；本线native三级均completed，AGY前台任务均已结束，无需继续等待。此后待新用户指令。

Mac artifacts根：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts（不是Git仓库）。代码worktree父：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004。完整协议ops/t2/PROTOCOL_CN.md，角色ops/t2/node/ROLE_CN.md，状态TASKS.md。

## 1. 已完成结论与报告
1. 最新工程候选int6.1 `da242df21c25fa71830171b806fa617927b38014`，父`40f788fab951d2df972fde2f200addde3bcb59b2`、祖先int6 `7212295799e82c098afa77e8daa623efa905bc27`。独占树wt-rust-int61-t032-final-20261009/clean。REPORT-T032.md及T032/luna-final/{REPORT_CN,FAULT_MATRIX,DIFF_SUMMARY,HANDOFF}_CN.md，实际命令/raw齐；default/live check与clippy通过、父组合exact1pass/exit0。未push/未部署/未启动/未做int6.1 Linux节点门。
   四项补丁：发送前durable dedup票据+严格journal恢复；ACK durable-before-clear失败pending/halt；node head/hash+canonical epoch/head/hash在生产者验证完成、入队前发布，intent/dispatch单次token短锁校验；热Sent→真实Gate outcome/ACK后，旧后台result代际拒绝、新鲜结果准入。split默认OFF，显式Live只live feature+BlockFinal允许；无split旧路径不强制hash。
   关键边界：dispatch grant是逻辑授权线性化点，grant后锁释放、立即调用Sender，不长持锁跨网络；之后源可推进，不保证物理字节写出时仍新鲜。组合测试不覆盖UDS/full-runner/真实签名和网络，物理断电未测。主脑复审这套语义后才考虑后续节点门，绝非实盘GO。
2. int6 `72122957`集成/矩阵/节点离线门/第三轮启动草案完成，仅候选。REPORT-T031.md；T031/integration-audit/output和T031/node-luna/output、T031/startup-final/output。28条本地test/clippy exit0；节点build-info test_bypasses=false，f1/f2 legacy对照一致、blockfinal缺applied jobs预期exit1财务UNKNOWN；run3零订单DEGENERATE；run5 All21/Best1 3录制语义一致，不是真实成交。启动草案DRY0、非DRY硬拒，production_ready=false，不部署。
3. Q1/Q2由P4已交：REPORT-Q1-Q2-0015.md（ops/t2/p4）。精确int5c0a743b4f vs int6 721、不split、同run5冻结corpus，whole P50全批1.68627×、非空1.63161×，订单仅3块DEGENERATE。旧2.77577×是旧fullscan vs新HOT/split，不证明live无split；不是完整线上/收益测量。Q3静态报告REPORT-T031-Q3.md，旧缺口补证REPORT-T031-Q3-R.md、REPORT-T031-Q3-ACK.md（c45/d83测试only分支），最终修补见T032。
4. T026税缓存e已staging，1517条/444slot、剔7键（5token），SHA817363d0ef468637afdb851c3664a1be7f28b0bcc58aa0d813c660c139c0b538。expiry最早2026-10-09T16:49:59.903480Z，停机/10月15恢复时必过期，不能直接实盘使用。TTL/status逐条拒绝在516a697a并已合int6/int6.1。REPORT-T026.md、REPORT-T026-C.md及T026-logs/missing-e-agy40；5406/5b的额外税刷新/兼容实验未合正式候选。
5. T016 TLS、T028b零发送彩排与对照工具已交；用户T028实际30/30、nonce231→261、fee15064663584000（历史，不是当前账户状态）。REPORT-T016.md、REPORT-T028b.md、REPORT-T028.md；T028-logs/results-agy40保存run-20261008T142803Z.jsonl及同hash原件；results-boundary-agy40/RESULT_BRIEF_CN.md限定量化口径：30早段可对齐，Python为用户态frame解析戳，T017为区块代理；collector全周期磁盘/退出/丢帧故障，UNKNOWN_OBSERVER_COVERAGE/NOT_PASS，不能据此最终解释R2 463ms。EOA calldata不等于executor EVM开销。
6. T029正式int6-pre2bc、默认关广播834b、观测O/S752/4f9已合721；REPORT-T029.md、REPORT-T028-O.md/REPORT-T028-S.md。T030只读BlockRazor feed切换/回滚设计已交REPORT-T030.md，未订阅/连对方feed、未改nitro，rollback_ready=false；旧绕过建议不适用。T017直连监控已停止，不得重启。

## 2. 在途/未完成项，恢复时优先级（不是现在开工指令）
无本线运行三级；未决是工程复审和恢复环境，不是后台任务。
P0：用户/主脑决定是否及何时开机与恢复feed，重新确认封禁/订阅和可用数据源。不要主动启动nitro/生产服务或绕过feed限制。00:16Z之后测量属“延迟feed期间”，与此前隔离；收工后没有新节点时效性数据。
P1：主脑/P4复审T032精确da242df2的diff与dispatch-grant语义；批准后主脑统一push。继续需要独立审查/完整runner复验的边界在报告，不能混用旧int6节点BIN充当int6.1。
P2：获恢复授权后重建/data材料、重新构建int6.1 Linux live/节点闸门；税缓存重新刷新/逐条TTL-status检查，旧e仅留研究复现。节点构建nice19、/data、磁盘/健康/P4护栏；build-info无test bypass；不直接执行旧用户发送命令。
P3：只有用户再次授权实盘，主脑重核nonce/资金/ledger/ACK/STOP/P4/进程/feed并决定go。根盘rhlive历史生产包与持久账本不可被新staging覆盖。发送命令先做零发送同路径彩排；本线仍不动真钱。

## 3. 关键分支、冻结SHA与push状态
下表“origin缓存可见”仅本地既有remote tracking/历史push证据；本次没有fetch/查询远端，因此不保证当前远端新鲜状态。所有仅本地项由主脑统一push；本线本次一个push也没执行。40/da/721等正式冻结树不改。

| 分支 | SHA | push状态 |
|---|---|---|
| r20/rust-int6-q3-ack-20261009 | `d83d8b6451af206b76db93e4da5f0fa6f70e1a1a` | 仅本地，未确认push；本次未push |
| r20/rust-int6-q3-mock-20261009-0030z | `c45ebc8e985c2ffca69e416df77f97b3d012add6` | 仅本地，未确认push；本次未push |
| r20/rust-int6-tax-entry-20261008-180845z | `516a697aa59d8bf63178d06748d2fabefc1958db` | 仅本地，未确认push；本次未push |
| r20/rust-int61-t032-final-20261009 | `da242df21c25fa71830171b806fa617927b38014` | 仅本地，未确认push；本次未push |
| r20/rust-int61-t032-node-20261009 | `40f788fab951d2df972fde2f200addde3bcb59b2` | 仅本地，未确认push；本次未push |
| r20/rust-lprobe-ab-tls | `7e123500096feb42bcf0c676876a9fb10661f7f9` | 仅本地，未确认push；本次未push |
| r20/rust-p4-int4 | `0fc5d5d2e2a819f8b7b88efa66cfa79c4c5507fe` | 已有本地origin缓存可见；本次未push |
| r20/rust-p4-int5 | `b56d907503084faf38385ce893b8ceb151789ef3` | 已有本地origin缓存可见；本次未push |
| r20/rust-p4-int5-shadow-t018 | `dfbb7b5ed9ceffa5707a10bc894df05893e05de3` | 仅本地，未确认push；本次未push |
| r20/rust-p4-int5b | `204974c20bf1009dafe64e42277142f018c8ce74` | 已有本地origin缓存可见；本次未push |
| r20/rust-p4-int5c | `0a743b4fa408249318db0f7a686658772be7f79e` | 已有本地origin缓存可见；本次未push |
| r20/rust-p4-int6-pre | `2bcadb23293ddf5838fee8be54d656e2a3e5be71` | 仅本地，未确认push；本次未push |
| r20/rust-p4-int6-pre-agy1 | `0a743b4fa408249318db0f7a686658772be7f79e` | 已有本地origin缓存可见；本次未push |
| r20/rust-p4-int6-pre-agy2 | `061556f15e61dab507d2e8030bcef147bcc955c1` | 仅本地，未确认push；本次未push |
| r20/rust-p4-int6-t031-20261008-222514z | `7212295799e82c098afa77e8daa623efa905bc27` | 仅本地，未确认push；本次未push |
| r20/rust-p4-send-multi | `834b5105a45639a9259691e0a6c4735ef7f321c8` | 已有本地origin缓存可见；本次未push |
| r20/rust-sender-observation-runner-20261008-202637z | `752e6d348e5bd6b02720afc123c1381fe6ff34c7` | 仅本地，未确认push；本次未push |
| r20/rust-sender-observation-summary-20261008-212413z | `4f9fe87ed82f7e35fcdc041938d3631dab00efbe` | 仅本地，未确认push；本次未push |
| r20/rust-t028-compare | `7e123500096feb42bcf0c676876a9fb10661f7f9` | 仅本地，未确认push；本次未push |
| r20/rust-t028-compare-a2 | `7e123500096feb42bcf0c676876a9fb10661f7f9` | 仅本地，未确认push；本次未push |
| r20/rust-t028-compare-final | `442c038b6a255813ef561b951bc4f0bdd28a6ca9` | 仅本地，未确认push；本次未push |
| r20/rust-t028-obs-final | `618a4fbdb1e65cb0756098b5e576fd164dd5feeb` | 仅本地，未确认push；本次未push |
| r20/rust-t028-sender-obs | `0a743b4fa408249318db0f7a686658772be7f79e` | 已有本地origin缓存可见；本次未push |
| r20/rust-t028b-final | `d9ad85a4f6ea571de558c3ca448a3d5493faf190` | 仅本地，未确认push；本次未push |
| r20/rust-t028b-rehearse | `442c038b6a255813ef561b951bc4f0bdd28a6ca9` | 仅本地，未确认push；本次未push |
| r20/rust-t028b-rehearse-a2 | `442c038b6a255813ef561b951bc4f0bdd28a6ca9` | 仅本地，未确认push；本次未push |
| r20/tax-stale44-20261008t171526z | `79c99277a9add549dc85898b5f39f7bde5eb3e02` | 仅本地，未确认push；本次未push |
| r20/taxcache-refresh-d-luna-final | `6ff4f6fdcdb5d812999a20152ceb983f1ae5b947` | 仅本地，未确认push；本次未push |

完整本线worktree/分支/初始status/remote缓存证据：CLOSEOUT_20261009/worktree_snapshot.json；关键refs：key_refs.json。T031依赖P4冻结源码 r20/rust-p4-t023c-tail2 /39f4ec21bab404af5c1d7ce4f164229f2a235252，其push状态由P4交接确认；本线本次不改该分支。其他历史本线分支也在worktree快照，不把含旧int5c祖先的远端缓存误当某实验分支本身已push。

## 4. 收工本地提交（不push，WIP不替代候选）
本线6处未提交状态均已就地保存。原detached树新建本地归档分支；残留未完成合并原MERGE_HEAD834b、冲突索引已保存unfinished_merge_index.txt，直接保存当前冲突标记为明确WIP，不解析/验收它。禁止把该合并WIP拿去构建部署。

| 分支 | 本地收工SHA | 用途 |
|---|---|---|
| r20/rust-lprobe-endpoint-ab | `c24106f11b5b8324e9711a522b169fadd7ae6ce2` | 收工本地WIP，不当作验收候选 |
| r20/taxcache-refresh-d | `458d28021941128a0400b86b0fb7a77e7556da35` | 收工本地WIP，不当作验收候选 |
| r20/taxcache-refresh-d-a2 | `458d28021941128a0400b86b0fb7a77e7556da35` | 收工本地WIP，不当作验收候选 |
| r20/t2-node-closeout-t026-refresh-d-prefx-control-20261009 | `50245ac8dcf70130154589017e777a5241acc4d4` | 收工本地WIP，不当作验收候选 |
| r20/t2-node-closeout-t029-acceptance-agy40-20261009 | `5ef319e6fb2c0af74b24caf24beb7821e052ea44` | 收工本地WIP，不当作验收候选 |
| r20/rust-p4-int6-pre-agy2 | `061556f15e61dab507d2e8030bcef147bcc955c1` | 保留冲突标记的未验收合并WIP，禁止合入候选 |

local_wip_commits.json含实际commit输出及原HEAD。post_commit_status.json：原盘点本线worktree剩余dirty=0。当前正式da候选与历史冻结721不受这些WIP影响。交接文档另存本地r20/t2-node-shutdown-handoff-20261009（wt-node-shutdown-handoff-20261009），从da分出、只保存本线报告/任务表/交接证据，commit完成SHA另见CLOSEOUT_20261009/handoff_commit.json。该分支也不push。

## 5. 节点/data依赖与Mac副本（关机后均需重新核实/恢复）
/data将清空是用户通知；本线不再连接节点抢救/重建，也不删除任何现有数据。

| 节点路径 | 依赖/关机损失 | 已有Mac副本/限制 |
|---|---|---|
| /data/t031-gate-72122957-233200/source、bin、logs、results | int6源码、Linux engine/replay、离线门 | T031/integration/output/rust-p4-int6-t031-72122957.tar.gz；T031/node-luna/output/node_raw/bin/{rh-engine-live,rh-replay}及logs/results。四项Mac SHA已核，与节点历史SHA一致；不是int6.1 BIN |
| /data/taxcache_staging/20261008e/rh_tax_probe_cache.engine.20261008e.json | 可复现缓存e，恢复时已过期不可直接用 | T026-logs/missing-e-agy40/rh_tax_probe_cache.engine.20261008e.json，SHA已核一致；T026-logs保存d刷新/37补刷及剔7清单。所有a/b/c/d的Mac全量覆盖未新核，勿假定齐全 |
| /data/t031-dry-721-20261008_235700Z | 第三轮go/window-only/stop纯DRY草案 | T031/startup-final/output有脚本、pin、DRY日志及FINAL_PIN_STATUS；production_ready=false/approved=false，不可当生产包启动 |
| /data/t028-lprobe-compare-d9ad85a4f6ea-20261008T142435Z-77680/runs/run-20261008T142803Z.jsonl | T028用户对照30笔原件 | T028-logs/results-agy40/run-20261008T142803Z.jsonl、intent及Python/T017相关文件存在；窗口全周期collector覆盖NOT_PASS |
| /data/t028_candidate_442c038b6a25_20261008T115254Z及后续d9ad staging | 对照工具build/DRY/TLS/rehearsal环境 | T028-staging、T028b-staging与T028-logs/T028b-logs保存源码包/helper/config/门原件；本次未逐个核所有Linux工具BIN副本，有缺失则重建，不沿用失效节点命令 |
| /data/taxcache_staging其他阶段、/data/hotpath_gates/*、/data/census_work/*、/data/hotpath_target* | 历史税/cache输入、corpus/影子/构建路径 | 仅本线已下载的T004–T031报告/日志/输入在Mac外置盘；不能声明census/nitro及其他线/data全量备份，本线无其所有权。已授权清理的各次target/cargo-home本就不保留，bin另有保存 |
| /data/t025*、其他P4/feed线录制corpus | P4历史性能/诊断输入，属其他线 | P4 REPORT-Q1-Q2-0015.md及其agy-1412目录负责，需P4交接确认；本线不复制/操作其工作树 |

Mac备份核实：CLOSEOUT_20261009/mac_backup_proof.json。
- int6 Linux engine SHA9f01745bae85dd6deeea3ae1d10403fad539bbd78ca74cbc15779d4926df5c65。
- int6 replay SHA dfaae36c4a77c368e2eb9543af20011926deefdfd2da4d0542933e7559859d95。
- 源码包 SHA ff40c0a9099a86c16b938297497c2a9b4430a7df2c1f443ef2ac1d01c325ab88。
- e缓存 SHA817363d0ef468637afdb851c3664a1be7f28b0bcc58aa0d813c660c139c0b538。

根盘保留并不保证服务/账本可直接续跑；~/rhlive由主脑管理，send_endpoints.env只保留节点路径引用 /home/ubuntu/rhlive/secrets/send_endpoints.env，不在Mac交接/Git复制密钥值。~/rh与nitro目录不归本线操作。

## 6. 资源、安全及停机状态
唯一许可Mac编译目录 /Volumes/My Passport/Local-Migrations/codex-t2/cargo-target-node；T032末三级24G，早期误用既有通用cargo-target实测38G，本次新增量未知，已停用但没删除。恢复后按协议不得沿用通用目录，>40G停止扩展告警。TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp。节点root>85%停、协议磁盘告警阈值与/data护栏均保留。

收工只做本地Git提交与交接，不push、不派新三级、不停止其他进程、不SSH、不启动任何服务或发送工具、不改生产/资金/STOP/ARMED。已更新TASKS/状态板。本线现在待命；旧ROLE自提和历史并行开工要求不覆盖用户本次收工指令。
