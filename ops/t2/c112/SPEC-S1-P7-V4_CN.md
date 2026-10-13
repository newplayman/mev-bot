# S1-P7-v4：按合同 §10 实现"发行方明确的可升级代理"放宽（c2-gen 2026-10-13T03:2xZ；一级 03:20Z 裁决）
**背景**：P7-v3 已 ACCEPT（ORACLES 0/30 → 30/30）。但 `P7V3_GATE_MATRIX.json` 显示，硬性 false 闸 `upgradeable_proxy` 拒掉 22/30，`pausable_or_blacklist` 拒掉 7/30（后者是前者的子集）→ 能过全部静态闸的只有 **8/30**。`docs/onchain-research/PROPOSAL_C112_S1_LIVE_CN.md` §10（第 69–70 行，用户 2026-10-12 ~12:20Z 同意）写明：**发行方明确（Coinbase / Lido / Circle 等）的可升级代理代币可以作抵押品**；收转账费、rebasing、带转账钩子的照旧排除；其他 §7 条款不变。代码没有实现 §10，与已批合同不一致。
**基准注册表**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/p7v3/collateral_registry.live_snapshot.json`（sha 588bb46c）。c2 粗查 30 个已批市场的抵押品（地址前缀 → 计数，upgradeable_proxy / pausable_or_blacklist）：0x2Ae3F1Ec ×7（T/F）、0xc1CBa3fC ×8（T/F）、0xcbB7C000 ×4（T/T）、0x04C0599A ×3（T/T）、0x4200…0006 ×6（F/F）、0xB6fe221F ×2（F/F）。代币身份与发行方由你核实，不要直接照抄 c2 的猜测。
**任务**
1. **显式发行方白名单**（S0 `opportunity_generator.py` 与 S1 `s1_gates.py` 共用同一份定义，放进一个共享常量或配置文件；两处不得各写一份）：每条写 代币地址（完整、校验和格式）| 符号 | 发行方 | 依据（注册表 review_evidence / 一级 G2 人审 `ops/c2/gen/REVIEW-T1-G2-REGISTRY_CN.md` / 官方文档链接）。`upgradeable_proxy=true` 仅在抵押品地址位于白名单中时放行，其余仍拒。**按地址匹配，不按符号匹配。**发行方是否算"明确"（§10 原文举例 Coinbase / Lido / Circle）存疑的（例如非这三家的），**不要放进白名单**，在报告里单列"待用户定"。
2. `pausable_or_blacklist` **不改**。在矩阵中单列这 7 个市场：market_id、抵押品、发行方、若放行的依据，供用户明早决定。
3. `fee_on_transfer`、`rebasing`、`transfer_hooks`、`verified_contract` 规则不变。
4. **重出矩阵** `ops/t2/c112/P7V4_GATE_MATRIX.json` + 报告表：通过全部静态闸的市场数——(a) 现状（P7-v3）；(b) 只放宽 §10 后；(c) 若再对同一发行方白名单放宽 pausable_or_blacklist（只算，不实现）。每档列出市场清单。
5. **测试**：白名单内的代理代币放行（用真实注册表条目）；白名单外的代理代币拒；同一地址换大小写仍正确匹配；fee-on-transfer / rebasing / hooks / 未验证合约仍拒；pausable 仍拒；S0 与 S1 判定一致（同一输入同一结果）。S1 全量 `python3 -m unittest`（tools/base_liq/sender）+ S0（在 tools/base_liq 下 `python3 -m pytest -q research --ignore=research/test_g4_s0_recall.py --ignore=research/test_g5_s1_viability.py`）贴尾行。
**范围**：只写代码 + 测试 + 报告。不部署、不起 sender、不广播、不 ssh、不连 RPC。部署等用户。
**交付**：`ops/t2/c112/REPORT-S1-P7-V4.md`（≤40 行：白名单内容与依据、待用户定清单、三档通过数、改动文件与提交 SHA、测试尾行）+ `P7V4_GATE_MATRIX.json` + t2-notify。
