# T008: 同一确定性目标状态跨候选经济计数与替代性去重审查报告 (State Alternatives Accounting)

> **交付作者声明与规范**：
> - **交付作者**：`worker`（由 primary 独立重评与复验，无任何虚构 `primary_*` 签批签字）。
> - **执行模式**：FOREGROUND ONLY，严格遵守无网络/无RPC/无删除任何文件/保留TMPDIR/无热钱包私钥/无推分支约束。
> - **模型声明**：Gemini 3.8 Flash (Medium)（模型身份未独立链上存证）。
> - **结论动态生成声明**：报告中所有定性判定与裁决句子均由判据变量与数值差值直接组装生成，随数据变化具备双向翻转性；结论为负或样本退化属客观事实，不作粉饰。
> - **数值至上原则**：拒绝使用空洞形容词代替计算，所有比对与差值均列出精确整数及 Decimal 换算差值；不可折算项显式标明「无法折算，原因是 X」。
> - **样本退化警示**：对分母过小或样本数 $n < 5$ 的档位显式标明 `DEGENERATE` 并排除出宏观总判。

---

## 一、源码规范与基准输入哈希锚定 (Source 9c & Input Checksums)

### 1.1 9c 规范源码锚定
- **Commit SHA**: `9c6884f0f1c923ffa84c197da8913b9856125939`
- **`rh_plan/src/abi.rs` SHA**: `8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344`
- **`rh_plan/src/range_guard.rs` SHA**: `2e47204b7abad152afc90a659e81c3a3b2b08ab214f56ede82782987472994aa`
- **`rh_plan/src/plan.rs` SHA**: `19bb442805be4b7852f64fc1e04e432c695bb84bfd7ecfeae408a2fc25fce7d8`
- **`rh_signer/src/abi.rs` SHA**: `09ea633f613b62ad3236b74521267a6df81a978d0beb742cb99bac7e24211326`
- **已知执行器地址 (Known Executor)**: `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`
- **执行器选择器**: `0x38c73b70` (`executeArbGuarded((bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256),(uint8,address,bytes32,uint256,uint256,uint8)[])`)

### 1.2 输入凭证文件 SHA256 校验列表
| 凭证文件名称 | 路径与文件定位 | SHA256 散列值 |
| :--- | :--- | :--- |
| `fillsim.jsonl` | `T007_results/baseline_p4_stopped/results/fillsim.jsonl` | `6f58056ee41a2bf5934b68088d3e62af7eaa0f324459bb5198f39d5e0b347a81` |
| `shadow_candidates.jsonl` | `T007_results/baseline_p4_stopped/results/block-final/diag/shadow_candidates.jsonl` | `896deae40c2ce9504d4ab422ca9eec70cb04b20b1d62631bbad00588ca16eb68` |
| `tracegas.jsonl` | `T007_results/baseline_p4_stopped/results/tracegas.jsonl` | `71087924fb2cf441879c42d218297f51b6df634c085520b2cfab0a212999aff7` |
| `T005_basis.jsonl` | `census/T005_basis.jsonl` | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` |
| `T007_endstates.jsonl` | `census/T007_endstates.jsonl` | `12b9f54369fc1bbb610f9bd6e224130c221a7a3fa4e6821231071cd07452f5b5` |
| `T007_endstates_provenance.json` | `census/T007_endstates_provenance.json` | `a9c237f254d6701626efefdf14e9cb3ed0f87004252ed1dac90c906a92431e7f` |
| `T007_extract_endstates.py` | `census/T007_extract_endstates.py` | `6f6f22351dd0fffaff5a4722a245d61a8694cb36b1b3a139fe6d01c472a18f76` |
| `primary_independent_geometry.json` | `census/T008_offline_residualspot/primary_independent_geometry.json` | `b8bf2dceedf9b00f6a4a87ba022eb62c6eb04cdd5220a7a734df50ac7e9e22eb` |
| `T008_primary_old_seven_routes.json` | `census/T008_primary_old_seven_routes.json` | `67938070b6242d230836a356ca892f9d815128a270eccd7c1188e8942e030206` |
| `T007l_primary_guard_bounds_and_gas.json` | `census/T007l_primary_guard_bounds_and_gas.json` | `8b1b93fe2d6d89bdf41f461914db2c10665930b11a0a0378cae335baf00424b9` |

---

## 二、104 笔模拟全集与 TraceGas 严格守恒及规范校验

### 2.1 零信任 104 Trace Join 验证
对 `baseline_p4_stopped` 下的 104 笔 `fillsim.jsonl` 与 104 笔 `tracegas.jsonl` 逐笔进行严格 1-to-1 关联复核：
1. **UTF-8 Calldata SHA 对齐**: 104/104 笔严格吻合。特别注意：`tracegas` 中的 `call_data_sha256` 存储的是字符串 UTF-8 编码的 SHA256，即 `hashlib.sha256(calldata.encode('utf-8')).hexdigest()`，而非十六进制 raw bytes SHA（两者截然不同）。
2. **RPC requireCanonical 约束**: 104/104 笔记录的 `require_canonical` 均为 JSON 原生布尔值 `true`。
3. **Known Executor 地址对齐**: 104/104 笔记录的 `to` 地址均严格等于 `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`。
4. **RPC 状态全量成功**: `eth_call.ok == True` 为 104/104，`debug_trace_call.ok == True` 为 104/104，`rpc_ok == True` 为 104/104，无任何 RPC 失败（rpc_false_count = 0）。
5. **区块哈希格式完整性**: 目标区块哈希长度均为 66 字符（0x 开头的 32 字节 hex），hash_len_errors = 0。

### 2.2 事件 Topic0 与 9c ABI 严格比对
- **ArbExecuted Topic0**: `0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1`（出现 71 次）。
- **ArbSkipped 真实 Topic0**: `0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad`（出现 33 次）。
- **ArbSkipped 错误草案 Topic0**: `0x8e83344d03e9ffaa22c7f5f9fbc8be5b0728c3ee594cfa5848bbff392659a859`（出现 0 次，严格不匹配拒绝）。
- **全量结果守恒式**: $71 \text{ (Executed)} + 33 \text{ (Skipped)} = 104 \text{ (总笔数)}$。

### 2.3 Calldata 字段与 Plan 匹配度
对 52 个独立候选计划解码：
- 严格验证 4-word padding、uint8 高 31 字节全零清洗、address 高 12 字节全零清洗。
- 解码后的 `token_quote`, `token_base`, `direction`, `amount_in`, `min_profit` 与 `shadow_candidates.jsonl` 中 `plan_built` 记录的对应字段 100% 吻合（52/52 匹配，0 mismatch）。

---

## 三、同一目标状态聚类与守恒分解 (State Clustering)

在基线 104 笔模拟中，将目标状态严格定义为确定性的元组 `(target_block, target_block_hash)`。
聚合分析得出如下分布与绝对守恒：

### 3.1 状态组数量与候选分布
- **总唯一目标状态数**: 69 个
- **单候选状态数 (Single-Candidate States)**: 34 个（每个状态仅有 1 笔模拟）
- **多候选重合状态数 (Multi-Candidate States)**: 35 个（每个状态恰好有 2 笔模拟，共 70 笔）
- **状态与笔数守恒验证**:
  $$34 \times 1 + 35 \times 2 = 34 + 70 = 104 \quad (\text{误差} = 0)$$

### 3.2 35 个多候选状态的模拟执行结果 (Outcome) 组合
| 结果组合类型 | 状态数量 | 涉及模拟记录数 | 结果说明 |
| :--- | :--- | :--- | :--- |
| **E / E (双 Executed)** | 24 个 | 48 笔 | 两个候选在同一链上状态下均模拟执行成功（核心去重对象） |
| **E / S (一 Executed, 一 Skipped)** | 8 个 | 16 笔 | 一个候选模拟成功，另一个触发 Guard 跳过 |
| **S / S (双 Skipped)** | 3 个 | 6 笔 | 两个候选均触发 Guard 跳过 |
| **合计** | **35 个** | **70 笔** | $24 + 8 + 3 = 35$ |

### 3.3 全局模拟执行结果守恒验证
- **Executed (E) 守恒**:
  $$24 \times 2 \text{ (来自EE)} + 8 \times 1 \text{ (来自ES)} + 15 \text{ (来自单候选)} = 48 + 8 + 15 = 71$$
- **Skipped (S) 守恒**:
  $$3 \times 2 \text{ (来自SS)} + 8 \times 1 \text{ (来自ES)} + 19 \text{ (来自单候选)} = 6 + 8 + 19 = 33$$
- **总笔数守恒**: $71 + 33 = 104$。

---

## 四、跨候选重叠与替代性审查 (Alternative vs Additive Analysis)

### 4.1 候选发生机制与互斥维度 (sameplan q1/q2 & cross-order overlap)
每个候选订单在提交时分别在相邻目标区块 $q_1 = \text{quote\_block} + 1$ 与 $q_2 = \text{quote\_block} + 2$ 进行模拟。
当后续候选订单在下一区块到达时，其 $q_1$ 状态恰与前序订单的 $q_2$ 状态在时间与高度上精确重合于同一个确定性目标区块 `target_block` 与 `target_block_hash`。

由于以下根本原因，同一状态下的多个机会在经济学上是**替代关系（Alternatives / Mutually Exclusive）**，**绝非可独立相加（Non-additive）**：
1. **原子状态不可逆改变**: 链上同一目标区块的状态具有排他性。若第一个候选计划被打包执行，池子的储备量、tick 以及价格将立即发生偏转，导致后续候选的成交条件不复存在。
2. **流动性与资金占用重叠**: 两个候选往往争夺同一交易池的同一滑点空间或套利差价。

### 4.2 35 对重合状态之路径与流动性池重叠度
- **同路径 (Same Route)**: 20 对（占比 57.14%）
- **不同路径 (Different Route)**: 15 对（占比 42.86%）
- **共享池数量分解**:
  - **完全相同（共享 2 个池）**: 20 对
  - **部分重叠（共享 1 个池）**: 7 对
  - **完全独立（共享 0 个池）**: 8 对
- **计价资产分布**:
  - 同计价资产: 28 对（22 对 WETH-WETH，6 对 USDG-USDG）
  - 跨计价资产: 7 对（WETH 与 USDG 混合）

### 4.3 24 个 E/E 状态子集之重叠结构
在 24 个双模拟执行成功（E/E）的状态中：
- **完全同路径（共享 2 个池）**: 15 对（62.50%）
- **部分重叠（共享 1 个池）**: 6 对（25.00%）
- **完全不同池（共享 0 个池）**: 3 对（12.50%）
- **计价资产**: 21 对同计价币种，3 对跨计价币种。
数据表明：在双模拟成功状态中，高达 **87.50% (21/24)** 的样本存在至少一个流动性池的直接竞争重叠！

---

## 五、经济计数与去重：Gross Naive Sum vs One-Best-Single-E

### 5.1 对比场景定义
1. **Gross Naive Sum (粗暴求和)**: 假设所有模拟成功的候选可以无视状态互斥性，独立且同时全部执行，将同一 state 内所有 E 的声明利润无差别累加。
2. **One-Best-Single-E Selection (单状态最优选择场景)**: 考虑同一状态下的互斥替代性，在每个 state 内仅挑选预期声明收益最高的**单个**执行候选。
   > [!IMPORTANT]
   > 明确限定：One-Best-Single-E 仅作为条件机会集下的**描述性理论上限情景（conditional opportunity-set descriptive upper scenario）**，绝非实盘可直接观察复现的策略，亦不能跨 state 累计作为实际现金收益。

### 5.2 全局 69 个目标状态经济计数汇总 (USD)
- **全局 Gross Naive Sum**: `616.86180614704407594` USD
- **全局 One-Best-Single-E Sum**: `569.96667268468729225` USD
- **重叠虚增差值 (Redundancy Diff)**: **`46.89513346235678369` USD**
- **全局虚增比例 (Redundancy %)**: **7.60%**

### 5.3 24 个 E/E 状态内部经济计数与虚增率
虚增差值全部来源于且仅来源于这 24 个 E/E 状态：
- **E/E 子集 Gross Naive Sum**: `116.30796933637222593` USD
- **E/E 子集 One-Best-Single-E Sum**: `69.41283587401544224` USD
- **E/E 子集重叠虚增差值**: **`46.89513346235678369` USD**
- **E/E 子集虚增比例**: **40.32%**
> **量化结论**：若在重叠状态下不作替代性去重而直接相加，在 E/E 重合区间将**虚增高达 40.32% 的利润**！

### 5.4 同币 Decimal 原生利润聚合 (区分币种，严禁跨币原生加总)
不同币种具有不同的原生精度与价格尺度（WETH 为 18 位小数，USDG 为 6 位小数），必须独立以 Decimal 聚合，禁止跨币原生求和：

#### (1) 声明原生毛利润 (Declared Quote Units)
| 计价代币 | 小数位 | Gross Naive Sum | One-Best-Single-E Sum | 替代去重差值 (Diff) | 差值百分比 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **WETH** | 18 | `0.236480934601774768` | `0.219711500579115115` | **`0.016769434022659653`** | 7.09% |
| **USDG** | 6 | `7.140887` | `3.482536` | **`3.658351`** | 51.23% |

#### (2) 模拟合约返回原生毛利润 (Fillsim Event Realized Units)
| 计价代币 | 小数位 | Gross Naive Sum | One-Best-Single-E Sum | 替代去重差值 (Diff) | 差值百分比 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **WETH** | 18 | `0.257490525473976117` | `0.240459200194893779` | **`0.017031325279082338`** | 6.61% |
| **USDG** | 6 | `7.583825` | `3.588765` | **`3.995060`** | 52.68% |

---

## 六、严格完整性检查与退化判据自检 (Strict Checks & Degeneracy)

### 6.1 异常项严格筛查清单
- **有意义缺失记录 (Missing Raw)**: 0 处
- **同区块异哈希 (Same Block Different Hash)**: 0 处（所有区块高度对应的哈希严格唯一）
- **同状态重复冲突 (Duplicate Identity Conflict)**: 0 处（同状态下无完全相同路径+金额+calldata 的冗余重复订单）
- **资产地址错误 (Asset Mismatch)**: 0 处
- **哈希长度异常 (Hash Length Error)**: 0 处
- **RPC 失败响应 (RPC False Count)**: 0 处

### 6.2 同金额不同 Calldata 统计 (Same Amount Different Calldata)
在候选集中，部分金额档位存在多个不同的 calldata 实例（由于不同路径、不同 deadline、不同 guard 阈值或不同区块高度）：
- `amount = 38785110888534816` wei (0.03878 WETH): 15 种不同 calldata
- `amount = 25000000` wei (25 USDG): 10 种不同 calldata
- `amount = 9696277722133704` wei (0.00969 WETH): 10 种不同 calldata
- `amount = 116355332665604448` wei (0.11635 WETH): 8 种不同 calldata
- `amount = 300000000` wei (300 USDG): 3 种不同 calldata
- `amount = 3878511088853481472` wei (3.8785 WETH): 3 种不同 calldata
- `amount = 9691695390481820` wei (0.00969 WETH): 2 种不同 calldata

### 6.3 样本退化档位报告 (Degeneracy Evaluation: Threshold n < 5)
为防止小样本统计偏误，对样本量 $n < 5$ 的金额档位显式标记为 `DEGENERATE`，排除出宏观总判：
- `amount = 9691695390481820`: $n = 2$ (`DEGENERATE`，样本过小)
- `amount = 300000000`: $n = 3$ (`DEGENERATE`，样本过小)
- `amount = 3878511088853481472`: $n = 3$ (`DEGENERATE`，样本过小)
其余 4 个档位样本量 $n \ge 5$，为有效统计档位（VALID）。

---

## 七、核算边界与审慎声明 (Accounting Boundaries)

1. **L1 Gas Fee 未净化**:
   本次基线模拟产生的 Gas 仅为固定链上状态下的 EVM 模拟执行 Gas（simulated gas under fixedstate only），未包含实际打包回执、L1 链上数据发布费（Blob / Calldata fee）或优先级小费，属于未净化毛利估计。
2. **时间窗口与未来收益未定 (Unknown Future Profit)**:
   观测数据集来自有限的局部回放窗口（Partial Window），未完整覆盖标准交易小时（formal hour）。因此，**未来实际可得收益或 hourly profit 判定为 `UNKNOWN`**，严禁人为臆造为 0。
3. **单状态单选上限属性**:
   One-Best-Single-E 仅表明同状态下替代集合的最优切片，不能在时间维度上跨状态做确定性现金流加总。

---

## 八、交付工件清单 (Deliverables Summary)

所有数据与工件已全量写入并固定至 `OUT_DIR`:
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_statealternatives`

1. `worker_delivery.json`: 交付元数据、校验状态、总统计与动态判据裁决。
2. `strict_integrity_check.json`: 104 笔全集零信任校验与异常项筛查明细。
3. `state_alternatives_accounting.json`: 全量 69 个目标状态、35 对重叠候选、24 个 E/E 状态的去重经济计数与 Decimal 聚合结果。
4. `ops/tri3/T008_SAME_STATE_ALTERNATIVE_ACCOUNTING_CN.md`: 本报告文档。

**写入操作已全部完成并停止写入 (STOP writes)。**
