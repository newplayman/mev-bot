# T045 第二轮非作者独审报告（sonnet，20261015T190153Z）

**结论：ACCEPT（有一项 UNKNOWN 待实盘机只读演练补证）。** 候选 SHA 全部吻合，F1-F5 行为与自述一致，逐 hunk 未发现未授权放宽；live 模式的真实 CLI 路径离线无法证明（需真实 ACCEPT 资格清单）。

## 核对
- 清单 SHA 6462c807…吻合；309 项逐一重算 0 不符；early_smoke 639e8a69、native_wei ec0864d7、native_ledger_rebuild 8a1a4523（与修前字节相同）；pin 已同步（early-smoke-config.json:8,13；runtime-config.json:17）。
- 独立重生成 diff：early_smoke 85 行、native_wei 4 行，与作者补丁一致；修前后清单内仅 8 个文件不同。

## F1（真实 CLI，无测试注入）
- 在 OUT/cand 内以 `python3 early_smoke.py --mode readonly ...` 子进程运行，经 http_proxy 指向 127.0.0.1 自起桩（RPC_URL 硬编码为 http://172.31.20.134:8547，urllib 走代理，不改源码）；bootstrap-evidence 内无 daily-*.json。
- A 账本 next_nonce=318、链上 318：ledger_blocker=null，ledger_budget=true，bootstrap_proof_loaded=false，穿过 proof 闸，停在 gas_plan（GAS_PLAN_SCHEMA_INVALID）与资格（占位清单）。
- B 链上 320：ledger_blocker=DAILY_REBUILD_PROOF_OR_INPUT_MISSING_UNKNOWN，拒绝。
- 证据：early_smoke.py:364-366、519-531、564-567、676；out-A/B/readonly-result.json。
- UNKNOWN：live 模式 CLI 需要真实 ACCEPT 资格+授权+密钥，离线不可驱动；逻辑与 readonly 同分支，由 mock-live 测试覆盖。补证方式：在实盘机用真实资格清单跑 `--mode readonly`（只读，不签名），确认 ledger_blocker=null 且 status 仅受 gas/资格影响。

## F2 通过
native_wei.py:196 `>=`→`==`，:206 `<`→`!=`；readonly 预览（early_smoke.py:524）与 live（:566）同判据。覆盖 321/319 对链上 320 均拒，320 通过；CE20 readonly 与 live 均拒且 signer 调用 0。

## F3 通过（附注）
native_ledger_rebuild.py 字节未改。注意：规格称 48 帽/0.5s“只记录不判失败”，实际 :77、:179、:184 是 `raise ValueError`，超限会拒绝重建；作者已声明需另行授权，非本次阻断。

## F4 通过（附注）
模板与 RPC-PLAN-R4.json 不再有 46 cap/生效的 500ms 规则（模板第 6 行仅以否定句提到 500ms）；ReadRpc 无帽无 sleep。

## F5 通过
`_final_sign_gate`（early_smoke.py:425-488，调用点 :592）在 signer_factory 之后、sign 之前重采样；0..30 块、头龄≤5s、nonce/余额漂移、fee/成本帽均 fail-closed。我写的整条 mock-live 流程反例（签名器创建后注入漂移）：nonce、余额、头+31、头龄 6s、base_fee>max_fee 全部拦截且 sign=0；头+2 与无漂移对照放行。

## F7 逐 hunk
- native_wei :196、:206：收紧。
- 构造器 Optional + `_required_bootstrap`、创世分支、main 去掉 `_test_bootstrap` 兜底：中性。
- `_prepare` 账本分支：链上=账本时不要求 proof 为作者已授权的 F1 放宽（哈希链仍由 `_load` 校验；新增 latest==pending、精确 nonce、同日检查，属收紧）。
- live proof 分支：收紧；`_final_sign_gate`：新增收紧（fee 只能下调）。
- 资金帽、STOP、锁、头龄常量无改动。**无阻断项。**

## 测试
- 作者套件全量（含此前被作者跳过的 git 类测试）：105 tests OK，exit 0。
- 第一轮 21 条反例：20 过；CE21 失败属预期——它断言的是旧缺陷（status≠0），现在 status=0 即缺陷已修，期望方向反转，不是回归。
- 我新增 8 条（review2-tests/test_review2_f5_f2.py）：全部 OK。

## 低级别备注
N1 test_t238_authorized_fixes.py 不在清单内（未 pin）；N2 最终门 nonce/余额与最终头分两次读取，毫秒级窗口，失败仅致交易失败不会超帽；N3 密钥在最终门之前读入内存（未签名）。

## 约束遵守
仅 127.0.0.1 桩（各 18 次请求，0 次 eth_sendRawTransaction）；未读密钥；未签名未发送；未删除任何文件；原候选目录未改动（复核 SHA 不变）。

产物：review.json、work/（桩、日志、exit、stdout/stderr）、out-A/、out-B/、review2-tests/、fx/。
