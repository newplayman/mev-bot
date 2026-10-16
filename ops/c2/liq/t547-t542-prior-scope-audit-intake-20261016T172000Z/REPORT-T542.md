# T542 T538 Nonce 门窄修非作者独立审计报告

- **审计结论**: `ACCEPT`
- **任务编号**: T542 (业务目标: T538 用户 nonce equality 窄修非作者独立审计)
- **调度进程 PID**: `42091`
- **派单 SHA256**: `f938667d5997abf50807605f9a048ed0c2c91a3e2d75ee3c3e834fb3352ac635`
- **规范路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/specs/T542-T538-NONCE-DELTA-INDEPENDENT-20261016T170417Z.md`
- **规范 SHA256**: `2a9c58cda394b77deaf6886c65e7a0907d41ba5a01830222e5fc3d87f4036b3d`
- **作者身份**: Luna, UUID `01a14430-dcf5-75a1-83bc-ce2dc26a0623` (唯一代码作者)
- **审者身份**: agy2 (gemini-3.8-flash / high), 会话 `602f29bf-98b8-4a3c-8da8-f7554b584d0b`, 独立非作者

---

## 1. 交付物与清单基线核对

- **作者 OUT 目录**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t447-minimal-sender-r3-rebase-bridge-20261016T101012Z/evidence-t538-20261016T165304Z`
- **作者候选目录**: `candidate-r4-native-authority-t538-20261016T165304Z`
- **源清单 (SOURCE-MANIFEST-T538.json)**:
  - SHA256: `3bc01b6318cc2b11dac41726221645b146bae8df257eab99174372e4e6856d09`
  - 文件数: 50 项，经逐字节 SHA256 比对完全一致，0 处不一致。
- **产出清单 (OUT-MANIFEST-T538.json)**:
  - SHA256: `813878c5dcf99dc511a1572a9c86dbe386b638a7bb8547d3a791d692703e8dab`
  - 文件数: 119 项，经逐项检查完全一致。
- **全量差分补丁 (DIFF-T518-to-T538.patch)**:
  - SHA256: `c8a88a21e0c495150853f80e6e005af43aee561bf91658097ab9b029b33f702a`
  - 范围专核: 严格仅修改 `src/arb_runtime_adapter.py` 以及 3 个测试文件 (`test_t500_native_rebase.py`, `test_t518_native_loader_authority.py`, 新增 `test_t538_nonce_authority.py`)。未改动任何其他源码或基础设施。

---

## 2. 差异专核 (T538 Delta)

1. **移除强制当日 proof**:
   - `require_current_native_daily_proof` 定义及其所有生产调用点已完全移除。
   - 历史 proof `last_proof_day=2026-10-15` / `proof_covered_through_nonce=318` 不再阻拦与链上一致的 nonce 320（用户已明确批准）。
2. **签前 strict nonce equality 门**:
   - 新增 `require_native_accounting_ready(state)`: fail-closed 检查 `next_nonce` 必须为非负整数且 `pending/unknown/stopped` 均为假。
   - 新增 `require_native_nonce_match(native_state, ledger_state, latest_nonce, pending_nonce)`:
     * 强绑定 `latest_nonce == pending_nonce == native_state.next_nonce == ledger_state['next_nonce']`；
     * 检查 `latest_nonce` 绝不能在 `native_state.used_nonces` 或 `ledger_state['used_nonces']` 中出现；
     * 强类型校验：布尔值、负数、None、非整型观测值均直接拒绝 (`CHAIN_NONCE_OBSERVATION_INVALID` / `ARB_LEDGER_NONCE_STATE_INVALID`)。
3. **冻结原语与安全上限保持不变**:
   - `NativeWeiLedger.evaluate` 字节未改动。
   - 冻结 pin SHA 完全相同:
     * `native_wei.py`: `62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59`
     * `frozen_bridge.py`: `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9`
     * `r2_sender.py`: `98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262`
     * `early_smoke.py`: `9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd`
   - 禁止平行重算 native 账本；未放松 caps/floor/累计/日费/UNKNOWN/STOP/熔断/锁/费用/calldata N+1保护/路由。

---

## 3. 调用时序专项审计 (Call-site Order Audit)

- **`send_once` 阶段**:
  1. **锁前阶段**: 调用 `require_native_accounting_ready(prelock_native_state)`。无链上 nonce 观测，不新增任何热路径 RPC 调用。
  2. **获取锁**: 获取共享钱包锁 `with WalletLock(...)`。
  3. **锁内重载**: 调用 `self._ledger_state()` 重新加载 native 与 extension 最新状态。
  4. **锁内前置校验**: 调用 `require_native_accounting_ready(native)`，确保账本无 pending/unknown/stopped。
  5. **签前快照**: 调用 `read_snapshot(self.rpc, self.config, intent, state, native, ...)`。该快照在 `self.ledger.append(reservation, ...)` (reserve) 和 `signer.sign_transaction` (sign) **之前**执行，确保链上 latest 与 pending 与本地账本 nonce 完全一致。
- **`readonly_preflight` 阶段**:
  - 同样通过 `require_native_accounting_ready` 与 `read_snapshot(..., native)` 进行同一 snapshot 门检查，逻辑完全对齐。
- **独立路径审计**:
  - `src/create_entrypoint.py` 为独立的 bootstrap 入口，未被 R4 运行时引用或调用，保持原样未改。
  - `send_once` 中的 `submit_post(post=None)` 回退到 `official_submit_post`，调用 `R2Submitter`，在测试中仅使用回环或测试回调，0 真实外网连接。

---

## 4. 独立测试与反例验证 (75 Tests Passed)

在新唯一 ROOT (`evidence-t542-20261016T170417Z`) 中通过 `O_EXCL` 复制完整 candidate 原字节，并在隔离环境 (`nice -n 10 python3 -I run_t542_tests.py`) 独立执行 65 个候选测试 + 10 个新增专项反例测试：
- **测试结果**: 75/75 OK (exit code 0)。
- **测试网络隔离**: 外部访问尝试 0 (无任何外网连接)，仅 2 次本地回环连接 (`127.0.0.1`)。
- **内存占用**: 峰值 RSS `63,782,912` 字节 (~60.8 MiB)，远低于 4 GiB 上限。
- **测试输出 SHA256**:
  - `stdout.raw`: `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` (0 bytes)
  - `stderr.raw`: `081c4ee33d99a21c310bf55cca0d660ea5547bcfa093feb4ddef1e2433b9bd54` (13300 bytes)
  - `exit.json`: `5fa7ffaa6a65209f9bd63d0fefed2cdbb443248b726f67151e090599022a14ad`
  - `egress.json`: `1be8263bb44df2ee5b2690938199119542c2f5e4a492fb74ac7a91e64cadfde6`

### 10 个反例专项覆盖情况：
1. `test_01_real_11_rows_ledger_and_six_permanent_artifacts`: 真实 11 行 ledger fixture (`b1a09072...`) + 6 条永久 artifact 进程内映射，验证累计 `70810646466000 wei`、日费/回滚 `665544816000 wei`、连续回滚 1 严格保留。
2. `test_02_chain_320_320_load320_nonce_gate_pass`: 链上 320/320 与本地 320 匹配，nonce 门正常 PASS。
3. `test_03_nonce_321_321_rejected`: 链上 321/321 与本地 320 不一致时拒绝 (`NATIVE_LEDGER_NONCE_MISMATCH`)。
4. `test_04_latest_pending_mismatch_rejected`: 链上 `latest != pending` 时拒绝 (`CHAIN_NONCE_LATEST_PENDING_MISMATCH`)。
5. `test_05_bool_negative_none_type_unknown_rejected`: 布尔值、负数、None、非整型观测值与 native 状态均拒绝 (`CHAIN_NONCE_OBSERVATION_INVALID` / `NATIVE_LEDGER_NONCE_STATE_INVALID`)。
6. `test_06_extension_nonce_or_usednonce_tampering_rejected`: extension 偷改 nonce 或 used_nonces 拒绝 (`NONCE_CHAIN_LEDGER_OR_ATTEMPT_MISMATCH` / `ARB_LEDGER_NONCE_STATE_INVALID`)。
7. `test_07_pending_unknown_stop_or_concurrent_mutation_rejected`: native/extension 处于 pending/unknown/stopped 拒绝 (`NATIVE_LEDGER_PENDING_UNKNOWN_OR_STOPPED` / `HISTORIC_PENDING_UNKNOWN_OR_STOPPED`)。
8. `test_08_real_snapshot_callchain_exact_identity`: 真实 snapshot RPC 调用链一致性检验。
9. `test_09_prohibit_empty_ledger_or_fake_new_proof`: 禁止空账本或伪造 proof 替代真实 11 行账本。
10. `test_10_callsite_order_audit`: 专项校验锁前无链上 RPC、锁内重载、签前快照、readonly 一致性及独立路径未改动。

---

## 5. 外部条件与环境说明

本评审意见受限于定向组件窄修范畴，以下事项属于外部条件，不属于本单组件结论所能替代：
- `POSTHOC >= 14/20/v31e` 观察要求；
- 实盘机上的生产只读演练 (`live readonly`)；
- 最终源一级 A 审全量授权；
- 用户亲贴最终批复。
