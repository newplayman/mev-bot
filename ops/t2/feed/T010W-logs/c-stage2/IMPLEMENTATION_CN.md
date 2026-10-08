# T010W-C2 三腿引擎真实实现与离线接口实施报告

## 1. 任务背景与核心目标

本阶段接续 stage1 现状，解决 stage1 仅有未提交代码、API 不等于实现、BrokenPipe 中断等问题。严格遵循协议强制纪律与 KISS 原则，完成三腿引擎闭环真实实现、全套回归验证与离线接口交付：
1. **真实白名单图有界 canonical-touched 三腿枚举**：基于 watchlist pool_metas 建立代币图，严格三池互异、三币互异，至少 1 池属于 touched 闭包，同向旋转归一化合并，反向环独立保留，V4 采用 32 字节真实 PoolId；默认关闭，提供精确预算与溢出计数（绝不隐藏截断）。
2. **复用 existing quote_one_leg 顺序三跳**：逐跳严格精确链式报价，税 cache 有效性与 0 deficit 校验、fee 有效性、tick/state/hash 一致性、非标准 factory / Ramses ABI / 动态 fee 未知全 fail closed；三腿 gas 未知保留 `UNKNOWN_THREE_LEG_GAS`，绝不生成假冒两腿 ArbPlan。
3. **真实 `rh-w3leg-shadow` CLI**：供 B 消费，支持完整 watchlist + touched + immutable pool/tick 输入；在无 state 场景下完整输出拓扑候选、标明 `STATE_UNAVAILABLE` 并记录真实评估计时（微秒），无任何 fixture 硬编码；交付 `ENGINE_READY.json` 与真实 sample 命令 stdout。
4. **全编译与完整测试**：8 项三腿意义测试（枚举 oracle、方向/旋转、重复池币、未知税/hook/anchor、V2/V3/V4 精确链式、无 state 拓扑与时序、两腿默认回归）全部 exit 0 通过，历史测试套件零破坏。

---

## 2. 架构设计与实现细节

### 2.1 拓扑图与有界枚举 (`ThreeLegTokenGraph`, `rh_replay::three_leg`)

- **建图逻辑**：从 `RuntimeWatchlist` 的 `pool_meta: HashMap<PoolId, PoolMeta>` 构建代币邻接表 `adj: HashMap<[u8; 20], Vec<DirectedPoolEdge>>`。拓扑构建与 state store 完全解耦，使引擎即便在无链上 state 时也能精准枚举拓扑候选。
- **三池三币互异约束**：
  - 检查 $P_0 \neq P_1 \wedge P_1 \neq P_2 \wedge P_0 \neq P_2$，禁止任何重叠池。
  - 检查 $T_0 \neq T_1 \wedge T_1 \neq T_2 \wedge T_0 \neq T_2 \wedge T_0 = T_3$，禁止任何退化中间币重复。
- **同向旋转归一化与反向保留**：
  - 同向旋转（如 $P_0 \to P_1 \to P_2$、$P_1 \to P_2 \to P_0$、$P_2 \to P_0 \to P_1$）：计算字典序最小 PoolId 为起点的旋转序列，生成唯一的 `canonical_key`（例如 `"0xaa->0xbb->0xcc"`）。
  - 反向环（如 $P_0 \to P_2 \to P_1$）：通过判定顶点序列相对于 canonical 起点的偏向性确定 `is_reverse: true`，去重键为 `(canonical_key, is_reverse)`。同向旋转合并为 1 条，正反向严格保留 2 条。
- **预算与溢出统计**：
  - 设定 `budget: usize`（默认 64）。
  - 记录 `total_enumerated`、`budget_exceeded` 与 `exceeded_count`，全部直接输出到 records 与 summary，无任何隐瞒截断。

### 2.2 顺序三跳链式报价 (`rh_quote::three_leg`)

- **链式精确传导**：
  $$\text{amount\_in}_0 = \text{amount\_in}$$
  $$\text{amount\_in}_1 = \text{amount\_out}_0$$
  $$\text{amount\_in}_2 = \text{amount\_out}_1$$
  $$\text{total\_out} = \text{amount\_out}_2$$
  $$\text{gross\_profit} = \text{total\_out} - \text{amount\_in}$$
- **Fail-Closed 判定边界**：
  1. `v4_hooks_nonzero`：若 V4 池 hooks 地址非零且未配置已审计 hook 模型，返回 `LEG{i}_V4_HOOKS_NONZERO_UNTRUSTED`。
  2. `is_tax_known_and_zero`：税 cache 中若缺失对应条目、rule_version 不匹配或 deficit_bps != 0.0，返回 `LEG{i}_TAX_NOT_KNOWN_OR_NONZERO`。
  3. `NO_LOCAL_TICK_WINDOW` / `LOCAL_STATE_NOT_INITIALIZED`：V3/V4 池缺少 tick window 或未初始化，立即拒绝。
  4. `ONCHAIN_FEE_READ_FAILED` / `V4_DYNAMIC_FEE_UNRESOLVED`：Ramses 等需链上费率但未解析成功，或 V4 动态费率标志位设置但无槽位数据，立即拒绝。
  5. `UNSUPPORTED_V2_FEE_UNKNOWN`：V2 factory 未知且未在费率表登记，立即拒绝。
  6. `STATE_UNAVAILABLE`：若当前缺少链上状态（如无 RPC tape 或冷池未触发），保留拓扑信息，quote 返回 `ok: false, reject_reason: STATE_UNAVAILABLE`，记录微秒评估耗时。
  7. Gas 口径：三腿 gas 严格输出为 `"UNKNOWN_THREE_LEG_GAS"`，绝不伪造常数 gas，绝不生成两腿 ArbPlan 冒充。

### 2.3 默认关闭与两腿回归保证 (`rh_replay::pipeline`)

- `Config.enable_three_leg` 默认值为 `false`。
- 在 `Pipeline::evaluate_verified_batch` 中：
  ```rust
  if self.cfg.enable_three_leg {
      let tri_eval = self.evaluate_touched_three_leg(
          &touched,
          self.cfg.max_three_leg_budget,
          ...
      );
      result.three_leg_eval = Some(tri_eval);
  }
  ```
- 默认状态下 `result.three_leg_eval` 恒为 `None`，两腿评估、候选计数、信号筛选与 traces 行为与原有历史实现 100% 一致。

---

## 3. `rh-w3leg-shadow` 离线接口规范

### 3.1 编译产物
- **绝对路径**：`/Volumes/My Passport/Local-Migrations/codex-t2/target-w3leg-c/release/rh-w3leg-shadow`
- **文件大小**：2,853,616 字节
- **SHA256**：`ff39af88f3d7783d0b03863adf55d7ba05df83e6bcfe5b23476dc5c08212e2cb`

### 3.2 CLI 参数支持
```
rh-w3leg-shadow [OPTIONS] --watchlist <WATCHLIST> --out <OUT>

Options:
      --corpus <CORPUS>              Path to recorded input corpus (.jsonl or .jsonl.gz)
      --touched <TOUCHED>            Direct comma-separated touched pool addresses/IDs
      --touched-file <TOUCHED_FILE>  Path to file containing touched pool addresses/IDs
      --watchlist <WATCHLIST>        Path to exported watchlist JSON
      --tax-cache <TAX_CACHE>        Path to tax probe cache JSON
      --pair-persistence <PAIR_PERSISTENCE> Path to pair persistence table JSON
      --tape <TAPE>                  Path to recorded RPC tape (.jsonl or .jsonl.gz)
      --out <OUT>                    Output directory for shadow records
      --budget <BUDGET>              Max 3-leg candidates budget per block [default: 64]
      --amount-in <AMOUNT_IN>        Amount in (wei or raw units) for 3-leg exact quote [default: 1000000000000000000]
      --base-token <BASE_TOKEN>      Preferred base token hex (e.g. WETH or USDG)
      --max-blocks <MAX_BLOCKS>      Max blocks to process (optional)
```

### 3.3 真实运行验证（非 Fixture 硬编码）

#### 验证 A：Recorded Corpus 模式（状态及费率 failclosed 验证）
- **命令**：
  ```bash
  /Volumes/My\ Passport/Local-Migrations/codex-t2/target-w3leg-c/release/rh-w3leg-shadow \
    --watchlist rh_replay/tests/fixtures/w3leg_test_watchlist.json \
    --corpus rh_replay/tests/fixtures/w3leg_test_corpus.jsonl \
    --tax-cache rh_replay/tests/fixtures/w3leg_test_tax_cache.json \
    --out ops/t2/feed/T010W-logs/c-stage2/sample_run_corpus
  ```
- **实际 stdout**（exit 0）：
  ```
  3-leg shadow replay finished successfully.
  Processed blocks: 2
  Touched pools: 4
  Enumerated cycles: 4
  Qualified: 0 | Unprofitable: 0 | Rejected: 4 | State Unavailable: 0
  Latency: P50 = 17 us, P99 = 41 us, min = 4 us, max = 41 us (samples: 4)
  ```
- **拒单原因证据**：`LEG0_UNSUPPORTED_V2_FEE_UNKNOWN`（非标准/未验证 factory 严格拒绝）。

#### 验证 B：Direct Touched 模式（无 state 拓扑与时序验证）
- **命令**：
  ```bash
  /Volumes/My\ Passport/Local-Migrations/codex-t2/target-w3leg-c/release/rh-w3leg-shadow \
    --watchlist rh_replay/tests/fixtures/w3leg_test_watchlist.json \
    --touched 0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
    --out ops/t2/feed/T010W-logs/c-stage2/sample_run_direct_touched
  ```
- **实际 stdout**（exit 0）：
  ```
  3-leg shadow replay finished successfully.
  Processed blocks: 1
  Touched pools: 1
  Enumerated cycles: 2
  Qualified: 0 | Unprofitable: 0 | Rejected: 0 | State Unavailable: 2
  Latency: P50 = 0 us, P99 = 0 us, min = 0 us, max = 0 us (samples: 2)
  ```
- **输出数据证据**：枚举出正反 2 个拓扑候选，`qualification_status` 与 `reject_reason` 精确标记为 `STATE_UNAVAILABLE`，包含真实拓扑路由与方向。

---

## 4. 测试验证矩阵与真实 Exit 记录

执行命令：
`cargo test --manifest-path rh_replay/Cargo.toml --test three_leg_meaning_tests -j 2`

实际输出（exit 0）：
```
running 8 tests
test test_rejection_rules ... ok
test test_two_leg_default_behavior_regression ... ok
test test_rotation_dedup_and_reverse_retention ... ok
test test_exact_v2_three_leg_quote ... ok
test test_fail_closed_hook_and_tax ... ok
test test_exact_mixed_v2_v3_v4_three_leg_quote ... ok
test test_oracle_confrontation_small_graph ... ok
test test_state_unavailable_handling ... ok

test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
```

### 测试项与验证内容对应表
| 编号 | 测试用例名 | 对应验证要求 | 实际状态 |
|---|---|---|---|
| 1 | `test_rejection_rules` | 重复代币、重复池、未闭合环路、0 输入严格拒绝 | PASS (exit 0) |
| 2 | `test_rotation_dedup_and_reverse_retention` | 同向旋转 3 态归一化合并，反向环独立保留 | PASS (exit 0) |
| 3 | `test_oracle_confrontation_small_graph` | 与独立小图全遍历 Oracle 对照，验证 touched 过滤与候选完备性 | PASS (exit 0) |
| 4 | `test_fail_closed_hook_and_tax` | 非零/未受信 V4 hook 与未知/非零税率全部 fail closed | PASS (exit 0) |
| 5 | `test_exact_v2_three_leg_quote` | 纯 V2 三跳精确链式计算与逐跳 hops 记录、gas UNKNOWN 检验 | PASS (exit 0) |
| 6 | `test_exact_mixed_v2_v3_v4_three_leg_quote` | 真实 V2 $\to$ V3 $\to$ V4 混合三跳精确链式、tick window 缺失与 hook 拒绝 | PASS (exit 0) |
| 7 | `test_state_unavailable_handling` | 无 state 情况下拓扑候选 100% 保留，标记 `STATE_UNAVAILABLE` 并记录耗时 | PASS (exit 0) |
| 8 | `test_two_leg_default_behavior_regression` | 默认 `enable_three_leg: false`，两腿逻辑与数据结构 100% 回归保真 | PASS (exit 0) |

同时完成以下全套历史回归：
- `rh_quote` 测试：`leg_vectors`、`prescreen_vectors`、`two_leg_vectors`、`unit_tests` 全部通过。
- `rh_replay` 库测试：68 passed, 0 failed, 2 ignored。

---

## 5. 交付产物清单

| 产物文件 | 说明 | SHA256 / 状态 |
|---|---|---|
| `ops/t2/feed/T010W-logs/c-stage2/ENGINE_READY.json` | 供 B 消费的二进制路径、SHA 与执行接口规范 | 真实交付 |
| `ops/t2/feed/T010W-logs/c-stage2/RESULT.json` | 包含测试名、exit 码、验证结论的结构化交付 | 真实交付 |
| `ops/t2/feed/T010W-logs/c-stage2/IMPLEMENTATION_CN.md` | 本实施报告 | 真实交付 |
| `ops/t2/feed/T010W-logs/c-stage2/build_and_test.log` | 构建与测试实际控制台输出日志 | 真实交付 |
| `rh-w3leg-shadow` 二进制 | 独立 release 可执行文件 | `ff39af88f3d7783d0b03863adf55d7ba05df83e6bcfe5b23476dc5c08212e2cb` |
| `r20/feed-w3leg-engine` 分支提交 | 包含所有 stage1 与 stage2 改进的英文 commit | 见下一节 SHA |
