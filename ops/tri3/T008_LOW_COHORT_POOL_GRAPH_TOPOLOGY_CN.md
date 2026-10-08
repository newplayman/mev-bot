# T008 低参与度队列经济图拓扑分析与结构性决策报告

> **执行原则声明**：
> 1. 本报告与对应分析工具严禁预先写死任何结论性句子，所有结论均由判据变量与数值计算动态拼装，能随底层数据翻转。结论为负是完全可接受、甚至预期的客观事实，不作任何粉饰。
> 2. 严禁用形容词替代计算。任何比较必须紧跟数值与差值；做不出换算处明确标明「无法折算，原因是 X」。
> 3. 判据退化由脚本自动识别并独立报告。分母接近 0 或某档样本量 $n < 5$ 显式标注 `DEGENERATE`，排除出总裁决。
> 4. 本文统一表述为「独立复算基准」、「只读参考基准」或「原始数据基准」，遵守不使用特定私有前缀规范。

---

## 1. 审计背景与 12,403 笔全量交易基准重算

依据只读输入证据 `T005_basis.jsonl`（SHA256: `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1`），本工具对全量交易进行了逐笔去重与路由哈希序列聚类重算：

* **全量交易笔数**：共计 12,403 笔（状态包含 `CONFIRMED` 与 `CONFIRMED_SINK`），独立交易哈希集合严格为 12,403 笔，重复交易哈希数为 0。
* **唯一路由组数量**：按存储的池序列与代币序列键 `(tuple(pools), tuple(tokens), "UNKNOWN")` 聚合，共计检出 5,463 组唯一路由。
* **低参与度诊断队列定义**：
  * **Cohort 1**（调用方地址 $\le 1$ 且总交易数 $n \ge 5$）：13 组路线，覆盖 92 笔交易。
  * **Cohort 2**（调用方地址 $\le 2$ 且总交易数 $n \ge 5$）：24 组路线，覆盖 203 笔交易。
  * **Cohort 5**（调用方地址 $\le 5$ 且总交易数 $n \ge 5$）：178 组路线，覆盖 1,244 笔交易。
* **嵌套关系守恒与防双重求和**：
  $$\text{Cohort 1} (13) \subset \text{Cohort 2} (24) \subset \text{Cohort 5} (178)$$
  各队列之间为严格包含关系，严禁将各队列总额跨组相加。与独立复算参考工件对比，路线数（13/24/178）、交易数（92/203/1244）、已知现金净额（误差 $< 10^{-20}$ USD）实现精确无缝对齐。

---

## 2. 经济图拓扑形式化分类与判据

历史基准记录的池序列与代币序列仅为链上事件的列表投影，并不代表交易实际走完的方向或顺序。为了科学界定每个路线的真实图结构，我们以每个物理池（或 V4 PoolKey 哈希）为无向边 $e=\{u, v\}$，以代币合约地址为图节点 $V$，建立无向多重图 $G=(V, E)$ 并进行形式化拓扑分类：

### 2.1 地址与哈希类型化校验
* **20 字节 EVM 地址**：符合正则 `^0x[0-9a-fA-F]{40}$`（长度 42 字符），类型归入 `EVM_ADDRESS_20B`。代币合约必须强制满足此类型，否则判入 `missing_metadata_unknown`。
* **32 字节池哈希 / PoolId**：符合正则 `^0x[0-9a-fA-F]{64}$`（长度 66 字符），类型归入 `POOL_ID_32B`。
* **原生零地址合法性与严格布尔解析**：
  * `0x0000000000000000000000000000000000000000` 仅在 Uniswap V4 显式元数据下合法。
  * 布尔字段解析严格杜绝 Python 原生 `bool("false") == True` 陷阱，字符串 `"false"`、`"0"` 严格解析为 `False`。
  * 原生零地址在非 V4（或 V4 证据不充分/矛盾）下不得仅凭 venue 自标签兼容冒充类型证明，一律归入 `missing_metadata_unknown`。
* **冲突元数据仲裁与动态手续费区分**：
  * 若同一池在全量基准不同交易中出现相互矛盾的代币对定义（无序代币对集合数 $> 1$），强制标记为代币图冲突（`TOKEN_GRAPH_CONFLICT`），元数据判定为 `UNKNOWN`，严禁静默首个胜出（first-win）。经全量扫描，基准内代币图冲突池数量为 0。
  * 若仅费率字段 `fee` 发生变动而代币对一致，判定为正常的动态费率变动（`FEE_DYNAMIC_CHANGE`），不判定为代币图冲突。全量基准中费率变动池数量亦为 0。

### 2.2 资产勘误：真实 WETH 地址核验与 USDG 反例区分
* **9c 源码真实 WETH 地址**：
  根据 9c 执行引擎源码 `rh_engine/src/order_adapter.rs: line 21`（commit: `9c6884f0f1c923ffa84c197da8913b9856125939`，文件总字节数 48,870，SHA256: `bbc50809ac9dea95eed184f13c8a4dc1d11bb9a5179a2d70459075626fed0a41`），明确定义：
  ```rust
  pub const WETH_ADDRESS: &str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73";
  ```
* **USDG 反例说明**：
  地址 `0x5fc5360d0400a0fd4f2af552add042d716f1d168` 在 9c 引擎及测试用例中明确定义为 **USDG**（精度 6 位的美元稳定币）。若将其误写为 WETH，会导致将原生零地址与稳定币的交易对误当作原生币与 WETH 的交易对，造成严重跨精度、跨资产拓扑误判。
* **别名归一化的源证明要求 (Unproven Source Path)**：
  在 9c 执行引擎代码中，不存在将 `0x000...000` 自动映射为 WETH 的执行路径。因此：
  * **主基准判定以原始图 (Raw Ground Truth) 为准**。
  * 假定归一化图仅作为对比场景（`HYPOTHETICAL_ALIAS_SCENARIO`）暴露，其状态标记为 `UNPROVEN_SOURCE_PATH`，不认证为实际链上执行路径。
  * 在更正为真实 WETH 地址后，Cohort 1/2/5 中原生零地址与真实 WETH 共存的路线数严格为 **0**（此前误报的 23 组共存路线实为原生零地址与 USDG 共存）。

### 2.3 五类图拓扑判定标准
1. **并行双资产多场馆 (`parallel2assetvenues`)**：
   * 独立代币节点数 $|V| = 2$。
   * 所有池边连接完全相同的无序代币对 $\{u, v\}$，即独立代币对数 $= 1$。
   * 边数 $|E| \ge 2$（$|E|=2$ 为标准双场馆空间套利；$|E| \ge 3$ 为同代币对 3+ 场馆并行套利）。
   * 无自环。
2. **精确 3 资产闭合三角 (`exact3asset_closed_triangle`)**：
   * 独立代币节点数 $|V| = 3$，池边数 $|E| = 3$。
   * 包含 3 个完全不同的代币对，且每个节点的度数均为 2（$\forall v \in V, \deg(v) = 2$）。
   * 图严格连通且无自环，形成封闭的 3-cycle（即 $A-B-C-A$）。
3. **4+ 简单多边形环路 (`simple_cycle_4plus`)**：
   * 独立代币节点数 $|V| \ge 4$，边数 $|E| = |V|$。
   * 每个节点的度数均为 2，图严格连通，无多重边且无自环，构成闭合多边形环路。
4. **分支 / 多重边 / 不闭合 (`branched_multiedge_nonclosure`)**：
   * 存在度数 $=1$（悬挂末端）或度数 $\ge 3$（中继枢纽）的节点。
   * 或存在多重边与自环。
5. **元数据缺失 (`missing_metadata_unknown`)**：
   * 路线中任意池缺失有效元数据或标识符非法。图结构保持 `UNKNOWN`，不作永久性负判。

---

## 3. 13 / 24 / 178 各队列拓扑分布与收益分解

对 Cohort 1、Cohort 2 和 Cohort 5 进行全量拓扑计算，所有数值均采用 60 位精度高精度运算，细分结果如下表：

### 表 1：各队列经济图拓扑分类明细与退化保留分析

| 诊断队列 | 拓扑分类类别 | 路线数 | 交易笔数 | 已知现金净额 (USD) | 未知净额笔数 | 全 4h 档 $n<5$ 退化路线数 | 剔除 Top 4h 净额 (USD) | 留存率 (Retention) | 最大单笔事件占比 | 原生/真实WETH 共存路线数 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Cohort 1** ($from \le 1$) | **parallel2assetvenues** | 4 | 25 | 0.1726873992071831513 | 0 | 2 (50.00%) | 0.0370646549429731671 | 21.46% | 21.52% | 0 |
| | **exact3asset_closed_triangle** | 8 | 60 | 20.4292669717443090687 | 0 | 5 (62.50%) | 7.9620606014496253457 | 38.97% | 8.58% | 0 |
| | **simple_cycle_4plus** | 1 | 7 | 0.7090846999063999320 | 0 | 1 (100.0%) | 0.2037891171701004974 | 28.74% | 32.21% | 0 |
| | **合计 (不跨组累加)** | **13** | **92** | **21.3110390708578921520** | **0** | **8 (61.54%)** | **8.2029143735626990102** | **38.49%** | **8.22%** | **0** |
| **Cohort 2** ($from \le 2$) | **parallel2assetvenues** | 9 | 94 | 0.2526287939863310453 | 46 | 6 (66.67%) | 0.0117728485732098048 | 4.66% | 15.66% | 0 |
| | **exact3asset_closed_triangle** | 11 | 83 | 20.5578788719643255557 | 0 | 6 (54.55%) | 7.9830502849947983108 | 38.83% | 8.53% | 0 |
| | **simple_cycle_4plus** | 3 | 19 | 1.0186420151041340520 | 0 | 2 (66.67%) | 0.2771994336249274974 | 27.20% | 22.42% | 0 |
| | **missing_metadata_unknown** | 1 | 7 | 0.0172163998284129596 | 0 | 0 (0.00%) | 0.0000000000000000000 | 0.00% (DEGENERATE) | 27.13% | 0 |
| | **合计 (不跨组累加)** | **24** | **203** | **21.8463660808832036126** | **46** | **14 (58.33%)** | **8.2720225671929356131** | **37.86%** | **8.02%** | **0** |
| **Cohort 5** ($from \le 5$) | **parallel2assetvenues** | 90 | 684 | 23.7706784219329809596 | 56 | 64 (71.11%) | 3.2340380844781447065 | 13.61% | 17.65% | 0 |
| | **exact3asset_closed_triangle** | 77 | 477 | 59.0810709671100992329 | 0 | 51 (66.23%) | 13.004997103233379203 | 22.01% | 7.73% | 0 |
| | **simple_cycle_4plus** | 9 | 71 | 3.9904474120778367860 | 0 | 4 (44.44%) | 0.4201220663396095184 | 10.53% | 11.65% | 0 |
| | **missing_metadata_unknown** | 2 | 12 | 0.0457599638153606919 | 0 | 0 (0.00%) | 0.0000000000000000000 | 0.00% (DEGENERATE) | 21.96% | 0 |
| | **合计 (不跨组累加)** | **178** | **1,244** | **86.8879567649362776704** | **56** | **119 (66.85%)** | **16.6591572540511334279** | **19.17%** | **5.26%** | **0** |

> [!NOTE]
> * **判据退化说明**：`missing_metadata_unknown` 分类中所有路线均集中在单一 4h 时间窗口内，剔除最大 4h 时间段后剩余收益为 0，留存率标为 `DEGENERATE`。
> * **全 4h 档 $n<5$ 退化率**：Cohort 1 为 61.54%（8/13），Cohort 2 为 58.33%（14/24），Cohort 5 为 66.85%（119/178）。过半数路线活跃度极其零散，缺乏在各个时间段稳定复现的交易频次。

---

## 4. 88 组 3+ 池多池投影路线的结构性决策

关于 Cohort 5 中检出的 **88 组 3+ 池多池投影路线**（合计捕获净额 63.11727834300329671078 USD，占 Cohort 5 总净额 86.88795676493627767041 USD 的 72.64%），我们对其核心结构归属做出以下明确裁决：

### 4.1 核心疑问与数据事实
* **核心疑问**：这 88 组多池投影高金额路线，究竟是**真候选 3 资产三角路径**，还是我方双腿引擎可通过截取 2 池子集分别覆盖的**双资产多场馆机会**？
* **事实核验结果**：
  * **真 3 资产闭合三角**：**77 组**（占比 87.50%），涉及 477 笔交易，历史捕获已知净额 59.08107096711009923285 USD。
  * **4 资产闭合多边形**：**9 组**（占比 10.23%），涉及 71 笔交易，历史捕获已知净额 3.9904474120778367860 USD。
  * **元数据缺失未定**：**2 组**（占比 2.27%），涉及 12 笔交易，历史捕获已知净额 0.04575996381536069193 USD。
  * **同代币对 3+ 场馆并行套利**：**0 组**（0.00%）。
* **裁决断言**：在 Cohort 5 的 88 组多池路线中，**没有任何一条**属于同代币对跨 3+ 场馆的并行套利。其结构全部是由 3 个或 4 个不同代币资产构成的封闭多资产环路。

### 4.2 双资产多场馆子集枚举测试与收益继承禁令
在全量基准（5,463 组路由）中，我们检索到了同代币对 3+ 场馆套利。针对此类路线，测试了 2 池子集枚举：
* **枚举规则**：对于 $k$ 个同代币对池，枚举所有组合 $C(k, 2)$ 作为双腿引擎候选种子。
* **收益继承核心禁令（Subset Non-Inheritance Rule）**：
  > **强制判据**：**2 池子集严禁继承历史多池群组的净收益！**
  > *原因*：历史多池交易是在多场馆之间通过多笔联动流动性交互实现的整体价差平抑。截取其中任意两个池作为独立两腿套利时，其面临的滑点、价差深度、Gas 损耗与对手方抢先交易环境完全不同。将历史多池捕获额等同于子集收益属于虚增预期的严重失实行为。

### 4.3 3 资产三角有界源码能力差 (Bounded Source Gap)
对于 77 组真 3 资产闭合三角路线：
1. **源码边界**：9c 源码执行适配器 `rh_plan/src/plan.rs: lines 170-175` 存在硬性代码校验：
   ```rust
   if plan.legs.len() != 2 {
       return Err(PlanRejectCode::PlanNotTwoLegLoop);
   }
   ```
   当前适配器仅支持 2-leg 环路，直接执行 3 腿三角会被拒绝。
2. **非永久性绝对负判**：此差距属于**有界源码能力差（Bounded Source Gap）**，即通过扩展 `rh_plan` 与 `rh_signer` 支持 3 腿循环即可消除该限制，并非数学或链上机制层面的不可行。
3. **执行顺序与获利方向缺失 (UNKNOWN)**：存储的池和代币数组只是日志提取中的静态投影，真实链上按哪条边作为起始注入、按顺时针还是逆时针流动盈利，缺乏追踪凭证，必须标记为 `DIRECTION_UNKNOWN`。
4. **未来竞争与预期收益未知 (UNKNOWN)**：历史已捕获价值 59.08 USD 仅为对手方历史已收割的存量，未来的每小时预期价值（Future USD/h）与市场竞争饱和度判定为 `UNKNOWN`。

---

## 5. Top 10 历史高金额 3+ 池路线图边明细

在 Cohort 5 的 88 组 3+ 池多池投影路线中，历史已知净额最高的前 10 条路线全部为**精确 3 资产闭合三角**，其图边明细、涉及场馆与费率如下：

### 表 2：Top 10 历史高金额 3+ 池闭合三角路线明细

| 排名 | 历史已知净额 (USD) | 交易数 | 涉及代币 (3 资产) | 边 1 池地址 / 场馆 / 费率 | 边 2 池地址 / 场馆 / 费率 | 边 3 池地址 / 场馆 / 费率 | 最大单笔占比 | 拓扑分类 (Raw) |
| :---: | :---: | :---: | :--- | :--- | :--- | :--- | :---: | :---: |
| **1** | 13.7641495 | 13 | USDG, 0xd0ca7111, 0xaf3d76f1 | `0xc3fc1d3d...` (V4, fee=10000)<br>USDG $\leftrightarrow$ 0xd0ca7111 | `0x00d2c56a...` (V4, fee=10000)<br>0xaf3d76f1 $\leftrightarrow$ 0xd0ca7111 | `0xaae0d815...` (V3, fee=500)<br>USDG $\leftrightarrow$ 0xaf3d76f1 | 12.73% | exact3asset_closed_triangle |
| **2** | 6.0629281 | 13 | USDG, 0xd0ca7111, 0x020bfc65 | `0xc3fc1d3d...` (V4, fee=10000)<br>USDG $\leftrightarrow$ 0xd0ca7111 | `0xbdc03ad5...` (V4, fee=10000)<br>0x020bfc65 $\leftrightarrow$ 0xd0ca7111 | `0x4b0c312f...` (V3, fee=10000)<br>0x020bfc65 $\leftrightarrow$ USDG | 11.86% | exact3asset_closed_triangle |
| **3** | 5.5192635 | 5 | USDG, 0xfa31d044, Native(0x0) | `0x367f70f0...` (V4, fee=49000)<br>USDG $\leftrightarrow$ 0xfa31d044 | `0x43273384...` (V4, fee=3000)<br>Native $\leftrightarrow$ 0xfa31d044 | `0x3b0cbf06...` (V4, fee=87)<br>Native $\leftrightarrow$ USDG | 81.66% | exact3asset_closed_triangle |
| **4** | 4.7422003 | 5 | USDG, Native(0x0), 0x62495198 | `0x24107d15...` (V4, fee=100)<br>Native $\leftrightarrow$ USDG | `0x43fea2e2...` (V4, fee=0)<br>Native $\leftrightarrow$ 0x62495198 | `0x7baedde6...` (V4, fee=50000)<br>USDG $\leftrightarrow$ 0x62495198 | 96.32% | exact3asset_closed_triangle |
| **5** | 4.2648555 | 6 | USDG, 0xfa31d044, Native(0x0) | `0x87e80420...` (V4, fee=41210)<br>USDG $\leftrightarrow$ 0xfa31d044 | `0x43273384...` (V4, fee=3000)<br>Native $\leftrightarrow$ 0xfa31d044 | `0x24107d15...` (V4, fee=100)<br>Native $\leftrightarrow$ USDG | 93.32% | exact3asset_closed_triangle |
| **6** | 3.6663136 | 5 | USDG, 0x39dbed3a, 0x2e8c3116 | `0xf2a0be59...` (RamsesV3, fee=1000)<br>0x39dbed3a $\leftrightarrow$ USDG | `0x230bc4a0...` (V4, fee=3000)<br>0x2e8c3116 $\leftrightarrow$ 0x39dbed3a | `0x592e3fb7...` (V4, fee=8388608)<br>0x2e8c3116 $\leftrightarrow$ USDG | 52.25% | exact3asset_closed_triangle |
| **7** | 2.6823352 | 5 | USDG, 0xfa31d044, Native(0x0) | `0x367f70f0...` (V4, fee=49000)<br>USDG $\leftrightarrow$ 0xfa31d044 | `0x43273384...` (V4, fee=3000)<br>Native $\leftrightarrow$ 0xfa31d044 | `0x24107d15...` (V4, fee=100)<br>Native $\leftrightarrow$ USDG | 45.41% | exact3asset_closed_triangle |
| **8** | 2.2419608 | 5 | USDG, 0x62495198, Native(0x0) | `0x293d3859...` (V4, fee=27860)<br>USDG $\leftrightarrow$ 0x62495198 | `0x43fea2e2...` (V4, fee=0)<br>Native $\leftrightarrow$ 0x62495198 | `0x3b0cbf06...` (V4, fee=87)<br>Native $\leftrightarrow$ USDG | 53.33% | exact3asset_closed_triangle |
| **9** | 2.0917159 | 8 | USDG, 0x2e8c3116, 0xf51fb54d | `0x592e3fb7...` (V4, fee=8388608)<br>0x2e8c3116 $\leftrightarrow$ USDG | `0x0ade8baa...` (V4, fee=5000)<br>0x2e8c3116 $\leftrightarrow$ 0xf51fb54d | `0x59de14b6...` (V4, fee=3000)<br>USDG $\leftrightarrow$ 0xf51fb54d | 36.98% | exact3asset_closed_triangle |
| **10** | 1.8265470 | 5 | USDG, 真实WETH, 0x385f4f8a | `0x52e65b17...` (V3, fee=100)<br>真实WETH $\leftrightarrow$ USDG | `0xe2c12a73...` (V3, fee=3000)<br>真实WETH $\leftrightarrow$ 0x385f4f8a | `0x46525dc1...` (V4, fee=2969)<br>0x385f4f8a $\leftrightarrow$ USDG | 73.13% | exact3asset_closed_triangle |

> [!IMPORTANT]
> * **收益集中度特征**：Top 10 中多条路线呈现极强的单笔利润驱动特征（例如 Rank 4 最大单笔占比达 96.32%，Rank 5 达 93.32%，Rank 3 达 81.66%）。表明历史累计净额由极端离群值主导，不具备日常稳态微利套利的频次特征。
> * **原生零地址介入特征**：Top 10 中有 5 条路线（Rank 3, 4, 5, 7, 8）包含 Uniswap V4 的原生 ETH 零地址池（`0x000...000` 与 USDG 及另一代币），验证了 V4 原生代币池在三角套利中的深度参与。
> * **真实 WETH 参与验证**：Rank 10 真实呈现了包含 `WETH_ADDRESS` (`0x0bd7d308...`)、`USDG` 与 `0x385f4f8a...` 的三资产闭合三角套利。

---

## 6. 反例验证与单元测试覆盖

为杜绝分类退化、类型缺陷与别名误判，在 `test_t008_low_cohort_pool_graph_topology.py` 中构建并执行了 16 组定向反例测试，测试通过率 100%（16/16 Passed）：

1. `test_01_exact3asset_triangle`: 验证 3 资产 3 边完全闭合三角分类正确性与节点度数（全 2）。
2. `test_02_parallel3pools_multivenue`: 验证 3 池同一代币对判定为 `parallel2assetvenues`，并断言子集禁绝继承历史群组净额。
3. `test_03_native_real_weth_mismatch_and_dual_exposure`: 验证真实 WETH 与原生零地址在原始视图为合法 3 资产三角，归一化后坍缩为自环多重边。
4. `test_04_native_usdg_no_alias_distinction`: 验证原生零地址与 USDG 绝非别名（6位稳定币 vs 18位原生币）。
5. `test_05_unproven_source_path_rule`: 验证源码缺少 actual path 时不可由入参布尔值冒充源证明，明确标为假定场景。
6. `test_06_strict_bool_parsing_and_non_v4_zero_address`: 验证严格布尔解析，杜绝 `bool('false')` 陷阱，拒绝非 V4 池出现原生零地址。
7. `test_07_invalid_token_20b_identifier`: 验证代币必须为 20 字节 EVM 地址，非法代币安全判定为 `missing_metadata_unknown`。
8. `test_08_bad_missing_token_metadata`: 验证缺失代币元数据安全判定为 `missing_metadata_unknown`。
9. `test_09_dedup_conflict_and_fee_distinction`: 验证代币图冲突进入 `UNKNOWN`，同时确认动态费率变化不误判冲突。
10. `test_10_reflexive_self_loop_or_duplicate_pool`: 验证自环边或多重边安全归入 `branched_multiedge_nonclosure`，不被误判为三角闭环。
11. `test_11_branched_multiedge_nonclosure`: 验证星型/分支不闭合结构正确归入 `branched_multiedge_nonclosure`。
12. `test_12_simple_cycle_4plus`: 验证 4 节点封闭环路正确归入 `simple_cycle_4plus`。
13. `test_13_twoedges_twonodes`: 验证标准双池双资产套利归入 `parallel2assetvenues`。
14. `test_14_pool_multi_identifier_lengths`: 验证 20B 地址与 32B 哈希的长度类型化解析。
15. `test_15_unknown_net_conservation`: 验证未知收益计数器与 Decimal 现金的高精度隔离累加。
16. `test_16_actual_n_classes_conservation_and_delivery_manifest`: 验证 13/24/178 队列分类守恒性（Cohort 1 为 13=8+4+1，Cohort 2 为 24=11+9+3+1，Cohort 5 为 178=77+90+9+2，且 88=77+9+2+0）与 SHA256 清单一致性。

---

## 7. 交付文件清单与 SHA256 哈希

本次离线审计工作产出的全部合法工件均已严格写入只读目标目录与允许文件列表：

### 7.1 代码与测试文件（工作区允许文件）
* `tools/chain_census/t008_low_cohort_pool_graph_topology.py`
* `test_t008_low_cohort_pool_graph_topology.py`
* `ops/tri3/T008_LOW_COHORT_POOL_GRAPH_TOPOLOGY_CN.md`

### 7.2 审计工件文件（OUT_DIR: `.../T008_offline_lowcohorttopology`）
* `input_sha256_manifest.json`: 输入依赖文件（8 项）的真实 SHA256 读取计算清单。
* `T008_counterexamples.json`: 包含 14 项形式化反例定义的对照库。
* `t008_low_cohort_pool_graph_topology.json`: 包含 12,403 笔交易、5,463 路线组重算数据、13/24/178 队列拓扑明细、Top 10 闭合三角路线与 88 组多池决策的完整结构化数据。
* `worker_delivery.json`: 包含作者 (worker)、交付状态 (DELIVERED)、9c 源码提交哈希与队列聚合摘要的验收清单。
