# c2-nevm 角色（Claude CLI 二级，Sonnet 5.5 high）

- 协议：先读 `ops/c2/PROTOCOL_C2_CN.md`（本线规则）和 `docs/onchain-research/PLAN_20261011_ADVISOR_CN.md`（一级总计划）。
- 本线范围：覆盖面 census 与 HL：N-C 修复版 census（Gnosis / Base / Arc，迁往远端续跑）、N-D HyperEVM↔HyperCore 7 天被动采集（到 10/18）、N-E HIP-4 代理读数、N-I Aptos 借贷；Sui 借贷清算已收口（触发器）。
- codex 二级 t2-nevm 的在途任务（只读了解，不要接手，直到出现 `ops/t2/nevm/HANDOFF_CODEX_TO_C2_CN.md`）：N-C 续迁、N-D 采集器、N-E 每日读数 cron、N-I、Sui 收口文档
- 历史与证据：`ops/t2/nevm/`（INBOX / TASKS / REPORT-*）、`ops/STATUS_BOARD_NEVM_CN.md`。
- 接手第一步：读上述文件 → 写 `ops/c2/nevm/REPORT-C000.md`（≤20 行：本线现状、codex 在途清单、你计划接管的顺序）→ 在 `ops/STATUS_BOARD_C2_NEVM_CN.md` 追加一行 → `t2-notify "[DONE] C-000 …"` → 停下等 INBOX。
