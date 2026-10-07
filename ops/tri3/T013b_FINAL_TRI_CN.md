# T013b 最终 4 小时三角套利基准度量报告 (FINAL TRI BASELINE)

> **声明与约束**：
> 1. 本报告为 T013b 批次对 4 小时基准运行（run2，14400.68 秒）真实指标（`T012_run2_final_metrics.json`）的纯离线观测度量，非 T007 bootstrap 实验。
> 2. 严禁任何网络/RPC/SSH/HTTP/浏览器操作，无任何私钥/资金/钱包交互，严禁修改线上进程或执行删除操作。
> 3. **负向发现属于正常且预期的基准结果**，不予粉饰；严禁使用主观形容词替代实际数值计算；所有指标差值、比率均显式给出，无法折算处明确写明原因。
> 4. 分母接近 0 或样本量过小处显式标为 `DEGENERATE` 并从总判定中隔离，不混入总裁决。
> 5. 鉴于每笔交易的当前基础费率未知（current fees unknown per basis），**严禁进行任何报价盈亏（quote pnl）或美元利润（profit $）估算**。

---

## 一、输入源与环境信息

| 输入项 | 来源路径 / 标识 | 记录与状态 |
|---|---|---|
| 主指标全量 JSON | `.../ops/t2/census/T012_run2_final_metrics.json` | 存在，大小 154,414 字节，时长 14400.678 秒 (4.000 小时) |
| 旧冻结样本报告 | `.../ops/t2/census/REPORT-T005f.md` | 存在，大小 1,201 字节，记录 191,109 行快照与 152,175 历史状态缺失 |
| 旧快照重算证据 | `.../ops/t2/census/T005_forward_primary_recalc.json` | 存在，SHA256: `aef3668fed25fc746e00228a56bdf7ff3bf383fdc51e5aa557ac9491e6821580` |
| 网关健康证据 | `.../ops/t2/census/T005_live_gate_evidence.json` | 存在，大小 5,888 字节 |
| 外部交付 JSON | `.../ops/t2/census/T013b_final_tri.json` | 154,631 字节，SHA256: `94a59caeefbc35f107d11214d94020047143c14c0b3f7ecfd33065e653735f38` |

---

## 二、Task 1: `no_estimate_by_reason` 独立独占分类聚合与守恒性校验

在 `T012_run2_final_metrics.json` 中，`bootstrap_job_counts.no_estimate_by_reason` 记录了未产生有效报价的原因，共包含 **745 个独立原因键（distinct reason keys）**，总失败事件计数为 **499,841 次**。

### 1. 独占分类规则定义 (Exclusive Category Rules)

为避免分类碰撞并确保严格互斥穷尽，判定按以下固定优先级顺序执行：
1. `exacthistoricalstate`：原因子串严格包含 `"historical state"`（无论大小写）。
2. `budget`：原因包含 `"budget"` 或 `"rate_limit"`。
3. `depth`：原因包含 `"iteration_cap_exceeded"` 或 `"state_range_incomplete"`（迭代上限或深度范围不足）。
4. `missingtick`：原因包含 `"tick"` 或 `"trie node"`（底层 tick/bitmap/spacing 数据缺失或解包错误，且未落入 historical state）。
5. `init`：原因包含 `"initialized"` 或 `"slot0"`（本地或池状态未初始化）。
6. `null`：原因包含 `"missing_eth_price"` 或 `"null"`（外部关键定价或返回值为空）。
7. `others`：其余未分类错误（如不支持的工场合约、无状态变更去重等）。

### 2. 聚合统计与守恒检验 (Totals Guard Conservation)

| 分类名称 (Category) | 包含独立键数 | 总计数 (Count) | 占总失败比率 (%) | 与最高类差值 (Diff vs exacthistoricalstate) | 状态 |
|---|---|---|---|---|---|
| `exacthistoricalstate` | 724 | 336,934 | 67.408% | 0 (基准) | 居绝对主导地位 (+174,027 相比其余总和) |
| `init` | 4 | 55,210 | 11.046% | -281,724 | 局部 slot0/未初始化失败 |
| `depth` | 2 | 48,395 | 9.682% | -288,539 | 迭代步数超限 (28430) + 状态范围不全 (19965) |
| `missingtick` | 10 | 47,487 | 9.500% | -289,447 | tick/bitmap 解包失败与 trie node 缺失 |
| `budget` | 1 | 11,786 | 2.358% | -325,148 | 预算或速率限制跳过 |
| `others` | 3 | 27 | 0.005% | -336,907 | V2工厂不支持 (12) + 状态未变去重 (15) |
| `null` | 1 | 2 | 0.000% | -336,932 | 缺失 ETH 定价 (2) (n=2，判定退化) |
| **总计 (Total Sum)** | **745** | **499,841** | **100.000%** | - | **严格守恒 (Conservation Verified)** |

- **守恒校验结果**：
  $$\sum \text{Category Counts} = 336934 + 55210 + 48395 + 47487 + 11786 + 27 + 2 = 499,841$$
  $$\sum \text{Category Keys} = 724 + 4 + 2 + 10 + 1 + 3 + 1 = 745$$
  分类间无重叠（Zero Collision），总数无泄漏（Zero Leakage），守恒检验通过。
- **原始数据保留**：所有 745 个原始键及其精确计数均已保存在交付产物 `T013b_final_tri.json` 的 `raw_reasons` 映射中。

---

## 三、Task 2: 三角套利核心流水线计数器清点与维度隔离

从 `T012_run2_final_metrics.json` 中提取的流水线关键计数器如下：

| 计数器名称 | JSON 字段路径 | 数值 | 物理与业务含义 |
|---|---|---|---|
| `tri.cycles` | `tri.cycles_enumerated` | **642,588** | 套利拓扑图中枚举的候选闭环数量 |
| `quotes` | `tri.quotes_evaluated` | **365,863** | 进入本地与远程定价评估阶段的报价次数 |
| `stateincomplete` | `tri.state_incomplete_count` | **441,136** | 因池状态不完整而被标记或跳过的评估次数 (比率 68.650%) |
| `records` | `tri.total_decisions_produced` | **471,682** | 流水线生成并记录的决策记录总行数 |
| `hotrpc` | `hot_thread_rpc_count` | **0** | 热路径执行线程上发生的 RPC 调用次数 (严格 0) |

### 维度隔离声明 (Dimension Isolation Statement)
1. **禁止混淆分母**：
   - `cycles_enumerated` (642,588) 是路径拓扑枚举维度；
   - `quotes_evaluated` (365,863) 是报价评估执行维度；
   - `state_incomplete_count` (441,136) 是缓存状态命中维度；
   - `total_decisions_produced` (471,682) 是输出决策落盘维度；
   - 此五个计数器属于不同流水线截面的异质物理量，**严禁使用其中任意单一指标充当整体归一化分母**。
2. **严禁累加独立 Gas / Tax 计数**：
   - 气费与税率探测属于独立条件下的测量，不可与周期决策记录数直接相加折算。

---

## 四、Task 3: 字段域限定 RPC 指标、健康暂停局限与 V3 费率陈旧诊断

### 1. RPC 错误度量对比与字段域限制 (Field-Scoped RPC Evaluation)
- **客户端统计数据**：
  - `total_calls`: **61,586**
  - `total_errors`: **7,997**
  - **总错误率**: $\frac{7,997}{61,586} = 12.985\%$
- **分方法分解**：
  - `eth_call`: 调用 61,353 次，错误 7,903 次，错误率 12.881%（p50 延迟 581.12 ms，p99 延迟 2,166.78 ms，最大延迟 30,851.07 ms）。
  - `eth_gasPrice`: 调用 233 次，错误 94 次，错误率 40.343%（p50 延迟 41.79 ms，p99 延迟 609.28 ms）。
- **字段域限制声明**：
  该 12.985% 错误率严格受限于本次基准测试客户端的 RPC 会话域内（field-scoped），**绝非 gate36 架构下的同一请求总体（population）**；二者上下文、网络路径及错误拦截定义不同，严禁跨总体直接等价类比。

### 2. 健康暂停度量局限性 (Health Paused Stats Lacks Wall-Clock Measure)
- 在历史及网关健康观测数据（如 `T005_live_gate_evidence.json`）中，`paused_s_total` 记录了网关暂停时间。
- **局限性**：该度量基于等待队列线程的累加时长或离散采样，**缺乏对全系统物理挂钟时间（wall-clock pause）的连续真实度量**。单个阻塞线程可能放大多倍暂停累加，无法直接折算为服务不可用挂钟时间。无法折算的原因是：源码未在物理时间轴上做并集去重（union of pause intervals）。

### 3. V3 费率陈旧诊断 (V3 Fee Stale Diagnostics)
- 在 `untrusted_by_reason` 中，`V3_ONCHAIN_FEE_STALE` 计数为 **113,515**。
- **性质定位**：此计数仅为系统内部监测到的池费率滞后症状的诊断计数（diagnostic counter）。
- **因果界定**：其根本触发原因（究竟为节点事件推送延迟、链上重组、还是本地缓存更新竞态）**未获证明**。
- **严格约束**：根据该计数，**不作任何性能改进声称（no performance improvement claim）**。

---

## 五、Task 4: 退化检测与单元测试隔离说明 (Degenerate Isolation)

1. **退化判据自查 (Degenerate Detection)**：
   - 分类 `null` 中仅有 `MISSING_ETH_PRICE` 2 次，样本量 $n = 2 < 5$，在统计上标记为 `DEGENERATE`，排除在主要趋势分析之外。
   - `hot_thread_rpc_count` 为 0，无法计算热路径 RPC 延迟或错误率，显式标明为零样本基准。
2. **报价与收益禁止推断**：
   - 由于每笔交易基础当前费用未知（current fees unknown per basis），所有净收益与 PnL 均记录为 `NONE`，当前费率状态记录为 `UNKNOWN_PER_BASIS`。
3. **单元测试与夹具保留**：
   - 单元测试套件 `test_t013_final_tri.py` 覆盖：
     - 缺失输入与空对象退化处理；
     - NaN 与非数值计数的退化检测；
     - 零样本（n=0）安全处理（无除零异常）；
     - 分类碰撞（collision）与互斥优先级测试；
     - 计数单位与流水线维度隔离测试；
     - 外部 TMPDIR 保留（严禁 unlink/rmtree/remove 清理）。
   - 全部 8 项测试已在本地 Python 3 环境下通过。

---

## 六、Task 5: 交付物清单与校验和 (Deliverables & Checksums)

- **外部 JSON 交付物**：
  - 路径：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T013b_final_tri.json`
  - 大小：154,631 字节
  - SHA256：`94a59caeefbc35f107d11214d94020047143c14c0b3f7ecfd33065e653735f38`
- **代码与测试交付物**：
  - `tools/chain_census/t013_final_tri.py`
  - `test_t013_final_tri.py`
  - `ops/tri3/T013b_FINAL_TRI_CN.md`
