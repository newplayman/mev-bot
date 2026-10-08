# T007f 宽输入变体（WIDE INPUTS）分析与交付报告

## 1. 执行概述与事实基准

本报告由离线确定性分析工具 `tools/chain_census/t007_wide_inputs.py` 独立计算生成，并由单元测试 `test_t007_wide_inputs.py` 严格验证。分析基于以下只读公开证据源与归档源码：
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled`（公开配置文件：`watchlist.json`, `pool_whitelist.json`, `pair_persistence.json`, `plan_config.json`）
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json`（T031 当前 1080 焦点池元数据源，SHA256: `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f`）
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T006-logs/20261008c/rh_tax_probe_cache.engine.20261008c.json`（T018 运行时特定税费缓存）
- 只读参考 T007b 输入构建工具与交付物：`../wt-census-t007b-shadowinputs/tools/chain_census/t007_shadow_inputs.py` 及 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs`
- 归档源码包：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz`（SHA256: `317204f09200feb75b75acbe85fde0e2afe65b91be5994e265928d979e728cb3`）

> **原则声明**：结论为负是可接受、甚至预期的结果，绝不进行任何形式的粉饰。禁止使用定性形容词替代计算；所有比较必须紧跟确切数值与差值。拓扑分析无法折算为价格、预期收益 (EV) 或 $/h，原因是拓扑结构仅包含池标识与静态参数，不包含链上瞬时储备量、实际订单流、报价深度滑点与执行Gas损耗。实际 EV 及节点承载能力在未来物理回放实验前维持 UNKNOWN。

---

## 2. 原始 736 差集与 78/658 覆盖独立复核

在构建第四个宽输入变体前，首先对 T007b 的原始 736 差集及 78 coverage 进行完全独立的复核计算：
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

---

## 3. FOCUS_OUTSIDE_WHITE 高频池深度分群与特征分析

与先前的 736 白名单缺失差集不同，本次第四个输入变体（WIDE INPUTS）聚焦于高频焦点池元数据中**位于原始白名单之外**（`FOCUS_OUTSIDE_WHITE`）的候选池：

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
| 序号 | 场所名称 (`venue`) | 池数量 (n) | 占比 (%) | 9c 源码适配器状态 |
|:---:|:---|:---:|:---:|:---|
| 1 | `uniswap_v4` | 268 | 74.65% | `STANDARD_SOURCE_CODE_ADAPTER_MATCH` |
| 2 | `other_v3_factory_0x1ac9db4a` | 50 | 13.93% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 3 | `uniswap_v3` | 17 | 4.74% | `STANDARD_SOURCE_CODE_ADAPTER_MATCH` |
| 4 | `other_v2_factory_0x8bceaa40` | 3 | 0.84% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 5 | `ramses_v3` | 3 | 0.84% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 6 | `other_v3_factory_0xece6ecd6` | 3 | 0.84% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 7 | `other_v3_factory_0x16494a80` | 3 | 0.84% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 8 | `other_v2_factory_0x3f9010f8` | 2 | 0.56% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 9 | `other_v2_factory_0xd8495e39` | 2 | 0.56% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 10 | `pancakeswap_v3` | 1 | 0.28% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 11 | `other_v3_factory_0xe7fef2bc` | 1 | 0.28% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 12 | `other_v3_factory_0x70fb47db` | 1 | 0.28% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 13 | `other_v3_factory_0x5481864d` | 1 | 0.28% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 14 | `other_v3_factory_0x43b2bf9f` | 1 | 0.28% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 15 | `other_v3_factory_0xf03875b5` | 1 | 0.28% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 16 | `other_v3_factory_0x0ec554f0` | 1 | 0.28% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| 17 | `other_v3_factory_0xaa5865dc` | 1 | 0.28% | `UNSUPPORTED_QUOTE_ADAPTER_OR_VARIANT_DROPPED` |
| **总计** | **全部 17 种 Venue** | **359** | **100.0%** | **标准适配: 285 / 不支持或未证明: 74** |

---

## 4. 9c 归档源码 Quote Adapter 审计与能力分离

结构化可加载（Structurally Loadable）仅代表符合 JSON Schema，绝不等于具备链上报价与执行能力。基于只读归档源码包 `node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz` 进行严格审计：

### 4.1 源码路径与适配器规则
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
   代码显式对非标准 venue 返回 `None`，触发 Fail-closed 拒绝。
2. **`config/unsupported_v3_variants.toml` 与 `rh_quote/src/unsupported.rs`**：
   配置中明确将工厂 `0x16494a80e08bcb9285d87b67149d7b01774d82f8`, `0xf03875b5ec5eac83cab83a6c2ab17844304aa7a0`, `0x43b2bf9f33036a02fc7a00935571c2a6b0108e66` 等列为不受支持的非标 V3 变体（Algebra 风格或多调用 revert），标记为 `DROP` 候选。

### 4.2 能力边界分离原则
- **Structurally Loadable (结构可加载)**：**359 个池**。反序列化无语法与格式阻碍。
- **Quoteable (Plain Standard Venue，标准报价支持)**：**285 个池**。
  - `uniswap_v4`: 268 个
  - `uniswap_v3`: 17 个
- **Unsupported Quote Adapters (不支持或未证明适配器)**：**74 个池**。
  - 包含 7 个非标 V2 工厂池与 67 个非标 V3 工厂池。
- **注册变体策略（Registered Variant Policy）**：
  为避免运行时引发大量订单适配器拒收（Adapter Refusal）或状态未初始化崩溃，主注册变体 `WIDE_STANDARD` 采用标准白名单过滤（仅纳入 `uniswap_v3` 和 `uniswap_v4` 共 285 个池）；同时生成对比变体 `WIDE_ALL`（纳入全部 359 个结构有效池）以供基准拓扑比对。

---

## 5. 第四个 Shadow 输入变体构建规范与基线保真证明

### 5.1 基线保真原则
1. **Baseline 原始行保真**：基线原有 3023 个池行的键、值、浮点数与十六进制字符串 100% 逐项无修改保留。
2. **`pair_index` 语义保真**：基线现存的全部 627 个交易对条目（索引 0 至 626）及其池排序完全不变。
3. **Rust Loader 原生代币语义（Raw Tokens, 无别名隐式映射）**：
   按 `rh_replay/src/types.rs:250-254` 真实逻辑，零地址 (`0x0000000000000000000000000000000000000000`) 严格保留为原生 Raw 形式，不执行任何静默别名转换。

### 5.2 变体构建结果统计

#### 变体 1：注册宽输入变体（`WIDE_STANDARD`，主注册变体）
- **纳入范围**：仅 Plain Standard Venue（`uniswap_v3`, `uniswap_v4`，共 285 个池）。
- **Baseline 存量池数**：3023。
- **Baseline 已含池数**：1。
- **新增并入池数**：$285 - 1 = \mathbf{284}$。
- **重构后总池数**：$3023 + 284 = \mathbf{3307}$。
- **交易对构建详情**：
  - 保留基线原有交易对：627 对。
  - 匹配并扩充基线现有交易对池列表：**102 个池**。
  - 新增独立交易对（$\ge 2$ 池）：**24 对**。
  - 重构后总交易对数：$627 + 24 = \mathbf{651}$ 对。
  - 单池未索引交易对（$< 2$ 池）：130 对（仅计入 `pools` 字典，不进入套利 `pair_index`）。
- **白名单重构**：
  - 原始白名单：3674。
  - 增补 Exact Pool IDs：285 个（这 285 个池均在原始白名单之外）。
  - 重构后白名单总量：$3674 + 285 = \mathbf{3959}$。

#### 变体 2：全量结构合规对照变体（`WIDE_ALL`，对照变体）
- **纳入范围**：全部 359 个结构有效池（含 74 个非标 venue 池）。
- **Baseline 存量池数**：3023。
- **Baseline 已含池数**：47。
- **新增并入池数**：$359 - 47 = \mathbf{312}$。
- **重构后总池数**：$3023 + 312 = \mathbf{3335}$。
- **交易对构建详情**：
  - 保留基线原有交易对：627 对。
  - 匹配并扩充基线现有交易对池列表：**116 个池**。
  - 新增独立交易对（$\ge 2$ 池）：**25 对**。
  - 重构后总交易对数：$627 + 25 = \mathbf{652}$ 对。
  - 单池未索引交易对（$< 2$ 池）：142 对。
- **白名单重构**：$3674 + 359 = \mathbf{4033}$。

---

## 6. 不可变交付物清单与 Manifest 详表

所有交付文件均已输出至目标目录：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007f_wideinputs`

### 6.1 完整文件 Manifest 表
| 文件名 | 字节数 (Bytes) | SHA256 校验和 | 实体数 / 状态 | 角色说明 |
|:---|:---:|:---:|:---:|:---|
| `baseline_watchlist.json` | 2,421,585 | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | 3,023 pools / 627 pairs | 严格冻结 T018 基准（diff = 0B） |
| `wide_watchlist.json` | 2,636,104 | `3a24e4f22694dead3bb11f89e0bd52d27262a53e793665029bf3b60630fa090b` | 3,307 pools / 651 pairs | 注册宽变体（+284 标准池，+24 对） |
| `watchlist.json` | 2,636,104 | `3a24e4f22694dead3bb11f89e0bd52d27262a53e793665029bf3b60630fa090b` | 3,307 pools / 651 pairs | 注册宽变体规范无缝替换副本 |
| `pool_whitelist.json` | 264,290 | `99e3c0d2de0320095167ac3deb9a38c38659c480878f64b0bc45809272b9331f` | 3,959 pools | 注册宽白名单（3674 原始 + 285 标准池） |
| `wide_all_watchlist.json` | 2,655,799 | `29121af0c81f2cbb37cbc2bd67348af759b7972c51e246762ac99b4c505f34de` | 3,335 pools / 652 pairs | 全量结构合规对照变体（+312 池，+25 对） |
| `wide_all_pool_whitelist.json` | 267,842 | `b9129c785c7d83405fe081541c428e78d324ef77d184be83e62e66ee22f2930e` | 4,033 pools | 全量结构合规对照白名单（3674 + 359） |
| `pair_persistence.json` | 54,230,145 | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | 4,206 pairs | 交易对持久化参数状态（保持严格一致） |
| `plan_config.json` | 797 | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | N/A | 执行计划配置（保持严格一致） |
| `tax_cache.json` | 600,536 | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` | 2,698 entries | 实测税费探针缓存（保持严格一致） |
| `focus_outside_whitelist_pools.json` | 3,081 | `9c9d0d29bff593591bca39ffa1df31e8b0e76642cab71ea2ac78845d4dac76c0` | 359 pools summary | 白名单外候选池分群与抽样元数据 |
| `unsupported_adapter_pools.json` | 49,741 | `77fd702f8624eb48d5c2a2ec939cbe88138a2141958bb4724a384bed9bbb32b5` | 74 pools | 非标及未支持适配器池完整列表及原因 |
| `wide_inputs_manifest.json` | 2,086 | `88fa1fd7940bc88f18d4665c3cee7d6cbd62ad67a846701e679e6bad55b5b797` | 10 entries | 输入清单元数据记录 |
| `t007_wide_inputs_primary.json` | 9,780 | `c06a03461e3f73751565787b9d41ff416e6d61bbdcc8de83c302929990d4be83` | 完整判据数据 | 离线计算主输出 JSON |

---

## 7. 动态判据组装与退化判定

所有结论句严格由判据变量动态组装生成，无写死预设断言：
1. **基线哈希裁决**：
   `verdict_baseline_sha = BASELINE_WATCHLIST_SHA_EXACT (83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3, diff_bytes=0)`
2. **原始缺失 736 差值裁决**：
   `verdict_missing_736 = MISSING_POOLS_DIFFERENCE_MATCH (actual=736, expected=736, diff=0, coverage_78=78, unresolved=658)`
3. **白名单外焦点池裁决**：
   `verdict_outside_white = FOCUS_OUTSIDE_WHITE_COUNT_MATCH (actual=359, expected=359, diff=0, struct_valid=359, plain_standard=285, unsupported=74)`
4. **注册宽变体重构裁决**：
   `verdict_wide_std = WIDE_STANDARD_POOLS_COUNT_MATCH (total=3307, expected=3307, diff=0, baseline=3023, added=284, total_pairs=651)`
5. **判据退化检测**：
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
collecting ... collected 12 items

test_t007_wide_inputs.py::TestT007WideInputs::test_baseline_row_and_pair_index_preservation PASSED [  8%]
test_t007_wide_inputs.py::TestT007WideInputs::test_degeneracy_detection_and_dynamic_verdicts PASSED [ 16%]
test_t007_wide_inputs.py::TestT007WideInputs::test_duplicate_conflict_and_inventory_analysis PASSED [ 25%]
test_t007_wide_inputs.py::TestT007WideInputs::test_ev_unconvertible_statement PASSED [ 33%]
test_t007_wide_inputs.py::TestT007WideInputs::test_focus_outside_whitelist_counts_and_cohorts PASSED [ 41%]
test_t007_wide_inputs.py::TestT007WideInputs::test_malformed_type_and_pool_id PASSED [ 50%]
test_t007_wide_inputs.py::TestT007WideInputs::test_original_missing_736_and_coverage_78_independent PASSED [ 58%]
test_t007_wide_inputs.py::TestT007WideInputs::test_pair_extension_semantics_and_raw_tokens PASSED [ 66%]
test_t007_wide_inputs.py::TestT007WideInputs::test_pipeline_execution_and_manifest_integrity PASSED [ 75%]
test_t007_wide_inputs.py::TestT007WideInputs::test_pool_metadata_strict_schema_rejection PASSED [ 83%]
test_t007_wide_inputs.py::TestT007WideInputs::test_quoteability_separation_and_9c_adapter_support PASSED [ 91%]
test_t007_wide_inputs.py::TestT007WideInputs::test_wide_variant_watchlist_and_whitelist_build PASSED [100%]

============================== 12 passed in 0.26s ==============================
```
