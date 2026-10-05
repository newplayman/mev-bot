# Hook Allowlist Implementation Notes (r20/hook-allowlist fix1)

## 1. 概述与核心准则

基于设计报告 `RH_HOOKS_V4_PLAN_20261003_CN.md`、主脑批准（10/3 0927-4）以及对抗复审（`ops/review_hookallow/REVIEW_CN.txt`），在分支 `r20/hook-allowlist` 实现"按 hook 地址白名单放行 hooked V4 池"的能力及 fix1 对抗加固。

### 核心准则
1. **默认关闭、关闭时逐字节等价**（C1, C2）。
2. **Fail-Closed 强校验**（C3）：加载期严格检查 hook 权限位，bit 3 (BSRD) 与 bit 2 (ASRD) 任一为 1 立即拒绝；T1 要求 bit 7 (BEFORE_SWAP) 与 bit 6 (AFTER_SWAP) 独立检查均为 0；extra_gas 必须在 [0, 1_000_000]；表条目最多 8 条；未知字段拒绝；地址严格校验小写十六进制正则 `^0x[0-9a-f]{40}$`，拒绝下划线与空格；`trusts()` 对 fee 缺失或无法解析为数字时一律 fail-closed 返回 False。
3. **动态费率永不放行**（C4）：`key.fee == 0x800000` 始终拒绝（`PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE`）。
4. **实盘双重门禁与池拦截**（C5, C6）：实盘有效放行 = 影子 allowlist（含其 deny_pools）∩ 签名限额 `[plan.allowed_v4_hooks]`。
   - 若未提供 `--v4-hook-allowlist`，签名表单独存在时不生效（有效放行表为空）；
   - 若提供 `--v4-hook-allowlist` 但未开 `--exclude-hooked-v4`，启动时发出 WARNING，并在 `run_summary.json` 中记录 `warning="exclude_hooked_v4_disabled"`；
   - 若 `allow_hooked_v4 = true` 与 `[plan.allowed_v4_hooks]` 并存，加载时发出 WARNING，并明确整张 `allowed_v4_hooks` 表被旁路（C5 wildcard 语义不变）；
   - 计划层及实盘 runner 对 `deny_pools` 中的池严格拒绝，返回新拒绝码 `PLAN_POOL_HOOK_DENIED`。
5. **ETH 价格源严格排除**（C7）：价格参考池严格排除所有原始 hooks≠0 的池，即使已放行。
6. **最终闸门保护**（C9）：`gate=true` 的腿即使在 `--v2-guard-replaces-gate on` 下也必须走原有最终闸门 `_simulate`，节点收到恰好 1 次 eth_call；闸门 revert 时阻断发送。

---

## 2. 统计数字与关键推导（数据源自真实输出）

### Watchlist 统计与数量说明
在基线及开启白名单下使用真实池数据与内置测试子集（`tools/shadow/testdata/`）：
- 关闭态（base / empty policy）：
  - watchlist 总数：1105
  - `hooked_v4_removed_count`：123
  - `hooked_v4_reprune.pairs_kept`：288
  - `pricing_ref_hooked_kept_count`：13
- 启用态（allowlist policy）：
  - watchlist 总数：1122（净增 17）
  - `hooked_v4_removed_count`：107（123 - 16 = 107）
  - `hooked_v4_reprune.pairs_kept`：291
  - `hook_allowlist_kept_count`：17
  - `pricing_ref_hooked_kept_count`：12

#### 为何 `pricing_ref_hooked_kept_count` 从 13 变为 12？
在 `tools/shadow/pool_watchlist.py` 的剪枝流水线中，**trust 分支先于 pricing-ref 分支执行**：
其中放行的 WETH/USDG 池 `0xb6e49f4c8d5636ba4fd38c5ad5a957e5073321cf866556cb898e0d9307b71486`（T1，hook 地址 `0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000`）原本是作为价格参考池被保留（计入 13 之一）。当策略启用后，该池先在 `policy.trusts(meta)` 中命中，被归入 allowlist 路径打上 `hook_tier="T1"`，因此在后续检查 pricing-ref 池时不再计入 `pricing_ref_hooked_kept_count`，使该计数由 13 降为 12。两者加和 `17 + 12 = 29`，完整覆盖所有保留的带 hook 池。

#### 为何打上 `hook_tier` 的池是 16 个而不是 17 个？
`hook_allowlist_kept_count = 17` 是在初始流水线中根据 allowlist 策略保留的池数量。在随后的 `prune_watchlist_to_arb_pairs` 二次剪枝中，池 `0xc055d81d` 因所在 token 对不满足 arb-pairs 候选条件被二次剪枝剔除，因此最终留在 watchlist 中且带有 `hook_tier` 的池实际为 16 个（其中 15 个非零 hook 新加入，2 个非 hook 池因配对解锁加入，净增 `15 + 2 = 17`）。

---

## 3. C2 关闭时等价性验证证据

在基线 `3160bf9` 与当前 tip 下执行 `tools/shadow/compare_equivalence.py`，比对结果完全一致：
1. **Watchlist JSON 等价**：
   - `exclude_hooked_v4=False`: SHA256 `87372a3a4a01f2b92e159944218eb039868182bf9f986a566e6b7eb187c7f35d`（100% 相同）
   - `exclude_hooked_v4=True`: SHA256 `1bea316c052d33f31b3881ca189f995a15342d1fc631e640bc7ebddb6cbfd3dc`（100% 相同）
2. **LivePlanConfig & 计划输出等价**：
   - base/curr SHA256: `5da6253ee948b9a10d58673009f35aad344ebf4952d2d694ae0321033fcd99ec`（未过滤 breakdown，100% 相同）
3. **Normalized Run Summary 等价**：
   - base/curr SHA256: `1bb526f18ecfaa049a352bcb99bbbe88b09184fa36953b58195cf43e9f88ccc5`（100% 相同）
4. **CLI Help Diff 等价**：
   - `live_runner.py`: ZERO DIFF
   - `engine.py`: 仅新增 `--v4-hook-allowlist`
   - `runner.py`: 仅新增 `--v4-hook-allowlist`

---

## 4. 变异检查与测试杀灭情况

1. `tools/shadow/mutation_check_hook_policy.py --jobs 6`: **7 mutants, 7 killed; survivors/invalid: none**
2. `tools/live/mutation_check_hook_plan.py --jobs 6`: **13 mutants, 13 killed; survivors/invalid: none**（包含修复后的合法 M15 以及复审变异 R1, R2, R24, R28, R45）
3. `tools/live/mutation_check_guard_gate.py --jobs 6`: **17 mutants, 17 killed; survivors/invalid: none**
4. `tools/live/mutation_check_live_runner.py`: **85 mutants, 85 killed; survivors/invalid: none**（实测变异总数确为 85，已全部杀死）
5. `tools/live/mutation_check_live_fastpath.py --jobs 6`: **20 mutants, 20 killed; survivors/invalid: none**
6. `tools/live/mutation_check_engine.py --jobs 6`: **125 mutants, 125 killed; survivors/invalid: none**

所有变异在运行测试前均通过了 `ast.parse` 与模块 clean import 前置检查，杜绝 SyntaxError / 导入异常假杀。
