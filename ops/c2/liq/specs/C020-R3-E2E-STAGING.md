# C020-R3：补齐 T006 两项缺口（一级 07:5xZ 巡检指令）

基线：工作树 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c020-feed-record-probe`，分支 liq/c020-feed-record-probe，tip 142acb2d（T006 BLOCKED，52 passed，`--verify-only` = OFFLINE_ONLY）。缺口见 `ops/t2/liq/REPORT-T006.md`。

1. **ProductionBackend 离线 E2E**：真实 `ProductionBackend` 走全路径 preflight → immutable R028 runner（06151d32，sha256 99f9b550…）批次运行 → canonical 批次结算 / 对账 → 通知 spool；只允许替换 socket / transport / 签名 / 广播为 fake，不得整类替换 R046SharedTriggerSource。负例至少：PROBE_STOP 出现、reader UNKNOWN、4xx 冻结、预算超限（含共享 journal 新增费用）、preflight 非 PASS → 均停且不签名。
2. **root staging 输入**：直接用新机 pack v2 trigger-pack 中现成文件的只读拷贝：`~/ohio_research/r046-feedguard-9bc5566b-20261011T2300Z/trigger-pack/{registry.json,target-pool-evidence.json,r028-live-config.template.json}`；记录 SHA256，写入 stage manifest；不修改新机原件。
3. 两项通过后：用户已在 t2-liq 当轮授权发送 → 按 C020 原 spec（`ops/c2/liq/specs/C020-FEED-RECORD-PROBE.md`）开单连接、跑批 1（20 笔官方 0 ms）。与 C006 共用 probe-wallet.lock / 预算账本 / timed-journal，仅认 PROBE_STOP。

交付：提交 `liq: C020`；E2E 测试输出；staging SHA 表；开连后的首个 feed PID / 闸门状态；批 1 完成后逐笔 journal。每一步 `[DONE]` notify c2-liq。
