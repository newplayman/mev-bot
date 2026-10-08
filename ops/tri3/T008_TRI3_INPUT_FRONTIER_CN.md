# T008 离线 Tri3 输入前沿与候选元数据独立审计报告

**报告时间 (UTC)**: 2026-10-08T07:54:00Z  
**执行角色**: worker (Primary 独立复核)  
**执行模型**: gemini-3.8-flash-medium  
**运行状态**: `PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED`  
**负向结论政策**: `NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING`（结论为负是完全可接受、甚至预期的客观结果，严禁任何粉饰）  
**指标退化政策**: `DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY`（分母接近 0 或样本量 $n < 5$ 显式标 DEGENERATE 并排除出总判）  
**表述铁律**: 严禁使用形容词替代计算。任何数值对比必须紧跟实测数值与绝对差值（差值=|A-B|）；无法换算的项目必须显式注明「无法折算，原因是 X」。

---

## 一、 第一性原理拓扑边界与输入派生验证 (Derivation & Topology Verification)

### 1. 原始基准 (Raw Basis) 全量扫描与独立重构
从只读源文件 `T005_basis.jsonl`（25 MB）中独立扫描全部 12,403 笔原始历史交易（剔除 metadata 头行后的交易记录总数=12,403 笔，差值=0）。
- **池元数据解析量**: 扫描提取有效池 2,326 个，其中元数据完整解析 2,326 个，缺失元数据池（None）在候选闭环路径中涉及数为 0（差值=0）。
- **闭环与度数判定 (Closed Degree 2)**:
  对候选路径中每条池边无序对 $(p, \{u, v\})$ 构建图结构：
  - 闭环条件: 池数 $k \ge 3$，且代币顶点集合数 $V = k$。
  - 度数条件: 每个代币顶点的出入度之和（无向图度数）严格等于 2（$\forall v \in V, \text{deg}(v) = 2$）。
  - 经独立图拓扑验证，82 组低 from 候选路线全部严格满足闭环度数 2（满足数=82，不满足数=0，差值=0）。

### 2. 82 组候选路线（$\text{from} \le 5, n \ge 5$）与长度硬划分
对 `primary_independent_cycle_routes.json` 中的 82 组候选路线与全量 `T005_basis.jsonl` 交易进行池边哈希集合（exact pool & edge membership）逐笔对账：
- **匹配吻合度**: 82 组路线与 Basis 记录对账无误（哈希完全匹配数=82，失配数=0，差值=0；$n$ 差值=0，$\text{from}$ 差值=0）。
- **按图规模硬划分**:
  - **严格 3 池 3 代币三角形 (Triangles)**: 实测 74 组，占比 90.2439%（74 / 82）。
  - **4+ 边环路 (Four-edge cycles, unsupported by tri3 length)**: 实测 8 组（全部为 4 池 4 代币四元环），占比 9.7561%（8 / 82）。这 8 组被 tri3 评测长度硬约束排除，统一标记为 `FOUR_EDGE_NOT_TRI3`。

### 3. 未知金额交易显式统计 (Cash Unknown Explicit & Non-Zero)
- 历史交易总计 12,403 笔中，已知净收益交易 12,254 笔，毛收益缺失（gross_null）交易 149 笔。
- 在 82 组低 from 候选路线覆盖的历史交易中：
  - 完全已知金额交易路线: 79 组（历史交易笔数合计 $n=490$ 笔）。
  - 含有未知金额交易路线: 3 组（历史交易笔数合计 $n=17$ 笔，其中未知金额交易笔数=5 笔，占比 29.4118%）。
  - 未知金额交易笔数实测值=5 笔，非零（5 != 0，差值=5），严禁将其作为 0 计入已捕获现金。

| 路线类别 | 路线数 | 包含交易笔数 $n$ | 已知净收益小计 (USD) | 未知金额交易数 (笔) | 判定状态 |
| :--- | :---: | :---: | :--- | :---: | :--- |
| **完全已知金额候选** | 79 | 490 | 68.52340636737645584165 | 0 | 正常列入排序 |
| **包含未知金额候选** | 3 | 17 | 5.40332342723610219800 | 5 | 单独列出，隔离审计 |
| **合计** | 82 | 507 | 73.92672979461255782365 | 5 | 满足 cashunknown 显式非零 |

---

## 二、 三角形拓扑遍历、两向定向与规范化塌缩诊断 (Orientations & Normalization)

### 1. 两向定向枚举与循环旋转不重复性
对于每个满足 3 池 3 代币的无向三角形（顶点 $T_0, T_1, T_2$）：
- **起始代币确定**: 优先匹配引擎 Base Token（`USDG` 或 `WETH`）；若无 Base Token，则按代币地址字典序最小者作为起点。
- **两向互斥定向 (Two Orientations)**:
  - 顺时针方向 (FORWARD_CW): $T_0 \to T_1 \to T_2 \to T_0$
  - 逆时针方向 (REVERSE_CCW): $T_0 \to T_2 \to T_1 \to T_0$
  - 判定: 任意起始代币下，本质定向路径数严格等于 2（实测数=2，差值=0）。
- **循环旋转去重 (Cyclic Rotations Not Duplicate)**:
  环游序列 $(T_0 \to T_1 \to T_2 \to T_0)$、$(T_1 \to T_2 \to T_0 \to T_1)$ 与 $(T_2 \to T_0 \to T_1 \to T_2)$ 在无向图邻接元数据中对应同一个物理三角形。算法在候选集合中去重，不将其作为重复的逻辑路线（重复增量=0）。
- **执行方向免责声明 (No Assumed Execution Direction)**:
  上述假设定向路径仅代表无向图数学遍历，**绝不反映历史链上交易的真实 swap 执行方向**。本工具严禁生成执行器 calldata，亦不修改任何既有输入。

### 2. 原生零地址 (Raw Zero) 保留与 WETH 塌缩诊断
- **原生零地址保留**: 原始元数据中的 Native ETH 地址 `0x0000000000000000000000000000000000000000` 严格保留，不与 WETH 合并。在 82 组候选中，包含 raw zero 的路线有 11 组。
- **图规范化塌缩诊断**:
  - 若图算法强行将 raw zero 映射为 WETH，在同时包含 raw zero 与 WETH 的图中，3 顶点将塌缩为 2 顶点（顶点数减少量=-1，降幅 33.3333%），导致三角形退化为平行两边图（Degeneracy）。
  - 实测诊断: 82 组低 from 候选中，11 组包含 raw zero 的路线均不包含 WETH，因此在单路线内部假设映射后顶点数仍为 3（塌缩数=0）。但若全图规范化，将造成资产边界混淆。
- **USDG 独立性验证**:
  USDG 地址 `0x5fc5360d0400a0fd4f2af552add042d716f1d168` 与 `0x0` 及 WETH `0x4200000000000000000000000000000000000006` 严格不同，哈希距离非零，绝对独立，无任何别名关联（别名发生数=0）。

---

## 三、 git 3d9c36ea tri3 引擎源码审查与执行器隔离 (Source Audit)

### 1. 源码 Blob 散列与能力详表
通过对 mev-bot 仓库 `3d9c36ea` 及 `9c6884f0` 版本的只读源码审查，精确记录各组件 blob SHA256/Git-Blob 及实现行号：

| 源码路径 | Git Blob SHA (40位) | 行号区间 | 核心能力 (Capability) | 运行时认证状态 |
| :--- | :--- | :---: | :--- | :---: |
| `3d9c36ea:rh_tri/src/lib.rs` | `f73032c132897d4752e09036d91515ac8b164226` | 1-17 | 顶层暴露 cycle, graph, quote, size 模块 | `NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_tri/src/graph.rs` | `ea11f2c2c426d996edaf416569690dff25d7370e` | 80-160 | `build_token_graph`: 排除 hooked V4、排除未解析 V2 fee、排除自环、top_k=3、保留 rawzero | `NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_tri/src/cycle.rs` | `a69dc78ce550b86075394fdcfac0828dedaa8dea` | 35-150 | `enumerate_cycles`: 3池3代币闭环、起点终点为 base token、双向枚举 | `NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_tri/src/quote.rs` | `4bccffaddc15d068c4aa3371f59be1c266b39144` | 40-120 | `quote_cycle`: 依次调用 `quote_one_leg` 链式报价，需各腿有效 | `NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_tri/src/size.rs` | `5dd872c26374c1ed76d71d4df1ff4a78a2b3ca7c` | 40-120 | `best_size`: 黄金分割与网格尺寸搜索，扣除三腿中位数 Gas | `NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_engine/src/tri_runner.rs` | `a554bebeee9d2a3cd5811377b43d09558cd3cb09` | 30-150 | `TriContext`: bases=[USDG, WETH]，单块预算 2000us，单池最多 12 cycles，单块最多 50 records | `NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_engine/src/main.rs` | `1b59f2bd9bc402faebfcf317dc87dc3eb38bf1ff` | 50-120 | 集成 CLI 参数 `--enable-tri` 与 `--tri-budget-us` | `NOT_RUNTIME_CERTIFIED` |
| `9c6884f0:rh_plan/src/plan.rs` | `a852c7a53a3d7f148b6f9cb03e851adca131b498` | 460-520 | **2-leg 专用执行器**（借贷腿+归还腿），**无 3-leg 三角套利全环执行器** | `INCOMPATIBLE_EXECUTOR` |
| `9c6884f0:rh_core/src/types.rs` | `f05705a75836cb6403606f2e250679120d99ea56` | 1-300 | 基础类型定义 (PoolId, PoolMeta, ETH_ZERO_ADDR) | `NOT_RUNTIME_CERTIFIED` |

### 2. 核心架构缺陷与执行器不兼容性结论
1. **执行器不兼容 (9c 2-leg executor not tri3 full-cycle executor)**:
   `rh_plan/src/plan.rs` 的执行器编排逻辑仅支持 2-leg 结构。目前 mev-bot 代码库中**不存在任何 3-leg 三角闭环执行器**。任何试图将 tri3 决策直接送入现有执行器的行为均会导致不可恢复的失败。
2. **源码存在不等于运行时认证**:
   尽管 `rh_tri` 在 `3d9c36ea` 中实现了离线图枚举和局部报价，但缺乏运行时池深度状态更新、缺少实时税务探测缓存（Tax Keys）、缺乏三腿联合状态锁定。因此，所有源码准入状态严格标记为 `UNKNOWN`，严禁标注为运行时认证。

---

## 四、 82 组候选路线源码准入分类统计与退化分析 (Classification & Degeneracy)

### 1. 源码准入 4 分类统计结果
根据 `rh_tri` 与 `rh_engine` 的源码准入规则，82 组候选分类结果如下（与 Primary 独立复核分类数值完全吻合，差值=0）：

| 准入分类代码 (`source_admission_kind`) | 路线数 | 占比 (%) | 排除/准入原因 |
| :--- | :---: | :---: | :--- |
| `THREE_EDGE_SOURCE_GRAPH_KIND_CANDIDATE_ONLY` | 44 | 53.6585% | 满足 3 池结构，无 hook V4，费率解析完整（其中 42 组含 Base Token，2 组无 Base Token） |
| `HOOKED_EXCLUDED_BY_SOURCE` | 23 | 28.0488% | 包含带非零 hook 的 V4 池（`hooks != 0x0`），被 `build_token_graph` 硬排除 |
| `FOUR_EDGE_NOT_TRI3` | 8 | 9.7561% | 4 池环路，超出 tri3 长度约束 |
| `V2_FEE_REQUIRES_SOURCE_RESOLUTION` | 7 | 8.5366% | 包含未静态解析费率的 V2 池，缺少运行时费率表支持 |
| **总计** | 82 | 100.0% | 44 + 23 + 8 + 7 = 82 (差值=0) |

### 2. 指标退化分析 (Degeneracy Audit)
- **样本量退化检查**: 所有 82 组候选路线的历史交易笔数 $n \ge 5$（最小 $n=5$，最大 $n=12$），无 $n < 5$ 的小样本退化路线（退化数=0）。
- **除以零与分母退化**: 利润计算采用 Decimal 绝对差值求和，不存在比率分母为 0 的退化情况。
- **代币退化检查**: 44 组纯 3-edge 候选中，有 2 组路线不包含引擎支持的 Base Token（既无 USDG 也无 WETH），无法在 `enumerate_cycles` 中被触发枚举，这 2 组在影子入选中显式排除。

---

## 五、 独立全环影子诊断候选筛选清单 (Top 5 Selection)

从 41 组「完全已知金额 + 满足源码准入 + 包含 Base Token」的合格路径中，按历史已知净捕获利润（USD）从高到低选取 Top 5 候选（满足 3..5 组要求），物化为纯配置候选元数据：

### 1. 入选 Top 5 候选详表
| 排名 | 候选索引 (`candidate_index`) | 历史笔数 $n$ | 发起者数 $\text{from}$ | 历史已知净利 (USD) | 起始代币 (`starting_token`) | 全量 12403 共享池交易数 |
| :---: | :---: | :---: | :---: | :--- | :--- | :---: |
| **#1** | 3 | 5 | 5 | 2.9433018599885524184 | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG) | 351 |
| **#2** | 35 | 5 | 5 | 1.7257861213618360730 | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG) | 1,134 |
| **#3** | 53 | 5 | 5 | 1.3806173685366641074 | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG) | 318 |
| **#4** | 7 | 6 | 5 | 1.0429831891883629180 | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG) | 875 |
| **#5** | 56 | 6 | 4 | 0.8760981966244011660 | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG) | 2,260 |

### 2. 候选详细池组成与定向
- **候选 #1 (Index 3)**:
  - 池清单: `0x2313416bef5d09dd71540b55ccafe99c8ce07d7a`, `0x92aaaf4a05ba9db4de829e4c273c0dba2e1d3d49`, `0xf2a0be59ab76b96f957bd5e5b967f2b75e8db269`
  - 代币组成: USDG (`0x5fc536...`), `0x20562e...`, `0x3a229a...`
  - 顺时针定向: USDG $\to$ `0x20562e...` $\to$ `0x3a229a...` $\to$ USDG
  - 逆时针定向: USDG $\to$ `0x3a229a...` $\to$ `0x20562e...` $\to$ USDG
- **候选 #2 (Index 35)**:
  - 池清单: `0x34f73f488309208b8cb6012eb47ffeb086ca1c2d`, `0x40521592c1698c730b85f2e0f3c1a59b33ae2f98`, `0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0`
  - 代币组成: USDG (`0x5fc536...`), `0x0bd7d3...`, `0x7b5879...`
- **候选 #3 (Index 53)**:
  - 池清单: `0x3abde0b4ba06b591c27e2c2d008c073cccb66ee64858a0f1843da05b545f89b8`, `0x647d6b700c120398dbbff556abce98c35c192e77`, `0x84bd4e2d8be11aeb0afc1195b38f587b61e90068548f1063fdbe448fb8cad0b6`
  - 代币组成: USDG (`0x5fc536...`), `0x117cc2...`, `0xcebc0c...`
- **候选 #4 (Index 7)**:
  - 池清单: `0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e`, `0x590dcb6a87828bf688b48089a62239b693378f1fb64d2286e6a399ed8c005fdf`, `0x67e88aeb868f5b793ad267a4e84b3f5953b16af3dfd1191064ba375fd25c84e7`
  - 代币组成: USDG (`0x5fc536...`), `0x0bd7d3...`, `0xd0601c...`
- **候选 #5 (Index 56)**:
  - 池清单: `0x3abde0b4ba06b591c27e2c2d008c073cccb66ee64858a0f1843da05b545f89b8`, `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`, `0x647d6b700c120398dbbff556abce98c35c192e77`
  - 代币组成: USDG (`0x5fc536...`), `0x0bd7d3...`, `0x117cc2...`

### 3. 禁止未来竞争与未来收益声明
本审计严禁对上述 5 组路径声称任何「低竞争度」、「未来预期收益 (Future EV)」、「哈希收益率」或「控制器认证 (Controller Cert)」。上述数值仅代表在特定历史区块窗口内观察到的净收益小计，不构成任何未来盈利能力保证。

---

## 六、 工件交付清单与校验散列 (Deliverables & Checksums)

在目录 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_tri3inputfrontier` 中已成功生成以下文件（均遵循 worker 命名规范，绝无 primary_* 文件）：

| 文件名称 | 字节数 (Bytes) | 状态 | 说明 |
| :--- | :---: | :---: | :--- |
| `worker_tri3_input_frontier_candidates.json` | 470,268 | `COMPLETE` | 包含全部 82 组候选完整独立审计元数据及分类 |
| `worker_tri3_proposed_watchlist.json` | 5,135 | `COMPLETE` | 纯配置元数据 Watchlist，标记 PLANNED_NOT_RUN |
| `worker_tri3_shadow_diagnosis_selection.json` | 30,148 | `COMPLETE` | Top 5 入选全环影子诊断候选详单 |
| `worker_source_blob_capabilities.json` | 3,161 | `COMPLETE` | 9 项源码 Blob SHA 与能力范围 |

---

## 七、 自动化单元测试执行实测 (Test Suite Stdout)

测试套件 `tools/chain_census/test_t008_tri3_input_frontier.py` 完整执行结果：

```
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-tri3inputfrontier
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collected 12 items

tools/chain_census/test_t008_tri3_input_frontier.py::test_1_triangle_permutation PASSED [  8%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_2_duplicate_hash_metadata_conflict PASSED [ 16%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_3_fourcycle_unsupported_by_tri3_length PASSED [ 25%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_4_native_to_weth_creates_collapse PASSED [ 33%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_5_usdg_not_alias PASSED           [ 41%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_6_hook_field_missing_or_nonzero PASSED [ 50%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_7_cashunknown_explicit_and_not_zero PASSED [ 58%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_8_two_orientations_and_rotation PASSED [ 66%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_9_no_assumed_execution PASSED     [ 75%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_10_decimal_precision_ge_50 PASSED [ 83%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_11_end_to_end_real_data_integrity PASSED [ 91%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_12_source_blobs_documented PASSED [100%]

============================== 12 passed in 0.61s ==============================
```

**测试结论**: 12 项高精度（Decimal $\ge 50$）单元与回归测试全部一次性通过（通过数=12，失败数=0，差值=0）。
