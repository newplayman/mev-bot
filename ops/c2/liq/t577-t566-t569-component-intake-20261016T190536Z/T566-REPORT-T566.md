[BLOCKED] T566 T551正式批量输入尚缺source-bound gas/tax/intent证据

# T566 R7 六项契约收口回报

## 交付

- 新候选：[candidate-r7-six-blocker-t566-20261016T183151Z](candidate-r7-six-blocker-t566-20261016T183151Z)。唯一代码基线为T545；原T545候选的327个已登记文件经逐项SHA核对，327/327仍与原收据一致。
- 相对T545的窄diff：[DIFF-T566-vs-T545.patch](DIFF-T566-vs-T545.patch)。src内7个文件修改、3个文件新增，没有删除文件。
- 最终清单：[SOURCE-MANIFEST-T566-final.json](SOURCE-MANIFEST-T566-final.json)，SHA-256 `c8ba30c1ddbb0da222fe799215267aae5a46ec2075a4a6d88306c20246711a6c`。清单包括候选566个文件、全部已核外部输入、冻结pin、diff和最终测试原件。
- 调用关系：[CALL-GRAPH-T566-final.md](CALL-GRAPH-T566-final.md)，SHA-256 `8d75b92b1f5081b2c171ad504e0436077a2dbf7f6fb2624aaf4ab8c90378bbe3`。
- 未决项：[LIMITATIONS-T566.md](LIMITATIONS-T566.md)，SHA-256 `e3d84caeff8891196c2418d9d1684e4c3e8dafb90d8d12a89f34a9f2f4a499dc`。

## 已完成的代码与验证

- `arb_candidate.main()`现在进入新增的`r7_batch.main()`完整批量CLI。CLI以O_EXCL创建结果文件；readonly消费当前完整journal后结束，live跟随追加到固定截止；journal读取拒绝symlink、inode替换、截断和撕裂末行。
- R7共享runtime固定执行套利单次`1e14 wei`、UTC日`5e14 wei`、累计`2e15 wei`、余额floor`4e14 wei`、回滚日帽`3.9e14 wei`、probe`0`和最多20次`submit_started`；批次截止`2026-10-18T00:00:00Z`。FX/USD不进入R7 runtime预算路径。冻结native账本内部`DAY_CAP=1e15`原字节不变，R7外层按授权的`5e14`更严上限判定。
- T551记录先筛纯V3、批准池、空pool key和WETH闭环，再核原calldata SHA/长度/冻结decoder字段、调用同一冻结bridge做BOUND。T551 source_line 130的公开历史bytes重建为900字节、SHA-256 `98caa9b444571654e290272534ae6e60afa3f07831916a1378d813321c998f2b`；LAB freshness被拒。source_line 131 V2样本在读取calldata前被拒。没有新增ABI编码器。
- 最新完整离线回归：`99 passed in 2.53s`，exit `0`。原始stdout/stderr/exit/egress在[candidate test evidence](candidate-r7-six-blocker-t566-20261016T183151Z/test-artifacts/offline-run-20261016T185617.564622Z)。socket守卫只放行127.0.0.1和候选目录内UDS；该次记录144个回环操作、0次外连尝试。
- 回归覆盖固定wei帽/独立日帽与回滚帽、probe零额度、nonce 320→321两笔闭环、source native SHA不变、20次计数持久化、单调clock 300ms边界、T551 BOUND/V2拒绝，以及官方回调和`post=None`直达两个submit分支。签名stub只在内存运行；测试账、锁和127服务均在候选测试目录。
- 冻结pin保持不变：native `62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59`，early_smoke `9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd`，r2_sender `98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262`，create_entrypoint `ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b`，bridge `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9`，native_ledger_rebuild `8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8`，runtime `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`，sender_primitive `dda3ceb2a24bbe6e69841a20abe6655a038662c2846bca6f415b3ad7cf4a203e`，head_gate `5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac`。完整before/after SHA在source manifest。

## 仍阻断完整接通的输入

冻结T551生产writer没有产生当前batch CLI要求的source-bound prepared intent、gas和zero-tax文件引用。其`append_final_calldata()`按封闭schema只给`would_send`追加9个unsigned calldata字段；冻结source和schema里没有`sender_intent_reference`、`gas_evidence_reference`、`tax_evidence_reference`。代码已在缺项路径列出这三组字段并fail-closed。

本轮可用的两条T551原件明确为`LAB_REPLAY_ONLY`，`producer_boot_id=LAB-REPLAY`、`clock_basis=LAB_REPLAY/linux:CLOCK_MONOTONIC`。它们只能回归公开历史bytes和拒绝路径，不能作为实时批量候选。由于没有真实同机T551记录和相应source-bound gas/tax/intent材料，本轮未执行完整r7 readonly CLI到链上签前读取边界；没有调用官方RPC、feed或生产服务。出现真实输入缺口时，代码不会以mtime、wall time或hash猜填。

## 生产状态

`NOT_READY`。最终一级A审、完整真实source set、最终SMOKE native重基、生产readonly及FINAL-BINDINGS均未完成。本轮没有读取真实key，没有取生产钱包锁，没有写生产ledger，没有签名或发送；不构成任何生产放行。

## 证据版本说明

初版`SOURCE-MANIFEST-T566.json`及`CALL-GRAPH-T566.md`均保留。复核时发现初版调用图中的source_line 130 SHA显示被截短，已在`CALL-GRAPH-T566-final.md`给出完整SHA，并生成新的最终清单；初版清单SHA为`0e7315d294fc922b4c170003758464b8ac20375b8bbda0ae999383e62954cecb`，最终清单明确记录其被替代关系。
