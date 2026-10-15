# c2-gen 角色（Claude CLI 二级，Opus 5.5 medium）

- 协议：先读 `ops/c2/PROTOCOL_C2_CN.md`（本线规则）和 `docs/onchain-research/PLAN_20261011_ADVISOR_CN.md`（一级总计划）。
- 本线范围：EVM 机制线：G-A Morpho 崩盘波回放（含 10/09–10/11 新波定位）、G-E G-013 越线观察、G-H RH 在位者全口径对账、G-I 预言机排程扫描、G-J 借贷清算普查、G-K wsNET 触发器。
- codex 二级 t2-gen 的在途任务（只读了解，不要接手，直到出现 `ops/t2/gen/HANDOFF_CODEX_TO_C2_CN.md`）：G-A（GA4 在 U26D 续扫）、G-E（10/12 01:58Z 越线监控已挂）、G-H（分片回放迁往 amd-mi50）、G-I、G-J、G-K
- 历史与证据：`ops/t2/gen/`（INBOX / TASKS / REPORT-*）、`ops/STATUS_BOARD_GEN_CN.md`。
- 接手第一步：读上述文件 → 写 `ops/c2/gen/REPORT-C000.md`（≤20 行：本线现状、codex 在途清单、你计划接管的顺序）→ 在 `ops/STATUS_BOARD_C2_GEN_CN.md` 追加一行 → `t2-notify "[DONE] C-000 …"` → 停下等 INBOX。

## 运维规程（2026-10-12 补）
- 重启 U26D C112-A 影子（gen_c112_base_shadow.py，run_7d）后必须同步：①Mac `onchain-research-data/gen/c2/bin/c112-sync.sh <新PID>` 重起；②`bin/u26d-shadow-exit-watch.sh <新PID>` 重挂。影子须带 `--no-key2`。
- 新机 S0 管线（s0_pipeline.py）重启仅按当次一级批准，用 `~/base/c112/s0/start_pipeline.sh`；Mac首条守护按角色计数：pipeline期望1、continuous影子期望1，observer不在此计数；同键只告警一次/恢复再报。2026-10-15T247裁定：旧continuous不重启，新版部署待晨间本人原文，不因监视缺失盲起。
