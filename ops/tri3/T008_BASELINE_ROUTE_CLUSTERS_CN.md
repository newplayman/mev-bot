# T008 新基线52计划按路线时间聚类与规范目标状态重叠图审计（主验与交付）

## 1. 核心任务背景与方法论边界

本项普查针对当前实际 52 个基线套利计划（共 104 次离线模拟调用，每个计划配对 q1 offset=1 与 q2 offset=2）进行微观结构剖析。区别于此前的统计方法：
1. **非全局到达桶（Not global arrival-bucket old R）**：不将所有计划混入全局时间窗口，而是以实际路线（Route）为单元进行严格的时间聚类与序列间隙测量。
2. **非配对单点矩阵（Not paired U）**：不局限于孤立的 q1→q2 状态转移，而是深入到各路线在链上目标区块上的物理资源争夺。
3. **非单最佳场景（Not J one-best scenario）**：不预设每个末态仅能选取一个理论最优解，而是构建全量计划的目标状态资源重叠图（Overlapping Canonical Targetstate Graph）。

> **判据与审计声明**：
> 1. 脚本禁止预先写死任何结论性句子，所有结论句均由判据变量与数值计算动态拼装。
> 2. 结论为负是可接受、甚至预期的结果，不进行任何粉饰。
> 3. 禁止使用形容词替代计算，所有对比必须附带具体数值与差值；无法折算时明确说明原因。
> 4. 显式执行判据退化（Degeneracy Audit）：对于样本数 $n < 5$ 的档位或分量，显式标记为 `DEGENERATE` 并隔离出总裁决。

---

## 2. 源码验证与三源哈希清单

源码依据提交 `9c6884f0f1c923ffa84c197da8913b9856125939`（`source_commit`）。
对 9c 提交中涉及 ABI 解析与调度的三个核心源文件，通过 `git show` 提取实际内容并计算其真实 bytes SHA-256 哈希清单：

| 源码文件路径 | Git Commit | 文件大小 (Bytes) | 真实 SHA-256 校验码 |
|---|---|---:|---|
| `rh_plan/src/leg.rs` | `9c6884f0f1c923ffa84c197da8913b9856125939` | 3,834 | `84694d136632629a48d2675ee66c5d63c3beeeea967bea75cd2a067f6946fe10` |
| `rh_plan/src/plan.rs` | `9c6884f0f1c923ffa84c197da8913b9856125939` | 28,362 | `daad0bc09852fd0b52affb9e3bc8d31bc9eb2bb03dcb4de0ce87a8150e35d44b` |
| `rh_engine/src/canonical_batch.rs` | `9c6884f0f1c923ffa84c197da8913b9856125939` | 57,840 | `8a4891975cede7d40af931eeffe004887167c8c28de13583c6e95bde3fc33767` |

- **Keccak-256 严苛性保证**：移除缺失 Crypto 库时用 SHA-256 冒充 Keccak 的降级分支，若无真实 Keccak 实现则严格抛出 `DENIED_KECCAK_MISSING` 异常。当前环境中由 `Crypto.Hash.keccak` 正确计算 256-bit EVM 池哈希，且解码出的所有 V4 `pool_id` 均与 public candidate orders 中声明的 guards poolId 100% 吻合比对通过。
- **Raw Skipped 严苛验证**：对于 `ArbSkipped` 调用，不再二选一盲目标记为 S，而是逐笔强校验其单条事件日志中的已知执行器地址（`0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`）、Topic0（`0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad`）以及 128 字符（64 字节）严格数据长度；非 E 且非合规 S 的未知 outcome（如回滚或空值）一律拒绝。

---

## 3. 候选时间来源与双列路线统计（Directed 14 vs Unordered 12）

### 3.1 真实候选墙钟时间与模拟计时严格解耦
- **候选单生成墙钟**：每个计划的真实发现时间严格来自 `shadow_candidates.jsonl` 中 `plan_built.candidate_order.detected_at_utc`，通过 `candidate_seq`、`order_id` 与 `quote_block` 三元要素精确 join。
- **模拟执行计时**：原 `fillsim.jsonl` 中的 `head_received_monotonic_ns`、`simulation_issued_monotonic_ns`、`simulation_completed_monotonic_ns` 正式标记为 `simulation_timing_ns` 标签，严禁冒充候选单真实墙钟。
- **单单独立定价**：对于 WETH 计价资产，严格采用每笔 public candidate order 自身记录的 `eth_price_usd_used`（范围在 2576.81 ~ 2579.53 之间变化），禁止使用静态 2578 表兜底；若未映射价格则显式拒绝。

### 3.2 有向路径（Directed 14）与无向池对（Unordered 12）双列展示
定向路线与无向池对分母严格独立（均以总计划数 52 为分母），双列互不混淆：

#### (A) 14 条定向路线（Directed Routes, leg_a -> leg_b）
| 路线序号 | 定向路线标识 (leg_a -> leg_b) | 计划数 | 占比 (分母52) | 退化状态 ($n < 5$) | 包含计划序号 (candidate_seq) |
|---|---|---:|---:|---|---|
| R01 | `v3:0x51b6ca77deae9f17c1d89edfb301ae50053c57a5->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 14 | 26.92% | VALID ($n=14 \ge 5$) | 5, 6, 7, 10, 15, 16, 18, 19, 20, 21, 41, 48, 49, 50 |
| R02 | `v3:0x9990de5a2eadfa50112077dae6630864d29ac309->v3:0x51b6ca77deae9f17c1d89edfb301ae50053c57a5` | 8 | 15.38% | VALID ($n=8 \ge 5$) | 23, 29, 30, 31, 32, 33, 34, 35 |
| R03 | `v4:0x72a76ad7183da5c6eee76138c123d12883b980f8af0180535c7909a4d581c8d8->v3:0xf2a0be59ab76b96f957bd5e5b967f2b75e8db269` | 7 | 13.46% | VALID ($n=7 \ge 5$) | 36, 37, 40, 42, 43, 44, 45 |
| R04 | `v2:0x8018ee3ad3c0321be0e69536733cd28e29564dd4->v3:0x51b6ca77deae9f17c1d89edfb301ae50053c57a5` | 6 | 11.54% | VALID ($n=6 \ge 5$) | 24, 25, 26, 27, 28, 51 |
| R05 | `v3:0x10cc6bd38112cac182db90b6a71d8bb5939526ba->v4:0xcfe929e50bfb073bd97567951f706d5ede443cc4ef3dcf736f98345d8303be39` | 3 | 5.77% | DEGENERATE ($n=3 < 5$) | 2, 3, 4 |
| R06 | `v4:0x72a76ad7183da5c6eee76138c123d12883b980f8af0180535c7909a4d581c8d8->v4:0x4be9657ec9002e528f4f17a5c43edc525a07f888f7b180c2afbf75e096c4f38a` | 3 | 5.77% | DEGENERATE ($n=3 < 5$) | 13, 38, 39 |
| R07 | `v3:0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0->v3:0x18ab375abb1891f998fb6e342613b339e8752486` | 2 | 3.85% | DEGENERATE ($n=2 < 5$) | 8, 9 |
| R08 | `v2:0x8018ee3ad3c0321be0e69536733cd28e29564dd4->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 2 | 3.85% | DEGENERATE ($n=2 < 5$) | 14, 17 |
| R09 | `v3:0x51b6ca77deae9f17c1d89edfb301ae50053c57a5->v2:0x8018ee3ad3c0321be0e69536733cd28e29564dd4` | 2 | 3.85% | DEGENERATE ($n=2 < 5$) | 46, 47 |
| R10 | `v4:0x3b0cbf0603ecc67b5fc9bb4fbb6ac9e08d3b2f406b63d1662a36063a7fe5e866->v3:0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` | 1 | 1.92% | DEGENERATE ($n=1 < 5$) | 1 |
| R11 | `v4:0xcfe929e50bfb073bd97567951f706d5ede443cc4ef3dcf736f98345d8303be39->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 1 | 1.92% | DEGENERATE ($n=1 < 5$) | 11 |
| R12 | `v3:0x50e43b43a8ee1e07e0ac978e92adff7dfbfb88e7->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 1 | 1.92% | DEGENERATE ($n=1 < 5$) | 12 |
| R13 | `v3:0x9990de5a2eadfa50112077dae6630864d29ac309->v2:0x0310ea1560b9f6dd55e8db1c5f80bd506dafc116` | 1 | 1.92% | DEGENERATE ($n=1 < 5$) | 22 |
| R14 | `v3:0xe2c12a7379706a291cadaaec1d22458be2f7239d->v4:0x9615c6678b519376b6603f33925985288590a9e99fa99e50255651aff6c378ac` | 1 | 1.92% | DEGENERATE ($n=1 < 5$) | 52 |

#### (B) 12 条无向池对（Unordered Pool Routes, pool_A <-> pool_B）
| 无向序号 | 无向池路线标识 | 计划数 | 占比 (分母52) | 退化状态 ($n < 5$) | 对应有向路径数 | 关联有向路线列表 |
|---|---|---:|---:|---|---:|---|
| U01 | `v3:0x51b6ca77deae9f17c1d89edfb301ae50053c57a5<->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 22 | 42.31% | VALID ($n=22 \ge 5$) | 2 | R01 (14单), R02 (8单) |
| U02 | `v2:0x8018ee3ad3c0321be0e69536733cd28e29564dd4<->v3:0x51b6ca77deae9f17c1d89edfb301ae50053c57a5` | 8 | 15.38% | VALID ($n=8 \ge 5$) | 2 | R04 (6单), R09 (2单) |
| U03 | `v3:0xf2a0be59ab76b96f957bd5e5b967f2b75e8db269<->v4:0x72a76ad7183da5c6eee76138c123d12883b980f8af0180535c7909a4d581c8d8` | 7 | 13.46% | VALID ($n=7 \ge 5$) | 1 | R03 (7单) |
| U04 | `v3:0x10cc6bd38112cac182db90b6a71d8bb5939526ba<->v4:0xcfe929e50bfb073bd97567951f706d5ede443cc4ef3dcf736f98345d8303be39` | 3 | 5.77% | DEGENERATE ($n=3 < 5$) | 1 | R05 (3单) |
| U05 | `v4:0x4be9657ec9002e528f4f17a5c43edc525a07f888f7b180c2afbf75e096c4f38a<->v4:0x72a76ad7183da5c6eee76138c123d12883b980f8af0180535c7909a4d581c8d8` | 3 | 5.77% | DEGENERATE ($n=3 < 5$) | 1 | R06 (3单) |
| U06 | `v3:0x18ab375abb1891f998fb6e342613b339e8752486<->v3:0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0` | 2 | 3.85% | DEGENERATE ($n=2 < 5$) | 1 | R07 (2单) |
| U07 | `v2:0x8018ee3ad3c0321be0e69536733cd28e29564dd4<->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 2 | 3.85% | DEGENERATE ($n=2 < 5$) | 1 | R08 (2单) |
| U08 | `v3:0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca<->v4:0x3b0cbf0603ecc67b5fc9bb4fbb6ac9e08d3b2f406b63d1662a36063a7fe5e866` | 1 | 1.92% | DEGENERATE ($n=1 < 5$) | 1 | R10 (1单) |
| U09 | `v3:0x9990de5a2eadfa50112077dae6630864d29ac309<->v4:0xcfe929e50bfb073bd97567951f706d5ede443cc4ef3dcf736f98345d8303be39` | 1 | 1.92% | DEGENERATE ($n=1 < 5$) | 1 | R11 (1单) |
| U10 | `v3:0x50e43b43a8ee1e07e0ac978e92adff7dfbfb88e7<->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 1 | 1.92% | DEGENERATE ($n=1 < 5$) | 1 | R12 (1单) |
| U11 | `v2:0x0310ea1560b9f6dd55e8db1c5f80bd506dafc116<->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 1 | 1.92% | DEGENERATE ($n=1 < 5$) | 1 | R13 (1单) |
| U12 | `v3:0xe2c12a7379706a291cadaaec1d22458be2f7239d<->v4:0x9615c6678b519376b6603f33925985288590a9e99fa99e50255651aff6c378ac` | 1 | 1.92% | DEGENERATE ($n=1 < 5$) | 1 | R14 (1单) |

**退化统计**：
- 有向路径：14 条中有 4 条 VALID（占 35/52 = 67.31%），10 条 DEGENERATE（占 17/52 = 32.69%）。
- 无向池对：12 条中有 3 条 VALID（占 37/52 = 71.15%），9 条 DEGENERATE（占 15/52 = 28.85%）。

---

## 4. 逐路线离散观测间隙（块 Gap 与真实墙钟 Gap）

> **严格声明（Notice）**：
> 区块间隙（Block Gaps）与候选单生成墙钟间隙（Walltime Gaps）仅反映离线重放过程中捕获到的离散观测事件；
> **绝不能认证为全局连续覆盖（Continuous Coverage），也绝不能认证为无竞争状态。**

| 路线 | 计划数 | 观测区块跨度 | gap==1 次数 | gap>1 次数 | 最大块 gap | 最小墙钟 gap (s) | 最大墙钟 gap (s) |
|---|---:|---|---:|---:|---:|---:|---:|
| R01 | 14 | 82970173 ~ 82970555 (跨 382 块) | 6 次 | 7 次 | 276 块 | 0.999849 s | 276.002279 s |
| R02 | 8 | 82970205 ~ 82970222 (跨 17 块) | 6 次 | 1 次 | 2 块 | 0.999248 s | 2.000673 s |
| R03 | 7 | 82970225 ~ 82970236 (跨 11 块) | 4 次 | 2 次 | 3 块 | 1.000003 s | 2.999719 s |
| R04 | 6 | 82970206 ~ 82970702 (跨 496 块) | 4 次 | 1 次 | 489 块 | 0.999650 s | 489.006900 s |

---

## 5. 规范目标状态重叠图与25个连通分量审计

### 5.1 构图与资源定义
每个计划执行两笔调用（q1 与 q2），分别针对 `target_block_hash` 目标状态，并在两条 leg 上操作确切池子。
若两个计划在**同一个目标区块哈希**上操作了**同一个池子**，即共享资源：
$$\mathcal{S}(\text{plan}_1) \cap \mathcal{S}(\text{plan}_2) \neq \emptyset, \quad \text{其中 } \mathcal{S}(\text{plan}) = \{ (\text{target\_block\_hash}, \text{canonical\_pool}) \}$$
> **资源重叠本质说明**：
> 在同一个目标区块哈希共享池资源，是观察到的**物理状态空间重叠关系**；
> **这并不等于会互斥、竞争或阻断；更不能强制错开区块后声称能够消除遮蔽或流动性饿死**；
> **单个候选单构成的独立连通分量，也不证明其存在独立经济盈利机会**。

### 5.2 连通分量规模分布（经 Primary 独立核验无误）
52 个计划共构成了 **25 个独立的连通分量**，成员构成与主验独立判定 100% 吻合：
- **包含多个计划的重叠分量**：**13 个分量**，涵盖 40 个计划（占总计划数的 $40/52 = 76.92\%$）。
- **单计划独立分量**：**12 个分量**（占总计划数的 $12/52 = 23.08\%$）。
- **分量尺寸分布**：`{7: 1, 4: 1, 3: 7, 2: 4, 1: 12}`。
- **跨有向路线发生池碰撞的分量（Cross-Directed Collision）**：共 **6 个分量**（`comp_13`, `comp_05`, `comp_07`, `comp_11`, `comp_17`, `comp_08`）。
- **跨无向路线发生池碰撞的分量（Cross-Unordered Collision）**：共 **6 个分量**（同上 6 个）。
- **退化分量审计**：25 个分量中，有 24 个分量其计划数 $n < 5$（标记为 `DEGENERATE`）；仅 1 个分量（`comp_13`，包含 7 个计划）满足 $n \ge 5$。

### 5.3 关键分量按 Offset 独立核算表
> **固定态槽位条件毛利声明（Caveat）**：
> 下述毛利为独立固定态槽位（offset 1 与 offset 2 彻底分开）模拟下的**条件账（conditional gross）**；
> **绝不构成可实现的净现金（not realizable net cash）**。
> 两槽位简单相加仅为**非可实现的技术诊断指标（technical diagnostic combined）**；
> **未来的真实净利、联立执行结果及真实因果关系均为 UNKNOWN**。

| 分量 ID | 计划数 | 有向路线数 | 无向路线数 | 包含计划序号列表 | Offset 1 毛利 (USD) | Offset 2 毛利 (USD) | 技术诊断合计 (USD) | 退化状态 |
|---|---:|---:|---:|---|---:|---:|---:|---|
| **comp_13** | 7 | 2 | 2 | 27, 28, 29, 30, 31, 32, 33 | 4.833778 | 3.277629 | 8.111407 | **VALID ($n=7 \ge 5$)** |
| comp_19 | 4 | 1 | 1 | 42, 43, 44, 45 | 1.364364 | 0.953790 | 2.318154 | DEGENERATE ($n=4 < 5$) |
| comp_02 | 3 | 1 | 1 | 2, 3, 4 | 515.602788 | 0.000000 | 515.602788 | DEGENERATE ($n=3 < 5$) |
| comp_03 | 3 | 1 | 1 | 5, 6, 7 | 6.155096 | 6.141740 | 12.296836 | DEGENERATE ($n=3 < 5$) |
| **comp_05** | 3 | 3 | 3 | 10, 11, 12 | 13.294516 | 13.871480 | 27.165996 | DEGENERATE ($n=3 < 5$) |
| **comp_07** | 3 | 2 | 2 | 14, 15, 16 | 15.027288 | 15.027288 | 30.054576 | DEGENERATE ($n=3 < 5$) |
| comp_09 | 3 | 1 | 1 | 19, 20, 21 | 26.293620 | 16.074508 | 42.368128 | DEGENERATE ($n=3 < 5$) |
| **comp_11** | 3 | 2 | 2 | 23, 24, 25 | 2.118564 | 1.649365 | 3.767929 | DEGENERATE ($n=3 < 5$) |
| **comp_17** | 3 | 2 | 2 | 38, 39, 40 | 0.994882 | 1.137366 | 2.132248 | DEGENERATE ($n=3 < 5$) |
| comp_04 | 2 | 1 | 1 | 8, 9 | 0.992092 | 0.496046 | 1.488138 | DEGENERATE ($n=2 < 5$) |
| **comp_08** | 2 | 2 | 2 | 17, 18 | 8.981588 | 12.876029 | 21.857617 | DEGENERATE ($n=2 < 5$) |
| comp_16 | 2 | 1 | 1 | 36, 37 | 0.488982 | 0.488982 | 0.977964 | DEGENERATE ($n=2 < 5$) |
| comp_20 | 2 | 1 | 1 | 46, 47 | 0.287157 | 0.143578 | 0.430735 | DEGENERATE ($n=2 < 5$) |
| comp_01 | 1 | 1 | 1 | 1 | 0.000000 | 0.000000 | 0.000000 | DEGENERATE ($n=1 < 5$) |
| comp_06 | 1 | 1 | 1 | 13 | 0.667321 | 0.000000 | 0.667321 | DEGENERATE ($n=1 < 5$) |
| comp_10 | 1 | 1 | 1 | 22 | 0.000000 | 0.000000 | 0.000000 | DEGENERATE ($n=1 < 5$) |
| comp_12 | 1 | 1 | 1 | 26 | 0.590083 | 0.841688 | 1.431771 | DEGENERATE ($n=1 < 5$) |
| comp_14 | 1 | 1 | 1 | 34 | 0.212973 | 0.174555 | 0.387527 | DEGENERATE ($n=1 < 5$) |
| comp_15 | 1 | 1 | 1 | 35 | 0.000000 | 0.000000 | 0.000000 | DEGENERATE ($n=1 < 5$) |
| comp_18 | 1 | 1 | 1 | 41 | 0.414827 | 0.000000 | 0.414827 | DEGENERATE ($n=1 < 5$) |
| comp_21 | 1 | 1 | 1 | 48 | 0.000000 | 0.000000 | 0.000000 | DEGENERATE ($n=1 < 5$) |
| comp_22 | 1 | 1 | 1 | 49 | 0.000000 | 0.000000 | 0.000000 | DEGENERATE ($n=1 < 5$) |
| comp_23 | 1 | 1 | 1 | 50 | 0.000000 | 0.000000 | 0.000000 | DEGENERATE ($n=1 < 5$) |
| comp_24 | 1 | 1 | 1 | 51 | 0.000000 | 0.000000 | 0.000000 | DEGENERATE ($n=1 < 5$) |
| comp_25 | 1 | 1 | 1 | 52 | 0.000000 | 0.000000 | 0.000000 | DEGENERATE ($n=1 < 5$) |

---

## 6. 未来试验优先级启发式（Optional Observation Isolation Heuristic）

> **性质声明（Not a Performance Certificate）**：
> 下述优先级评分仅为观测探测隔离的可选启发式指导；
> **绝非性能保证证书，不能断言实施后可消除流动性竞争或饿死，也不能保证任何真实净利。**

1. **多路线冲突分量隔离（DECOUPLE_EXCLUSIVE_BLOCKS）**
   - 涉及分量：`comp_13` (7 plans, 2 routes)、`comp_05` (3 plans, 3 routes)、`comp_07` (3 plans, 2 routes)、`comp_11` (3 plans, 2 routes)、`comp_17` (3 plans, 2 routes)、`comp_08` (2 plans, 2 routes)。
   - 启发式建议：可选在试验中错开不同路线的注入区块，以便单独观察各路线的探测反应。
2. **同路线连续探测隔离（SPACED_TEMPORAL_TRIALS）**
   - 涉及分量：`comp_19` (4 plans)、`comp_02`、`comp_03`、`comp_09` (各 3 plans) 等。
   - 启发式建议：增大探测区块间隔步长。
3. **独立观测单点（INDEPENDENT_PROBE_CONFIRMED）**
   - 涉及分量：12 个单计划分量（`comp_01`, `comp_06`, `comp_10`, `comp_12`, `comp_14`, `comp_15`, `comp_18`, `comp_21`, `comp_22`, `comp_23`, `comp_24`, `comp_25`）。
   - 启发式建议：在样本中无状态交叠，可作为孤立探针参考。

---

## 7. 严苛反例与边界测试覆盖（13 项测试全部通过）

测试套件 `tools/chain_census/test_t008_baseline_route_clusters.py` 完整覆盖以下 13 项严苛反例场景，100% 通过（耗时 0.19s）：

1. **实际 52 计划基准完整性**：验证 52 计划、14 有向路线、12 无向路线、25 分量、13 多计划/12 单计划、6 跨有向/6 跨无向碰撞、SHA 匹配。
2. **路线观测间隙与退化通知**：验证 notice 字段与 gap 记录。
3. **`routeorderpermutation`**：严格区分有向路线 A->B 与 B->A；乱序输入时按 target_block 排序 q1/q2。
4. **`missinghash`**：目标区块哈希为空或缺失时严格抛出 ValueError。
5. **`duplicateconflict`**：单计划调用数非 2（如 3 次）时抛出异常。
6. **`targethashdiff`**：相同高度不同区块哈希严格归为不同状态节点。
7. **`sameblockdifferentroute`**：同高度但无共享池的不同路线保持隔离。
8. **`sharedpoolnotexactroute`**：异构路线共享池正确合并并报告跨路线数 $\ge 2$。
9. **`unknownoutcome_rejection`**：非 ArbExecuted / ArbSkipped 的 outcome（如 Reverted 或空）严格报错拒绝。
10. **`raw_s_fake_rejection`**：伪造的 ArbSkipped 日志（emitter 错误、Topic0 错误、数据长度非法）被逐笔拒绝。
11. **`different_candidate_prices_and_no_fallback`**：验证各计划使用自身独立的 `eth_price_usd_used`，严禁无价格时静态表兜底。
12. **`real_candidate_walltime_not_simtime`**：验证真实候选墙钟为 `candidate_detected_at_utc`（~1.79e9 s），与模拟计时（`simulation_timing_ns`）严格解耦。
13. **`missing_keccak_rejection`**：缺 Keccak 时严禁 SHA-256 冒充，确保 EVM Keccak-256 唯一正确性。

---

## 8. 交付文件校验与状态（Worker Delivery）

交付物存放于输出目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_baselineclusters/`

- `baseline_route_clusters.json`: 完整聚类与重叠图明细（含双列路线、offset 独立账、真实检测时间与模拟计时标签）
- `clusters_summary.json`: 汇总指标、退化隔离与动态拼装判据
- `worker_delivery.json`: 交付清单、测试结果与 SHA 记录
- 严格遵守规则：**未在输出目录写入任何 `primary_*` 文件**。
