# T008 离线双池稀疏上下文税缓存键提案事实报告 (SPARSE PAIR TAX KEYS)

## 1. 核心架构与第一性原理

本报告针对全量 12,403 笔 Basis 交易中识别出的 5,210 笔图结构双池并行（2parallel）套利交易，独立原始派生出满足低调用方分布（$\text{from} \le 5$）、最小观测样本（$n \ge 5$）且全量共享池上下文极低（$\text{sharedpoolcontext} \le 10$）的 6 条两池并行候选路线。严格依据 git `9c6884f0` 生产代码实现，提取具体税缓存查询键（Tax Cache Lookup Keys），并只读审计冷冻快照（`T007b_shadowinputs/tax_cache.json`）中的原始键存在性，生成自包含的提案数据包。

### 核心约束与审计公理
1. **零预先写死与判据驱动**：结论陈述完全由判据变量与数值计算动态装配。结论为负、未认证或缺失是可预期、可接受的客观事实，绝不粉饰。
2. **禁止形容词替代计算**：所有偏离、差值与比较均附带绝对数值（如差值 $= 0$ 条，覆盖率 $= 54.55\%$）；无法折算处显式标注具体原因。
3. **退化判据显式隔离**：对样本量 $n < 5$ 或分母接近零的指标显式标记 `DEGENERATE`，排除出总裁决。
4. **9c 报价代币优先级规范**：严格执行 `rh_replay/src/pipeline.rs` 第 2640–2646 行优先级规则：$\text{USDG} > \text{USDC} > \text{WETH}$。若交易对包含 USDG，报价币为 USDG；否则若包含 USDC，报价币为 USDC；否则若包含 WETH，报价币为 WETH；若均不包含则判定为 `UNKNOWN`，严禁猜测经济方向或历史交易顺序。
5. **EVM 标识符与协议键格式**：
   * 严格规范 20 字节地址与 32 字节池哈希。
   * USDG（`0x5fc5360d0400a0fd4f2af552add042d716f1d168`）与 Robinhood WETH（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）绝对独立，严禁别名为 Optimism/Base 链 WETH `0x4200000000000000000000000000000000000006`。
   * 依据 `rh_replay/src/types.rs` 第 541–568 行，`TaxCache::lookup` 键格式为 `{tokenbase}|{recipientkind}|{recipient}`。
   * V4 协议中单例 Manager 20 字节地址（`0x8366a39cc670b4001a1121b8f6a443a643e40951`）作为 `recipient`，而 32 字节 pool ID 独立保留作为池身份；两个不同 V4 池由于共享 Manager 地址产生相同的提案键是设计预期，并不代表相同经济路线，严禁将 32 字节 pool ID 抹平成 Manager 地址。
6. **冷冻快照只读存在性审计 (RAW KEY PRESENCE ONLY)**：
   * 依据 `rh_plan/src/tax.rs` 第 12–28 行与第 41 行测试，原始快照状态 `status == "OK"` 不等同于订单运行时状态 `status == "KNOWN"`。
   * 缺失键保持 `MISSING_SNAPSHOT_ENTRY`，已存在键标为 `NOT_RUNTIME_VALIDATED`，严禁伪造零赤字（0.0 deficits）或虚假 live 条目。
7. **数据提案边界与旧门禁隔离**：
   * 输出数据包严格标记为 `DATA_PROPOSAL_ONLY` 与 `PLANNED_NOT_RUN`。
   * 历史通用路径门禁（H generic route gate / L tax budget / parser）依然保持 `BLOCKED` 状态，不作认证。

---

## 2. 9c6884f0 生产代码约束与输入来源凭证

### 2.1 Git `9c6884f0` 生产代码凭据

| 代码文件路径 | Git Blob SHA | 关键代码行号 | 生产逻辑规范 |
| :--- | :--- | :--- | :--- |
| `rh_plan/src/tax.rs` | `fbaf34ab81be697c435472faa14f5d07a171aac2` | L12–28, L41 | `classify_base_tax` 仅当 `status == "KNOWN"` 且两腿赤字均为有限数值且等于 0.0 时返回 `Clear`；传入 `"OK"` 直接返回 `Unknown`。证明原始快照事实与规划门禁严格解耦。 |
| `rh_replay/src/types.rs` | `35337f5859d2a0fc2775ddfb98bad8dcf0852f44` | L432–443, L541–595 | 定义 `WETH_ADDRESS`、`USDG_ADDRESS`、`USDC_ADDRESS`；`TaxCache::lookup` 构建 `{tokenbase}\|{recipientkind}\|{recipient}`，V4 使用 `0x8366...` 作为接收方。 |
| `rh_replay/src/pipeline.rs` | `dcb749b57f34dc9ceb235159d68f0a7793d09c3d` | L2640–2651 | 报价代币优先级选择：$\text{USDG} > \text{USDC} > \text{WETH}$，基准代币为配对中的另一代币；调用 `tax_cache.lookup(&tok_base, ...)`。 |

### 2.2 只读输入凭证清单

| 输入文件名 | 文件路径 | SHA256 校验和 | 文件大小 (字节) |
| :--- | :--- | :--- | :--- |
| `T005_basis.jsonl` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl` | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` | 26,217,406 |
| `primary_independent_parallel_routes.json` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_fullparallelfrontier/primary_independent_parallel_routes.json` | `ddb6ee2ecd93834d8f07b2c3146beb613f694c54c49a4397783f642f2f4e22dd` | 1,216,709 |
| `tax_cache.json` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/tax_cache.json` | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` | 600,536 |

---

## 3. 独立派生与 Primary 台账核对

在全量 12,403 笔 Basis 交易中，独立执行 2parallel 图结构匹配与全量共享池上下文去重统计：

| 审计核对项 | 独立原始推导值 | Primary 台账基准值 | 数值差值 | 判据状态 |
| :--- | :---: | :---: | :---: | :---: |
| 全量 Basis 交易总数 | 12,403 | 12,403 | 0 | 完全匹配 |
| 识别 2parallel 交易总数 | 5,210 | 5,210 | 0 | 完全匹配 |
| 准入候选路线数 ($n \ge 5, \text{from} \le 5, \text{ctx} \le 10$) | 6 | 6 | 0 | 100.0% 集合匹配 |
| 路线执行腿总事件数 (Leg Incidences) | 12 | 12 | 0 | 完全匹配 |
| 经 9c 规范去重后税缓存提案键数 | 11 | 11 | 0 | 完全匹配 |
| 共享 V4 Manager 键合并路线数 | 1 (Route 2) | 1 | 0 | 完全匹配 |

---

## 4. 6 条候选路线税缓存键提案包明细

### 4.1 候选路线全景对照表

| 候选编号 | 路线 ID | 样本 $n$ | 上下文 $\text{ctx}$ | 报价代币 (Quote) | 基准代币 (Base) | 报价规则 | Leg 0 协议与键 | Leg 1 协议与键 | 路线独立提案键数 |
| :---: | :--- | :---: | :---: | :--- | :--- | :--- | :--- | :--- | :---: |
| **C1** | `route_parallel_886122d4ea085944` | 59 | 7 | WETH (`0x0bd7...`) | `0xc72c...` | `PRIORITY_WETH_P2` | V4 (`0x590e...`)<br>`0xc72c...\|V4_POOLMANAGER\|0x8366...` | V2 (`0xec63...`)<br>`0xc72c...\|V2_PAIR\|0xec63...` | 2 |
| **C2** | `route_parallel_f4c8061878bb52a2` | 11 | 8 | WETH (`0x0bd7...`) | `0x56a9...` | `PRIORITY_WETH_P2` | V3 (`0x0d3a...`)<br>`0x56a9...\|V3_POOL\|0x0d3a...` | V2 (`0xe533...`)<br>`0x56a9...\|V2_PAIR\|0xe533...` | 2 |
| **C3** | `route_parallel_1d4b1271708466af` | 5 | 9 | USDG (`0x5fc5...`) | `0x3df3...` | `PRIORITY_USDG_P0` | V3 (`0x7d84...`)<br>`0x3df3...\|V3_POOL\|0x7d84...` | V4 (`0xfbad...`)<br>`0x3df3...\|V4_POOLMANAGER\|0x8366...` | 2 |
| **C4** | `route_parallel_829276de8d02a278` | 5 | 8 | USDG (`0x5fc5...`) | `0x9b23...` | `PRIORITY_USDG_P0` | V3 (`0x1cd6...`)<br>`0x9b23...\|V3_POOL\|0x1cd6...` | V3 (`0x9b97...`)<br>`0x9b23...\|V3_POOL\|0x9b97...` | 2 |
| **C5** | `route_parallel_902627fb21951149` | 5 | 4 | WETH (`0x0bd7...`) | `0xc0f1...` | `PRIORITY_WETH_P2` | V4 (`0xd77d...`)<br>`0xc0f1...\|V4_POOLMANAGER\|0x8366...` | V3 (`0xf501...`)<br>`0xc0f1...\|V3_POOL\|0xf501...` | 2 |
| **C6** | `route_parallel_be2b65bec9da925d` | 5 | 6 | USDG (`0x5fc5...`) | `0x238e...` | `PRIORITY_USDG_P0` | V4 (`0x0a81...`)<br>`0x238e...\|V4_POOLMANAGER\|0x8366...` | V4 (`0xcf49...`)<br>`0x238e...\|V4_POOLMANAGER\|0x8366...` | **1 (两V4池共享Manager)** |

### 4.2 12 个腿事件 (Leg Incidences) 与 11 个去重提案键

在 6 条候选路线中，共计包含 $6 \times 2 = 12$ 个腿事件。由于候选 C6（Route 2）的两腿均为 Uniswap V4 池（Pool ID 分别为 `0x0a81a80dc7b3926f62163209e29e45b174fbac816206e51562db44eda94b8ba1` 与 `0xcf49aac0941bbbdb761aa856c35786d98b25006924ae898474d7f0a7e44ac6d8`），两者在 9c `TaxCache::lookup` 中均使用相同的 20 字节 Manager 地址 `0x8366a39cc670b4001a1121b8f6a443a643e40951`，且共享相同的基准代币 `0x238e40b75ae78a1388a14e517d855893e92e58db`，因此两腿的税缓存查询键完全重合为：
`0x238e40b75ae78a1388a14e517d855893e92e58db|V4_POOLMANAGER|0x8366a39cc670b4001a1121b8f6a443a643e40951`

去重后产生精确的 **11 个独立税缓存提案键**。

---

## 5. 冷冻快照存在性审计与只读事实

在只读模式下检索冷冻快照文件 `T007b_shadowinputs/tax_cache.json`（包含 1,524 条既有记录）：

### 5.1 11 个去重税缓存提案键检索结果

| 序号 | 提案缓存键 (Tax Cache Key) | 所属协议与接收方 | 冷冻快照存在性 | 原始状态 (raw status) | 原始赤字 (deficit bps) | 原始探测时间戳 (probed_at_utc) | 规则版本 (rule_version) | 运行时审计分类 |
| :---: | :--- | :--- | :---: | :---: | :---: | :--- | :---: | :--- |
| **1** | `0x238e40b7...\|V4_POOLMANAGER\|0x8366...` | V4 (0x8366...) | **已存在** | `OK` | `0.0` | `2026-10-07T18:11:35.708064+00:00` | 1 | `RAW_ENTRY_PRESENT_NOT_RUNTIME_VALIDATED` |
| **2** | `0x3df3644b...\|V3_POOL\|0x7d84...` | V3 (`0x7d84...`) | **缺失** | `null` | `null` | `null` | `null` | `MISSING_SNAPSHOT_ENTRY` |
| **3** | `0x3df3644b...\|V4_POOLMANAGER\|0x8366...` | V4 (0x8366...) | **已存在** | `OK` | `0.0` | `2026-10-07T18:11:56.919698+00:00` | 1 | `RAW_ENTRY_PRESENT_NOT_RUNTIME_VALIDATED` |
| **4** | `0x56a98db1...\|V2_PAIR\|0xe533...` | V2 (`0xe533...`) | **已存在** | `OK` | `100.0` | `2026-10-07T18:12:19.532207+00:00` | 1 | `RAW_ENTRY_PRESENT_NOT_RUNTIME_VALIDATED` |
| **5** | `0x56a98db1...\|V3_POOL\|0x0d3a...` | V3 (`0x0d3a...`) | **已存在** | `OK` | `0.0` | `2026-10-07T18:12:19.731990+00:00` | 1 | `RAW_ENTRY_PRESENT_NOT_RUNTIME_VALIDATED` |
| **6** | `0x9b23573b...\|V3_POOL\|0x1cd6...` | V3 (`0x1cd6...`) | **已存在** | `OK` | `0.0` | `2026-10-07T18:13:46.780582+00:00` | 1 | `RAW_ENTRY_PRESENT_NOT_RUNTIME_VALIDATED` |
| **7** | `0x9b23573b...\|V3_POOL\|0x9b97...` | V3 (`0x9b97...`) | **已存在** | `OK` | `0.0` | `2026-10-07T18:13:46.980721+00:00` | 1 | `RAW_ENTRY_PRESENT_NOT_RUNTIME_VALIDATED` |
| **8** | `0xc0f1a405...\|V3_POOL\|0xf501...` | V3 (`0xf501...`) | **缺失** | `null` | `null` | `null` | `null` | `MISSING_SNAPSHOT_ENTRY` |
| **9** | `0xc0f1a405...\|V4_POOLMANAGER\|0x8366...` | V4 (0x8366...) | **缺失** | `null` | `null` | `null` | `null` | `MISSING_SNAPSHOT_ENTRY` |
| **10** | `0xc72c01aa...\|V2_PAIR\|0xec63...` | V2 (`0xec63...`) | **缺失** | `null` | `null` | `null` | `null` | `MISSING_SNAPSHOT_ENTRY` |
| **11** | `0xc72c01aa...\|V4_POOLMANAGER\|0x8366...` | V4 (0x8366...) | **缺失** | `null` | `null` | `null` | `null` | `MISSING_SNAPSHOT_ENTRY` |

### 5.2 审计统计总结
* **总提案键数**：11 个。
* **冷冻快照已存在键数**：6 个（覆盖率 $= 6 / 11 \times 100\% = 54.55\%$）。
* **冷冻快照缺失键数**：5 个（缺失率 $= 5 / 11 \times 100\% = 45.45\%$）。
* **非零赤字发现**：在已存在的 6 个键中，提案键 4（`0x56a98db1...|V2_PAIR|0xe533...`）录得明确非零税率赤字 `deficit_bps = 100.0`（扣税 1.0%）。依据 `rh_plan/src/tax.rs`，此条目即便在快照中存在，也将被判定为 `BaseTaxVerdict::Nonzero`，阻断免税执行。
* **事实与门禁解耦**：所有 6 个既有条目严格标注为 `NOT_RUNTIME_VALIDATED`，绝不因历史快照含有 `status == "OK"` 就衍生出运行期准入；5 个缺失条目严格保持 `MISSING_SNAPSHOT_ENTRY`，缺失赤字严格保持 `null`，绝不虚构 0.0 赤字。

---

## 6. 退化判据审计与最终裁决

### 6.1 退化判据状态报告
1. **样本量退化检查 (Sample N Degeneracy)**：
   * 候选路线最小样本量：$\min(n) = 5$。
   * 退化阈值：$n < 5$。
   * 判定：`NON_DEGENERATE`（所有 6 条候选路线 $n \ge 5$）。
2. **除零风险退化检查 (Zero Denominator Degeneracy)**：
   * 提案键数 $= 11 > 0$，执行腿事件数 $= 12 > 0$。
   * 判定：`NON_DEGENERATE`。

### 6.2 最终结论装配

本报告独立派生出 6 条满足严格筛选标准的双池并行候选路线，精确计算 12 个执行腿事件与 11 个去重税缓存提案键。其中 Route 2 的两 V4 池因共享 Manager 地址正确合并为同一提案键，32 字节 pool ID 独立保留，未发生池身份抹平。冷冻快照中检索得 6 个既有键与 5 个缺失键，覆盖率为 54.55%。

所有提案数据包严格标记为 `DATA_PROPOSAL_ONLY` 与 `PLANNED_NOT_RUN`。旧有通用路径门禁（H genericroutegate / L taxbudget / parser）依然保持 `BLOCKED` 状态。未来若需在生产或沙盒环境中执行此类路线，必须在授权的研究窗口内对缺失的 5 个键及需重测的键进行实际探针刷新（Probe Refresh），严禁在缺乏有效运行时缓存的情况下进行盲目发射。
