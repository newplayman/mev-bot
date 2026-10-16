# T487 纯 gas 材料元数据非作者独立审查报告

- **任务编号**: T487
- **审查角色**: `independent_review_gas_metadata`
- **审查者**: agy2 gemini-3.8-flash/high档1第1次
- **代码原审者**: `01a14428-863f-78d0-ae17-d25a66eea116` (PID: 21491)
- **代码作者**: `01a13b70-334d-7e31-b459-41195823c178`
- **目标 ART Commit**: `4711117525ec946be0349f404ba22f9d17853efa`
- **审查结论**: **ACCEPT**（仅针对 GasPlan 元数据组件）

---

## 边界与限制声明（CRITICAL）

1. **仅限元数据组件**: 本次审查仅针对 C2 封装的纯 gas 代码材料元数据（GasPlan component）及其实际 Provenance。
2. **整体 REJECT 原件保持**: `overall-review-REJECT.original.json` 保持不变（SHA256: `e7f2bf6d8f7b999b35e2937b21d4e0801bbe985fc423b63db554377a97de5df3`，verdict: `REJECT`），绝未转为 overall ACCEPT。
3. **未授权生产资格**: 本次核验**绝不构成**生产资格（Production Qualification）批准，也未批准终端追加（Terminal Append）。
4. **最终 18 键未通过**: 最终 18 键绑定必须随后续入口新 manifest 重新计算，不得提前确认通过。
5. **0 RPC 与 Socket 阻断**: 本次审查全程对 socket 实施硬阻断，0 外部网络连接，0 RPC 请求，0 native ledger 加载，0 资金代码改动，0 生产锁/账本/签发操作。

---

## 五大检查项逐项执行证据

### 检查 1：原 executor-output.json 的 GAS_CODE_VERDICT 与六条均 ACCEPT，原件 SHA e2fe6e...；整体 REJECT 原件保持
- **executor-output.json SHA256**: `e2fe6e67efb728f62a6be77a08c1a579650d4e1dca0239e0f49fbe089f28425c`
- **预期 SHA256**: `e2fe6e67efb728f62a6be77a08c1a579650d4e1dca0239e0f49fbe089f28425c`（一致：True）
- **GAS_CODE_VERDICT**: `ACCEPT`
- **六项 checks 全部 ACCEPT**:
  1. `G1_ZERO_L1`: ACCEPT (`early_smoke.py:319-327`)
  2. `G2_INTRINSIC_AND_UPPER`: ACCEPT (`early_smoke.py:288-294,328-334`)
  3. `G3_GAS_LIMIT_AND_MAX_FEE`: ACCEPT (`early_smoke.py:330-332,403-415`)
  4. `G4_ACTUAL_SIGNED_TRANSACTION_COST`: ACCEPT (`early_smoke.py:467-486`)
  5. `G5_BALANCE_NONCE_AND_FLOOR`: ACCEPT (`early_smoke.py:418-434,487-492`)
  6. `G6_SIGNER_ORDER_AND_COUNTEREXAMPLES`: ACCEPT (`early_smoke.py:589-609; tests/test_t472_cost_terminal.py:276-291`)
- **overall-review-REJECT.original.json**:
  - SHA256: `e7f2bf6d8f7b999b35e2937b21d4e0801bbe985fc423b63db554377a97de5df3`
  - verdict: `REJECT`（未作修改，保持原件）
- **C2 BOUNDARY.md 保持约束**: 仅将 gas-code 明确 ACCEPT 组件封装为 GasPlan 静态角色，未修改 source/caps/rules，不能认为终态追加获得资格。

---

### 检查 2：gas-role GAS-BOUND-REVIEW 87c9... 在 ART 提交，git cat-file 逐字节对比；dispatch 字段一致
- **ART Commit**: `4711117525ec946be0349f404ba22f9d17853efa` (commit 对象已确认)
- **提交路径**: `ops/c2/liq/reviews/C2-SMOKE-GAS-T483-20261016T132735Z/GAS-BOUND-REVIEW.json`
- **git cat-file blob SHA256**: `87c9624af15082e649faf8c34469b9be4aa1226f336a135d1e67fb74eba50d12`
- **本地文件 SHA256**: `87c9624af15082e649faf8c34469b9be4aa1226f336a135d1e67fb74eba50d12`
- **逐字节比对结果**: 100% 逐字节完全一致（Exact byte match: True）
- **Commit 中的 7 个文件逐一 cat-file 验证**: 全部 7 个文件与本地完全一致。
- **Dispatch 字段一致性**:
  - `executor_pid`: 21491（与 original-dispatch 的 `actual_pid` 一致）
  - `reviewer_uuid`: `01a14428-863f-78d0-ae17-d25a66eea116`（与 original-dispatch 的 `resume_uuid` 一致）
  - `author_uuid`: `01a13b70-334d-7e31-b459-41195823c178`（与 author_uuid 一致）
  - `executor_output_path`: `executor-output.json`，SHA256: `e2fe6e67efb728f62a6be77a08c1a579650d4e1dca0239e0f49fbe089f28425c`
  - `actual_dispatch_path`: `original-dispatch.json`，SHA256: `63344e20cf1e4f052935018d58a9aded9370591b362b0471e3f0af96c3e28f72`
  - 路径与 SHA 均可完全重载，不借用测试 PID，不要求审者进程存活。

---

### 检查 3：新 plan 4cad...，early9769/createca5f，真实 ART/路径/reviewSHA，gas_rules 与旧 6654 100% 同、canonical 45e5024d；assetacf8/deploy4845/crossafa4 未变
- **新 gas-plan.json SHA256**: `4cadf641c1e677cda1d1d9c969cf6b4f38eed19680ed82d2ab6d8520bdcc2923`
- **旧 gas-plan.json SHA256**: `6654003f8cd6bb1d19c97370b6af188d398813a3d75361353dd6e428b39942dd`
- **源码 Pin**:
  - `early_smoke.py`: `9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd` (early9769)
  - `create_entrypoint.py`: `ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b` (createca5f)
- **真实 ART 与 Review 绑定**:
  - `art_git_commit`: `4711117525ec946be0349f404ba22f9d17853efa`
  - `art_review_path`: `ops/c2/liq/reviews/C2-SMOKE-GAS-T483-20261016T132735Z/GAS-BOUND-REVIEW.json`
  - `gas_bound_review_sha256`: `87c9624af15082e649faf8c34469b9be4aa1226f336a135d1e67fb74eba50d12`
- **gas_rules 规范化比对**:
  - `gas_rules` 内容与旧 6654 plan 对象 100% 相同。
  - `canonical_sha(gas_rules)`: `45e5024d549a6ea08665805c6432ff3bc07fda77fab171377182ce6def6a7f8f` (即 canonical45e5024d，完全一致)
- **依赖组件原字节未变**:
  - `asset-plan.json`: `acf8168769045b450b83755ab3743b74d517a9a4076214fd4b421a4d0d8c782a` (assetacf8)
  - `deployment-evidence.json`: `4845e132df8e0b54f8484904532a53281818e09aaed772724492910df84716cf` (deploy4845)
  - `cross-sender-ledger.json`: `afa452f2eb448962893556094949d9d99c362ae9129c39d14fafef705d3dfb1f` (crossafa4)
- **字段 diff 限制**:
  - 发生变更的字段仅限于允许项：`['art_git_commit', 'art_review_path', 'candidate_source_sha256', 'gas_bound_review_sha256']`
  - 旧 19a1deff... 审查已明确替换，禁止用旧 19a1 gas 审当新资格。
  - GasPlan 静态 schema 保持 `rh-early-smoke-gas-plan/v1`。

---

### 检查 4：用 candidate create_entrypoint.py 的原 verify_review_provenance (sha ca5f26c7) 做 0RPC 校验
- **Candidate 入口**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z/create_entrypoint.py`
- **Candidate SHA256**: `ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b` (ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b)
- **执行方式**:
  - 动态导入候选模块中的 `verify_review_provenance`
  - 对 socket 实施全局阻断（禁止任何 socket 连接）
  - 0 RPC 调用，不加载 native ledger，不运行 live/main/readonly 进程
  - 仅使用只读 git 子进程
- **检验执行结果**:
  - ROLE 路径验证: 成功返回 verified_provenance 字典，无异常。
  - MATERIAL stage 路径验证: 成功返回 verified_provenance 字典，无异常。
- **源码依赖检查**:
  - Candidate 源码依赖中 `early_smoke.py` 为 `9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd`，`create_entrypoint.py` 为 `ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b`，`gas_rules_sha256` 为 `45e5024d549a6ea08665805c6432ff3bc07fda77fab171377182ce6def6a7f8f`，未检测到未授权的依赖变动。

---

### 检查 5：新 review.json 给 ACCEPT/REJECT 仅此 metadata 组件，逐条原 SHA/实际命令、范围/限制与交付清单
- **review.json verdict**: `ACCEPT`（仅限于 GasPlan metadata component）
- **所有执行命令输出完整保存在 `COMMAND-RUN-LOGS.json`**。
- **交付清单齐备**: 所有证据文件均保存在 `OUT` 目录，并经由 `EVIDENCE-SHA256.txt` 校验。
- **重申**: 不得写生产资格或最终 18 键已通过；最终 18 键必须随后续入口新 manifest 重算。未修改 C2 任何材料。
