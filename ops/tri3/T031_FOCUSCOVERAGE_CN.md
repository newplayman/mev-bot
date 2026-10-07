# T031 观察现金流闭环关注清单结构覆盖审计报告

## 1. 任务背景与审计边界

本任务（T031）针对此前观测并确认的 **146 条严格现金流闭环路径（strict plain cash cycles）** 展开**研究关注清单（Focus Watchlist）结构覆盖度（Structural Coverage）与配对持久性（Pair Persistence）审计**。
本审计恪守以下第一性原则与安全边界：
- **前台纯只读运行（Foreground Only）**：绝不发起任何网络、RPC、SSH、HTTP 或浏览器请求；
- **文件无损保留（No Deletion）**：严禁执行任何文件删除或清理操作（不调用 unlink/rmdir/rmtree/rm，测试夹具通过外部 TMPDIR 的 mkdtemp 保留）；
- **零特权操作**：严禁任何私钥、签名、资金、环境转储或生产进程控制操作；
- **负向发现客观接纳**：禁止预写写死结论句子，所有裁决句由判据变量与数值动态拼装，能随数据完全翻转；绝不粉饰部分覆盖或未覆盖之客观事实；
- **禁止形容词替代计算**：任何结论必须紧随实测数值与差值；无法折算时明确阐明阻断原因；
- **退化样本独立排查**：样本 $n < 5$ 或分母为 0 显式标记 `DEGENERATE`，不混入总判。

---

## 2. 输入证据凭据与哈希/尺寸清单

本次审计严格消费以下 5 项确定性输入源，其实测 SHA256 哈希与字节如下：

| 输入证据项 | 绝对路径 / 来源 | 字节数 (Bytes) | SHA256 哈希 |
| :--- | :--- | :--- | :--- |
| **T006e 现金路径** | `.../ops/t2/census/T006e_primary/actual_spray_accounting.json` | 3,771,209 | `0b7ae9e847c17cff17e9ec884b55e3cecfce7ec2247ba8d6fce7c0f1e63a8fc4` |
| **形式化元数据** | `.../ops/t2/feed/T002-capture/formal-inputs.jsonl` (Line 3 pools) | 2,280,266 | `f94ff8a8ff8855cf83d25ceea2ba2c2c0ce9aeebba9b85c18408f653457a44f8` |
| **关注清单配置** | `.../ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json` | 747,408 | `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f` |
| **配对持久性缓存** | `.../ops/t2/census/T031_focus_inputs/tri3_focus_pair_persistence.json` | 1,482,466 | `9e6c5e80bac38e276942cfe3ca6af66db3315a90a06146c2ae057232067fe7d6` |
| **T018 运行参数** | `.../ops/t2/census/T018_run4_final_metrics.json` (args only) | 32,582 | `f38ffb4f3b794bf29a6711a1a724b12c6a084eb8e3fbbe98f1a23a31fe319b9d` |

---

## 3. 55 池描述性拓扑足迹分析 (Pool Footprint)

在 146 条已确认现金流路径中，去重后共涉及 **55 个独立流动性池**。经与形式化元数据输入（formal-inputs.jsonl 第 3 行 `value.pools`）全量比对：
- **形式化元数据匹配池数**：55 / 55（匹配率 = 100.0%，差值 = 0）；
- **协议/工厂分布（保持原始元数据标签，绝不臆测品牌）**：
  - `uniswap_v3`: 13 个池
  - `other_v3_factory_0x5481864d`: 10 个池
  - `ramses_v3`: 7 个池
  - `other_v3_factory_0x16494a80`: 7 个池
  - `other_v2_factory_0x8bceaa40`: 4 个池
  - `other_v3_factory_0xece6ecd6`: 4 个池
  - `other_v3_factory_0xaa5865dc`: 2 个池
  - `other_v3_factory_0x1ac9db4a`: 2 个池
  - `other_v3_factory_0x6fdf38f9`: 1 个池
  - `other_v3_factory_0xe51960f1`: 1 个池
  - `other_v3_factory_0x0ec554f0`: 1 个池
  - `other_v2_factory_0xa95da9b9`: 1 个池
  - `other_v3_factory_0xf03875b5`: 1 个池
  - `other_v3_factory_0xcefc5da4`: 1 个池
- **池类型架构**：
  - `V3-like` (`is_v3=True`): 50 个池 (90.909091%)
  - `V2-like` (`is_v3=False, is_v4=False`): 5 个池 (9.090909%)
  - `V4-like` (`is_v4=True`): 0 个池 (0.0%)
- **Hook 状态**：55 个池中无任何挂载非零 Hook 的池（Hooked 数量 = 0）。

---

## 4. 146 条现金闭环结构覆盖评测

对 146 条已确认现金流路径在研究关注清单（`tri3_focus_watchlist.json`）中的覆盖状态进行逐腿比对：

### 4.1 覆盖分档统计
- **闭环总数**：146 条
  - 双腿闭环（2 legs）：108 条
  - 三腿闭环（3 legs / 三角套利）：37 条
  - 四腿闭环（4 legs）：1 条
- **全腿结构覆盖（All Legs Covered）**：**141 条**（占比 = 96.575342%）
- **部分腿覆盖（Partial Legs Covered）**：**3 条**（占比 = 2.054795%）
- **零腿覆盖（No Legs Covered）**：**2 条**（占比 = 1.369863%）

### 4.2 缺失池明细清单（7 个独立池）
全量闭环中共发现 **7 个独立池**未被关注清单包含：

| 缺失池地址 | 协议类别 (Venue) | V3/V4 标记 | 原始工厂 (Factory) | 美元成交量 (USD Volume) | 费率 (Fee bps) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `0x23fc3e56343c115a82ad6b69583b40e0f4030d4e` | `uniswap_v3` | V3=True, V4=False | `0x1f7d7550b1b028f7571e69a784071f0205fd2efa` | 17,065.36 | 30.0 |
| `0x555d770f5ccf2d2ad1b67ff11519698fffa24693` | `other_v3_factory_0x6fdf38f9` | V3=True, V4=False | `0x6fdf38f92ead1adfc04b73aaa947ab254f6c0916` | 15,387.96 | 30.0 |
| `0x9c2d4f4cf35d2f974d8220840de5773b518d72bc` | `uniswap_v3` | V3=True, V4=False | `0x1f7d7550b1b028f7571e69a784071f0205fd2efa` | 9,777.81 | 100.0 |
| `0xbde4b6e7f65d8944712d8b87b9820fddcbe93b60` | `other_v3_factory_0x16494a80` | V3=True, V4=False | `0x16494a80e08bcb9285d87b67149d7b01774d82f8` | 17,139.58 | 35.0 |
| `0xbf3bb81de6285b8310a028d1c2cd38f9419d54c1` | `other_v2_factory_0x8bceaa40` | V3=False, V4=False | `0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f` | 2,361,629.69 | 30.0 |
| `0xd835548370eda48d88c7dfa780c3651c67a70694` | `ramses_v3` | V3=True, V4=False | `0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8` | 504,632.62 | 100.0 |
| `0xf6831aaf374b353757f0de6b3dd2a74697671c69` | `other_v3_factory_0xe51960f1` | V3=True, V4=False | `0xe51960f1b45f1c9fb6d166e6a884f866fc70433b` | 1,374,174.20 | 30.0 |

---

## 5. 现金聚合与资产隔离核算

### 5.1 聚合准则
1. **单闭环单代币仅计一次（Counted Once per Cycle）**：严禁按池数量或腿数量重复累加闭环头寸；
2. **非同质资产严禁跨币种相加（Unlike Assets Never Combined）**：观察涉及 `0x5fc5...` 与 `0x0bd7...` 两种不同底层代币，在无定序时点确定性无套利预言机报价的情况下，无法折算法币总值，必须严格按代币独立核算。

### 5.2 分档核算数据表

| 结构覆盖分档 | 代币地址 | 闭环数 | 原生累加现金 (Raw Cash) | 守恒性校验 |
| :--- | :--- | :--- | :--- | :--- |
| **全腿覆盖 (All Legs)** | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | 17 | 3,974,932 | 一致 (差值=0) |
| **全腿覆盖 (All Legs)** | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | 124 | 88,814,698,586,429 | 一致 (差值=0) |
| **部分覆盖 (Partial)** | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | 2 | 39,601 | 一致 (差值=0) |
| **部分覆盖 (Partial)** | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | 1 | 9,896,138,191,198 | 一致 (差值=0) |
| **零腿覆盖 (None)** | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | 0 | 0 | 一致 (差值=0) |
| **零腿覆盖 (None)** | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | 2 | 17,599,575,391,490 | 一致 (差值=0) |
| **总计 (Total)** | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | 19 | 4,014,533 | 守恒检验通过 (Sum=Total) |
| **总计 (Total)** | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | 127 | 116,310,412,169,117 | 守恒检验通过 (Sum=Total) |

> [!IMPORTANT]
> **结构性资格不等于链上就绪性**：结构性配置覆盖（Structural Eligibility）仅证实闭环中的池在拓扑清单中存在，绝不代表实时链上状态完备性（Current State Readiness）或可执行净套利利润（Executable Profit）。

---

## 6. 配对持久性与标量判据审计

### 6.1 双腿闭环配对持久性
在 108 条双腿闭环中：
- **持久性缓存记录存在**：**103 条**闭环（去重后涉及 28 个独立配对，占比 = 95.370370%）；
- **持久性缓存记录缺失**：**5 条**闭环（涉及 5 个独立配对）；根据规范，缺失记录明确标记为 **`UNKNOWN`**，**绝非 FAILED**；
- **标量判据读取**：所有存在记录均提取标量（`n`, `close_le1_frac`, `p_alive_end_of_plus3`, `duration_p50`, `arbitrage_close_frac` 等）；
- **退化检测**：实测 28 个配对样本数均满足 $n \ge 5$ 且 `insufficient=False`，退化样本数 = 0。

### 6.2 多腿闭环与价格/Tick 状态
- **三腿/四腿闭环（38 条）**：多腿三角/多跳套利不具备跨池双向配对持久性单记录，按规范评估为 **`UNKNOWN`**（非 FAILED）；
- **价格与 Tick 状态**：静态离线输入中不包含实时价格/Tick 状态，按规范全量标记为 **`UNKNOWN`**。

---

## 7. 历史配置连续性与执行能力独立评测

### 7.1 文件哈希快照 vs 历史连续性
- **实测关注清单 SHA256**：`cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f`
- **T018 run4 args 记录哈希**：`cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f`
- **哈希比对结果**：`sha_matches = True`；文件名基名 `tri3_focus_watchlist.json` 比对一致。
- **历史连续性裁决**：**`HISTORICAL_CONFIG_CONTINUITY_UNKNOWN`**
  - **因果边界**：当前静态文件哈希与文件名匹配仅证明当前快照与 run4 启动参数一致，并非 run4 运行全程或历史各时点文件未发生修改的链上/运行时凭证。历史配置连续性明确判定为 `UNKNOWN`。

### 7.2 三腿 vs 双腿执行能力
- **配置源检查**：`tri3_focus_watchlist.json` 结构中不包含任何针对三腿执行能力的定义字段（`has_explicit_tri_capabilities = False`）；
- **CLI 参数边界**：虽然 T018 命令行包含 `enable_tri: True`，但严禁仅从 CLI 启动参数推断代码真实运行时行为；
- **能力裁决**：**`TRI_VS_2LEG_CAPABILITIES_UNKNOWN`**。

---

## 8. 审计裁决汇总表

| 审计维度 | 动态裁决代码 (Verdict Code) | 数值判据与差值依据 | 退化状态 (Degenerate) |
| :--- | :--- | :--- | :--- |
| **结构覆盖度** | `PARTIAL_STRUCTURAL_COVERAGE` | 全覆盖=141 (96.58%), 部分=3 (2.05%), 零覆盖=2 (1.37%), 缺失池=7 | `VALID_SAMPLE` (n=146) |
| **现金流聚合** | `CASH_CONSERVED_PER_TOKEN_ONCE_PER_CYCLE` | 守恒性校验=True; 2类不同底层代币按各自维度独立核算，跨币种相加阻断 | `VALID_SAMPLE` |
| **配对持久性** | `PAIR_PERSISTENCE_CRITERIA_PROCESSED` | 双腿记录存在=103/108 (95.37%), 缺失=5 (评估为UNKNOWN非FAILED); 价格/Tick=UNKNOWN | `VALID_SAMPLE` (n=108) |
| **历史配置连续性** | `HISTORICAL_CONFIG_CONTINUITY_UNKNOWN` | 当前实测哈希与参数哈希差值=0 (匹配=True)，静态匹配非历史连续证明 | `VALID_SAMPLE` |
| **多腿执行能力** | `TRI_VS_2LEG_CAPABILITIES_UNKNOWN` | 配置文件无三腿结构声明 (False)，禁止仅凭CLI参数推断运行时内部行为 | `VALID_SAMPLE` |

---
**审计执行状态**：前台独立执行完毕，无网络/无RPC/无删除，已生成确定性主产物 JSON。
