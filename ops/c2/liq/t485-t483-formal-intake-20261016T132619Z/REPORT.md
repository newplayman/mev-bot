# T483 独立终审报告

**裁决：REJECT。** 独立审查范围是冻结的 410 项候选、T483 授权增量、STOP/终态证据入口、静态 gas 代码和离线回归。下游一级审、生产只读/追加和最终 smoke 是 conditions；本次没有执行生产动作。

## 身份与冻结来源

- reviewer：`01a14428-863f-78d0-ae17-d25a66eea116`；模型 `gpt-6-luna`，effort `xhigh`。dispatch 中实际 PID 为 `21491`；dispatch SHA-256 `63344e20cf1e4f052935018d58a9aded9370591b362b0471e3f0af96c3e28f72`。作者 UUID：`01a13b70-334d-7e31-b459-41195823c178`。
- 候选审查副本：`t483-final-snapshot/`；410 项 manifest `732d68fe7fea04688b9c8b451441d36282900db527b8901f6cf6c1bc8f417cc5`，closure `7797eee555019c28ad581865b13c028ca0425f8800a26eab7820106b8b579e71`。初始复制 410/410 匹配；测试后快照复核无漂移，见 `FINAL-SNAPSHOT-RECHECK.json`。
- 相对 T482 声明的 `1ffa9028…` 清单为 6 项 manifest delta；T482 实际留存副本与其自述 manifest 在 append/native/test 三项上不一致，实际副本到本候选的内容变化为 3 项。与 T477 c56 的完整补丁保留于两个 `DIFF-*.patch`。准确计数见 `MANIFEST-CHECK-FINAL.json` 和 `MANIFEST-CHECK-ERRATA.json`。
- 授权文件实测 SHA-256：`20c59b83a4e192b7bb489921032540af322c3fb44bc5d2ec9464f597cad94ae4`；与指定 `20c59b83…` 一致。授权窗口终止 `2026-10-21T19:38:20Z`；bootstrap 硬到期 `2026-10-17T00:00:00Z`。

## 三项分项结论

- **NEW_ENTRYPOINT_VERDICT：REJECT。** `append_t472_final_sign_boundary_once.py:56-62` 先创建 `evidence_dir`，再检查 STOP/UNKNOWN，并且先写 `stop-union-observation.json` 才分支拒绝。实际本地 OS flock 探针证明 STOP 在锁内 lstat，但证据目录/文件已经写出；没有 RPC、账本未变。STOP/UNKNOWN 失败后路径保留，后续会被 `evidence_dir.exists()` 阻止重试。
- **TERMINAL_EVIDENCE_VERDICT：REJECT。** 固定 RID `rh-smoke-26553611c0af462da7698afc7af0ae60`、reserve `9454536000000` wei、8 行历史、seq 8、实费 0、next nonce 319、累计 envelope `70145101650000` wei 的保留副本回归通过；但新入口在 STOP 判定前落证据，且 `append_once` 的非 test-only API 接受 `rpc_call` 与 `stop_paths` 注入。测试证明本地非 test-only 调用可以在真本地 flock 和内存假 RPC 下向副本追加一次。不能把此行为当作生产凭据。
- **GAS_CODE_VERDICT：ACCEPT（仅静态代码/离线回归）。** 六项静态检查与 T238 8 项、目标套件 26 项通过；+0.6%/1%、超过实际签名 maxFee、费用帽反例覆盖在原件索引中。新 `GAS-BOUND-REVIEW.json` 与 `gas-plan.json` 因真实 ART commit/executor 元数据尚未提交仍为 `PENDING_ART_COMMIT`、不可消费；不继承旧 gas 资格。C2 finalize-only 字段和之后仍需独立检查的范围在 `FINALIZE-GAS-C2.json`。

## 阻断发现

1. `append_t472_final_sign_boundary_once.py:56-64`：evidence mkdir 与 STOP observation write 均先于 STOP/UNKNOWN 拒绝。STOP 和 UNKNOWN 负例只触及本地副本，没有 RPC/账本追加，但违反“STOP 先于任何 evidence/RPC/账本写”。
2. `append_t472_final_sign_boundary_once.py:33-45,77-94`：非 test-only 路径绑定仅检查路径值，未固定 `_rpc` 或真实 STOP sentinel 输入。生产模式可从 Python callable 参数传入假 RPC/STOP 路径。空 STOP 列表的探针最后被 `native_wei.py:82-87` 拒绝，但已在拒绝前产生四次 fake callback 与完整证据写入；另一个本地非 test-only 假 RPC 探针成功对合成账本副本追加 seq 8。
3. 新旧 STOP sentinel 字面路径为 `PROBE_STOP`、`PROBE_LITE_STOP`、`RH_V2_LIVE_STOP`（`native_wei.py:414-423`），`lstat` 对 symlink 计作 present、I/O 错误进入 UNKNOWN，静态逻辑正确；问题在于可被调用者覆盖及判定/写入顺序。

历史 signer/key 事实保持如实：`signer_constructed=true`、`key_read_state=true`、`signing_invoked=false`、`signed_transaction_returned=false`。证据不能把曾读取 key 的旧现场改写成未读取。T1J 10:20 对 generic settle/held 的旧基线限制已裁为本增量非阻断，本报告不扩大该修复范围。

## 测试与安全边界

- 目标回归 26/26，exit 0；T238 gas 8/8，exit 0；STOP/UNKNOWN 行为探针 3/3，exit 0；真实本地 flock 的 STOP 顺序探针 exit 0。真实 42-frame replay 到合成 signer 边界，无签名正文落盘。完整测试名、stdout/stderr、exit、socket guard 计数见 `TEST-COMPLETE-INDEX.json`、`TEST-T238-GAS-INDEX.json`、`STOP-PROBE-V3-INDEX.json` 和 `STOP-REAL-LOCAL-FLOCK-V2-INDEX.json`。
- 非 test-only fake RPC 行为探针的 unittest exit 1；失败发生在 append 返回后、补充 `_load()` 断言时路径映射上下文已结束。副本已成功追加；因此该结果列为行为观察，不计测试通过，见 `NONTEST-RPC-PROBE-OBSERVED-RESULT.json` 与 `RUN-HISTORY.json`。
- 410 项源码安全扫描未发现删除/autoclean API；所有探针和测试都在外置盘保留式副本；socket/HTTP 连接被进程内拦截，计数 0。没有访问真实 key、生产锁、生产账本、RPC、签名/发送或生产启停。

## 18 键绑定与后续条件

`EXPECTED-BINDINGS.json` 按候选 `early_smoke.py` 的实际 `SmokeBundle.verify()`/main.binding 更新算法生成 18 键，manifest entries=410，trusted root `REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md` SHA `908a87c7…`。由于 gas plan 的 ART commit/review provenance 尚不存在，当前 18 键状态是 `PRELIMINARY_PENDING_C2_ART_FINALIZATION`，不能称最终绑定。C2 补真实 ART 元数据、冻结 gas 规则与 plan 后需重算全部 18 键并交独立元数据核验及 T1J 专项审；本报告不准许生产追加或 smoke。

旧轮 T475/T477/T482 的 review 文件均保留原样；本终稿不回写旧 verdict。结构化裁决见 `review.json`；全部交付文件 SHA-256 清单见 `EVIDENCE-SHA256.txt`。
