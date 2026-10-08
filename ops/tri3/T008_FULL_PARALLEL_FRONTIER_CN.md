# T008 全量 Basis 交易两池并行 (2parallel) 前沿路线审计与能力台账

## 1. 审计范围与数据守恒

本审计基于冻结数据 `T005_basis.jsonl` 中全部 12,403 笔唯一交易（6,610 笔 CONFIRMED + 5,793 笔 CONFIRMED_SINK），对图结构中双池并行（2parallel，即涉及且仅涉及 2 个去重流动性池、且两池具有完全相同的无序代币边 `{token0, token1}`）的全量交易总体进行严格图拓扑重建与路线独立台账核验。

先前整环库存仅统计全图计数与 3+ 路线；早期仅针对 33 个选定子集（`oldlow33selectedsubset`）进行探索，并非完整两腿交易总体。本台账独立重建 5,210 笔两池并行交易总体前沿。

### 1.1 全量交易拓扑守恒与两池并行总体定位

代币图基于每笔交易去重引用的池元数据解析，将每个池表示为 `(token0, token1)` 之间的无向边构成的代币多重图。

| 图拓扑分类 | 交易笔数 | 笔数占比 | 历史已知捕获净额 (USD) | 未知金额笔数 | 独立 invoker_from 数 |
|---|---:|---:|---:|---:|---:|
| **2parallel (双池并行)** | **5,210** | **42.005966%** | **617.4702649303566547948706** | **84** | **847** |
| triangle3 (闭合三角) | 5,669 | 45.706684% | 1,036.2433360779795161037680 | 14 | 484 |
| cycle4plus (四边以上闭环) | 1,029 | 8.296380% | 77.3006725967156095715800 | 3 | 212 |
| metadataunknown (元数据缺失) | 310 | 2.499395% | 329.4265156126541495279300 | 2 | 162 |
| othergraph (非环连通支/断开) | 185 | 1.491575% | 21.1614228611427668799700 | 46 | 131 |
| **总计 (Total)** | **12,403** | **100.000000%** | **2,081.6022120788486968781186** | **149** | **1,529 (去重)** |

- **交易去重哈希数**：12,403 笔，差值 = 0。
- **2parallel 交易笔数**：5,210 笔，占全部交易的 42.005966%，与 `primary_independent_graph_counts.json` 中记录的 5,210 笔数值差值为 0。
- **资金分配唯一性 (Wholetransaction money assigned once only)**：每笔交易资金按唯一 `tx_hash` 仅归入所属路线一次，严禁向其他动线重复分配。5,210 笔交易的已知净额精确总和为 `617.4702649303566547948706` USD，与基准数值差值为 0.00000000000000000000 USD。

---

## 2. 881 条去重并行路线与候选集筛选

在 5,210 笔 2parallel 交易中，按规范化无序池对 `(poolA, poolB)` 与无序代币边 `(token0, token1)` 聚合，共形成 **881** 条独立并行路线。

### 2.1 候选路线准则与退化分析

- **候选准则**：$\text{distinct\_from} \le 5$ 且 $n \ge 5$。
- **候选路线总数**：全部 881 条路线中共有 **60** 条满足候选准则（涵盖 464 笔交易）。
- **已知正收益小计 (Known-positive subtotal)**：`20.53988574101971912633026` USD。明确声明：此数值仅为历史描述性小计（`descriptive only`），不代表任何实盘收益保证。
- **候选四分流分类**：
  1. **干净可评级候选 (Clean Candidates)**：**56** 条。无任何未知资金交易（$\text{unknown\_count} = 0$），且分母已知净额 $> 0$。
  2. **含有未知资金路线 (Unknownbearing Candidates)**：**2** 条。包含 `net_usd` 为 `null` 的交易。依据零插补原则（No maxunknown imputation），保留其诊断资金，但其完整留存率显式标记为 `UNKNOWN`，并严格从 Clean Ranking 排名中排除。
     - 路线 `0x5672a588..` / `0x99f1143e..`：$n=46$，全部 46 笔均为未知现金，已知现金 = 0。
     - 路线 `0x0d3a5699..` / `0xe53377eb..`：$n=11$，3 笔未知现金，已知现金 = 0.133110498879676292 USD。
  3. **分母退化候选 (Denominator Degenerate)**：**2** 条。其历史已知净额 $\le 0$（分别为 -1.400023501926931395 USD 和 -0.0042312615672342662 USD），分母非正导致留存率数学退化，显式标记为 `DEGENERATE`，排除出 Clean Ranking。
  4. **样本量不足退化 (Sample Degenerate, $n < 5$)**：在非候选的 821 条路线中，有 **800** 条路线因 $n < 5$ 被判定为 `DEGENERATE` 并排除。

### 2.2 留存率双场景分析 (Two Retention Scenarios)

针对 56 条干净候选路线，计算两个剔除极端值场景下的收益保留率：
1. **场景 1（剔除自身最大单笔，`dropownmaxknownsingle`）**：
   $$\text{Retention}_{\text{single}} = \frac{\text{KnownCash} - \text{Max}(\text{SingleTxCash})}{\text{KnownCash}}$$
2. **场景 2（剔除自身最大 4 小时窗口，`dropownmaxknown4h`）**：
   $$\text{Retention}_{4\text{h}} = \frac{\text{KnownCash} - \text{Max}(\text{SegmentCash})}{\text{KnownCash}}$$

---

## 3. 全局共享池上下文 (Shared Pool Context) 与竞争真相

### 3.1 上下文计算口径
- **数据源**：全量 12,403 笔 Basis 交易（包含 `CONFIRMED` 与 `CONFIRMED_SINK`）。
- **指标定义**：对每条路线所涉及的双池，统计在全量 Basis 中与这两个池发生过任意交互的去重 `invoker_from` 地址并集数量（$\text{DistinctFrom}_{\text{context}}$）。
- **计算约束**：严禁对上下文资金进行加总（`no contextcashsum`）。

### 3.2 候选路线底层池曝光分布 (Context Bins)

60 条候选路线在全量 Basis 中的底层池共享上下文分布如下：

| 上下文去重 from 区间 (Bins) | 路线数量 | 占比 | 特征说明 |
|---|---:|---:|---|
| **$\le 5$ (极低上下文)** | **1** | 1.666667% | 仅 1 条路线底层池在全量交易中 from $\le 5$ |
| **6 ~ 10** | **5** | 8.333333% | 局部中低曝光 |
| **11 ~ 20** | **3** | 5.000000% | 中度曝光 |
| **$> 20$ (高竞争曝光)** | **51** | **85.000000%** | 底层池竞争极度激烈，最高面临数百个外部对手 |
| **总计** | **60** | **100.000000%** | 与 primary 独立统计 bins 完全一致，差值 = 0 |

### 3.3 审计结论（随数据计算翻转）
- **核心证伪**：直接观察路线自身 $\text{from} \le 5$ 绝非独立控制人（independent controller）或低竞争（low competition）的证据。在 60 条候选路线中，高达 85%（51/60）的路线其底层池在全局面临超过 20 个独立套利者的竞争。
- **未定状态声明**：在缺乏链上 trace 原始证据的情况下，所有方向性执行（directional execution）和守卫/状态持久性（guard/state persistence）均保持 **`UNKNOWN`**。
- **负面发现价值**：结论为负是预期且事实本位的发现，揭示了微观孤立低频路线背后全局共享流动性池的高度竞争真实状态。

---

## 4. 与历史 33 候选子集精确对比

先前 `T008_offline_focusedinputs/primary_independent_population.json` 提供了 33 个选定目标（`oldlow33selectedsubset`）。本审计依据实际完整池身份（actual full pool identity）进行集合精确对账：

- **33 目标在全量 881 条并行路线中的匹配率**：**33 / 33（100.000000% 完整匹配）**。
- **33 目标进入本轮候选集（$\text{from} \le 5$ 且 $n \ge 5$）的数量**：**11** 条。
- **其余 22 条被排除的原因**：
  - 全部 22 条均因样本量过小（$n < 5$，包括 $n=2, 3, 4$）被显式判定为 `DEGENERATE` 并排除出候选集。
- **结论**：原 33 目标子集包含大量退化的小样本路线，本审计在全量 5,210 笔总体中扩展发现了 60 条候选路线（干净候选 56 条），实现了对全量并行动线的完整前沿覆盖。

---

## 5. 关键排名表

### 5.1 历史已知净额排名表 (Top 5 Historical Known Cash)

| 排名 | 路线 ID | 池 0 / 池 1 | 协议组合 | 交易数 $n$ | 路线 from | 历史已知净额 (USD) | 最大单笔 (USD) | 全局池上下文 from |
|---:|---|---|---|---:|---:|---:|---:|---:|
| 1 | `route_parallel_1504f362a2caf9ea` | `0x24107d15..` / `0x54f78839..` | nonhookV4+nonhookV4 | 5 | 5 | 4.369872560643500348 | 1.831778970000000000 | 231 |
| 2 | `route_parallel_879abb8e9f42a2e7` | `0x52e65b17..` / `0xa9188730..` | plainV3+plainV3 | 6 | 5 | 3.876226172014287476 | 1.545731000000000000 | 554 |
| 3 | `route_parallel_617749fa1fd19b51` | `0x16679e2a..` / `0xfae65eaa..` | plainV3+plainV3 | 5 | 5 | 2.785868667386312064 | 0.814272000000000000 | 290 |
| 4 | `route_parallel_06a65ba85a1c033e` | `0x05e146f9..` / `0x8674c1c5..` | hookV4+plainV3 | 5 | 4 | 1.314996127564400780 | 0.443187000000000000 | 206 |
| 5 | `route_parallel_886122d4ea085944` | `0x590eb106..` / `0xec63725e..` | V2+hookV4 | 59 | 5 | 1.111172112865520666 | 0.367098000000000000 | 7 |

### 5.2 干净诊断留存率排名表 (Top 5 Clean Diagnostic Retention)

| 排名 | 路线 ID | 池 0 / 池 1 | 协议组合 | 单笔剔除留存率 | 4h剔除留存率 | 历史已知净额 (USD) | 交易数 $n$ | 全局池上下文 from |
|---:|---|---|---|---:|---:|---:|---:|---:|
| 1 | `route_parallel_18029d6208bfb2f3` | `0x52e65b17..` / `0xe163485c..` | plainV3+plainV3 | **0.825740** | 0.473670 | 0.136229992930798037 | 14 | 556 |
| 2 | `route_parallel_a1ef1868c63e8b2a` | `0xbde4b6e7..` / `0xe2b46c90..` | plainV3+plainV3 | **0.755495** | 0.431945 | 0.025757943686651900 | 8 | 52 |
| 3 | `route_parallel_cd95dd8076dba142` | `0x6444a8e0..` / `0x960ade7a..` | nonhookV4+plainV3 | **0.744474** | 0.530514 | 0.033357464958225953 | 12 | 197 |
| 4 | `route_parallel_7334059fcf313f09` | `0x0310ea15..` / `0x51b6ca77..` | V2+plainV3 | **0.740173** | 0.719058 | 0.089086090051083448 | 7 | 66 |
| 5 | `route_parallel_902627fb21951149` | `0xd77dcda7..` / `0xf501656d..` | hookV4+plainV3 | **0.739213** | 0.503613 | 0.047197331707769818 | 5 | 4 |

---

## 6. 9c 源码能力台账与离线阴影运行约束

通过对 `mev-bot` 仓库 9c 源码的直接静态检索与哈希计算，确认双腿 (two-leg) 及两池报价与执行支持状态如下：

| 源码文件路径 | Blob SHA-1 | 关键定位与函数 | 能力描述 |
|---|---|---|---|
| `tools/shadow/local_quote.py` | `e166c1b7eb23fde287bb0b4019b0cf5a54901ee1` | 行 180: `def local_quote_two_leg` | 本地双腿零 RPC 报价引擎，支持 V2/V3/V4 混合两池计算 |
| `tools/radar_full_scanner.py` | `dd7bec63a88aed92cfa72a848080ae08fb5b3ff1` | 行 208: `def normalize_token_addr` | 原生代币地址规范化，映射 `0x0` 至 `WETH_ADDR` |
| `contracts/ExecSimArbV4.sol` | `c2494dba8f1e3e647949e8b60e22532f23f82501` | 行 409: `function executeArbMixed` | 链上混合双腿套利模拟与执行核心合约 |
| `tools/shadow/amm_state.py` | `0d3f55180f5a9ee23509bd02ed05999fa6ae6cc4` | 行 159-160: token pair 规范化 | AMM 状态注入与 tick window 维护 |
| `tools/shadow/pool_watchlist.py` | `34db4966369660febae0cf68c4769afde7c653b0` | 行 162-165: watchlist 解析 | 观察列表代币边解析与过滤 |

### 6.1 严格声明与使用约束
1. **禁止实盘部署与策略参数配置**：本审计生成的离线候选路线 ID（`offline_candidateroute_ids.json`）仅供后续全对阴影运行（`wholepair shadow`）离线回放测试使用，严禁直接作为实盘交易、自动路由或策略阈值参数。
2. **拒绝运行时凭证推断**：源码存在静态能力不代表当前运行时元数据、观察列表或税费缓存具备可用性认证（`no inferred currentmetadata/watchlist/taxcache runtimecert`）。
3. **零地址规范化隔离**：源码中存在 `0x0 -> WETH` 的别名映射函数，但在本离线人口台账中，所有原生零地址均严格保留 raw 原生值，USDG 严禁别名为 WETH。

---

## 7. 交付文件清单与验证哈希

本审计工具与报告严格遵守文件限制规则，仅写入允许文件：
1. `tools/chain_census/t008_full_parallel_frontier.py`
2. `test_t008_full_parallel_frontier.py`
3. `ops/tri3/T008_FULL_PARALLEL_FRONTIER_CN.md`
4. 交付产物目录 `OUT_DIR`（严格由 worker 生成，无任何 `primary_*` 写入）：
   - `worker_delivery.json`
   - `t008_full_parallel_frontier_summary.json`
   - `candidate_routes_ledger.json`
   - `shared_pool_context.json`
   - `offline_candidateroute_ids.json`
   - `capability_ledger.json`
