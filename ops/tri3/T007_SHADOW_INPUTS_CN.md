# T007 不可变 Shadow 输入变体分析与交付报告

## 1. 执行概述与事实基准

本报告由离线确定性分析工具 `tools/chain_census/t007_shadow_inputs.py` 独立执行，并由单元测试 `test_t007_shadow_inputs.py` 严格验证。分析基于以下只读公开证据源与归档源码：
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled`（公开配置文件：`watchlist.json`, `pool_whitelist.json`, `pair_persistence.json`, `plan_config.json`）
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/experiment_config.json` 与 `local-shadow-input-manifest.json`
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T006-logs/20261008c/rh_tax_probe_cache.engine.20261008c.json`（T018 运行时特定税费缓存）
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json`（候选池元数据源，SHA256: `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f`）
- 归档源码包：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz`（SHA256: `317204f09200feb75b75acbe85fde0e2afe65b91be5994e265928d979e728cb3`）

> **原则声明**：结论为负是可接受、甚至预期的结果，绝不进行任何形式的粉饰。禁止使用定性形容词替代计算；所有比较必须紧跟确切数值与差值。拓扑分析无法折算为价格、预期收益 (EV) 或 $/h，原因是拓扑结构仅包含池标识与静态参数，不包含链上瞬时储备量、深度流动性、实际报价滑点与执行Gas损耗。

---

## 2. 归档源码核验与 Rust Loader 语义更正

### 2.1 源码真实跨度与只读核验
对归档源码包 `node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz` 进行只读检查：
1. **`ExportedPool` 反序列化字段** (`rh_replay/src/types.rs:119-140`)：
   包含 `pool`, `token0`, `token1`, `fee`, `is_v3`, `is_v4`, `tick_spacing`, `hooks`, `usd_volume`, `usd_volume_hex`, `factory`, `fee_bps`, `fee_bps_hex`, `fee_ok`, `fee_status`, `venue`。
2. **`RuntimeWatchlist::from_exported` 交易对加载器** (`rh_replay/src/types.rs:232-265`)：
   在 `lines 250-254` 中：
   ```rust
   for item in &exported.pair_index {
       let t0 = parse_address(&item.pair.0)
           .map_err(|e| format!("Bad pair token0 {}: {}", item.pair.0, e))?;
       let t1 = parse_address(&item.pair.1)
           .map_err(|e| format!("Bad pair token1 {}: {}", item.pair.1, e))?;
       let pair_key = (t0, t1);
   ```
3. **`parse_address` 实现** (`rh_core/src/types.rs:36-44`)：
   直接对 40 字符十六进制串执行 `hex::decode_to_slice` 得到 `[u8; 20]`，**绝无**将零地址 (`0x0000000000000000000000000000000000000000`) 映射至规范 WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`) 的逻辑。

### 2.2 纠正错误声明
- **更正事实**：Rust loader 读取并解析的是原始（RAW）交易对代币地址；既不存在也不支持由 loader 在加载时隐式建立原生 ETH 到 WETH 的别名映射。
- **杜绝捏造**：更正此前“Rust loader 原生别名支持”的不实断言。

---

## 3. Schema 严格校验与反例排查

### 3.1 主反例剖析与修复
- **反例特征**：在初版 `discover_missing_metadata` 中，仅简单校验 `token0`, `token1`, `fee_bps is not None`, `venue`。当候选行仅包含 `token0/token1/fee_bps=False/venue='unknown'` 且缺失 `pool/is_v3/is_v4/fee_ok` 时，因 Python 中 `False is not None` 为真，该行会被错误放行。
- **修复措施**：建立 12 项强类型 Schema 校验函数 `validate_pool_metadata`，彻底拦截该反例及各类格式残缺行。

### 3.2 严格序列化 Schema 校验规则
1. `poolkey identity equals meta.pool`：`meta["pool"]` 必须存在且与字典键严格一致（小写一致），必须为合法 20 字节或 32 字节十六进制。
2. `token20bytehex`：`token0` 与 `token1` 必须为合法 20 字节十六进制地址。
3. `is_v3/is_v4 exactbool compatible physicalpoolkind`：`is_v3` 与 `is_v4` 必须为严格布尔型，禁止同时为 True。20 字节物理池 `is_v4` 必须为 False；32 字节物理池 `is_v4` 必须为 True 且 `is_v3` 为 False。
4. `required fee_bps numericnonboolfinite`：必须为数值型（int 或 float，非 bool）且必须为有限数（`math.isfinite`）。
5. `fee_ok bool(required)`：必须存在且必须为严格布尔型。
6. `fee u32nullable nonbool`：可为 None，若存在必须为 $[0, 2^{32}-1]$ 整数（非 bool）。
7. `tick_spacing i32nullable nonbool`：可为 None，若存在必须为 $[-2^{31}, 2^{31}-1]$ 整数（非 bool）。
8. `hooks/factory addressornull`：可为 None，若存在必须为合法 20 字节十六进制地址。
9. `usdvolume finiteornull`：可为 None，若存在必须为有限数值（非 bool）。
10. `fee_status stringornull`：可为 None，若存在必须为字符串。
11. `venue stringornull`：可为 None，若存在必须为字符串。

### 3.3 736 差集与 78/658 分布测算
- **白名单池总数**：3674（均为合规物理池，无重复，无格式错误）。
- **Baseline 监控池总数**：3023。
- **交集池数量**：2938。
- **缺失白名单池差集 ($\text{Whitelist} \setminus \text{Watchlist}$)**：$3674 - 2938 = \mathbf{736}$（差值绝对值为 736，与预期偏差为 0）。
  - 20 字节池 (V2/V3)：212
  - 32 字节池 (V4)：524
- **缺失池发现与未解析原因分布**：
  - **合规解析池 (Resolved)**：**78 个**（全部 100% 通过 12 项严格 Schema 校验）。
  - **未解析池 (Unresolved)**：**658 个**。
  - **未解析原因**：`missing_from_source = 658`。这 658 个池在离线允许的焦点源中不含元数据记录。该情况确认为数据缺失（`data_absence`），非路由故障（`not_route_failure`）。

---

## 4. Baseline 交易对保真与 Extended 变体构建

### 4.1 保真原则与原生对处理
1. **Baseline 原始行保真**：Baseline 原有的 3023 个池以及 `pair_index` 的全部 627 个条目、原始排列顺序与分组语义得到 100% 逐项保留（条目 0 到 626 完全无改动）。
2. **存量别名组地位披露**：Baseline 中已存的交易对分组作为历史输入保留，标记为 `input_unknown_not_claimed_runtime_verified`。
3. **原生交易对 (rawzero) 处理披露**：对新增解析的 78 个池，原生 ETH (`0x0000000000000000000000000000000000000000`) 严格保留为其真实 raw 地址，不执行任何向 WETH 的静默替换。

### 4.2 交易对扩展计算
- **匹配并扩展现有 Baseline 原始交易对**：**12 个池**（这 12 个池的 raw 代币对与 Baseline 原有交易对一致，追加并入对应项的池列表中）。
- **非匹配池形成的全新交易对**：66 个池归属于 65 个新 raw 交易对。
  - 其中 **1 个新交易对**包含 $\ge 2$ 个池（具体为 2 个池）：
    `['0x0000000000000000000000000000000000000000', '0x791229e3ebd6cfdc3d8157f48722684173c29ad9']`
    包含池：`0x2944d4ea031cfb316572a7b0a4afe912a5757dec0d6be757afff4cae0a110ef1` 与 `0x6cb221105f9756634e34c0d5b95c099b56d52c7b6388d761e3c4549a011fbf1b`。
    该交易对追加至 `pair_index` 末尾（`pair_index` 长度由 627 增至 628）。
  - 其余 **64 个新交易对**仅含 1 个池。在 `arb-pairs` ($\ge 2$ 池) 过滤模式下不加入 `pair_index`，但完整包含在 `pools` 字典中。

---

## 5. Venue 与适配器能力审计

结构化 Schema 合规仅代表符合 JSON 反序列化格式，不能证明具备 Quote 适配器支持或能够在链上实际执行：
- 在 `rh_engine/src/order_adapter.rs:275-285` 中，order adapter 仅对 `"v2"`, `"v3"`, `"v4"` 进行匹配；`config/unsupported_v3_variants.toml` 显式列出了不受支持的非标 V3 变体。
- **78 个池的 Venue 与适配器分类**：
  - `uniswap_v4`: 40 个池 $\to$ `STANDARD_SOURCE_CODE_ADAPTER_MATCH`
  - `uniswap_v3`: 27 个池 $\to$ `STANDARD_SOURCE_CODE_ADAPTER_MATCH`
  - `other_v2_factory_0x8bceaa40`: 5 个池 $\to$ `UNKNOWN_SOURCE_PATH_PROOF_ABSENT`
  - `other_v3_factory_0xea561e05`: 2 个池 $\to$ `UNKNOWN_SOURCE_PATH_PROOF_ABSENT`
  - `other_v3_factory_0xe7fef2bc`: 2 个池 $\to$ `UNKNOWN_SOURCE_PATH_PROOF_ABSENT`
  - `other_v3_factory_0x58f497d3`: 1 个池 $\to$ `UNKNOWN_SOURCE_PATH_PROOF_ABSENT`
  - `ramses_v3`: 1 个池 $\to$ `UNKNOWN_SOURCE_PATH_PROOF_ABSENT`（虽在 `v3_onchain_fee_venues` 列表中，但本地 prescreen 适配器路径缺失）
- 严禁随意标称“VERIFIED”，费率或适配器不可用时显式归类为 `unavailable_fee` / `unknown_capability`。

---

## 6. 不可变 Shadow 输入变体交付物与 Manifest

生成的所有不可变交付物均存放于外部输出目录：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs`

### 6.1 完整交付物 Manifest 列表

| 文件名 | 字节数 (Bytes) | SHA256 校验和 | 实体数 / 状态 | 角色说明 |
|---|---|---|---|---|
| `baseline_watchlist.json` | 2,421,585 | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | 3,023 pools / 627 pairs | T018 严格基准（逐字节一致，diff=0B） |
| `extended_watchlist.json` | 2,476,270 | `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da` | 3,101 pools / 628 pairs | 保留基准 627 对 + 并入 78 池 + 追加 1 原生 raw 对 |
| `pool_whitelist.json` | 236,828 | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | 3,674 pools | 白名单池原始列表（五项 Baseline 无变更之一） |
| `pair_persistence.json` | 54,230,145 | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | 4,206 pairs | 交易对持久化参数状态（五项 Baseline 无变更之二） |
| `plan_config.json` | 797 | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | N/A | 执行计划配置（五项 Baseline 无变更之三） |
| `tax_cache.json` | 600,536 | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` | 2,698 entries | T018 实验节点实测 probe cache（五项 Baseline 无变更之四） |
| `shadow_inputs_manifest.json` | 914 | `fafa2a2558efb15837d5c487302d0204a550e402f3967ae99ffa90a4cccf91cc` | 6 files recorded | 变体输入清单元数据 |
| `t007_shadow_inputs_primary.json` | 6,366 | `8842a7af0666a7739b57f0d1da97e35941d8efc630f98c07af71fc6c837d6b0c` | 完整判据数据 | 离线计算主输出 JSON |
| `unresolved_missing_whitelist_pools.json` | 44,682 | `fffcebfd0f0a7930b81284696fe46e2729edb37bced85527fe0500c7891a3b57` | 658 pools | 缺失且未解析池显式清单（DATA_ABSENCE） |

---

## 7. 动态判据组装与退化判定

所有结论句严格由判据变量动态组装生成：
1. **基线哈希裁决**：
   `verdict_baseline_sha = BASELINE_WATCHLIST_SHA_EXACT (83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3, diff_bytes=0)`
2. **缺失池差值裁决**：
   `verdict_missing_pools = MISSING_POOLS_DIFFERENCE_MATCH (actual=736, expected=736, diff=0, resolved=78, unresolved=658)`
3. **扩展变体重构裁决**：
   `verdict_extended_rebuild = EXTENDED_POOLS_COUNT_MATCH (total=3101, expected=3101, diff=0, baseline=3023, added=78, total_pairs=628)`
4. **判据退化检测**：
   - 分母（白名单独立池数）：$N = 3674 > 0$，非退化。
   - 解析分群样本量：$n = 78 \ge 1$，非退化。
   - `degenerate_flag = NON_DEGENERATE`

---

## 8. 自动化测试执行结果

执行 `python3 -m pytest -v test_t007_shadow_inputs.py` 输出：
```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007b-shadowinputs
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 7 items

test_t007_shadow_inputs.py::TestT007ShadowInputs::test_counterexample_discover_missing_metadata_strict_schema PASSED [ 14%]
test_t007_shadow_inputs.py::TestT007ShadowInputs::test_counts_consistency_against_artifacts PASSED [ 28%]
test_t007_shadow_inputs.py::TestT007ShadowInputs::test_duplicate_conflict PASSED [ 42%]
test_t007_shadow_inputs.py::TestT007ShadowInputs::test_malformed_type PASSED [ 57%]
test_t007_shadow_inputs.py::TestT007ShadowInputs::test_native_pair_index_baseline_preservation PASSED [ 71%]
test_t007_shadow_inputs.py::TestT007ShadowInputs::test_rebuild_pair_index PASSED [ 85%]
test_t007_shadow_inputs.py::TestT007ShadowInputs::test_unchanged_baseline_bytes PASSED [100%]

============================== 7 passed in 0.04s ===============================
```
7 项自动化测试全部通过，所有反例校验、基准保真与离线安全约束全部得到满足。
