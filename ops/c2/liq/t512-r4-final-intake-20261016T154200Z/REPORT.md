[DONE] T506

# T506 最小 sender R4 离线交付

## 结论

T500 基线上完成 maxBlock N+8 → N_obs+1 窄变换与 rollback P1 状态重放；唯一冻结 bridge/native/R2/early_smoke/runtime/ledger rebuild pin 保持。**当前生产状态仍为 NOT_READY**，没有执行生产 readonly/send/A 审。

最终候选：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t447-minimal-sender-r3-rebase-bridge-20261016T101012Z/evidence-t506-20261016T152311Z/candidate-r4-tighten-revert-t506-20261016T152311Z-v4`
候选 SOURCE-MANIFEST SHA256：`c1f1c8a51efea75cc78cd9585a1868e041e850f56a6827b44a09ff933f964d89`（38 个源码/fixture 项，另保留 T500 原 manifest）
T499/T459 两条真实历史 BOUND 转换证明：`evidence/bridge-tightening-unsigned-proof.json`，SHA256 `0344b2eebff7e1bebee79f4fd1703ab0b18e179b4cf48642c91efbcc42be32e8`；包含原始与 transformed unsigned calldata、两边 SHA/长度、解码字段差和 deadline。

## 验收证据

- 最终回归：48/48 pass，exit 0；原始 stdout `test-runs/run-006/stdout.raw` SHA256 `2f9171e65860d15cdb9b8650d40b8f6795faa6ce6ad7b50e515c3ec7d906301c`；stderr 为空，SHA256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`；exit record `test-runs/run-006/exit.json`。
- socket 拦截：`test-runs/run-006/egress-guard.json`，外部尝试 0，仅两次 127.0.0.1 loopback connect，分别对应两个 mock submit 分支。
- T499 样本：89990566，1572 bytes，原始 maxBlock 89990574 → 89990567；89991226，932 bytes，原始 89991234 → 89991227；deadline 均未改。原始绑定 hash 与 authoritative hash 一致。
- frozen bridge SHA256 `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9`；native 62241、early_smoke、R2 sender、create entrypoint、rebuild、runtime 的 pin 均与 T500 完全相同并逐项验过。
- 逐文件差异：`FILE-DIFF-vs-T500.patch`；调用图：`CALL-GRAPH.md`；未决与限制：`LIMITATIONS.md`；各轮 raw 记录：`ITERATION-LOG.md`。
- 完整 final candidate artifact manifest：`evidence/candidate-complete-manifest-v4.json`；全 OUT manifest：`MANIFEST-T506.json`。

## 生产缺项与待批

[NEED-APPROVAL] status-0 rollback cap/连续阈值作为用户批量草稿规则仍待一级批准；本实现不创建新资金帽。

仍缺 nonce 320 当前日新 proof、6 小时观测、POSTHOC-lite ≥70%、完整 A 类独立审、最终生产 readonly 验证和新批量授权原文。旧 nonce 319 proof 不可复用。没有改生产账本/锁、SMOKE/v31d、AGENTS 或冻结原语。

按本单限制，报告只存于新 T506 OUT；`ops/t2/cliq/ROLE_CN.md` 在指定位置不存在，本轮依照用户指令及已给 protocol 执行。
