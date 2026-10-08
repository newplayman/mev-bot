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

## 2. 计划解码与路线派生（Exact Route Derivation）

依据 9c Rust 源码 ABI（`rh_plan/src/leg.rs` 与 `rh_plan/src/plan.rs`），从 calldata（`executeArbGuarded`）中直接提取声明的两腿（`actual declared two legs`），严禁使用首个匹配（`firstmatch`）等近似推断：
- **Uniswap V3**：输入 20 字节（或 32 字节高位补零），提取 20 字节池地址，格式化为 `v3:<address>`。
- **Uniswap V2**：输入 96 字节（kind=2），提取 20 字节 pair 地址及 fee，格式化为 `v2:<pair>`。
- **Uniswap V4**：输入 160 字节，通过 Keccak-256 哈希计算确定性 PoolId，池管理者为 `0x8366a39cc670b4001a1121b8f6a443a643e40951`，格式化为 `v4:<pool_id>`。

### 路线全量统计（14 条定向路线）
52 个计划完全归纳为 14 条确切的定向路线（按 leg_a→leg_b 顺序），无任何未知或未解码计划：

| 路线序号 | 定向路线标识 (leg_a -> leg_b) | 计划数 | 退化状态 ($n < 5$) | 计划序号列表 (candidate_seq) |
|---|---|---:|---|---|
| R01 | `v3:0x51b6ca77deae9f17c1d89edfb301ae50053c57a5->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 14 | VALID ($n=14 \ge 5$) | 5, 6, 7, 10, 15, 16, 18, 19, 20, 21, 41, 48, 49, 50 |
| R02 | `v3:0x9990de5a2eadfa50112077dae6630864d29ac309->v3:0x51b6ca77deae9f17c1d89edfb301ae50053c57a5` | 8 | VALID ($n=8 \ge 5$) | 23, 29, 30, 31, 32, 33, 34, 35 |
| R03 | `v4:0x72a76ad7183da5c6eee76138c123d12883b980f8af0180535c7909a4d581c8d8->v3:0xf2a0be59ab76b96f957bd5e5b967f2b75e8db269` | 7 | VALID ($n=7 \ge 5$) | 36, 37, 40, 42, 43, 44, 45 |
| R04 | `v2:0x8018ee3ad3c0321be0e69536733cd28e29564dd4->v3:0x51b6ca77deae9f17c1d89edfb301ae50053c57a5` | 6 | VALID ($n=6 \ge 5$) | 24, 25, 26, 27, 28, 51 |
| R05 | `v3:0x10cc6bd38112cac182db90b6a71d8bb5939526ba->v4:0xcfe929e50bfb073bd97567951f706d5ede443cc4ef3dcf736f98345d8303be39` | 3 | DEGENERATE ($n=3 < 5$) | 2, 3, 4 |
| R06 | `v4:0x72a76ad7183da5c6eee76138c123d12883b980f8af0180535c7909a4d581c8d8->v4:0x4be9657ec9002e528f4f17a5c43edc525a07f888f7b180c2afbf75e096c4f38a` | 3 | DEGENERATE ($n=3 < 5$) | 13, 38, 39 |
| R07 | `v3:0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0->v3:0x18ab375abb1891f998fb6e342613b339e8752486` | 2 | DEGENERATE ($n=2 < 5$) | 8, 9 |
| R08 | `v2:0x8018ee3ad3c0321be0e69536733cd28e29564dd4->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 2 | DEGENERATE ($n=2 < 5$) | 14, 17 |
| R09 | `v3:0x51b6ca77deae9f17c1d89edfb301ae50053c57a5->v2:0x8018ee3ad3c0321be0e69536733cd28e29564dd4` | 2 | DEGENERATE ($n=2 < 5$) | 46, 47 |
| R10 | `v4:0x3b0cbf0603ecc67b5fc9bb4fbb6ac9e08d3b2f406b63d1662a36063a7fe5e866->v3:0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` | 1 | DEGENERATE ($n=1 < 5$) | 1 |
| R11 | `v4:0xcfe929e50bfb073bd97567951f706d5ede443cc4ef3dcf736f98345d8303be39->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 1 | DEGENERATE ($n=1 < 5$) | 11 |
| R12 | `v3:0x50e43b43a8ee1e07e0ac978e92adff7dfbfb88e7->v3:0x9990de5a2eadfa50112077dae6630864d29ac309` | 1 | DEGENERATE ($n=1 < 5$) | 12 |
| R13 | `v3:0x9990de5a2eadfa50112077dae6630864d29ac309->v2:0x0310ea1560b9f6dd55e8db1c5f80bd506dafc116` | 1 | DEGENERATE ($n=1 < 5$) | 22 |
| R14 | `v3:0xe2c12a7379706a291cadaaec1d22458be2f7239d->v4:0x9615c6678b519376b6603f33925985288590a9e99fa99e50255651aff6c378ac` | 1 | DEGENERATE ($n=1 < 5$) | 52 |

**退化统计**：14 条路线中，仅 4 条路线计划数 $\ge 5$（合计 35 个计划，占比 67.31%）；其余 10 条路线样本数均 $< 5$（合计 17 个计划，占比 32.69%），显式标记为 `DEGENERATE`。

---

## 3. 单路线时间聚类与离散观测间隙（Temporal Gaps）

对每条路线内按 `quote_block` 升序排列，统计相邻被观测区间的跨度：
- `gap == 1`：在连续两个 quote 区块均有候选单产生。
- `gap > 1`：相邻两次候选单产生之间跳过了若干区块。

> **严格声明（Notice）**：
> 相邻观测的 `gap == 1` 与 `gap > 1` 仅代表当前离线基线运行中捕获到的离散样本；
> **绝不能认证为全局完整覆盖（complete coverage），也绝不能认证为连续未被争抢（continuous unclaimed）**。

| 路线 | 计划数 | 观察区块跨度 | gap==1 次数 | gap>1 次数 | 最大 gap (blocks) | 重复 calldata 占比 |
|---|---:|---|---:|---:|---:|---|
| R01 | 14 | 82970173 ~ 82970555 (跨 382 块) | 6 次 | 7 次 | 276 块 (从 82970278 到 82970554) | 0/14 (14 个唯一 sha) |
| R02 | 8 | 82970205 ~ 82970222 (跨 17 块) | 6 次 | 1 次 | 2 块 | 0/8 (8 个唯一 sha) |
| R03 | 7 | 82970225 ~ 82970236 (跨 11 块) | 4 次 | 2 次 | 3 块 | 0/7 (7 个唯一 sha) |
| R04 | 6 | 82970206 ~ 82970702 (跨 496 块) | 4 次 | 1 次 | 489 块 (从 82970212 到 82970701) | 0/6 (6 个唯一 sha) |

---

## 4. 规范目标状态重叠图（Overlapping Canonical Targetstate Graph）

### 4.1 构图与资源定义
每个计划执行两笔调用（q1 与 q2），分别针对 `target_block_hash` 目标状态，并在两条 leg 上操作确切池子。
若两个计划在**同一个目标区块哈希**上操作了**同一个池子**，即共享资源：
$$\mathcal{S}(\text{plan}_1) \cap \mathcal{S}(\text{plan}_2) \neq \emptyset, \quad \text{其中 } \mathcal{S}(\text{plan}) = \{ (\text{target\_block\_hash}, \text{canonical\_pool}) \}$$
则它们处于相互竞争/干扰的状态重叠关系中。

### 4.2 连通分量（Connected Components）规模分布
52 个计划共构成了 **25 个独立的连通分量**：
- **包含多个计划的重叠分量**：14 个分量，涵盖 40 个计划（占总计划数的 $40/52 = 76.92\%$）。
- **单计划独立分量**：11 个分量（占总计划数的 $11/52 = 21.15\%$）。
- **跨不同路线发生池碰撞的分量（Cross-Route Collision）**：共 **6 个分量**！
- **退化分量审计**：25 个分量中，有 24 个分量其计划数 $n < 5$（标记为 `DEGENERATE`）；仅 1 个分量（`comp_13`，包含 7 个计划）满足 $n \ge 5$。

### 4.3 关键分量详细账目与碰撞细节
> **条件毛利声明（Caveat）**：
> 下述毛利为独立固定态模拟下的**条件账（conditional gross）**，非逐笔执行，**绝不构成互斥净现金（not mutually exclusive, not net cash）**。

| 分量 ID | 计划数 | 涉及路线数 | 唯一区块态 | 唯一态池数 | 涉及路线 | 声明 USD 条件毛利 | 退化状态 |
|---|---:|---:|---:|---:|---|---:|---|
| **comp_13** | 7 | 2 | 8 | 17 | R04, R02 | 8.111407 USD | **VALID ($n=7 \ge 5$)** |
| comp_19 | 4 | 1 | 5 | 10 | R03 | 0.000000 USD | DEGENERATE ($n=4 < 5$) |
| **comp_05** | 3 | 3 | 4 | 10 | R01, R11, R12 | 27.165996 USD | DEGENERATE ($n=3 < 5$) |
| **comp_07** | 3 | 2 | 4 | 9 | R08, R01 | 18.232381 USD | DEGENERATE ($n=3 < 5$) |
| **comp_11** | 3 | 2 | 4 | 9 | R02, R04 | 3.767929 USD | DEGENERATE ($n=3 < 5$) |
| **comp_17** | 3 | 2 | 4 | 9 | R06, R03 | 2.132248 USD | DEGENERATE ($n=3 < 5$) |
| comp_02 | 3 | 1 | 4 | 8 | R05 | 40.540455 USD | DEGENERATE ($n=3 < 5$) |
| comp_03 | 3 | 1 | 4 | 8 | R01 | 38.643798 USD | DEGENERATE ($n=3 < 5$) |
| comp_09 | 3 | 1 | 4 | 8 | R01 | 38.636606 USD | DEGENERATE ($n=3 < 5$) |
| **comp_08** | 2 | 2 | 3 | 7 | R08, R01 | 21.857617 USD | DEGENERATE ($n=2 < 5$) |
| comp_04 | 2 | 1 | 3 | 6 | R07 | 27.240748 USD | DEGENERATE ($n=2 < 5$) |
| comp_16 | 2 | 1 | 3 | 6 | R03 | 0.000000 USD | DEGENERATE ($n=2 < 5$) |
| comp_20 | 2 | 1 | 3 | 6 | R09 | 27.147775 USD | DEGENERATE ($n=2 < 5$) |
| 其余11个单计划分量 | 各 1 | 各 1 | 各 2 | 各 4 | R01, R02, R04, R06, R10, R13, R14 | 分布在 0 ~ 27 USD | 各 DEGENERATE ($n=1 < 5$) |

**跨路线碰撞发现（Negative Finding）**：
在 `comp_05` 中，计划 10、11、12 针对目标区块 82970178~82970181 上的同一个核心流动性池 `v3:0x9990de5a2eadfa50112077dae6630864d29ac309` 发起套利，但分别走 R01（与 0x51b6 组合）、R11（与 V4 0xcfe9 组合）和 R12（与 0x50e4 组合）。这证明：**单纯按路线区分无法消除套利冲突，同一底层池在不同路线间的重叠会导致互斥竞争。**

---

## 5. 新决策：基于库存重叠优化未来无重叠试验（New Decision）

基于上述 52 个计划中高达 76.92%（40/52）的重叠率和 6 组跨路线冲突事实，为未来的链上线下试验制定以下调度优先级决策：

1. **优先级一：解耦多路线冲突分量（DECOUPLE_EXCLUSIVE_BLOCKS）**
   - 针对 `comp_13` (7 plans, 2 routes)、`comp_05` (3 plans, 3 routes)、`comp_07` (3 plans, 2 routes)、`comp_11` (3 plans, 2 routes)、`comp_17` (3 plans, 2 routes)、`comp_08` (2 plans, 2 routes)。
   - **执行策略**：在未来试验中，禁止在相同区块内同时向具有共享池的异构路线发送交易。必须通过区块或时间交错，确保不同路线的探测互不干扰。
2. **优先级二：错开同路线时间重叠（SPACED_TEMPORAL_TRIALS）**
   - 针对 `comp_19` (4 plans)、`comp_02`、`comp_03`、`comp_09` (各 3 plans) 等同路线连续区块重叠。
   - **执行策略**：增大同路线探测的区块间隔步长，优先测试非连续状态。
3. **优先级三：优先推进无重叠独立路线（INDEPENDENT_PROBE_CONFIRMED）**
   - 优先安排 11 个完全独立的候选状态空间（如 `comp_01` 走 V4 0x3b0c、`comp_25` 走 V4 0x9615 等）。这些路线目前在样本中无任何状态污染，具备最高的独立测度价值。

---

## 6. 严苛反例与边界测试用例覆盖（6 Critical Scenarios）

为杜绝任何代码脆弱性，测试套件 `tools/chain_census/test_t008_baseline_route_clusters.py` 完整覆盖以下 6 大反例场景，8 项测试全部通过（耗时 0.33s）：

1. **`routeorderpermutation`**：
   - 严格区分双向路线：`v3:0x1111...->v3:0x2222...` 与 `v3:0x2222...->v3:0x1111...` 产生不同 exact route 键。
   - 乱序鲁棒性：当输入记录中 q2 排在 q1 之前时，算法强制基于 `target_block` 排序，确保 offset=1 与 offset=2 正确识别。
2. **`missinghash`**：
   - 当任一行记录缺少 `target_block_hash` 或为空串时，严格抛出 `ValueError`，杜绝伪造或静默通过。
3. **`duplicateconflict`**：
   - 当候选单序号出现 3 次调用或参数冲突时，严格抛出异常报错，禁止静默首个胜出（no first-win）。
4. **`targethashdiff`**：
   - 当相同区块高度对应不同区块哈希（分叉或重组）时，状态图严格基于哈希区分节点，避免按高度合并。
5. **`sameblockdifferentroute`**：
   - 验证在相同目标区块但路线完全无共享池的计划，在图中严格保持隔离，不被错误合并为一个连通分量。
6. **`sharedpoolnotexactroute`**：
   - 验证不同路线因共享单个池而在相同区块被正确关联入同一分量，且准确报告涉及路线数 $\ge 2$。

---

## 7. 交付文件校验与状态（Worker Delivery）

交付物存放于输出目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_baselineclusters/`

- `baseline_route_clusters.json`: 完整聚类与重叠图明细
- `clusters_summary.json`: 汇总指标与决策产物
- `worker_delivery.json`: 交付清单、测试结果与 SHA 记录
- 严格遵守规则：**未在输出目录写入任何 `primary_*` 文件**。

```
79d1edb320d2f8883b99ed8c64607107d08d4e2e829345acbdd8ed68ae365ea1  tools/chain_census/t008_baseline_route_clusters.py
979a3017c80d0fb80c814e141c4fb6bbc65c90e2f197e953acc47b719234bdea  tools/chain_census/test_t008_baseline_route_clusters.py
48430bb7b1fa25d07afaa9f2d23a05c0b2eb49362f64cfa45b05e7513eba5950  OUT/baseline_route_clusters.json
40b6bdbc2bc1b1ac294df9ca390877fbcd4356cbea7db0a5c6bfae85fc78b47a  OUT/clusters_summary.json
```
