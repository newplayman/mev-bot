[DONE] T-011 0a743b4fa408249318db0f7a686658772be7f79e

完成时间 UTC：2026-10-08T01:33:20.424441+00:00。已完成 int5c 合并、全套验证、预批节点闸门、Linux release+live 构建和 T010-staging B 包替换。未部署、未启动实盘；停止等待 INBOX。

## 1. 最终提交与合并验收

- own branch `r20/rust-p4-int5c`，最终提交 `0a743b4fa408249318db0f7a686658772be7f79e`；普通 push 成功，父级完成前再次 ls-remote 核对一致、worktree clean。
- merge parents：实测骨架 `9c6884f0f1c923ffa84c197da8913b9856125939` + int5 `b56d907503084faf38385ce893b8ceb151789ef3`；tree `4a69b4c91b8a4c295d6455c45897e67dd51ab36f`。没有改用332骨架或a752后续版。
- 保留9c canonical/newHeads proof、startup catch-up、broad-filter transport及shadow observer。相对int5b `204974c20bf1009dafe64e42277142f018c8ce74`共20路径，逐路径语义及SHA见 [最终9c保留审计](T011-logs/FINAL_9C_PRESERVATION_AUDIT_CN.md)。9条9c主体路径逐字未变；相对9c共19变化路径。
- canonical与legacy dispatch统一经 `handle_order_and_commit_sent`；只有真实 `OrderResult::Sent` 才向同一 Pipeline 补记精确ticket（dedup key/fingerprint/block）；拒单、错误不补记。真实 sealed batch fixture驱动同一Pipeline/Gate/OrderPath，两条Gate反转E2E包含outcome ACK屏障；父级独立复跑2/2通过。删除Sent补记的mutation实际失败101，恢复后2/2通过，见 [父级E2E](T011-logs/parent-same-pipeline-e2e.json)、[mutation日志](T011-logs/sent-mutation-test.log)。
- 新batch seam仅 `test-mock && debug_assertions`，旧feature-only mock注入是T009/int5已存在的范围；本次交付default/live均未编译test-mock。没有声称release+test-mock变体另有debug拒绝。
- clippy小修把canonical参数组聚合为WorkerConfig/FetchBlockContext，没有新增lint屏蔽。canonical/runner含rustfmt噪音，审阅使用 `git diff -w --ignore-blank-lines`；AdapterRefusal Box形态在int5b已有，相对204对应路径仅空白变化。spawn可见性收窄为pub(crate)，仓内调用及受影响crate均已验证。

两轮AGY各100秒timeout124后按协议转三级Luna。父级复核曾发现canonical dispatch漏ticket接线、旧注入测试不能替代same-Pipeline测试，两项均在冻结提交前修正并重验；失败日志保留，未计入最终通过数。见 [合并说明](T011-logs/MERGE_RESOLUTION_CN.md)、[静态验收及源映射](T011-logs/FINAL_COMMIT_STATIC_REVIEW_CN.md)。

## 2. 最终源码验证（实际命令输出）

| 项目 | 最终结果 |
|---|---|
| engine release/default all-targets | 138通过、0失败、1既有忽略 |
| replay release/default all-targets | 59通过、0失败 |
| engine debug/test-mock all-targets，冻结提交完整重跑 | 18 targets，160通过、0失败、9忽略；exit0 |
| canonical focused / block-final replay focused | 18/18、19/19 |
| mock lib / mock_live_e2e | 90/90、21/21（亦包含于最后全量） |
| engine default及test-mock、replay clippy | 全targets `-D warnings` exit0 |
| 其余crate矩阵 | 21项有效验收全通过；初次submit clippy101小修后重跑通过 |
| 本地default/live release+符号 | 构建exit0；35模式扫描各0违规；LIVE build-info bypasses=false |
| T018真实25参数CLI | default与live特性解析测试各1/1；非路径值一致；unknown flag反例拒绝 |

核心14条实际命令、退出码、日志哈希见 [commands-exits.json](T011-logs/commands-exits.json)；最后完整mock证据见 [final-full-mock-command.json](T011-logs/final-full-mock-command.json)，日志SHA256 `0196d80612141bd41f456d0c09321761c0c961bf5ce34f1843100de09f6dcf86`。父级核对最终HEAD/远端/clean、14条日志哈希、最终全量输出160/0/9、8源文件测试前后哈希，见 [最终源码核验](T011-logs/parent-final-source-validation.json)。其他crate命令索引见 [crate matrix](T011-logs/crate-matrix/commands-exits-final.json)，最终288路径映射见 [source-hashes-final.json](T011-logs/source-hashes-final.json)。

本地LIVE SHA256 `0a84cb0b6ade9f6325d2fa69a6e021cae6a9bdc8d597f4a6042a9c5656309634`；default扫描时SHA256 `e94795b7eb2a9d74650f7917f1cd8bdfcbe37bd95358299e6e7e68307fee9cb3`（该target后被live构建替换，不声称default文件仍保留）。本地证明见 [parent-local-live-proof.json](T011-logs/parent-local-live-proof.json)。

## 3. 预批节点闸门：通过，初次磁盘失败保留

原始目录 `~/hotpath/gate_0a743b4fa408249318db0f7a686658772be7f79e`，独立default target `/data/hotpath_target_gate_0a743b4fa408249318db0f7a686658772be7f79e`；nice19、锁定离线构建，避免他人并发target。

首次第26条run5新模式A因root盘ENOSPC失败，实查root48G/48G仅376K，/data余742G；P4_WINDOW absent，健康正常。未删除、清理或覆盖原产物。新结果目录 `/data/hotpath_gate_results_0a743b4fa408249318db0f7a686658772be7f79e_retry2`：复核并复用原5条成功构建/复制/符号记录，全部28条回放命令在新目录实际重跑。最终33条记录：31条exit0、2条预期oracle-only INCOMPLETE exit1，全部符合预期。

- 旧f2/f1六项cmp均SAME；旧run3/run5精确确定性通过。
- 新run3 A/B与新run5 A/B各六产物cmp0，共12项一致；performance在执行前排除，不删除输出。
- 新run3：2287块/6759日志/39867信号/0订单，明确 `DEGENERATE_NO_ORDER_PNL_INFERENCE`。
- 新run5：6851块/27037日志/921391信号/21订单，标记 `OBSERVED,NOT_A_FILL_RECORD`；不是21笔成交。
- run3/run5均tape miss=0、fallback=0；canonical completeness仍UNKNOWN，scope为corpus_subset_final。新f2/f1没有可信applied-job输入，保持INCOMPLETE、orders=null/financial UNKNOWN，不能记成完整新模式PASS或收益证据。
- 重跑51健康样本max0.373285s；原56样本max1.051443s，总107样本均低于2s护栏；监控P4 marker，未触碰P4 window。

原失败见 [磁盘诊断](T011-logs/node-storage-failure-diagnosis.log)、[run5失败](T011-logs/node-run5-a-failure.log)。最终33条命令及所有cmp/摘要/健康/来源见 [父级节点闸门核验](T011-logs/parent-node-gate-proof-0a743b4fa408249318db0f7a686658772be7f79e-hotpath_gate_results_0a743b4fa408249318db0f7a686658772be7f79e_retry2.json)，其SHA256 `c746b5d6388881fda319dc872220aa10acb86ca7bb4c8341b522c21d8e08608c`。

来源说明：retry wrapper本地文件启动后被增强，原launcher完成时取到增强版hash；父级已从原模板重建实际执行版，SHA256 `bd3dcab27fffe49b987bd5022ebcc766f7065d0a656d34fea964c27acc2463da`，保留增强版但不冒称其执行。见 [wrapper来源纠正](T011-logs/retry-wrapper-provenance-correction.json)。该纠正不改源、binary或回放结果；collector缺项由已有实际日志只读推导。

## 4. 节点Linux release+live：构建并独立复核通过

- 请求路径：`/home/ubuntu/hotpath/p4r2_0a743b4f/bin/rh-engine`。
- root盘满，因此新建 `~/hotpath/p4r2_0a743b4f` symlink指向新 `/data/p4r2_0a743b4f`；实际binary `/data/p4r2_0a743b4f/bin/rh-engine`。目录/文件均新建、不覆盖。
- 独立target `/data/hotpath_target_live_0a743b4fa408249318db0f7a686658772be7f79e`；私有cargo metadata与TMPDIR在/data，仅引用公共依赖缓存，无凭据链接；nice19、offline、locked、release、features=live。节点Rust实际1.93。
- binary SHA256：`955bef8dc15df44af8e68fadce09fee2210398dca1c90783518dc0ad75a5d028`。
- build-info：features=[live]、profile=release、opt_level=3、test_bypasses_compiled=false；ELF64 x86-64；35符号模式0违规、4新hook字节计数0。
- live与gate源码archive同一SHA256：`f7e71709045d072b089ad6c6a726381db01b78d23a6e1f06bf1332d6a66eee10`，逐文件与冻结提交映射通过。

父级再次SSH只读核对binary/hash/build-info/symbols/help/真实symlink目标，见 [Linux LIVE完整证明](T011-logs/parent-live-binary-proof-0a743b4fa408249318db0f7a686658772be7f79e-data-backing.json)。第一次核验helper漏import os，修正helper后实际exit0；原错误日志保留，不是binary失败。只执行离线回放、help/build-info等批准命令，没有正常启动engine或bridge。

T018参数来源仅为9c影子block-final真实进程，见 [actual argv](T011-logs/t018-9c-actual-argv.json)。完整25个flags在Linux LIVE真实run --help中全部可用；同集合及非路径值在live parser测试实际解析，见 [参数对应核验](T011-logs/parent-parser-argv-correspondence.json)。块末开关为 `--quote-mode block-final`，无单独seal flag；RPC timeout仍默认800ms。9c的影子诊断与5ms门豁免不能冒充int5c完整候选的实测成交或收益结果。

## 5. T010-staging B已改为int5c

[T010-staging README](T010-staging/README_CN.md)与 [candidate manifest](T010-staging/candidate-manifest.json)当前候选仅A-int5/B-int5c；B-int5b保留并标记VOID，旧脚本不覆盖。A元数据/脚本/diff逐字未改。B-int5c新脚本绑定0a提交、上述Linux路径与955bef8d哈希；pre/window均显式block-final；README版本链为9c→(+int5)→int5c，旧a752参数证据仅历史。

父级实际14/14检查通过：4 bash-n、6 dry-run、4常规执行guard exit78。dry-run只显示命令；未部署/未运行真实桥/引擎。见 [实际脚本验收](T011-logs/T011-staging-validation.json)、[父级最终包核验](T011-logs/parent-final-staging-validation.json)、[独立staging复审](T011-logs/FINAL_STAGING_REVIEW_CN.md)。包内31个payload的SHA256SUMS实际全通过，candidate manifest列30个非self/non-sums文件；总32文件。

- `SHA256SUMS` SHA256：`b38afa1f11d5c2a8d0170aa35e7dd348ecefd25a999c45b0f5ca5fd4c580ccc9`。
- `candidate-manifest.json` SHA256：`0d8a7d7df5313d8a6cef84fefd5e5cbf3883beb6bf46b27accfe749d4342c3b9`。
- C缓存1524 OK，固定SHA256 `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc`；旧1471的slots/时间戳未变，新53 OK；残余3失败+1native排除，strict validator实际exit0 VALID_PARTIAL。固定expiry `2026-10-08T18:10:28.472655Z`，约01:20Z快照余16.8h足6h，未续写时间戳；真实启动时仍需重验TTL。
- canary1 / gas2e14；window200 / gas2e15 / 6h；共享200含canary，窗口实际余199。K3五个既有限值保持，ETH2577.5、minProfit0.03与层级限额保持。

正式生产manifest未读取或核验，proposed_manifest_approved=false；草案不等于生产输入就绪。旧P4_USER_COMMANDS.sh仍指fd293730，需要后续在选定候选后生成正式命令/manifest。包中旧全局证据按当时快照保留；最后冻结提交完整mock与14核心命令的最新证明在T011-logs。原generator输出中“proposed_manifest_approved:true”是对实际false的断言布尔，不是批准；原stdout保留、[澄清文件](T011-logs/staging-update-execution-clarification.json)明确实际false。后续不因该日志授予生产权限。

## 6. 实际启动前保留项与收尾

节点root48G/48G磁盘已满。本任务通过新/data路径交付，不删除任何旧输出；实际P4启动前必须由后续授权流程处理并核验root/log/journal及/data可写空间。T010 README已写入该条件；此外仍需候选裁决/正式manifest/实时TTL与nonce/余额/STOP-watchdog-Governor/ACK-settle等既有启动前验收。本报告不是实盘放行，不设RH_LIVE_ARMED、不移除LIVE_STOP、不碰~/rh或rhlive，不更改nitro/生产服务。

任务表与自身状态板行已更新DONE；历史进行中记录保存在 [REPORT snapshot](T011-logs/REPORT-T011-INPROGRESS-SNAPSHOT.md)。本线停止等待INBOX，不新增节点负载。

## 节点磁盘协议同步（2026-10-08T01:38:19.066055+00:00）

已读取 PROTOCOL_CN.md 末节“节点磁盘”（一级01:37Z）。用户通知根盘已腾至62%；这是用户/一级提供的后续状态，本轮未SSH复测，不覆盖上文任务执行时的ENOSPC证据。今后节点源码包、闸门目录、构建产物及临时输出全部物理落在/data，禁止再往~/hotpath写大目录；新闸门路径采用/data/hotpath_gates/<sha>/，target采用独立/data/hotpath_target*。每次节点任务开始先执行df -h /；根盘使用率>85%立即停止节点任务并以[ESCALATE]报告一级，不自行清理。P4_WINDOW及健康护栏保持。此次仅同步记录，未修改已验收启动包或节点文件。
