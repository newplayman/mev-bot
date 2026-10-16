[DONE] T477 独立终稿：REJECT

# T477 冻结版非作者独审

审查记录时间：2026-10-16T12:40:04Z。身份：reviewer/session `01a14428-863f-78d0-ae17-d25a66eea116`，`gpt-6-luna` / `xhigh`；作者 UUID `01a13b70-334d-7e31-b459-41195823c178`。C2 dispatch 未给本审者 PID，故 UNKNOWN，不作进程枚举。

## 结论

**独立结论：REJECT。** 审查先在候选路径固定了与指定 c56/410 manifest 完全一致的原始字节副本，410/410 SHA、大小及 closure 均匹配。随后在最终 binding 校验时发现候选路径本身仍保留 c56/410 manifest，但追加入口和 `native_wei.py` 至少两项成员字节已不同于 manifest。独审只对 OUT 中保留的原始 pinned snapshot 作代码结论，不追随移动源。该快照上的新追加入口还有一项硬缺陷：可接受锁前 60 秒产生、仍处于 120 秒年龄窗内的对账，测试副本中实际追加成功。

这不是生产放行。生产路径、生产锁和生产账本没有访问。

## 固定字节、授权和材料

- 审查字节副本：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t477-20261016T121452Z/t477-candidate-copy-0tjxf6ub`，manifest `c56f8bc871dd47eac7c77b858e55ed0d693e362d23a4f3c918b0cbb48e5e49a0` / 410项，closure `b85885812df763e805f1ab66104070254700b5371e51de7a2a1c50e4011eda45`；410/410 成员匹配。基线 `af881af30606fd96d751eb4e76fb84b09b8bca8375419eeece650d90a9db0315` / 93项。相对基线新增 317、修改 9、删除 0、未变 84。完整路径/SHA与修改文件 unified diff 见 `SOURCE-DIFF.json` 和 `MANIFEST-CHECK.json`。
- 候选当前路径在 `2026-10-16T12:40:04Z` 的复核发现 manifest 仍为 c56/410，但 `append_t472_final_sign_boundary_once.py` 实际 SHA `2b3a6506…`（manifest 为 `3c64655d…`），`native_wei.py` 实际 SHA `53b7287e…`（manifest 为 `6e4917ac…`）。见 `LIVE-PATH-DRIFT.json`。**因此当前候选路径不是被审的冻结终版。** 不读取漂移后的文件内容，也不猜其新语义。
- 授权 SHA `20c59b83a4e192b7bb489921032540af322c3fb44bc5d2ec9464f597cad94ae4`。材料 JSON 唯一差异为 `contract_address` 大小写，从 `0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe` 改为 `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`；其他键和值不变，两份文件各544字节。gas/asset/deployment/cross 四份指定源材料 SHA 与审查时读取的 stage 输入值相同。
- `r2_sender.py`、`create_entrypoint.py`、`native_ledger_rebuild.py`、冻结合约、runtime、initcode 的 snapshot SHA 相对基线不变；六项 wei 帽/底线值不变。
- T475 的原 `review.json` SHA `2d872af7691aab4059f5a7a1736af5279c68e3b8b9ef709e3a4936957fc6de7c` 与原件保留；本报告不改写它，也不把旧测试作为本轮结果。上一版 411 项实际清单未留存，411→410 行级增量记 UNKNOWN。

## 新入口与终态

**NEW_ENTRYPOINT_VERDICT=REJECT；TERMINAL_EVIDENCE_VERDICT=REJECT。** 在 pinned snapshot 中，`append_t472_final_sign_boundary_once.py:16-18` 先读输入 evidence 再取得锁；`native_wei.py:93-97` 只校验 captured 时间距当前0–120秒，没有把采样时刻与锁取得时刻关联。入口没有持锁后重新查询 chain/latest/pending/balance，而依赖调用者提供的旧 reconciliation。

审者以 test-only 锁和合成账本构造了 60 秒锁前快照：入口返回 `APPENDED_ONCE`；旧 8 行字节前缀保留；seq8 `not_submitted`，实费0，释放 `9454536000000` wei，next_nonce仍319，累计 `70145101650000` wei。该反例命中本轮要求的锁后同轮核对，见 `PRELOCK-SNAPSHOT-COUNTEREXAMPLE.json`。

账本会计逻辑其余部分通过：仅释放 RID `rh-smoke-26553611c0af462da7698afc7af0ae60`，reserve `9454536000000`，保留历史hash链及旧seq5 evidence重读；单次成功后重入被原8行SHA拒绝；nonce/余额/篡改/重复与live-out两文件出现时均拒绝。正常 umask下新证据目录0500、文件0400。`final-sign-gate.json` 缺席是授权要求，不作为finding。T1J已判 generic settle/held 旧基线限制不阻本scope，本审不扩大修复范围。

## Gas与18键

费用闸逻辑在 pinned snapshot 中通过静态检查及定向测试：实签 gas × 实签 maxFee，latest baseFee ≤ 实签 maxFee，reserve/单笔/日/累计/rollback帽、nonce与余额漂移及native floor继续生效；signer_factory严格在final gate后，key_read按真实状态记录。RPC42录制回放仅本地数据、socket受拦截；42帧到合成 signer，baseFee 20,150,000 wei、实签maxFee 60,096,000 wei、费用 9,374,976,000,000 wei，未submit且没有签名原文落盘。

18键按 pinned snapshot `early_smoke.main` lines 687–688 的AST literal + update原算法计算，逐键见 `EXPECTED-BINDINGS-PRELIMINARY.json`。结果是 PRELIMINARY、非资格：gas-plan仍pin早期 `early_smoke.py` SHA `19a1deff…`，新的source是 `9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd`；没有新gas-bound review，不复用旧review。`gas_review=NOT_FINAL`。

## 测试与安全

本轮重新跑的定向测试：T472 8、T464 RPC42 1、T273 6、T436 4、T238 8均通过；early_smoke受限测试里整模块有一个顺序失败，单测重跑通过。广泛 discovery 跑了135项，16 fail/35 error；它需要 manifest外的 historical bootstrap/root-preflight/T178 输入，且旧gas review绑定也已过时，因此不作PASS声称。逐次原始 stdout/stderr、exit与哈希已保存在 `TEST-RESULTS.json` 所列文件。

0 RPC、0 SSH/HTTP外连、0生产锁、0生产账本读写、0真实key、0真实签名、0 submit。T464仅合成signer在内存签名并立即止于提交前，trace仅保留摘要。全部测试副本和输出留在 OUT；无自动清理。

重审条件：作者提供新的唯一冻结候选及匹配manifest；修正锁后采样时间绑定并用旧快照反例回归；更新gas plan/review source binding；C2补真实git provenance与派单PID；之后仍需T1J专项终态审、生产readonly/stat和一级最终审。bootstrap于2026-10-17T00:00Z到期，授权窗口至2026-10-21T19:38:20Z。
