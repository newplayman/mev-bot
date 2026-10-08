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
| **总计 (Total)** | **12,403** | **100.000000%** | **2,081.6022120788486968781186** | **149** | **968 (去重)** |

- **交易去重哈希数**：12,403 笔，差值 = 0。
- **全局唯一 invoker_from 数**：968 个（实测真实去重值，严禁使用类别机械加和的 1,529）。
- **2parallel 交易笔数**：5,210 笔，占全部交易的 42.005966%，与 `primary_independent_graph_counts.json` 中记录的 5,210 笔数值差值为 0。
- **资金分配唯一性 (Wholetransaction money assigned once only)**：每笔交易资金按唯一 `tx_hash` 仅归入所属路线一次，严禁向其他动线重复分配。5,210 笔交易的已知净额精确总和为 `617.4702649303566547948706` USD，与基准数值差值为 0.00000000000000000000 USD。

---

## 2. 881 条去重并行路线与候选集筛选

在 5,210 笔 2parallel 交易中，按规范化无序池对 `(poolA, poolB)` 与无序代币边 `(token0, token1)` 聚合，共形成 **881** 条独立并行路线。
路线 ID 签名绑定完整代币边签名 `f"{p0}_{p1}_{tokens[0]}_{tokens[1]}"`，并在全量 Basis 检验跨记录池元数据冲突（冲突数为 0），确保 881 路线身份精确唯一无碰撞。

### 2.1 候选路线准则与退化分析

- **候选准则**：$\text{distinct\_from} \le 5$ 且 $n \ge 5$。
- **候选路线总数**：全部 881 条路线中共有 **60** 条满足候选准则（涵盖 464 笔交易）。
- **两类资金统计群体的明确区分**：
  1. **候选路线总已知净额有符号总计 (Candidate Known Signed Total)**：`19.135630977525553465096` USD。该数值涵盖全部 60 条候选路线（包括 2 条负净额退化路线与 2 条含未知资金路线）。
  2. **候选路线已知正收益小计 (Candidate Known-Positive Subtotal)**：`20.539885741019719126296` USD。该数值仅覆盖已知净额 $> 0$ 的 57 条路线，属不同统计群体，两者差值恰好为 2 条负收益路线净额之和（`1.4042547634941656612` USD）。
  3. **明确声明**：两项数值均为历史描述性切片（`descriptive only`），不代表任何实盘实际净利保证（`no actual net`）。
- **候选四分流分类**：
  1. **干净可评级候选 (Clean Candidates)**：**56** 条。无任何未知资金交易（$\text{unknown\_count} = 0$），且分母已知净额 $> 0$。留存率精确计算并参与评级。
  2. **含有未知资金路线 (Unknownbearing Candidates)**：**2** 条。包含 `net_usd` 为 `null` 的交易。依据零插补原则（No maxunknown imputation），保留其有符号已知剩余资金，但其完整留存率显式标记为 `UNKNOWN`，并严格从 Clean Ranking 排名中排除。
     - 路线 `route_parallel_7912bcaa8308a3b1`（池 `0x5672a588..` / `0x99f1143e..`）：$n=46$，全部 46 笔均为未知现金，已知现金 = 0 USD，剔除自身最大单笔后剩余 = 0 USD，留存率标为 `UNKNOWN`。
     - 路线 `route_parallel_e1a1d2dd9687dfe4`（池 `0x0d3a5699..` / `0xe53377eb..`）：$n=11$，3 笔未知现金，已知现金 = `0.133110498879676292` USD，单笔最大 = `0.019940320197717354` USD，剔除自身最大单笔后剩余 = `0.113170178681958938` USD，留存率标为 `UNKNOWN`。
  3. **分母退化候选 (Denominator Degenerate)**：**2** 条。其历史已知净额 $\le 0$。有符号已知剩余资金予以计算保留（严禁丢弃为 None），留存率因分母非正数学退化，显式标为 `DEGENERATE_NONPOSITIVE_DENOMINATOR`，排除出 Clean Ranking。
     - 路线 `route_parallel_392275821d996341`（池 `0x24107d15..` / `0x8dae3fd4..`）：$n=11$，已知现金 = `-1.400023501926931395` USD，单笔最大 = `0.16485040481659993` USD，剔除自身最大单笔后有符号剩余 = `-1.564873906743531325` USD。
     - 路线 `route_parallel_59767a2d73657c17`（池 `0xb56d399c..` / `0xdac1904d..`）：$n=6$，已知现金 = `-0.0042312615672342662` USD，单笔最大 = `0.0026614165252205023` USD，剔除自身最大单笔后有符号剩余 = `-0.0068926780924547685` USD。
  4. **样本量不足退化 (Sample Degenerate, $n < 5$)**：在非候选的 821 条路线中，有 **800** 条路线因 $n < 5$ 被显式标为 `DEGENERATE_N_LESS_THAN_5` 并排除出候选集。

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
| **$\le 5$ (极低上下文)** | **1** | 1.666667% | 仅 1 条路线底层池在全量交易中 observed from $\le 5$ |
| **6 ~ 10** | **5** | 8.333333% | 局部中低曝光 |
| **11 ~ 20** | **3** | 5.000000% | 中度曝光 |
| **$> 20$ (高曝光)** | **51** | **85.000000%** | 底层池在全局交易记录中出现 >20 个观察到的独立地址 |
| **总计** | **60** | **100.000000%** | 与 primary 独立统计 bins 完全一致，差值 = 0 |

### 3.3 审计结论（随数据计算翻转，事实为本）
- **核心澄清与证伪**：直接观察路线自身 $\text{from} \le 5$ 绝非独立控制人（independent controller）或低竞争（low competition）的证明。在 60 条候选路线中，高达 85%（51/60）的路线其底层池在全量 Basis 记录中面临超过 20 个**观察到的去重地址（observed addresses）**。
- **严禁过度推断**：观察到的地址数量仅为数据集内的历史交互地址计数，**不得推断为独立套利者（independent arbitrageurs）、因果竞争（causal competition）或全网真实情况**（Basis 仅为采样窗口，非全网真值）。
- **未定状态声明**：在缺乏链上 trace 原始证据的情况下，所有方向性执行（directional execution）和守卫/状态持久性（guard/state persistence）均保持 **`UNKNOWN`**。
- **负面发现价值**：结论为负是预期且事实本位的发现，揭示了微观孤立低频路线背后全局流动性池的高度交互真实状态，非预设证明。

---

## 4. 与历史 33 候选子集精确对比

先前 `T008_offline_focusedinputs/primary_independent_population.json` 提供了 33 个选定目标（`oldlow33selectedsubset`）。本审计依据实际完整池身份（actual full pool identity）进行集合精确对账：

- **33 目标在全量 881 条并行路线中的匹配率**：**33 / 33（100.000000% 完整匹配）**。
- **33 目标进入本轮候选集（$\text{from} \le 5$ 且 $n \ge 5$）的数量**：**11** 条。
- **其余 22 条被排除的原因**：全部 22 条均因样本量过小（$n < 5$，包括 $n=2, 3, 4$）被显式判定为 `DEGENERATE_N_LESS_THAN_5` 并排除出候选集。
- **结论**：原 33 目标子集包含大量退化的小样本路线，本审计在全量 5,210 笔总体中扩展发现了 60 条候选路线（干净候选 56 条），实现了对全量并行动线的完整前沿覆盖。

---

## 5. 关键排名表（严格由实际 JSON 数据渲染）

### 5.1 历史已知净额排名表 (Top 5 Historical Known Cash)

| 排名 | 路线 ID | 池 0 / 池 1 | 协议组合 | 交易数 $n$ | 路线 from | 历史已知净额 (USD) | 最大单笔 (USD) | 单笔剔除剩余 (USD) | 留存率 | 上下文 from |
|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | `route_parallel_3282ff7179803e21` | `0x24107d15..` / `0x54f78839..` | nonhookV4+nonhookV4 | 5 | 5 | 4.369872560643500348 | 4.195263925457058 | 0.174608635186442348 | 0.039957374674727302 | 231 |
| 2 | `route_parallel_d2257917f28b5383` | `0x52e65b17..` / `0xa9188730..` | plainV3+plainV3 | 6 | 5 | 3.876226172014287476 | 2.6349639318728464 | 1.241262240141441076 | 0.320224410304834472 | 554 |
| 3 | `route_parallel_44b267b2b4638bf2` | `0x16679e2a..` / `0xfae65eaa..` | plainV3+plainV3 | 5 | 5 | 2.785868667386312064 | 2.6207933651967505 | 0.165075302189561564 | 0.059254516956262113 | 290 |
| 4 | `route_parallel_16bb5ac2652be18d` | `0x05e146f9..` / `0x8674c1c5..` | hookV4+plainV3 | 5 | 4 | 1.314996127564400780 | 0.3553361921401961 | 0.959659935424204680 | 0.729781567647396876 | 206 |
| 5 | `route_parallel_8bfc5323a6b83a51` | `0x590eb106..` / `0xec63725e..` | V2+hookV4 | 59 | 5 | 1.111172112865520666 | 0.7768673965028944 | 0.334304716362626266 | 0.300857727162097536 | 7 |

### 5.2 干净诊断留存率排名表 (Top 5 Clean Diagnostic Retention)

| 排名 | 路线 ID | 池 0 / 池 1 | 协议组合 | 单笔剔除留存率 | 4h剔除留存率 | 历史已知净额 (USD) | 交易数 $n$ | 上下文 from |
|---:|---|---|---|---:|---:|---:|---:|---:|
| 1 | `route_parallel_771bd4db8aae6372` | `0x52e65b17..` / `0xe163485c..` | plainV3+plainV3 | **0.825671777985999249** | 0.473674346351375667 | 0.136229992930798037 | 14 | 556 |
| 2 | `route_parallel_aaafac54a0f870be` | `0xbde4b6e7..` / `0xe2b46c90..` | plainV3+plainV3 | **0.755474380955792426** | 0.431943237286327956 | 0.025757943686651900 | 8 | 52 |
| 3 | `route_parallel_778e0c7d3a5b936d` | `0x6444a8e0..` / `0x960ade7a..` | nonhookV4+plainV3 | **0.744499643946235395** | 0.530518135256435551 | 0.033357464958225953 | 12 | 197 |
| 4 | `route_parallel_18647f7c64d7a9d8` | `0x0310ea15..` / `0x51b6ca77..` | V2+plainV3 | **0.740235592609006901** | 0.719064927916982215 | 0.089086090051083448 | 7 | 66 |
| 5 | `route_parallel_809cf09b97d7dca7` | `0xd77dcda7..` / `0xf501656d..` | hookV4+plainV3 | **0.739219177293088743** | 0.503595941812086237 | 0.047197331707769818 | 5 | 4 |

---

## 6. 9c 源码能力台账与离线阴影运行约束

通过对 `mev-bot` 仓库 `git 9c6884f0` 静态审计，Rust 核心 crate（`rh_core`, `rh_plan`, `rh_quote`）对两腿 (two-leg) 规划、报价与代币归一化的实际支持如下：

| Crate / 源码文件路径 | Blob SHA-1 | 规模 (行/字节) | 关键函数与定位 | 源码能力描述与状态 |
|---|---|---:|---|---|
| `rh_core/src/types.rs` | `f05705a75836cb6403606f2e250679120d99ea56` | 422 行 / 13,380 B | 行 17-23: `normalize_token_addr` | 原生代币地址规范化，映射 `ETH_ZERO_ADDR` 至 `WETH_ADDR` (SUPPORTED_IN_SOURCE) |
| `rh_plan/src/plan.rs` | `a852c7a53a3d7f148b6f9cb03e851adca131b498` | 784 行 / 28,362 B | 行 101-175: `build_live_plan` | 严格校验 `legA` 与 `legB` 且拒绝非两腿路径（`PlanNotTwoLegLoop`）(SUPPORTED_IN_SOURCE_WITH_LIMITATIONS) |
| `rh_quote/src/leg_quote.rs` | `a2ad39ceda2c0fc6a89914c7b3f34a50ae7f6128` | 341 行 / 10,100 B | 行 11-19: `model_family`<br>行 22-30: `v4_hooks_nonzero` | 支持 V2/V3/V4 池模型分类，检查并标记非零 untrusted hooks (SUPPORTED_IN_SOURCE) |
| `rh_quote/src/two_leg.rs` | `9c47b41bc58fe187ba065afc4e4e5c9ee7ca2e14` | 363 行 / 10,279 B | 行 123-161: `local_quote_two_leg` | 双腿本地零 RPC 报价引擎，对非零 untrusted hooks 显式拒绝 (`V4_HOOKS_NONZERO_UNTRUSTED_LOCAL`) (SUPPORTED_IN_SOURCE) |
| `rh_quote/src/unsupported.rs` | `e3cb248ad882cffd383871b074ba8ffd4c43b97a` | 75 行 / 2,334 B | 行 10-25: `UnsupportedV3Variants` | 不支持的 V3 变体名单过滤黑白名单 (SUPPORTED_IN_SOURCE) |

### 6.1 显式未支持与无法运行时认证的项目清单
1. **任意动态 V4 Hook 执行**：**`UNSUPPORTED`**。当前源码仅支持零 hook 或受信任 hook tier；任何非零且未配置白名单的 V4 hook 均直接返回拒报（`V4_HOOKS_NONZERO_UNTRUSTED_LOCAL`）。
2. **三腿及以上路径**：**`UNSUPPORTED`**。`rh_plan` 与 `rh_quote/two_leg.rs` 严格限制为 2 腿闭环，3+ 腿被显式拒绝为 `PlanNotTwoLegLoop`。
3. **运行时元数据、费率与观察列表认证**：**`UNKNOWN_NOT_RUNTIME_CERTIFIED`**。源码静态存在不能证明生产环境中元数据、税费表或观察列表的实时有效性。
4. **Rust 二进制执行能力**：**`UNKNOWN_WITHOUT_RUNTIME_EVIDENCE`**。源码静态存在不能推断运行时二进制行为；**严禁声称当前 Python 工作树具备 Rust 二进制执行能力**。
5. **方向性执行与守卫状态持久性**：**`UNKNOWN_WITHOUT_RAW_TRACE_EVIDENCE`**。缺乏链上真实 trace 与状态 diff 原始证据下，保持 UNKNOWN。

### 6.2 离线阴影运行约束
- 本审计生成的离线候选路线 ID（`offline_candidateroute_ids.json`）仅供后续全对阴影运行（`wholepair shadow`）离线回放测试使用，严禁直接作为实盘交易、自动路由或策略阈值参数。
- 在本离线人口台账中，所有原生零地址均严格保留 raw 原生值，USDG 严禁别名为 WETH。

---

## 7. 交付文件清单与验证哈希

本审计工具与报告严格遵守文件限制规则，仅写入允许文件：
1. `tools/chain_census/t008_full_parallel_frontier.py`
2. `tools/chain_census/test_t008_full_parallel_frontier.py`（新测试套件，根目录测试文件 `test_t008_full_parallel_frontier.py` 严格保持原封不动作为归档证据）
3. `ops/tri3/T008_FULL_PARALLEL_FRONTIER_CN.md`
4. 交付产物目录 `OUT_DIR`（严格由 worker 生成，无任何 `primary_*` 写入）：
   - `worker_delivery.json`
   - `t008_full_parallel_frontier_summary.json`
   - `candidate_routes_ledger.json`
   - `shared_pool_context.json`
   - `offline_candidateroute_ids.json`
   - `capability_ledger.json`
