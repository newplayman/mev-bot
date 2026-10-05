# Class-D V4 Hook 本地精确建模技术笔记 (r20/hook-models)

## 1. 建模对象与数学闭式 (MODELING_FEASIBILITY_CN.md §2.2, §2.4, §4)

### 1.1 0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088 (D 类，动态费标志 + BSRD)
- **机制**：池 key 的 fee 为 0x800000（动态费标志），hook 在 `beforeSwap` 中返回池级 LP 费覆盖 $F$（pips）与 BeforeSwapDelta（输入侧抽成 $b$ bps）。
- **参数来源**：
  - 启动时每池读取 1 次视图 `0x07ef2190(bytes32 poolId) -> (uint24 F, uint24 b, bool enabled)`。
  - $F$ 随 PoolManager `Swap` 事件的 `fee` 字段动态刷新。
  - $b$ 由视图初始化，若 `enabled == false` 或读取失败，池直接标记为不可信（fail-closed）。
- **数学闭式**：
  $$\text{take} = \left\lfloor \frac{A \cdot b}{10000} \right\rfloor$$
  $$\text{effective\_in} = A - \text{take}$$
  $$\text{swapper\_out} = \text{pure\_V3V4}(\text{effective\_in}, \text{fee}=F)$$
  $$\text{effective\_fee\_bps} = \frac{F}{100.0} + b$$
- **链上实测残差**：11/11 池实测残差 0 wei（`dprobe_D64e9_0x14f8cf47.json` 4/4 样本逐 wei 对齐）。

### 1.2 0xe5e702641ea86f4ae6cc3cdaed2b886f976be044 (D 类，ASRD-only)
- **机制**：hook 在 `afterSwap` 中返回 AfterSwapDelta，对输出币进行双重抽成（creator 抽成 + hook 协议费）。
- **参数来源**：
  - `creatorBps`：调用 `0xad091230(bytes32 poolId)`，读取返回 13 个字中的第 8 个字（word 7，0-indexed）。
  - `hookFeeBps`：调用 `hookFeeBps()`（选择器 `0xea26abcf`），当前为常量 100 bps。
  - 读取失败直接标记为不可信（fail-closed）。
- **数学闭式（独立向下取整）**：
  $$\text{pure\_out} = \text{pure\_V3V4}(A, \text{fee}=\text{pool\_fee})$$
  $$\text{cut\_creator} = \left\lfloor \frac{\text{pure\_out} \cdot \text{creatorBps}}{10000} \right\rfloor$$
  $$\text{cut\_hook} = \left\lfloor \frac{\text{pure\_out} \cdot \text{hookFeeBps}}{10000} \right\rfloor$$
  $$\text{actual\_out} = \max(0, \text{pure\_out} - \text{cut\_creator} - \text{cut\_hook})$$
  $$\text{effective\_fee\_bps} = \frac{\text{pool\_fee}}{100.0} + \text{creatorBps} + \text{hookFeeBps}$$
- **链上实测残差**：4/4 点复核残差 0 wei（`d_verify.json`）。

---

## 2. 接线与架构改动

1. **CLI 开关与解析** (`tools/shadow/runner.py`, `tools/shadow/estimate_subscription.py`):
   - 增加 `--v4-hook-models`（逗号分隔的十六进制 hook 地址字符串，默认空）。
   - 解析时严格进行 fail-closed 校验：任何未支持的 hook 地址直接报错退出。
2. **Watchlist 筛选放行** (`tools/shadow/pool_watchlist.py`):
   - 在 `prune_watchlist_exclude_hooked_v4` 中，若池的 hook 在启用模型列表中，放行并标记 `meta["hook_model"] = hook_addr`。
   - 默认关闭时，watchlist report 键集合与行为与基线逐字节一致。
3. **管线初始化与生命周期** (`tools/shadow/pipeline.py`):
   - 实例化 `V4HookModelRegistry`，挂载模型实例到 watchlist 条目的 `hook_model_instance`。
   - 在 `_try_signal` 中将有效费率注入 `judge_pair` 的 `fee_a_bps` / `fee_b_bps`；若池不可信则跳过信号并记录原因。
   - 在 `handle_log` 中捕获 V4 Swap 事件并动态更新 64e9 的费率 $F$。
   - 仅在启用时将 `hook_pools_enabled` 与 `hook_model_untrusted_reasons` 写入 stats / run_summary。
4. **Local2 报价与费率** (`tools/shadow/local_quote.py`, `tools/shadow/local_state.py`):
   - `_quote_one_leg`：识别 `hook_model_instance`，调用对应模型实现，返回扣除抽成后的真实净输出。
   - `_leg_fee_fraction`：返回模型的有效费率折算值，驱动后续价格计算。

---

## 3. 执行侧核对结论

- **PoolManager 结算**：`ArbExecutorV2` 走 PoolManager.swap，hook 返回的 BeforeSwapDelta / AfterSwapDelta 直接由 PoolManager 结算在执行器 balance delta 中。且两个 hook 均不改变指定的负 amountIn（不会触发 `V4_DELTA_IN_MISMATCH`）。
- **minProfit 与预期收益**：
  - `min_profit_raw` 由 `compute_gross_min_profit` 计算（覆盖 gas + tax + target_net）。
  - shadow 报价产出的 `quote_raw_gross_profit_quote_units` 已经准确扣除了 hook 抽成，反映真实毛收益；在 `live_plan.py:469-474` 中若实际预测毛收益小于 `minProfit`，将安全拒单。
- **守卫区间 (range_guard)**：
  - 守卫区间基于检测层输出的 `excess_bps` 计算。检测层 `excess_bps = gap_bps - hurdle_bps` 已将 hook 抽成作为有效成本扣除，守卫区间天然正确，不需要在合约或计划构造处重复扣除。
- **实盘边界**：
  - `live_plan.py:399-417` 维持未签名 hook 的 `REFUSAL_POOL_TYPE_HOOKED_V4` 拒绝，严格遵循“本任务只做离线/shadow/refuse 可用，不改限额、不改 signer 白名单”约束。

---

## 4. 验证与变异测试结论

- 全量单元测试：`python3 -m pytest -q -p no:cacheprovider tools` 全部通过（3668 passed, 1 xfailed）。
- 变异测试：
  - `tools.shadow.mutation_check_hook_models --jobs 3`：**10 / 10 KILLED (100%)**
  - `tools.live.mutation_check_hook_plan --jobs 3`：**13 / 13 KILLED (100%)**
  - `tools.live.mutation_check_engine --jobs 3`：**125 / 125 KILLED (100%)**
  - `tools.shadow.mutation_check_onchain_fee --jobs 3`：**20 / 20 KILLED (100%)**
- 默认关闭等价性：
  - `equiv_harness.py --flags off`：**7 个场景 0 差异**
  - `tools/shadow/equiv_check_onchain_fee.py`：**0 差异**
