# T010W-A3 集成准备与独立源码/测试验收报告

## 1. 源码版本与工作树核验事实表

本轮任务严格遵循协议纪律与 KISS 原则，在独立集成工作树中完成多分支合并、全套实机独立构建、全量测试复跑及深度架构代码审计。

### 1.1 各源工作树真实状态与 HEAD 绑定

| 模块 | 分支名 / 工作树路径 | 初始 HEAD SHA | 当前工作区状态 | 最终关联 HEAD SHA | 说明 |
|---|---|---|---|---|---|
| **A 设计** | `r20/feed-w3leg-design`<br>`.../wt-feed-w3leg-a` | `c6220ddc` | clean | `2c4e8ee9` | 提交了 `docs/RESULT.json` 中的 `git_head_sha` 绑定修正（c6220ddc） |
| **B 回放** | `r20/feed-w3leg-replay`<br>`.../wt-feed-w3leg-b` | `5c854f22` | clean | `5c854f22` | 保持不变，包含回放工具、事实表适配与图发现工具 |
| **C 引擎** | `r20/feed-w3leg-engine`<br>`.../wt-feed-w3leg-c` | `7ead458b` | clean | `7ead458b` | 阶段 2 交付的真实三腿引擎、链式报价与 shadow CLI |
| **C3 safe** | `r20/feed-w3leg-safe`<br>`.../wt-feed-w3leg-safe` | `7ead458b` | clean | `7ead458b` | 检查未见新的提交，`SOURCE_READY.json` 不存在 |
| **集成树 (int)** | `r20/feed-w3leg-int`<br>`.../wt-feed-w3leg-int` | `7ead458b` (起步基准) | clean | `924989ed` | 合并 A 与 B 后的定稿集成提交 |

### 1.2 合并过程与冲突分析

1. **合并 B 分支 (`5c854f22`)**：
   - 执行命令：`git merge 5c854f22`
   - 合并结果：Fast-forward 之外的自动合并（ORT 策略），新增 12 个文件（包括 `tools/w3leg_replay/`、`tests/test_w3leg_replay.py`、`CORPUS_INTERIM.md` 等），**零冲突**。
2. **合并 A 分支 (`2c4e8ee9`)**：
   - 执行命令：`git merge 2c4e8ee9`
   - 合并结果：ORT 策略自动合并，新增 6 个文件（包括 `docs/THREE_LEG_ENGINE_DESIGN_CN.md`、`docs/integration-contract.json`、`scratch_verify.py` 等），**零冲突**。
3. **物理零冲突原因**：
   - A 模块专注于顶层设计规格与合约审计 (`docs/`)；
   - B 模块专注于离线回放与事实表抽取脚本 (`tools/w3leg_replay/`, `tests/test_w3leg_replay.py`)；
   - C 模块专注于底层 Rust 引擎核心计算 (`rh_quote/src/three_leg.rs`, `rh_replay/src/three_leg.rs`, `rh_replay/src/bin/w3leg_shadow.rs`)。
   - 三方修改的代码物理路径完全正交，无重叠文件。
4. **语义与运行纪律约束（默认关闭与零发送）**：
   - **默认关闭**：`Config.enable_three_leg` 默认设定为 `false`。在 `Pipeline::evaluate_verified_batch` 中，若未显式开启该配置，`three_leg_eval` 恒为 `None`，两腿主路径的候选评估、信号构建与 traces 行为保持 100% 原始状态，零旁路开销。
   - **零发送**：`rh-w3leg-shadow` 仅为本地离线 CLI 工具，无任何 RPC 写方法调用、无以太坊私钥加载、无网络发送模块；B 回放工具为纯离线分析 Python 脚本；完全杜绝任何未授权广播。
   - **防擅自扩大白名单**：不支持或未经验证的 DEX 协议（如非标准 Ramses uint24 ABI、未审计 V4 hook）全部实施硬编码 Fail-Closed 拦截，不向生产 watchlist 引入任何新池。

---

## 2. 独立技术深度审计（第一性原理剖析）

不盲从 C 报告的文字声明，对其核心代码进行独立第一性原理剖析与计算核验。

### 2.1 实际枚举 Oracle 与 CPU 边界（“只截 output 但仍全枚举”）

- **代码实现位置**：`rh_replay/src/three_leg.rs` 中的 `ThreeLegTokenGraph::enumerate_touched_cycles`。
- **算法流程**：
  ```rust
  let mut seen_canonical: BTreeSet<(String, bool)> = BTreeSet::new();
  let mut collected: Vec<ThreeLegCandidateRoute> = Vec::new();
  for p_touch in valid_touched {
      for (start_tok, mid_tok) in directions {
          for edge1 in edges_from_mid {
              for edge2 in edges_from_end {
                  // ... 检查三池互异、三币互异、闭环 ...
                  if seen_canonical.insert(dedup_key) {
                      total_count += 1;
                      if collected.len() < budget {
                          collected.push(final_candidate);
                      }
                  }
              }
          }
      }
  }
  ```
- **关键缺陷剖析**：
  1. **下游报价有界，图遍历无界**：`collected` 列表在达到 `budget`（默认 64）后停止压入，使得下游 `quote_three_leg_exact` 的精确数学计算次数严格限制在 $\le \text{budget}$ 次（微秒级有界）。
  2. **外层搜索无 early-stop**：尽管 `collected.len() == budget`，三重循环**不会中断**，依然遍历完每一个 touched 池、每一个邻接边、构造格式化字符串 `format!("{}->{}->{}", ...)` 并在 `BTreeSet` 中进行 $O(\log N)$ 的插入与比较，仅为了计算 `total_count` 和 `exceeded_count`。
  3. **计算量推导**：
     设触及池数量为 $K$（$K \le |V_{\text{touched}}|$），相关代币的平均连接度为 $\bar{d}$（每个代币相连的池子数量）。图遍历的组合搜索复杂度为 $O(2 \cdot K \cdot \bar{d}^2)$。
     - 在当前微基准小图（$K = 4, \bar{d} \le 3$），最大搜索步数 $2 \times 4 \times 9 = 72$，CPU 耗时 $< 0.1\text{ ms}$；
     - 若在全网白名单稠密子图（例如涉及 WETH/USDC/USDT 等核心枢纽币，$\bar{d} \approx 25$），当单块 $K = 10$ 时，内部循环将达到 $2 \times 10 \times 25^2 = 12,500$ 次；伴随 1.25 万次堆内存字符串分配与 BTreeSet 查找，CPU 耗时可能激增至数毫秒，破坏块末评估的硬实时边界。
  4. **审计判定**：**OUTPUT_BOUNDED_ONLY**。引擎当前的 CPU 保护是半程的，仅截断了输出候选数，未在图搜索层设置硬遍历预算（例如超过 `max_traversal_steps` 时直接退出）。

### 2.2 确定性（Determinism）与跨运行稳定性

- **代码实现位置**：`rh_replay/src/three_leg.rs` 中的 `ThreeLegTokenGraph::build`。
- **关键缺陷剖析**：
  1. `valid_touched` 数组在进入搜索前执行了 `valid_touched.sort()`，保证了起点池的遍历顺序确定。
  2. 但在 `ThreeLegTokenGraph::build` 构建邻接表时：
     ```rust
     pub fn build(pool_metas: &HashMap<PoolId, PoolMeta>) -> Self {
         let mut adj: HashMap<[u8; 20], Vec<DirectedPoolEdge>> = HashMap::new();
         for (pid, meta) in pool_metas { ... adj.entry(t0).or_default().push(...); }
     }
     ```
     `pool_metas` 是标准库 `HashMap`，其默认哈希种子（RandomState）在每次进程启动时是随机生成的。
     因此，`adj.get(&mid_tok)` 中的 `Vec<DirectedPoolEdge>` 元素排列顺序，取决于 `HashMap` 的内部迭代顺序！
  3. **后果**：当候选环路总数 $N > \text{budget}$ 时，被收集进入前 `budget` 个名额的具体候选环路，可能因进程重启或在不同机器上运行而出现**随机置换**！这直接违背了离线回放“可确定性重现（deterministic replay）”的硬性铁律。
  4. **修复要求**：在 `build` 完成后，必须显式对每一个代币的 `adj` 向量按 `(edge.pool, edge.to_token)` 进行字典序排序。

### 2.3 税 Cache 两侧与 TTL 时效性

- **代码实现位置**：`rh_quote/src/three_leg.rs` 第 122–129 行。
- **事实分析**：
  ```rust
  for i in 0..3 {
      let meta = pools[i];
      let in_tok = tokens[i];
      if !is_tax_known_and_zero(in_tok, meta) {
          return ThreeLegQuoteResult { reject_reason: Some(format!("LEG{}_TAX_NOT_KNOWN_OR_NONZERO", i)), .. };
      }
  }
  ```
- **关键缺陷剖析**：
  1. **单侧输入代币检查**：循环逐跳检查了 $T_0, T_1, T_2$ 作为输入代币（in_tok）时的税率情况。但是，某些代币在从池中转出给调用者（Transfer out / Sell）时存在独立的出币税。代码未对每跳的 `token_out` 针对该池 recipient 实施出币税核验。
  2. **完全缺失 TTL 机制**：`TaxCache` 的内存结构中仅检查 `rule_version == 1 && deficit_bps == 0.0`，无任何采集时间戳、无 TTL（Time-To-Live）有效期衰减逻辑。若某个代币在链上更新了合约逻辑或费率，陈旧的 0 deficit 缓存将永久生效，造成击穿。

### 2.4 状态 Epoch / Hash 因果锚点

- **代码实现位置**：`rh_replay/src/bin/w3leg_shadow.rs` 与 `rh_replay/src/pipeline.rs`。
- **事实分析**：
  1. CLI 在 `corpus` 模式下，将整个 batch 的日志通过 `buffer.seal_offline` 密封并注入 `Pipeline`。
  2. 评测是在 `pl.evaluate_verified_batch(batch)` 之后调用 `pl.evaluate_touched_three_leg`，此时池状态已被当前块日志推进，状态因果锚点为 **BLOCK_FINAL**（块末状态）。
  3. **状态因果一致性隐患**：`evaluate_touched_three_leg` 在检查三池状态时，仅检查了 `self.store.states.get(&route.pools[i]).is_some()`，**完全没有核验 `state.block_number == current_block`**！若环路中某 1~2 个池子在当前块未发生任何交易，引擎将直接混用旧块（甚至是数百块之前）的陈旧状态，导致报价计算的物理状态基底不同步。

### 2.5 CLI Anchor 与 Latency 口径对账

- **数据对比**：
  - `rh-w3leg-shadow` 输出：`Latency: P50 = 9 us, P99 = 73 us, min = 6 us, max = 73 us`。
  - 实盘/前向影子延迟（T-002 / T-006）：P50 = 17.8 ms，P95 = 155 ms。
- **数值与物理含义对账**：
  - **差值计算**：$17.8\text{ ms} = 17,800\text{ }\mu\text{s}$，相差约 **1,977 倍**（两数量级以上）。
  - **原因剖析**：CLI 中的测量打点是 `eval_start = Instant::now()`，仅包裹了单个候选路径的 `quote_three_leg_exact` 纯 CPU 数学运算（微秒级单核算法耗时）。
  - **严禁混淆**：微秒级算法耗时**绝非**端到端提前量或实盘系统响应时延！实盘时延涵盖网络帧接收、WebSocket 消息解码、ArbOS 内部交易顺序前缀推进、系统状态预取及发单签名上链。不能将微秒级算法耗时挪用为“我方延迟充裕”的论据。

---

## 3. 全套测试实测重跑与证据汇总

彻底补齐此前缺失的构建日志与完整套件 stdout，所有测试均在本地独立完成，真实 exit 0。

```
=== 测试执行汇总 ===
1. rh_replay::three_leg_meaning_tests: 8 / 8 passed (exit 0)
2. rh_replay --lib:                    68 passed, 0 failed, 2 ignored (exit 0, 用时 123.59s)
3. rh_quote:                           12 / 12 passed (exit 0, 涵盖 4 个测试套件)
4. tests/test_w3leg_replay.py:         9 / 9 passed (exit 0, 用时 0.02s)
5. rh-w3leg-shadow (CLI 真实运行):     2 种模式全部 exit 0
```

### 3.1 `rh_replay::three_leg_meaning_tests`（8 项三腿意义测试）
- **命令**：`cargo test --manifest-path rh_replay/Cargo.toml --test three_leg_meaning_tests`
- **结果**：`test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s`，**Exit Code: 0**。
- **用例清单**：
  1. `test_rejection_rules` (PASS)
  2. `test_two_leg_default_behavior_regression` (PASS)
  3. `test_rotation_dedup_and_reverse_retention` (PASS)
  4. `test_exact_v2_three_leg_quote` (PASS)
  5. `test_fail_closed_hook_and_tax` (PASS)
  6. `test_exact_mixed_v2_v3_v4_three_leg_quote` (PASS)
  7. `test_oracle_confrontation_small_graph` (PASS)
  8. `test_state_unavailable_handling` (PASS)

### 3.2 `rh_replay --lib`（68 项历史库回归测试）
- **命令**：`cargo test --manifest-path rh_replay/Cargo.toml --lib`
- **结果**：`test result: ok. 68 passed; 0 failed; 2 ignored; 0 measured; 0 filtered out; finished in 123.59s`，**Exit Code: 0**。
- **证据文件**：`ops/t2/feed/T010W-logs/a-stage3/rh_replay_lib_tests.log`。
- **说明**：2 个 ignored 用例分别为微基准和合成压测，与生产逻辑无关；历史 68 项核心逻辑（包括 block_batch、pipeline 块末结算、bprime 去重规则、pyrandom 对应等）全部通过，零破坏。

### 3.3 `rh_quote`（12 项报价库全套测试）
- **命令**：`cargo test --manifest-path rh_quote/Cargo.toml`
- **结果**：全套通过，**Exit Code: 0**。
  - `leg_vectors.rs`: 1 passed
  - `prescreen_vectors.rs`: 1 passed
  - `two_leg_vectors.rs`: 1 passed
  - `unit_tests.rs`: 9 passed（涵盖 `test_direction_constant`, `test_prescreen_margin_usd`, `test_clamp_tick_window`, `test_two_leg_v2_to_v3_ok` 等）
- **证据文件**：`ops/t2/feed/T010W-logs/a-stage3/rh_quote_tests.log`。

### 3.4 `test_w3leg_replay.py`（9 项 Python 离线回放测试）
- **命令**：`PYTHONPATH=. pytest tests/test_w3leg_replay.py`
- **结果**：`9 passed in 0.02s`，**Exit Code: 0**。
- **证据文件**：`ops/t2/feed/T010W-logs/a-stage3/python_replay_tests.log`。

### 3.5 二进制独立编译与真实运行检验
- **二进制产物**：`/Volumes/My Passport/Local-Migrations/jobs2/target-w3leg-int/release/rh-w3leg-shadow`
- **文件体积**：2,853,712 字节
- **SHA256**：`2f970619edf3754dfe8db220406f49c13ce1d3e5cfd0a765a1a7d7d334b9de4c`
- **真实运行 A（Recorded Corpus 模式）**：
  - 处理区块：2 个；触及池：4 个；枚举环路：4 个；拒绝：4 个（因非标准 V2 工厂费率未知被 Fail-Closed 拦截）；合格：0。
  - 时延统计：P50 = 9 $\mu$s, P99 = 73 $\mu$s。**Exit Code: 0**。
- **真实运行 B（Direct Touched 模式）**：
  - 处理区块：1 个；触及池：1 个；枚举环路：2 个（正反向拓扑）；状态缺失：2 个；合格：0。
  - 时延统计：P50 = 1 $\mu$s, P99 = 1 $\mu$s。**Exit Code: 0**。

---

## 4. C3 独立安全树修补核验与冻结集成基准

- **核验对象**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-safe`。
- **核验时间**：2026-10-09 00:16 (UTC 16:16)。
- **事实记录**：
  - 检查该目录下无 `SOURCE_READY.json`；
  - 该工作树 HEAD 仍停留在 `7ead458b`；
  - 判定：**C3 修补尚未就绪**。
- **裁决**：
  严格遵循用户指令“不空等或假称已合，先交冻结集成 SHA/独验报告”。本集成报告正式冻结当前合并定稿提交为：
  **`924989ed53d491a061a545a667e0cd02642798ac`**。

---

## 5. 节点影子只写数据要求与排程准入规范（仅规范，不运行）

本阶段严格执行离线纪律，不启动任何节点进程。

### 5.1 节点影子前向模拟数据要求
1. **完整三池 Getter 与 Tick Window**：
   - 对于 V3/V4 池，仅有 slot0 无法闭合三跳精确报价，必须具有同 hash 下跨度 $\ge 120$ ticks 的已初始化 Tick Window 镜像。
2. **三元组代币输入顺序对齐**：
   - 必须基于链上实际事件的 `token0/token1` 严格还原每跳的入出代币。
3. **真实可盈利块及延续性追溯**：
   - 需要 $qb$ 块触发及 $qb+1 / qb+2$ 块末状态，用于衡量三腿获利机会的跨块持续性，避免单点虚假瞬态。

### 5.2 本机 Nitro 8548 入口与严令禁区
- **严禁外部 Feed 直连**：严格遵守【紧急禁令】，严禁直连 `feed.mainnet.chain.robinhood.com`，严禁使用代理、更变 IP 或 IPv6。
- **只读本机入口**：所有影子数据源必须且仅能来自本机已存在的 Nitro 8548 RPC（`eth_subscribe logs`, `newHeads`, 或本地只读 Tape 回放）。
- **进程权限限制**：影子进程必须以 `nice 19` 低优先级运行，无签名私钥，仅写输出日志至外置盘。

### 5.3 主脑排程需求与健康护栏
- **排程顺位**：必须排在 `t2-p4` 节点闸门之后；
- **P4_WINDOW 互斥**：若节点检测到 `/data/census_work/P4_WINDOW` 存在，所有影子任务必须立即主动退出；
- **健康护栏**：若节点 head lag 落后超过 1 秒，立即中止并告警。

### 5.4 Fork 协议支持边界与 Fail-Closed 铁律
- **Ramses 等非标准 Fork**：已知 Ramses slot0 第 6 字段为 `uint24`（50000），标准 Uniswap V3 为 `uint8`。在缺少独立重编译且审计的 ABI 适配之前，**必须严格 Fail-Closed 拒绝**，严禁伪装为标准池。
- **未审计 V4 Hooks**：若 V4 池 hooks 地址非零且无离线审计白名单，**必须严格拒绝**。
- **严禁擅自扩大生产白名单**：在未取得主脑明确授权前，白名单仅维持当前现有验证集合。
