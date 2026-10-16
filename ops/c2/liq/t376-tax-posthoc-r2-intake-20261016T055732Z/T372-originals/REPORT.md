# T372 POSTHOC directed R2 验收报告

## 1. 执行基准与阻断闭环
- **任务编号与模型**：T372 directed R2；执行模型 agy2 gemini-3.8-flash (PID 77701，源自 `dispatch.json`)。
- **审查与复核角色**：作者记录为 T372 author (PID 77701)；复核者记录为 self-test (PID 77701，自动化套件)，已移除第三方独审身份。
- **资金裁决**：`worker_accept_funds = false`（禁止 worker 自判放行资金）。
- **破坏性调用扫描**：交付脚本扫描命中 0 次禁止调用（`out/destructive_scan.json`，违规数 = 0）。

## 2. 真实阻断修复证据
- **离线 Binder 接通**：接通严格离线 binder（SHA `f96add8500f732928c8462a691273d2b8045e5173633957e3145877d78f32dc6`），完成 calldata/route/amount/emitter/receipt 全量强校验。
- **同块前缀构建与系统交易拦截**：`build_block_state_calls` 完整重构块内前缀交易；前缀中 ArbOS `0x6a` 交易被显式标记 `SYS_CONTEXT_UNPROVEN_0x6a_SKIPPED`，阻止自判可成交。
- **事件解码与收益核算**：成功分支由 `0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe` 解码 `ArbExecutedN` 提取 `exact_profit`；执行 Gas 与 L1 Gas 独立分离，不重复累加；未知链上有效代币价格与 L1 费率时，`total_net` 严格为 UNKNOWN；回滚时 `simulated_gross = None` (UNKNOWN)，绝非 0 或 100% 误差。
- **网络合同与 `--rpc` 生效**：受 `/data2/liq-m3-four-gates-20261016T003232Z/rpc_pacer.py claim("T372")` 限速（≤5 HTTP/s）与白名单约束，前置健康检查 `chainId=0x1237, syncing=False, headage=0s` 均通过。完成 5 条 live RPC 调用，包括 `eth_simulateV1` 真实调用（req_sha `aa1935240ae9d897...`，resp_sha `0ead3349638731d4...`，返回码 0），审计明细记入 `out/rpc_live_audit_trail.json`。

## 3. 评测数据与判据退化报告
- **历史 4 条 would 样本回放**：
  - 块 89679511：sim_status = REVERT，simulated_gross = None，原因 = `SYS_CONTEXT_UNPROVEN_0x6a_SKIPPED`，`REVERT: execution reverted`
  - 块 89679518：sim_status = REVERT，simulated_gross = None，原因 = `SYS_CONTEXT_UNPROVEN_0x6a_SKIPPED`，`REVERT: execution reverted`
  - 块 89679519：sim_status = REVERT，simulated_gross = None，原因 = `SYS_CONTEXT_UNPROVEN_0x6a_SKIPPED`，`REVERT: execution reverted`
  - 块 89679522：sim_status = REVERT，simulated_gross = None，原因 = `SYS_CONTEXT_UNPROVEN_0x6a_SKIPPED`，`REVERT: execution reverted: MIN_OUT`
- **判据退化分析**：
  - 合格样本数 `eligible_n = 0`，最低门槛 `minimum_n = 5`，差值 = -5。
  - 状态判定：`DEGENERATE`（原因：`ELIGIBLE_N_BELOW_MINIMUM`）。
  - 无法折算相对误差，原因是：4 条候选在真实链上前缀模拟中均触发回滚且含未证实系统交易，未产生已确认毛利事件。
  - 裁决：排除出 PASS 裁决，按规范真实报告 DEGENERATE，不予粉饰。

## 4. 交付与抽核清单
- **测试复跑**：`retest.stdout`、`retest.stderr`、`retest.exit`（真实 returncode = 0，13/13 测试通过）。
- **≥3 条 RPC 抽核**（`out/three_sample_audit.json`）：
  - 抽核 1 (id 1, `eth_chainId`): req_sha `6f995035...`, resp_sha `1fb0f19b...`, bytes 42, rc 0
  - 抽核 2 (id 1001, `eth_getBlockByNumber`): req_sha `a3d89b81...`, resp_sha `206db0af...`, bytes 1892, rc 0
  - 抽核 3 (id 1002, `eth_simulateV1`): req_sha `aa193524...`, resp_sha `0ead3349...`, bytes 2276, rc 0
  - 抽核 4 (id 518, `eth_simulateV1` 历史 raw): req_sha `3297a7d4...`, resp_sha `21fbe578...`, bytes 4577, 错误 `MIN_OUT`
- **全量产物清单**：记录于 `manifest.json`，共 23 项产物，逐项 SHA256 校验一致。
