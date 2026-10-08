# T007 不可变 Shadow 输入变体分析与交付报告

## 1. 执行概述与事实基准

本报告由离线确定性分析工具 `tools/chain_census/t007_shadow_inputs.py` 独立执行并由单元测试 `test_t007_shadow_inputs.py` 严格验证。分析基于以下只读公开证据源：
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled`（公开配置文件：`watchlist.json`, `pool_whitelist.json`, `pair_persistence.json`, `plan_config.json`）
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/experiment_config.json` 与 `local-shadow-input-manifest.json`
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T006-logs/20261008c/rh_tax_probe_cache.engine.20261008c.json`（T018 运行时特定税费缓存）
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json`（已验证候选池元数据源）

> **原则声明**：结论为负是可接受、甚至预期的结果，不进行任何形式的粉饰。禁止使用定性形容词替代计算；所有比较必须附带确切数值与差值。拓扑分析无法折算为价格、预期收益 (EV) 或 $/h，原因是拓扑结构仅包含池标识与静态参数，不包含链上瞬时储备量、深度流动性、实际报价滑点与执行Gas损耗。

---

## 2. Schema 解析与 736 差集独立计算

### 2.1 Schema 结构特征
1. **`pool_whitelist.json` Schema**：
   - 格式：由字符串组成的单一 JSON 列表。
   - 元素：池物理标识符（20字节地址 `0x{40 hex}` 或 32字节 V4 PoolId `0x{64 hex}`）。
   - 原始条目数：3674 条。去重小写条目数：3674 条（重复数：0，格式非法数：0）。
   - 结构分布：20 字节地址 975 个，32 字节 V4 PoolId 2699 个。

2. **`watchlist.json` Schema**：
   - 格式：JSON 对象，包含四个顶层键：`_meta`, `pair_index`, `pools`, `v3_onchain_fee_venues`。
   - `pools` 字段：字典映射，键为池标识符，值为包含以下字段的元数据对象：
     `pool`, `token0`, `token1`, `fee`, `is_v3`, `is_v4`, `tick_spacing`, `hooks`, `usd_volume`, `usd_volume_hex`, `factory`, `fee_bps`, `fee_bps_hex`, `fee_ok`, `fee_status`, `venue`。
   - `pair_index` 字段：列表，每个元素为 `{"pair": [token0, token1], "pools": [pool_id, ...]}`。在 Rust loader (`rh_replay/src/types.rs`) 语义下，原生 ETH 地址 (`0x0000000000000000000000000000000000000000`) 被规范化映射为规范 WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`)。在 Baseline 中，`watchlist_mode` 为 `arb-pairs`，所有被收录的交易对均包含 $\ge 2$ 个池。

### 2.2 集合交并差独立测算 (736 差异分解)
经过两套独立解析器计算，集合差值严格成立：
- $\text{Pool Whitelist} = 3674$
- $\text{Baseline Watchlist Pools} = 3023$
- $\text{交集} (\text{Whitelist} \cap \text{Watchlist}) = 2938$
- **差集 $\text{Whitelist} \setminus \text{Watchlist}$ (Requested 736)**：$3674 - 2938 = \mathbf{736}$（差值绝对值为 736，与预期要求完全一致，偏差为 0）。
- **差集 $\text{Watchlist} \setminus \text{Whitelist}$**：$3023 - 2938 = \mathbf{85}$。

$$\begin{aligned}
\text{Whitelist 结构 (3674)} &= \text{交集 (2938)} + \text{缺失白名单池 (736)} \\
\text{Watchlist 结构 (3023)} &= \text{交集 (2938)} + \text{非白名单监控池 (85)}
\end{aligned}$$

736 个缺失白名单池的物理类型分解：
- 20 字节物理地址 (V2/V3): **212**
- 32 字节 V4 PoolId: **524**

### 2.3 元数据溯源与可解析性
对 736 个缺失白名单池在已允许的证据源（T031 Focus Watchlist，1080池）中进行严格匹配：
1. **完全支持且元数据完整的池 (Fully Supported Resolved)**：**78 个**
   - 20 字节 V2/V3 池：38 个（V2: 5 个，V3: 33 个）
   - 32 字节 V4 池：40 个
   - 均具备完整合规的 `token0`, `token1`, `fee`, `venue`, `fee_bps` 等字段。
2. **缺失或不一致元数据未解析池 (Unresolved / Missing / UNKNOWN)**：**658 个**
   - 20 字节池：174 个
   - 32 字节 V4 池：484 个
   - 这 658 个池在现有公开元数据源中缺失必要字段（如交易代币对或费率）。严格遵循非捏造原则，显式归入 `unresolved_missing_whitelist_pools.json` 并标记为 `UNKNOWN`，不编造任何假数据。

---

## 3. Shadow 输入变体交付物与 Manifest

生成的所有不可变交付物均存放于外部输出目录：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs`

### 3.1 变体规范定义
1. **BASELINE 变体 (`baseline_watchlist.json`)**：
   - 严格保持与 T018 运行所用 3023 池 baseline 逐字节完全一致（Byte Exact）。
   - 文件字节数：`2421585` 字节（与合约预期差值：0 字节）。
   - SHA256：`83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3`。
   - 保证基线不可篡改，杜绝静默替换。

2. **EXTENDED 变体 (`extended_watchlist.json`)**：
   - 由 Baseline 3023 池与已解析并完全支持的 78 个白名单池取并集。
   - 总池数：$3023 + 78 = \mathbf{3101}$ 个池。
   - 严格重建 `pair_index`：原生 ETH 地址映射为规范 WETH；在 `arb-pairs` 模式下筛选包含 $\ge 2$ 个池的交易对。
   - 重建后交易对数：**628** 个交易对（相比 Baseline 的 627 个交易对，净增 1 个具有 2 池的新套利对，另外 19 个池增强并扩充了现有交易对中的可用池深度）。
   - 序列化字节数：`2476607` 字节。
   - SHA256：`1ea68d86f95458c60db8ef2511fa8aff9fe2f1ae3ac6248f6091981eeb0e39b5`。

3. **参照变体 (Census Focus / Widegraph Variants)**：
   - T031 Focus Watchlist（1080池）：SHA256 为 `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f`。
   - T052 Widegraph 并集（3413池）：SHA256 拓扑独立保持，作为研究参照变体，与生产 baseline 明确隔离。

### 3.2 完整交付物 Manifest 列表

| 文件名 | 字节数 (Bytes) | SHA256 校验和 | 池数量 / 实体数 | 角色说明 |
|---|---|---|---|---|
| `baseline_watchlist.json` | 2,421,585 | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | 3,023 pools / 627 pairs | T018 严格基准（逐字节一致） |
| `extended_watchlist.json` | 2,476,607 | `1ea68d86f95458c60db8ef2511fa8aff9fe2f1ae3ac6248f6091981eeb0e39b5` | 3,101 pools / 628 pairs | 并集 78 个完全支持池并重建 pair_index |
| `pool_whitelist.json` | 236,828 | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | 3,674 pools | 完整白名单池列表（无变更） |
| `pair_persistence.json` | 54,230,145 | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | 4,206 pairs | 交易对持久化参数状态（无变更） |
| `plan_config.json` | 797 | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | N/A | 执行计划配置（无变更） |
| `tax_cache.json` | 600,536 | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` | 2,698 tax entries | T018 实验节点实测 probe cache（无变更） |
| `shadow_inputs_manifest.json` | 914 | `704d08c185dfed02d109e40bf0245d5772c6a1fcbb2ffcc3bf03368dcb3cd1de` | 6 files recorded | 变体输入清单元数据 |
| `t007_shadow_inputs_primary.json` | 5,788 | `01a930368681ae2aa5975f282ea9d8e69915e4be6c3ebdff2d1c5f2b0aa2e4cd` | 完整判据数据 | 离线计算主输出 JSON |
| `unresolved_missing_whitelist_pools.json` | 44,565 | `7481f49305993e35ab4c55254ac5e2cc57f653f1ab09b990438bf8b26f3d3086` | 658 pools | 缺失且未解析元数据池显式清单 |

---

## 4. 分群 (Cohorts) 与适配器 (Adapters) 状态

### 4.1 池分群分布 (Cohorts)
- `intersection` (交集池): **2,938** 个池，同时在白名单与基准监控列表中。
- `outside_whitelist` (基准独有池): **85** 个池，在基准监控列表中但未被白名单显式包含。
- `missing_whitelist_resolved` (已补齐元数据白名单池): **78** 个池，具有完整 schema 支持并已并入 Extended 变体。
- `missing_whitelist_unresolved` (元数据缺失白名单池): **658** 个池，标记为 `UNKNOWN`，待后续链上元数据采集。

### 4.2 适配器与 Venue 分布
在已补齐的 78 个池中，各交易场所 (Venue) 的分布如下：
- `uniswap_v4`: 40 个池（完全兼容，原生/代币对）
- `uniswap_v3`: 27 个池（完全兼容标准 V3 适配器）
- `other_v2_factory_0x8bceaa40`: 5 个池（兼容标准 V2 Sync 适配器）
- `other_v3_factory_0xea561e05`: 2 个池（需 `v3_onchain_fee_venues` 或静态费率）
- `other_v3_factory_0xe7fef2bc`: 2 个池（需 `v3_onchain_fee_venues` 或静态费率）
- `ramses_v3`: 1 个池（在 `v3_onchain_fee_venues` 白名单中支持）
- `other_v3_factory_0x58f497d3`: 1 个池

---

## 5. 判据变量与退化判定报告

所有裁决句严格由判据变量动态组装生成：
1. **基线哈希裁决**：
   `verdict_baseline_sha = BASELINE_WATCHLIST_SHA_EXACT (83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3)`
   （差值字节 = 0）
2. **缺失池差值裁决**：
   `verdict_missing_pools = MISSING_POOLS_DIFFERENCE_EXACT_736 (resolved=78, unresolved=658)`
   （与要求差值 = 0）
3. **扩展变体重构裁决**：
   `verdict_extended_rebuild = EXTENDED_POOLS_VALID_3101 (pairs=628, added=78)`
   （总池数偏差 = 0）
4. **判据退化检测**：
   分母为白名单有效池数量（$n = 3674$），非零且样本充裕。
   `degenerate_flag = NON_DEGENERATE`

---

## 6. 自动化测试结果

执行 `python3 test_t007_shadow_inputs.py` 输出：
```text
test_counts_consistency_against_artifacts (__main__.TestT007ShadowInputs.test_counts_consistency_against_artifacts)
Test exact mathematical decomposition of 736 difference and 3101 union. ... 
RUNNING TEST: test_counts_consistency_against_artifacts
ok
test_duplicate_conflict (__main__.TestT007ShadowInputs.test_duplicate_conflict)
Test duplicate detection and token conflict reporting in inventory. ... 
RUNNING TEST: test_duplicate_conflict
ok
test_malformed_type (__main__.TestT007ShadowInputs.test_malformed_type)
Test strict rejection of malformed addresses and pool IDs. ... 
RUNNING TEST: test_malformed_type
ok
test_rebuild_pair_index (__main__.TestT007ShadowInputs.test_rebuild_pair_index)
Test rebuilding pair_index with canonical zero->WETH and arb-pairs filter. ... 
RUNNING TEST: test_rebuild_pair_index
ok
test_unchanged_baseline_bytes (__main__.TestT007ShadowInputs.test_unchanged_baseline_bytes)
Test that BASELINE variant preserves exact T018 bytes and SHA256. ... 
RUNNING TEST: test_unchanged_baseline_bytes
ok

----------------------------------------------------------------------
Ran 5 tests in 0.029s

OK
```
测试全部通过，所有条件与校验均满足。
