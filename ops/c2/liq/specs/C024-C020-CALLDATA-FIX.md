# C024 修复 C020 触发路径缺 calldata（一级 C023 裁决 10:47Z）—— 执行器 codex t2-liq

GOAL：让 C020 R4 控制器在**真实 sidecar 事件结构**下能产生触发。批 1（09:36–10:06Z）0 触发的根因（REPORT-C023-BATCH1-ZERO-TRIGGER.md）：
- `ops/c2/liq/c020_controller.py:226-229` 的 `R046SharedTriggerSource._dispatch` 只在 `event['calldata']` 是字符串时才生成触发；
- 真实 Rust sidecar 的 `RecordEvent`（`rust_liq_feed/src/main.rs:103-120`）没有 calldata，只带 `raw_tx`；
- `ops/c2/liq/c020_approved_v2/r046_runtime.py:92` 执行 `row.pop("raw_tx")`，只用来恢复 from，没有补出 calldata；
- `ops/c2/liq/tests/test_c020_production_e2e.py:42` 的假事件自带 calldata，所以 E2E 通过。

约束（一级裁决，逐条必须满足）：
1. 只改 C020 包内副本：`ops/c2/liq/c020_approved_v2/` 和 `ops/c2/liq/c020_controller.py`，以及测试和 manifest 的 SHA 更新。**不动新机长录制 619499 及其部署件，不在新机部署任何东西。**
2. calldata 只进触发路径；recorder 落盘仍只记元数据（`r046_recorder.accept` 的 required 字段不变），不得把 calldata 或 raw_tx 写进录制文件。
3. 用已审的 `r028_feed_provider.signed_tx_fields(raw_bytes)` 解析 raw_tx，不自写 RLP。解析失败时该笔不触发并计数，不 fail-open。另外核对 `calldata[:10] == selector`，不一致的不触发。
4. E2E 假事件改成真实 sidecar 结构（只带 raw_tx，不带 calldata）；新增回归测试"真实结构 → ≥1 触发"；新增负例"缺 raw_tx 或解析失败 → 0 触发且不 crash"。
5. 离线回放（零网络）：夹具 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c024/batch1-0940-0942-sidecar-shaped.jsonl`（sha256 5d5a8b6a…；c2 从批 1 录制 09:40–09:42Z 用家庭节点补 raw_tx 构造，事件 7,221 笔，含 heartbeat；按 pack registry 计，路由+选择器命中 831 笔）。把夹具逐行送进修复后的 runtime 事件分支和 controller `_dispatch`（假 segment 队列，不起 sidecar、不连 feed、不签名、不广播），用 `c020-r4` pack 的 `registry.json` 和 `target-pool-evidence.json` 只读副本，报告产生的触发数。预期 ≈831；不一致要解释差额。
6. diff ≤40 行（不含测试）；不改金额、延迟、批次参数、预算、闸门、路由。
7. 不得 `git add -A`；只提交上述文件，commit message `liq: C024 C020 trigger calldata from raw_tx`。

DELIVERABLES：
- `ops/t2/liq/REPORT-C024.md`（≤30 行）：commit SHA、diff 行数、新旧 controller 和 runtime 的 SHA256、pytest 命令和输出尾行、回放触发数、未决项。
- 回放脚本和输出放在 `codex-t2/liq/C024/`。
- 完成后 notify c2-liq `[DONE] C024 …`。之后由 c2 验收，一级审 diff，再由用户对"同参数 + 修复版"当轮授权，**之后才可部署或开批**。现在不得部署，也不得开批。

## 附加约束（一级 11:00Z 顾问 #5，全线测试规则）
- 正例回归测试的输入**只能用真实录制事件**：用上述夹具（真实录制元数据 + 链上真实 raw_tx）截取一段作 golden fixture，放进测试目录并记 SHA。手写假事件只能用作反例。
- 入口必需字段缺失（kind=event 但没有 raw_tx）→ 必须报警并 fail-closed 停机（BLOCKED + 通知），不能静默不触发。单笔第三方交易解析失败（合约创建或未知类型）只计数，不停机，计数写进 stats 和报告。
