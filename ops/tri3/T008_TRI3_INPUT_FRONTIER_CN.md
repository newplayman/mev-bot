# T008 离线 Tri3 输入前沿与候选元数据独立审计报告

**报告时间 (UTC)**: 2026-10-08T08:18:00Z  
**执行角色**: worker (Primary 独立复核)  
**执行模型**: gemini-3.8-flash-medium  
**运行状态**: `PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED`  
**负向结论政策**: `NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING`（结论为负是完全可接受、甚至预期的客观结果，严禁任何粉饰）  
**指标退化政策**: `DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY`（分母接近 0 或样本量 $n < 5$ 显式标 DEGENERATE 并排除出总判）  
**表述铁律**: 严禁使用形容词替代计算。任何数值对比必须紧跟实测数值与绝对差值（差值=|A-B|）；无法换算的项目必须显式注明「无法折算，原因是 X」。

---

## 一、 第一性原理拓扑边界与输入派生验证 (Derivation & Topology Verification)

### 1. 原始基准 (Raw Basis) 全量扫描与独立重构
从只读源文件 `T005_basis.jsonl` 中独立扫描全部 12,403 笔原始历史交易（剔除 metadata 头行后的交易记录总数=12,403 笔，差值=0）。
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
- 在 82 组低 from 候选路线覆盖的全部 530 笔历史交易中：
  - 完全已知金额交易路线: 79 组（历史交易笔数合计 $n=513$ 笔）。
  - 含有未知金额交易路线: 3 组（历史交易笔数合计 $n=17$ 笔，其中未知金额交易笔数=5 笔，占比 29.4118%）。
  - 未知金额交易笔数实测值=5 笔，显式非零（5 != 0，差值=5），严禁将其作为 0 计入已捕获现金。
  - 全部 82 组候选路线历史交易笔数合计: $513 + 17 = 530$ 笔（差值=0）。

| 路线类别 | 路线数 | 包含交易笔数 $n$ | 已知净收益小计 (USD) | 未知金额交易数 (笔) | 判定状态 |
| :--- | :---: | :---: | :--- | :---: | :--- |
| **完全已知金额候选** | 79 | 513 | 68.52340636737645584165 | 0 | 正常列入排序 |
| **包含未知金额候选** | 3 | 17 | 5.40332342723610219800 | 5 | 单独列出，隔离审计 |
| **合计** | 82 | 530 | 73.92672979461255782365 | 5 | 满足 cashunknown 显式非零 |

- **历史笔数分布区间**: 最小交易笔数 $n_{\min}=5$，最大交易笔数 $n_{\max}=23$（由 Row 5 候选贡献）；发起者数 $\text{from}_{\min}=1$，$\text{from}_{\max}=5$。

---

## 二、 三角形拓扑遍历、两向定向与规范化塌缩诊断 (Orientations & Normalization)

### 1. 两向拓扑定向与循环旋转等价性
对于每个满足 3 池 3 代币的无向三角形（顶点 $T_0, T_1, T_2$）：
- **拓扑定向数 (Topological Directions mod Cyclic Rotation)**:
  在无向图旋转模等价下，本质遍历方向严格为 2（FORWARD_CW 与 REVERSE_CCW，实测数=2，差值=0）。
  - 循环旋转去重: 环游序列 $(T_0 \to T_1 \to T_2 \to T_0)$、$(T_1 \to T_2 \to T_0 \to T_1)$ 与 $(T_2 \to T_0 \to T_1 \to T_2)$ 在无向图邻接元数据中对应同一个物理三角形。算法在候选集合中去重，不将其作为重复的逻辑路线（重复增量=0）。
- **配置 Base 定向路径数差异 (Configured Base-Oriented Paths Count Different)**:
  在 `rh_tri::cycle::enumerate_cycles` 源码中，评测必须以配置 Base 代币（`USDG` 或 `RH_WETH`）作为循环的起点和终点。因此：
  - 三角形包含 1 个 Base 代币时: 配置 Base 路径数 $= 1 \times 2 = 2$ 条。
  - 三角形包含 2 个 Base 代币时（如同时包含 USDG 与 RH_WETH）: 配置 Base 路径数 $= 2 \times 2 = 4$ 条。
  - 三角形包含 0 个 Base 代币时: 配置 Base 路径数 $= 0$ 条。
  - **数值对比**: 在包含 2 个 Base 代币的三角形中，拓扑旋转等价定向数=2，而配置 Base 路径数=4，二者数值严格不相等（$2 \ne 4$，差值=2）。
- **执行方向免责声明 (No Assumed Execution Direction)**:
  上述假设定向路径仅代表无向图数学遍历，**绝不反映历史链上交易的真实 swap 执行方向**。本工具严禁生成执行器 calldata，亦不修改任何既有输入。

### 2. 真实代币派生与原生零地址 (Raw Zero) WETH 塌缩诊断
- **真实链上 Base 代币派生**:
  通过只读解析 `git 3d9c36ea:rh_replay/src/types.rs` 源码字节，直接派生得到：
  - `RH_WETH`: `0x0bd7d308f8e1639fab988df18a8011f41eacad73`
  - `USDG`: `0x5fc5360d0400a0fd4f2af552add042d716f1d168`
  - 坚决拒绝错误链（Optimism/Base 链）预设地址 `0x4200000000000000000000000000000000000006`，若出现则硬报错终止。
- **原生零地址保留**: 原始元数据中的 Native ETH 地址 `0x0000000000000000000000000000000000000000` 严格保留，不与 WETH 合并。在 82 组候选中，包含 raw zero 的路线有 11 组。
- **图规范化塌缩诊断**:
  - 若图算法强行将 raw zero 映射为 WETH，在同时包含 raw zero 与 WETH 的图中，3 顶点将塌缩为 2 顶点（顶点数减少量=-1，降幅 33.3333%），导致三角形退化为平行两边图（Degeneracy）。
  - 实测诊断: 82 组低 from 候选中，11 组包含 raw zero 的路线均不包含 WETH，因此在单路线内部假设映射后顶点数仍为 3（塌缩数=0）。但若全图规范化，将造成资产边界混淆。
- **USDG 独立性验证**:
  USDG 地址 `0x5fc5360d0400a0fd4f2af552add042d716f1d168` 与 `0x0` 及 `RH_WETH` 严格不同，哈希距离非零，绝对独立，无任何别名关联（别名发生数=0）。

---

## 三、 git 3d9c36ea tri3 引擎源码审查与执行器隔离 (Source Audit)

### 1. 源码 Blob 散列与能力详表
通过对 mev-bot 仓库 `3d9c36ea` 及 `9c6884f0` 版本的只读源码审查，通过 `git rev-parse`、`git show` 与 SHA256 动态读取实际源码 blob 散列、字节数与实现行号：

| 源码路径 | Git Blob SHA (40位) | 字节数 (Bytes) | SHA256 (64位十六进制) | 行数 | 核心能力范围与限制 (Capability Caveats) | 运行时认证状态 |
| :--- | :--- | :---: | :--- | :---: | :--- | :---: |
| `3d9c36ea:rh_tri/src/lib.rs` | `f73032c132897d4752e09036d91515ac8b164226` | 650 | `c4595ffc0649725f05dcfd2aa7e5e317c3722a45749f7b6070621415f36e4f3a` | 17 | 顶层暴露 cycle, graph, quote, size 模块 | `UNKNOWN_NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_tri/src/graph.rs` | `ea11f2c2c426d996edaf416569690dff25d7370e` | 5,899 | `5cc82097f6f0c20487ffd3ef39c0010692950caa99fef250576fdf890fa18259` | 183 | `build_token_graph`: 区分 native/WETH；top_k=3；排除 hooked V4 及未解析 V2；排除自环 | `UNKNOWN_NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_tri/src/cycle.rs` | `a69dc78ce550b86075394fdcfac0828dedaa8dea` | 7,082 | `507b08929d095d9a8ecfd7f30c4fc93d17d30377ceb2b3c5a689743092e99810` | 215 | `enumerate_cycles`: 3池3代币闭环；起点终点为配置 base；max_z 与 max_cycles 条件截断 | `UNKNOWN_NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_tri/src/quote.rs` | `4bccffaddc15d068c4aa3371f59be1c266b39144` | 3,734 | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | 131 | `quote_cycle`: 依次调用 `quote_one_leg`；向 to_quote_meta 传递原始代币；需 amount_out > 0 | `UNKNOWN_NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_tri/src/size.rs` | `5dd872c26374c1ed76d71d4df1ff4a78a2b3ca7c` | 6,012 | `8795167dcfb2f763f9b2d8614cefcdd1a8a29a4a75bc03598506bfd95a2d6ff3` | 193 | `best_size`: 网格搜索与黄金分割优化；扣除三腿中位数 Gas 估算 | `UNKNOWN_NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_engine/src/tri_runner.rs` | `a554bebeee9d2a3cd5811377b43d09558cd3cb09` | 17,535 | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | 444 | `TriContext`: 硬编码 bases=[USDG, RH_WETH]；块边界触发；单块预算 2000us；单池最多 12 cycles；单块最多 50 records | `UNKNOWN_NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_engine/src/main.rs` | `1b59f2bd9bc402faebfcf317dc87dc3eb38bf1ff` | 67,730 | `2ff1feb0629738419619bf449f131cfc24c7f07e59f40c744f4ffb415a78ca2a` | 1,772 | 集成 CLI 参数 `--enable-tri` 与 `--tri-budget-us` | `UNKNOWN_NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_replay/src/replay.rs` | `0b821ffdcccde6491d968de53f24908ed2b3994c` | 35,529 | `9441762fc66bdb9f75d35c93682d8edc83c922c9413e192be18e57f7e614f051` | 920 | `to_quote_meta`: 传递原始代币，保留 native/WETH 区分 | `UNKNOWN_NOT_RUNTIME_CERTIFIED` |
| `3d9c36ea:rh_replay/src/types.rs` | `9e089bc25ab3ef21a1b70f133a70bb43033812ae` | 35,288 | `dfb475ffd514134f841b2631641ecb5bf6344a3929b448214cb50c4c94c2e35b` | 1,033 | 定义规范 RH 常量：RH_WETH (0x0bd7...) 与 USDG (0x5fc5...) | `UNKNOWN_NOT_RUNTIME_CERTIFIED` |
| `9c6884f0:rh_plan/src/plan.rs` | `a852c7a53a3d7f148b6f9cb03e851adca131b498` | 28,362 | `daad0bc0f12462bfa33ca123df626c11dbb5b7e887f8aa84aa7aee6a7ae89d13` | 784 | **2-leg 专用执行器编排**（借贷腿+归还腿），**完全不包含 3-leg 三角套利全环执行器** | `INCOMPATIBLE_EXECUTOR` |
| `9c6884f0:rh_core/src/types.rs` | `f05705a75836cb6403606f2e250679120d99ea56` | 13,380 | `e947d2fe7489ddf392ddbbf6c63a76384fa47cf4b6e51e70d4d8ef7ee475681c` | 422 | 基础类型定义 (PoolId, PoolMeta, ETH_ZERO_ADDR) | `UNKNOWN_NOT_RUNTIME_CERTIFIED` |

### 2. 核心架构缺陷与执行器不兼容性结论
1. **执行器不兼容 (9c 2-leg executor not tri3 full-cycle executor)**:
   `rh_plan/src/plan.rs` 的执行器编排逻辑仅支持 2-leg 结构。现有 9c 只能引用 2-leg 报价与执行请求，目前 mev-bot 代码库中**不存在任何 3-leg 三角闭环执行器**。任何试图将 tri3 决策直接送入现有执行器的行为均会导致不可恢复的失败。
2. **源码存在不等于运行时认证**:
   尽管 `rh_tri` 在 `3d9c36ea` 中实现了离线图枚举和局部报价，但缺乏运行时池深度状态更新、缺少实时税务探测缓存（Tax Keys）、缺乏三腿联合状态锁定。因此，所有源码准入状态严格标记为 `UNKNOWN`，严禁标注为运行时认证。
3. **V4 Hook 缺失按 UNKNOWN 处理**:
   若池元数据声明 `is_v4` 但缺失 `hooks` 字段，一律分类为 `HOOK_METADATA_UNKNOWN`，严禁默认将其视为无 hook（`hooks=0x0`）。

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
- **样本量退化检查**: 所有 82 组候选路线的历史交易笔数 $n \ge 5$（最小 $n=5$，最大 $n=23$），无 $n < 5$ 的小样本退化路线（退化数=0）。
- **除以零与分母退化**: 利润计算采用 Decimal 绝对差值求和，不存在比率分母为 0 的退化情况。
- **代币退化检查**: 44 组纯 3-edge 候选中，有 2 组路线不包含引擎支持的 Base Token（既无 USDG 也无 RH_WETH），无法在 `enumerate_cycles` 中被触发枚举，这 2 组在影子入选中显式排除。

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

### 2. 候选详细池组成、真实代币与定向路径（绝对杜绝虚构代币）
所有代币地址直接来自底层数据 JSON，严格真实，无任何伪造：
- **候选 #1 (Index 3)**:
  - 池清单:
    - `0x2313416bef5d09dd71540b55ccafe99c8ce07d7a`
    - `0x92aaaf4a05ba9db4de829e4c273c0dba2e1d3d49`
    - `0xf2a0be59ab76b96f957bd5e5b967f2b75e8db269`
  - 真实代币组成 (3 顶点):
    - `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG)
    - `0x39dbed3a2bd333467115de45665cc57f813c4571`
    - `0x813d909bec3d16c10a6e1e5e0a6725c332f735ba`
  - 顺时针拓扑定向: `0x5fc536...` $\to$ `0x39dbe...` $\to$ `0x813d9...` $\to$ `0x5fc536...`
  - 逆时针拓扑定向: `0x5fc536...` $\to$ `0x813d9...` $\to$ `0x39dbe...` $\to$ `0x5fc536...`
  - Base 路径数: 2 条（仅含 1 个 Base 代币 USDG）。

- **候选 #2 (Index 35)**:
  - 池清单:
    - `0x34f73f488309208b8cb6012eb47ffeb086ca1c2d`
    - `0x40521592c1698c730b85f2e0f3c1a59b33ae2f98`
    - `0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0`
  - 真实代币组成 (3 顶点):
    - `0x0bd7d308f8e1639fab988df18a8011f41eacad73` (RH WETH)
    - `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG)
    - `0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3`
  - Base 路径数: 4 条（包含 2 个 Base 代币：USDG 起点 2 条，RH WETH 起点 2 条；拓扑旋转等价定向数=2）。

- **候选 #3 (Index 53)**:
  - 池清单:
    - `0x3abde0b4ba06b591c27e2c2d008c073cccb66ee64858a0f1843da05b545f89b8`
    - `0x647d6b700c120398dbbff556abce98c35c192e77`
    - `0x84bd4e2d8be11aeb0afc1195b38f587b61e90068548f1063fdbe448fb8cad0b6`
  - 真实代币组成 (3 顶点):
    - `0x0bd7d308f8e1639fab988df18a8011f41eacad73` (RH WETH)
    - `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG)
    - `0xc60ba256b44334a0cd2c7242e98b88f031abb006`
  - Base 路径数: 4 条（包含 2 个 Base 代币：USDG 与 RH WETH；拓扑旋转等价定向数=2）。

- **候选 #4 (Index 7)**:
  - 池清单:
    - `0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e`
    - `0x590dcb6a87828bf688b48089a62239b693378f1fb64d2286e6a399ed8c005fdf`
    - `0x67e88aeb868f5b793ad267a4e84b3f5953b16af3dfd1191064ba375fd25c84e7`
  - 真实代币组成 (3 顶点):
    - `0x0000000000000000000000000000000000000000` (Native Zero ETH)
    - `0x18e674231a58c239dc7daedcffe15ec3a24cff5c`
    - `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG)
  - Base 路径数: 2 条（仅含 1 个 Base 代币 USDG；原生 0x0 严格保留，不塌缩）。

- **候选 #5 (Index 56)**:
  - 池清单:
    - `0x3abde0b4ba06b591c27e2c2d008c073cccb66ee64858a0f1843da05b545f89b8`
    - `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`
    - `0x647d6b700c120398dbbff556abce98c35c192e77`
  - 真实代币组成 (3 顶点):
    - `0x0bd7d308f8e1639fab988df18a8011f41eacad73` (RH WETH)
    - `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG)
    - `0xc60ba256b44334a0cd2c7242e98b88f031abb006`
  - Base 路径数: 4 条（包含 2 个 Base 代币：USDG 与 RH WETH；拓扑旋转等价定向数=2）。

### 3. 禁止未来竞争与未来收益声明
本审计严禁对上述 5 组路径声称任何「低竞争度」、「未来预期收益 (Future EV)」、「哈希收益率」或「控制器认证 (Controller Cert)」。上述数值仅代表在特定历史区块窗口内观察到的净收益小计，不构成任何未来盈利能力保证。

---

## 六、 工件交付清单与校验散列 (Deliverables & Checksums)

在目录 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_tri3inputfrontier` 中已成功生成以下文件（均遵循 worker 命名规范，绝无 primary_* 文件修改）：

| 文件名称 | 字节数 (Bytes) | 状态 | 说明 |
| :--- | :---: | :---: | :--- |
| `worker_tri3_input_frontier_candidates.json` | 577,018 | `COMPLETE` | 包含全部 82 组候选完整独立审计元数据及分类 |
| `worker_tri3_proposed_watchlist.json` | 6,187 | `COMPLETE` | 纯配置元数据 Watchlist，标记 PLANNED_NOT_RUN |
| `worker_tri3_shadow_diagnosis_selection.json` | 37,741 | `COMPLETE` | Top 5 入选全环影子诊断候选详单 |
| `worker_source_blob_capabilities.json` | 7,404 | `COMPLETE` | 11 项源码 Blob SHA、真实 SHA256、行号与能力范围 |
| `worker_delivery.json` | 1,036 | `DELIVERED` | worker 交付元数据与核验摘要 |

---

## 七、 自动化单元测试执行实测 (Test Suite Stdout)

测试套件 `tools/chain_census/test_t008_tri3_input_frontier.py` 完整执行结果：

```
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3
cachedir: .pytest_cache
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-tri3inputfrontier
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 18 items

tools/chain_census/test_t008_tri3_input_frontier.py::test_1_triangle_permutation PASSED [  5%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_2_duplicate_hash_metadata_conflict PASSED [ 11%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_3_fourcycle_unsupported_by_tri3_length PASSED [ 16%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_4_native_to_weth_creates_collapse PASSED [ 22%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_5_usdg_not_alias PASSED [ 27%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_6_hook_field_missing_or_nonzero PASSED [ 33%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_7_cashunknown_explicit_and_not_zero PASSED [ 38%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_8_two_orientations_and_rotation PASSED [ 44%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_9_no_assumed_execution_and_incompatible_executor PASSED [ 50%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_10_decimal_precision_ge_50 PASSED [ 55%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_11_end_to_end_real_data_integrity PASSED [ 61%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_12_source_blobs_real_git_reading PASSED [ 66%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_13_weth_derived_from_git_proving_not_420000 PASSED [ 72%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_14_weth_input_changed_test PASSED [ 77%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_15_source_hash_changes_and_inversion PASSED [ 83%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_16_topological_rot_vs_configured_base_paths_count_different PASSED [ 88%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_17_source_model_identity_unverified PASSED [ 94%]
tools/chain_census/test_t008_tri3_input_frontier.py::test_18_worker_delivery_generation PASSED [100%]

============================== 18 passed in 2.54s ==============================
```

**测试结论**: 18 项高精度（Decimal $\ge 50$）单元与回归测试全部通过（通过数=18，失败数=0，差值=0）。
