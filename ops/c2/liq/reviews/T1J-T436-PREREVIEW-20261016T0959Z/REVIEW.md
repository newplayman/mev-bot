# T1J 一级预审：t2 冒烟修复候选（REPORT-T436）——非正式专项审（2026-10-16T09:59Z）

结论：**预审通过，可进入非作者独审 + 18 键**；正式"终态追加专项审"需等独审 ACCEPT、18 键重算和追加 runbook 冻结后再做。

| 项 | 结果 | 证据 |
|---|---|---|
| 改动范围 vs 用户 v3（190ef2ae）| PASS | 对比 T361 基线：仅 native_wei.py(ec0864d7→25c5a577)、freeze_manifest.py、early-smoke/runtime config 的 native_wei pin、新 inputs/、新测试与夹具；early_smoke 19a1deff / create_entrypoint ca5f26c7 / r2_sender 98ab1262 / native_ledger_rebuild 8a1a4523 / head_gate 5d04312f / ArbExecutorV3.sol 1244a476 未变 |
| 方案 A 材料 | PASS | inputs/deployment-evidence.json 4845e132 与原 6390cbb8（=T420 所用）只差 contract_address 大小写；eth_utils.to_checksum_address 复算 = 0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE |
| 账本终态语义 | PASS | not_submitted 只认 rh-smoke-3e5ddb06…、nonce 319、reserve 9360000000000、fee 0、nonce_after 319；daily/envelope 只减这笔预留；next_nonce 不动；其它 UNKNOWN 保留；普通 append() 拒绝该类型；须持锁 |
| 夹具真实性 | PASS | test-fixtures/production-ledger-readonly-copy.jsonl caece7c1 = 实盘机生产账本 09:52Z 实测 SHA（5 行） |
| 离线测试复跑 | PASS | 临时副本：定向 6/6 OK，全量 118/118 OK；manifest 48777478 逐项 91/91 无差，闭包 d53e5baa |
| 同轮对账新鲜度 | 需关注 | 代码只验事实不验新鲜度；夹具 snapshot_utc=09:09:39Z。生产追加必须绑定持锁后新做的对账原件 |
| 证据文件永久依赖 | 需关注 | _load() 每次都按路径重读 artifacts 并核 SHA；生产须用账本旁专用目录绝对路径、0400，否则账本永久拒载（不出钱，但会卡住全部后续操作） |
| 旧 native_wei 读者 | 需关注 | 追加后旧副本会报 LEDGER_EVENT_UNKNOWN；最小 sender / POSTHOC / 跨 sender 账本须 pin 25c5a577+ |
| 追加入口 | 需关注 | 候选内无调用 append_not_submitted() 的入口；确切命令/脚本须进 manifest 冻结并经审 |

另：T440 v3.1d 预检一级抽核 3/3 一致（SHA256SUMS 12661501、conf 232f88fa FULLEXEC=0/REQUIRE_ELIGIBLE=0/TAX c6e5d317、无同类进程、avail 3037 MiB），**2026-10-16T09:59Z 已批起跑**（PREPARED-START-COMMAND 4889306b）。
