# T007f 宽输入变体（WIDE INPUTS）分析与交付报告

## 1. 执行概述与事实基准

本报告由离线确定性分析工具 `tools/chain_census/t007_wide_inputs.py` 独立计算生成，并由单元测试 `test_t007_wide_inputs.py` 严格验证。分析基于以下只读公开证据源与归档源码：
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled`（公开配置文件：`watchlist.json`, `pool_whitelist.json`, `pair_persistence.json`, `plan_config.json`）
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json`（T031 当前 1080 焦点池元数据源，SHA256: `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f`）
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T006-logs/20261008c/rh_tax_probe_cache.engine.20261008c.json`（T018 运行时特定税费缓存）
- 归档源码包与逐文件冻结 SHA256：
  - 源码归档包：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz`（SHA256: `317204f09200feb75b75acbe85fde0e2afe65b91be5994e265928d979e728cb3`）
  - 订单适配器源码：`rh_engine/src/order_adapter.rs`（SHA256: `bbc50809ac9dea95eed184f13c8a4dc1d11bb9a5179a2d70459075626fed0a41`）
  - 变体规则配置：`config/unsupported_v3_variants.toml`（SHA256: `a5c7178172e6391328f713df90ecb86ec84dead7f3167e8922077b84f0563168`）
  - 变体源码模块：`rh_quote/src/unsupported.rs`（SHA256: `6cb31a969428edf978d9bdef39b9d0f5e6b618a0efe1616cb3f0a387bed503a5`）

> **原则声明**：结论为负是可接受、甚至预期的结果，绝不进行任何形式的粉饰。禁止使用定性形容词替代计算；所有比较必须紧跟确切数值与差值。拓扑分析无法折算为价格、预期收益 (EV) 或 $/h，原因是拓扑结构仅包含池标识与静态参数，不包含链上瞬时储备量、实际订单流、报价深度滑点与执行Gas损耗。实际 EV 及节点承载能力在未来物理回放实验前维持 UNKNOWN。

---

## 2. 原始 736 差集、78 覆盖与 359 宽候选池集合正交性解析

在构建第四个宽输入变体前，必须完全独立复核集合关系，并明确澄清拓扑区别：
1. **白名单总量与去重验证**：
   - 原始 `pool_whitelist.json` 总行数：3674 行。
   - 小写去重后物理池数量：3674（重复数 = 0，格式畸形数 = 0）。
   - 池类型分布：20 字节池 (V2/V3) = 848，32 字节池 (V4) = 2826。
2. **基线监控池总量验证**：
   - 原始 `watchlist.json` 池总量：3023。
   - 小写去重后池数量：3023（格式畸形数 = 0，代币冲突数 = 0）。
   - 池类型分布：20 字节池 (V2/V3) = 720，32 字节池 (V4) = 2303。
3. **差集复核**：
   - 交集池数量：$\text{Watchlist} \cap \text{Whitelist} = \mathbf{2938}$。
   - 原始白名单独有缺失池差集 ($\text{Whitelist} \setminus \text{Watchlist}$)：$3674 - 2938 = \mathbf{736}$（差值绝对值 736，与预期偏差为 0）。
     - 其中 20 字节池：212
     - 其中 32 字节池：524
   - 从 T031 焦点源 (1080 池) 中解析出的白名单缺失池：**78 个**（全部 100% 通过 12 项严格 Schema 校验）。
   - 未能从焦点源解析的白名单缺失池：$736 - 78 = \mathbf{658}$ 个（确认为 `missing_from_source` 数据缺失，非路由故障）。
4. **与 359 宽候选池的本质区别（集合严格正交）**：
   - 原始缺失 736 池定义为：$\text{Whitelist} \setminus \text{Baseline Watchlist}$（**在白名单内**，但基线监控未纳入的池）。
   - 宽输入候选 359 池定义为：$\text{Focus} \setminus \text{Whitelist}$（T031 焦点池中**位于原始白名单之外**的高频池）。
   - **集合交集严格为 0**：$\text{Missing 736} \cap \text{Outside White 359} = \mathbf{\emptyset}$（重叠池数 = 0）。
   - 两者属于黑白分明的不同拓扑集合，绝不可混为一谈。

---

## 3. FOCUS_OUTSIDE_WHITE 高频池深度分群与特征分析

### 3.1 总体统计与 Schema 强类型校验
- **T031 Focus Watchlist 池总数**：1080。
- **Focus 在白名单内池数**：721。
- **Focus 在白名单外候选池总数 (`FOCUS_OUTSIDE_WHITE`)**：$1080 - 721 = \mathbf{359}$ 个池。
- **真实 9c ExportedPool 严格 Schema 校验**：
  - 12 项强校验（PoolKey 标识一致性、20 字节 Token 格式、`is_v3`/`is_v4` 布尔互斥与物理池长度兼容、`fee_bps` 有限数值且非 bool、`fee_ok` 严格布尔、`fee` u32、`tick_spacing` i32、`hooks`/`factory` 地址合法性、`usd_volume` 有限数值、`venue`/`fee_status` 字符串）。
  - **结构合法池 (Structurally Valid)**：**359 个**（100.0%）。
  - **结构畸形池 (Structurally Invalid)**：**0 个**（Fail-closed 拦截生效，无残缺行放行）。

### 3.2 属性分群（Cohorts）
1. **费率合规性 (`fee_ok`)**：
   - `True`：359 个池（100.0%）。
   - `False`：0 个池。
2. **Hooks 状态（零地址 vs 非零地址）**：
   - `zero_or_null`（`0x0000000000000000000000000000000000000000` 或 None）：**221 个池**（61.56%）。
   - `nonzero`（非零 Hook 合约地址）：**138 个池**（38.44%）。
3. **物理池类型分布**：
   - 32 字节哈希标识 (V4)：**268 个池**（74.65%）。
   - 20 字节地址标识 (V2/V3)：**91 个池**（25.35%）。
4. **与 Baseline 存量监控池重叠状态**：
   - Baseline 中本已包含的白名单外池（watchlist_only 85 中的重叠项）：**47 个池**。
   - 对 Baseline 为全量全新的池：$359 - 47 = \mathbf{312}$ 个池。

### 3.3 详细 Venue 分布清单（17 种 Venue）
| 序号 | 场所名称 (`venue`) | 池数量 (n) | 占比 (%) | 适配器角色定位 | 报价能力状态 (Quoteability) |
|:---:|:---|:---:|:---:|:---|:---|
| 1 | `uniswap_v4` | 268 | 74.65% | `STANDARD_VENUE_CANDIDATE` | `UNKNOWN`（预注册候选，待物理回放实测证明） |
| 2 | `other_v3_factory_0x1ac9db4a` | 50 | 13.93% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 3 | `uniswap_v3` | 17 | 4.74% | `STANDARD_VENUE_CANDIDATE` | `UNKNOWN`（预注册候选，待物理回放实测证明） |
| 4 | `other_v2_factory_0x8bceaa40` | 3 | 0.84% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 5 | `ramses_v3` | 3 | 0.84% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 6 | `other_v3_factory_0xece6ecd6` | 3 | 0.84% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 7 | `other_v3_factory_0x16494a80` | 3 | 0.84% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 8 | `other_v2_factory_0x3f9010f8` | 2 | 0.56% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 9 | `other_v2_factory_0xd8495e39` | 2 | 0.56% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 10 | `pancakeswap_v3` | 1 | 0.28% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 11 | `other_v3_factory_0xe7fef2bc` | 1 | 0.28% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 12 | `other_v3_factory_0x70fb47db` | 1 | 0.28% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 13 | `other_v3_factory_0x5481864d` | 1 | 0.28% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 14 | `other_v3_factory_0x43b2bf9f` | 1 | 0.28% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 15 | `other_v3_factory_0xf03875b5` | 1 | 0.28% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 16 | `other_v3_factory_0x0ec554f0` | 1 | 0.28% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| 17 | `other_v3_factory_0xaa5865dc` | 1 | 0.28% | `UNMEASURED_VENUE_CANDIDATE` | `UNMEASURED`（未证明全链路必被拒绝，未实测） |
| **总计** | **全部 17 种 Venue** | **359** | **100.0%** | **标准候选: 285 / 未测量候选: 74** | **Quoteability: UNKNOWN (285) / UNMEASURED (74)** |

---

## 4. 9c 归档源码 Quote Adapter 审计与能力分离

结构化可加载（Structurally Loadable）仅代表符合 JSON Schema，绝不等于具备链上报价与执行能力。基于只读冻结源码包 `node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz` 进行严格审计：

### 4.1 源码路径与真实代码片段
1. **`rh_engine/src/order_adapter.rs:275-285` 场所匹配**：
   ```rust
   match venue {
       "v2" => {
           obs.insert("kind".to_string(), json!(1));
           obs.insert("reserve0".to_string(), non_null("reserve0")?);
           obs.insert("reserve1".to_string(), non_null("reserve1")?);
       }
       "v3" | "v4" => {
           obs.insert("kind".to_string(), json!(if venue == "v4" { 3 } else { 2 }));
           obs.insert("value".to_string(), non_null("sqrt_price_x96")?);
       }
       _ => return None,
   }
   ```
   代码注释明确指出：`/// Meta-driven (venue_cheap / venue_expensive = the pool meta), NOT data-driven:`。
   **核心事实**：不可把 venue 名称视为确定 adapter 能力！源码中匹配的是 `"v2"`, `"v3"`, `"v4"`，而元数据中的 venue 字符串是 `"uniswap_v3"`、`"uniswap_v4"` 等。不能未证明非 Uniswap 工厂必在完整引擎管道中被返回 None 拒绝。
2. **`config/unsupported_v3_variants.toml` 与 `rh_quote/src/unsupported.rs`**：
   配置中包含不受支持的非标 V3 变体（如部分 Algebra 工厂），标记为 `DROP` 候选。

### 4.2 能力边界分离原则
- **Structurally Loadable (结构可加载)**：**359 个池**。反序列化无语法与格式阻碍。
- **Pre-registered Standard Candidates (预注册标准候选)**：**285 个池**（`uniswap_v4`: 268 个，`uniswap_v3`: 17 个）。其实际链上报价能力（Quoteability）严格标定为 **`UNKNOWN`**（未经物理回放实测证明，不可主观推定）。
- **Unmeasured Non-Standard Candidates (未测量非标候选)**：**74 个池**（7 个非标 V2 工厂池 + 67 个非标 V3 工厂池）。因未证明其在全部路径必被 None 拒绝，标签定性为 **`UNMEASURED`**（未测量），而非主观定性为 unsupported。
- **注册变体策略（Registered Variant Policy）**：
  主注册变体 `WIDE_STANDARD` 采用标准场所过滤（纳入 285 个标准候选池，quoteability 标记为 UNKNOWN）；同时生成全量对比变体 `WIDE_ALL`（纳入全部 359 个结构有效池）以供基准拓扑比对。

---

## 5. 第四个 Shadow 输入变体构建规范与基线保真证明

### 5.1 基线保真原则
1. **Baseline 原始行保真 (Raw Metadata Pool Row)**：基线原有 3023 个池行的键、值、浮点数与十六进制字符串 100% 逐项无修改保留。
2. **`pair_index` 语义与旧成员相对顺序保真**：
   - 彻底修复对扩充池列表调用 `.sort()` 导致旧成员相对顺序被颠倒的缺陷（原先 102 个被扩充组中有 59 个组的旧成员相对顺序被修改）。
   - **执行原则**：仅 `append` 追加新池，绝不排序既有列表；深拷贝保留原有 `pair_index` 条目的全部元数据字段（如 `custom_metadata` 等）。
   - 通过 meaningful 反序 fixture 单元测试严格防退化，且对真实 Baseline 全部 627 组进行子序列顺序比对，扰动数严格为 0。
3. **Rust Loader 原生代币语义（Raw Tokens, 无别名隐式映射）**：
   按 `rh_replay/src/types.rs:250-254` 真实逻辑，零地址 (`0x0000000000000000000000000000000000000000`) 严格保留为原生 Raw 形式，不执行任何静默别名转换。
4. **白名单原生保留与增量唯一性 (Whitelist Only)**：
   原白名单 3674 个条目的原始顺序与大小写 100% 原样保留；仅向末尾追加不在原白名单中的新增池 ID（新增 white only），绝不修改或重排旧白名单。

### 5.2 变体构建结果统计

#### 变体 1：注册宽输入变体（`WIDE_STANDARD`，主注册变体）
- **纳入范围**：仅 Plain Standard Venue 预注册候选（`uniswap_v3`, `uniswap_v4`，共 285 个池，Quoteability 标记为 UNKNOWN）。
- **Baseline 存量池数**：3023。
- **Baseline 已含池数**：1。
- **新增并入池数**：$285 - 1 = \mathbf{284}$。
- **重构后总池数**：$3023 + 284 = \mathbf{3307}$。
- **交易对构建详情**：
  - 保留基线原有交易对：627 对。
  - 匹配并扩充基线现有交易对池列表：**102 个池**（旧成员相对顺序严格保持不变）。
  - 新增独立交易对（$\ge 2$ 池）：**24 对**。
  - 重构后总交易对数：$627 + 24 = \mathbf{651}$ 对。
  - 单池未索引交易对（$< 2$ 池）：130 对（仅计入 `pools` 字典，不进入套利 `pair_index`）。
- **白名单重构**：
  - 原始白名单：3674。
  - 增补 Exact Pool IDs：285 个（全部为不在原白名单中的标准候选池）。
  - 重构后白名单总量：$3674 + 285 = \mathbf{3959}$。

#### 变体 2：全量结构合规对照变体（`WIDE_ALL`，对照变体）
- **纳入范围**：全部 359 个结构有效池（含 74 个未测量 venue 池）。
- **Baseline 存量池数**：3023。
- **Baseline 已含池数**：47。
- **新增并入池数**：$359 - 47 = \mathbf{312}$。
- **重构后总池数**：$3023 + 312 = \mathbf{3335}$。
- **交易对构建详情**：
  - 保留基线原有交易对：627 对。
  - 匹配并扩充基线现有交易对池列表：**116 个池**（旧成员相对顺序严格保持不变）。
  - 新增独立交易对（$\ge 2$ 池）：**25 对**。
  - 重构后总交易对数：$627 + 25 = \mathbf{652}$ 对。
  - 单池未索引交易对（$< 2$ 池）：142 对。
- **白名单重构**：$3674 + 359 = \mathbf{4033}$。

---

## 6. 不可变交付物清单与 Manifest 详表

所有交付文件均已输出至目标目录：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007f_wideinputs`

### 6.1 完整文件 Manifest 表（磁盘实测 SHA256 与字节数）
| 文件名 | 字节数 (Bytes) | 实际 SHA256 校验和 | 实体数 / 状态 | 角色说明 |
|:---|:---:|:---:|:---:|:---|
| `baseline_watchlist.json` | 2,421,585 | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | 3,023 pools / 627 pairs | 严格冻结 T018 基准（diff = 0B vs 合约） |
| `wide_watchlist.json` | 2,636,104 | `2f6ea637fb48b01d97ed605c18f3fc5f35784128f5d44fd917b28fef01b93d63` | 3,307 pools / 651 pairs | 注册宽变体（+284 标准池，+24 对，保真旧成员顺序） |
| `watchlist.json` | 2,636,104 | `2f6ea637fb48b01d97ed605c18f3fc5f35784128f5d44fd917b28fef01b93d63` | 3,307 pools / 651 pairs | 注册宽变体规范无缝替换副本 |
| `pool_whitelist.json` | 264,290 | `99e3c0d2de0320095167ac3deb9a38c38659c480878f64b0bc45809272b9331f` | 3,959 pools | 注册宽白名单（3674 原始 + 285 标准池） |
| `wide_all_watchlist.json` | 2,655,799 | `792fc01d3de3b7095241dbff4d7d0c4b12653faedfad7ef9f243c820ffdeb019` | 3,335 pools / 652 pairs | 全量结构合规对照变体（+312 池，+25 对） |
| `wide_all_pool_whitelist.json` | 267,842 | `b9129c785c7d83405fe081541c428e78d324ef77d184be83e62e66ee22f2930e` | 4,033 pools | 全量结构合规对照白名单（3674 + 359） |
| `pair_persistence.json` | 54,230,145 | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | 4,206 pairs | 交易对持久化参数状态（保持严格一致） |
| `plan_config.json` | 797 | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | N/A | 执行计划配置（保持严格一致） |
| `tax_cache.json` | 600,536 | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` | 2,698 entries | 实测税费探针缓存（保持严格一致） |
| `focus_outside_whitelist_pools.json` | 3,214 | `a9b786ced52bc0b8b013e164299f92e5855116e883fedcbabead268b723533d7` | 359 pools summary | 白名单外候选池分群与抽样元数据 |
| `unmeasured_adapter_pools.json` | 49,842 | `a0264265a19717bcdcca6b850e247f9fab2c5c90d3ed0539a3e84e352a492efa` | 74 pools | 未测量非标场所池列表及审计定性 |
| `unsupported_adapter_pools.json` | 49,842 | `a0264265a19717bcdcca6b850e247f9fab2c5c90d3ed0539a3e84e352a492efa` | 74 pools | 未测量非标场所池列表（历史文件名兼容别名） |
| `wide_inputs_manifest.json` | 2,937 | `81047e66213e02e05dcfd96ee9e1f300d9c76329eb4a0008e42d8ae3af7de51a` | 12 entries | 输入清单实际磁盘元数据记录 |
| `t007_wide_inputs_primary.json` | 11,335 | `0967a1dee04625acc9b461bc2414bdd8fd1f60d0fcee06bf6a6a882cbc6bbb5a` | 完整判据数据 | 离线计算主输出 JSON |

---

## 7. 动态判据组装与退化判定

所有结论句严格由判据变量动态组装生成，无写死预设断言：
1. **基线哈希裁决**：
   `verdict_baseline_sha = BASELINE_WATCHLIST_SHA_EXACT (83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3, diff_bytes=0)`
2. **原始缺失 736 差值裁决**：
   `verdict_missing_736 = MISSING_POOLS_DIFFERENCE_MATCH (actual=736, expected=736, diff=0, coverage_78=78, unresolved=658)`
3. **白名单外焦点池裁决**：
   `verdict_outside_white = FOCUS_OUTSIDE_WHITE_COUNT_MATCH (actual=359, expected=359, diff=0, struct_valid=359, plain_standard=285, unmeasured=74, quoteability=UNKNOWN)`
4. **注册宽变体重构裁决**：
   `verdict_wide_std = WIDE_STANDARD_POOLS_COUNT_MATCH (total=3307, expected=3307, diff=0, baseline=3023, added=284, total_pairs=651)`
5. **集合正交性裁决**：
   `orthogonality_status = STRICTLY_DISJOINT_TOPOLOGICAL_SETS (intersection=0)`
6. **判据退化检测**：
   - 白名单分母：$N = 3674 > 0$，非退化 (`denom_degenerate = false`)。
   - 候选池样本量：$n = 359 \ge 1$，非退化 (`cohort_degenerate = false`)。
   - 标准池样本量：$n_{std} = 285 \ge 1$，非退化 (`std_degenerate = false`)。
   - 综合退化标志：`degenerate_flag = NON_DEGENERATE`。

---

## 8. 自动化测试执行结果

执行 `python3 -m pytest -v test_t007_wide_inputs.py` 得到以下无遗漏全绿输出：
```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3
cachedir: .pytest_cache
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007f-wideinputs
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 13 items

test_t007_wide_inputs.py::TestT007WideInputs::test_baseline_row_and_pair_index_preservation PASSED [  7%]
test_t007_wide_inputs.py::TestT007WideInputs::test_degeneracy_detection_and_dynamic_verdicts PASSED [ 15%]
test_t007_wide_inputs.py::TestT007WideInputs::test_duplicate_conflict_and_inventory_analysis PASSED [ 23%]
test_t007_wide_inputs.py::TestT007WideInputs::test_ev_unconvertible_statement PASSED [ 30%]
test_t007_wide_inputs.py::TestT007WideInputs::test_focus_outside_whitelist_counts_and_cohorts PASSED [ 38%]
test_t007_wide_inputs.py::TestT007WideInputs::test_malformed_type_and_pool_id PASSED [ 46%]
test_t007_wide_inputs.py::TestT007WideInputs::test_original_missing_736_and_coverage_78_independent PASSED [ 53%]
test_t007_wide_inputs.py::TestT007WideInputs::test_pair_extension_semantics_and_raw_tokens PASSED [ 61%]
test_t007_wide_inputs.py::TestT007WideInputs::test_pair_index_old_pools_relative_order_preserved_with_reverse_fixture PASSED [ 69%]
test_t007_wide_inputs.py::TestT007WideInputs::test_pipeline_execution_and_manifest_integrity PASSED [ 76%]
test_t007_wide_inputs.py::TestT007WideInputs::test_pool_metadata_strict_schema_rejection PASSED [ 84%]
test_t007_wide_inputs.py::TestT007WideInputs::test_quoteability_separation_and_9c_adapter_support PASSED [ 92%]
test_t007_wide_inputs.py::TestT007WideInputs::test_wide_variant_watchlist_and_whitelist_build PASSED [100%]

============================== 13 passed in 0.35s ==============================
```
