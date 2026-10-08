# T007k 部分窗口费用与毛利离线连接复核分析报告 (v2 严格版)

## 1. 任务背景、第一性原理与核心准则

本报告针对新基线真实 partial 快照候选数据集（`baseline_partial_0243`）进行确定性离线严格连接、独立 gas 复核、raw 事件与 plan 严格对齐、逐 offset 费用/毛利核算与停止事实审计。
在执行与撰写过程中，严格遵守以下第一性原理准则：
1. **禁止预先写死结论性语句**：所有裁决与结论必须由判据变量实时组装，随客观数据计算翻转；明确负面或条件性结论（如净额 UNKNOWN、未完结 formal_complete=False、分档退化 DEGENERATE）是完全预期且可接受的结果，绝不粉饰；
2. **禁止形容词替代计算**：所有评估必须紧跟精确量化数值与差值，做不出换算时明确说明「无法折算，原因是 X」；
3. **判据退化自动识别与报告**：分母为零或分档样本过小（$n < 5$）显式标记 `DEGENERATE` 并排除出总判，不得混入总裁决；
4. **逐 Offset 独立核算与去重 (严禁跨 Offset 混合加总或推论竞争)**：
   - Offset+1 与 Offset+2 代表同一候选在不同目标块深度上的互斥延迟模拟，现实中单笔机会在链上只能执行一次，绝对禁止将 q1 与 q2 加总；
   - 目标块与代币对竞争分析必须在各 Offset 内部独立进行（按独立 targetblock + 无序 tokenpair 聚合去重）；跨 offset 混合得到的重叠纯属互斥状态投影，不能当作竞争，不具备首发/后发链上因果关系，亦不累计 PNL；
5. **真实停止事实与存活窗口严格界定**：
   - P4 采集进程已于时间戳 $1791427354.8268785$ 停止（进程状态 `STOPPED`），外部完成时间戳为 $1791427355.1343322$；
   - 因缺少 inner final 与 fillsim footer，快照正式完结标识 `formal_complete = False`；
   - 有效存活窗口以实测 progress engine_valid 下界 $1434.6721148439974$ 秒与 outer stop 上界 $1462.2655972$ 秒界定（两者差值 $27.5935$ 秒）；
   - **【严禁事项】快照捕获完成时刻距离 ready 之差为 $1492.282$ 秒，该时刻仅为快照文件落盘时间，严禁将其作为存活窗口！P4 既已停止，严禁说快照“未结束”；正式小时收益因时长为区间且 L1 费用未知，严格标记为 `UNKNOWN`**；
6. **ArbExecuted Raw 事件与 Plan 严格校验，缺失保留 UNKNOWN 非 0**：
   - 严格解码 raw log topics（长度 3，topic0 匹配事件签名，topic1/2 检查 24 字节 0-padding 并提取 quote/base token 地址）；
   - 严格解码 raw data 4 个 32 字节 word（word0 uint8 direction 及 31 字节 0-padding，word1 amountIn，word2 minProfit，word3 realizedProfit）；
   - 校验 known executor（raw.address 必须匹配 executor 且为有效 EVM 地址）与 RPC true；
   - 严格与 plan 中的 tokenQuote、tokenBase、direction、amountIn、minProfit 对齐；
   - 缺少 quote_token_decimals 或缺少 quote_token_usd 价格或缺少 profit，严格保留 `UNKNOWN`，绝不默认填 18、1.0 或 0；
7. **保守 Gas 语义**：
   - 模拟测量中的 GasUsed 仅为不同执行路径（执行完成 vs 守卫跳过返回）的代码分支消耗差异，非实际链上支付成本（actual paid gas）；
   - 绝对禁止将执行与跳过的 Gas 差值反事实推论（counterfactual）为“节省 Gas”或“防止亏损”。

---

## 2. 输入不可变文件清单与 SHA-256 校验和

| 文件标识 | 路径 | SHA-256 校验和 | 字节数 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **shadow_candidates** | `.../results/block-final/diag/shadow_candidates.jsonl` | `896deae40c2ce9504d4ab422ca9eec70cb04b20b1d62631bbad00588ca16eb68` | 952,121 | 只读锁定 |
| **fillsim** | `.../results/fillsim.jsonl` | `6f58056ee41a2bf5934b68088d3e62af7eaa0f324459bb5198f39d5e0b347a81` | 398,799 | 只读锁定 |
| **tracegas** | `.../results/tracegas.jsonl` | `71087924fb2cf441879c42d218297f51b6df634c085520b2cfab0a212999aff7` | 85,525 | 只读锁定 |
| **snapshot_manifest** | `.../baseline_partial_0243/snapshot_manifest.json` | `8b44d2064ab958f29922232c22fca1febc94abc3260e4c8f950b3ddebc6bbd28` | 1,378 | 只读锁定 |
| **experiment_config** | `.../baseline_partial_0243/experiment_config.json` | `234da914eb038d0e206f507703addc8c72d07d6230514814c1182c8e97bc7d47` | 1,225 | 只读锁定 |
| **plan_config** | `.../T007b_shadowinputs/plan_config.json` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | 797 | 只读锁定 |

---

## 3. 严格连接、Raw 事件与独立复核结果

本次分析连接器对 156 条候选记录（52 条 `candidate_seen`，52 条 `plan_built`，52 条 `gate_result`）、104 条 `fillsim` 模拟记录、104 条 `tracegas` 记录进行了四元组严格绑定：
- **连接键**：`calldata_sha256 + block_hash + from + to + offset`；
- **规范性校验**：`require_canonical` 字段 104 条均为强类型布尔值 `True`（非布尔或非 `True` 记录为 0）；
- **原始十六进制 Gas 独立复核**：对 `root_gas_used_raw` 进行独立十六进制解析解码为整数，与 sidecar 中的 `root_gas_used_int` 对比，不一致数为 0（104 / 104 匹配）；
- **请求 Gas Limit 校验**：104 条请求 Gas 均为正整数且 $\le 2,000,000$（实际均为 910,000）；
- **ArbExecuted 严格 Raw 校验 (71 条)**：
  - known executor: `raw.address == executor == to` 全部 71 条一致；
  - topics: 均为 3 个 topic，topic0 为事件签名，topic1/2 前 24 字符均为 0-padding，提取出的 quote/base 地址与 plan 记录 100% 对齐；
  - data: 均为 256 hex 字符（4 个 word），word0 direction 前 62 字符全 0 padding 且与 plan.direction 对齐，word1 amountIn 与 plan.amountIn 对齐，word2 minProfit 与 plan.minProfit 对齐，word3 realizedProfit 与 event 标头 100% 对齐；
  - RPC 状态: `eth_call.ok is True` 且 `trace_error is None` 全部满足；
- **歧义碰撞检查**：双向哈希歧义冲突为 0，有效连接率达到 100.0%（104 / 104）。

---

## 4. 逐 Offset 模拟毛利与条件 Gas 成本核算

> **特别注意**：Offset+1 与 Offset+2 代表不同延迟深度的互斥场景，必须独立列出，绝对禁止相加。

### 4.1 Offset+1 档位核算结果
- **样本总量**：$n = 52$ 笔
- **严格匹配成功**：52 笔（100.0%）
- **执行结果构成**：
  - 成功执行 (`ArbExecuted`)：40 笔（76.92%）
  - 跳过拦截 (`ArbSkipped`)：12 笔（23.08%）
  - 异常失败：0 笔
- **模拟毛利总额 (USD)**：$598.3199$ USD
  - 平均单笔毛利：$14.9580$ USD
  - 极值区间：最小 $0.1436$ USD，最大 $335.8397$ USD
- **模拟 Gas 消耗测量**：
  - 成功执行均值：$417,219.80$ Gas（区间：$[286,232, 540,405]$）
  - 跳过拦截均值：$47,679.58$ Gas（区间：$[44,753, 54,366]$）
  - 执行与跳过 Gas 均值差值：$369,540.22$ Gas
  - *【语义说明】该差值仅反映完整执行路径与提前返回路径的模拟消耗差异，非真实链上已付 Gas，不构成反事实“节省”；*
- **条件 Gas 成本 ($10^7$ wei = 0.01 gwei)**：
  - 40 笔成功执行 Gas 成本总和：$0.4303$ USD（平均每笔 $0.010757$ USD）
  - 条件净额参考 (排除 L1 费用)：$598.3199 - 0.4303 = 597.8896$ USD
- **正式净额**：`UNKNOWN`（原因：L1 calldata fee 未在快照中采集）
- **Top 收益集中度**：
  - Top 1：$335.8397$ USD，占总毛利 $56.13\%$
  - Top 3：$525.8219$ USD，占总毛利 $87.88\%$
  - Top 5：$541.8964$ USD，占总毛利 $90.57\%$
- **组内目标块与代币对竞争**：
  - 独立 (targetblock, tokenpair) 组合数：$52$ 组；
  - 组内冲突竞争组数：$0$ 组（单 Offset 内部 100% 独立，无竞争冲突）。

### 4.2 Offset+2 档位核算结果
- **样本总量**：$n = 52$ 笔
- **严格匹配成功**：52 笔（100.0%）
- **执行结果构成**：
  - 成功执行 (`ArbExecuted`)：31 笔（59.62%）
  - 跳过拦截 (`ArbSkipped`)：21 笔（40.38%）
  - 异常失败：0 笔
- **模拟毛利总额 (USD)**：$73.1540$ USD
  - 平均单笔毛利：$2.3598$ USD
  - 极值区间：最小 $0.1436$ USD，最大 $10.2381$ USD
- **模拟 Gas 消耗测量**：
  - 成功执行均值：$419,745.74$ Gas（区间：$[286,290, 540,405]$）
  - 跳过拦截均值：$48,028.38$ Gas（区间：$[44,753, 54,366]$）
  - 执行与跳过 Gas 均值差值：$371,717.36$ Gas
- **条件 Gas 成本 ($10^7$ wei = 0.01 gwei)**：
  - 31 笔成功执行 Gas 成本总和：$0.3355$ USD（平均每笔 $0.010823$ USD）
  - 条件净额参考 (排除 L1 费用)：$73.1540 - 0.3355 = 72.8185$ USD
- **正式净额**：`UNKNOWN`（原因：L1 calldata fee 未在快照中采集）
- **Top 收益集中度**：
  - Top 1：$10.2381$ USD，占总毛利 $14.00\%$
  - Top 3：$26.3126$ USD，占总毛利 $35.97\%$
  - Top 5：$39.1400$ USD，占总毛利 $53.50\%$
- **组内目标块与代币对竞争**：
  - 独立 (targetblock, tokenpair) 组合数：$52$ 组；
  - 组内冲突竞争组数：$0$ 组（单 Offset 内部 100% 独立，无竞争冲突）。

### 4.3 延迟跨块衰减量化对比
- **毛利总额衰减**：从 Offset+1 的 $598.3199$ USD 降至 Offset+2 的 $73.1540$ USD，绝对差值 $-525.1659$ USD，衰减幅度达 $87.77\%$；
- **拦截跳过率上升**：跳过笔数从 Offset+1 的 12 笔（23.08%）上升至 Offset+2 的 21 笔（40.38%），差值增加 $+17.30\%$；
- **极值压缩**：单笔最大毛利从 $335.8397$ USD 降至 $10.2381$ USD，差值减少 $-325.6016$ USD（缩减 $96.95\%$）。

---

## 5. 规模档细分与退化分析 (DEGENERATE 自动排除)

| 规模档位 | Offset+1 样本 (成/跳) | Offset+1 毛利 (USD) | Offset+2 样本 (成/跳) | Offset+2 毛利 (USD) | 退化标记 | 退化原因与排除判定 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **25_usd** | $n=23$ (14 / 9) | $4.4394$ | $n=23$ (11 / 12) | $3.3220$ | `NORMAL` | $n=23 \ge 5$，有效参与分档评估 |
| **100_usd** | $n=15$ (14 / 1) | $21.0250$ | $n=15$ (12 / 3) | $19.4001$ | `NORMAL` | $n=15 \ge 5$，有效参与分档评估 |
| **300_usd** | $n=11$ (10 / 1) | $57.2526$ | $n=11$ (8 / 3) | $50.4319$ | `NORMAL` | $n=11 \ge 5$，有效参与分档评估 |
| **10000_usd** | $n=3$ (2 / 1) | $515.6028$ | $n=3$ (0 / 3) | $0.0000$ | `DEGENERATE` | **分档样本量过小 ($n=3 < 5$)，自动排除出总判** |

> **退化说明**：在 Offset+1 中，10000 USD 档的 2 笔成功交易贡献了 $515.6028$ USD 毛利（占总毛利 $86.17\%$）。但由于该档位总样本量仅为 $n=3 < 5$，统计支撑薄弱，按规则显式标记为 `DEGENERATE` 并排除出总判。

---

## 6. 目标块与代币对竞争冲突审计：跨 Offset 互斥 vs 组内独立

- **跨 Offset 互斥说明**：
  此前按跨 offset 混合得到 28 个重叠组，但 Offset+1 (q1) 与 Offset+2 (q2) 是互斥模拟，在单次链上执行中不可能同时发生；将 q1 与 q2 混在一起编造“首发 75% vs 后发 89.29%”因果纯属错误口径。
- **逐 Offset 独立审计结果**：
  - **Offset+1 内部**：独立 (targetblock, tokenpair) 组合数为 52 组，组内冲突竞争组数为 **0** 组；
  - **Offset+2 内部**：独立 (targetblock, tokenpair) 组合数为 52 组，组内冲突竞争组数为 **0** 组；
  - **结论**：在真实 partial 快照的各个独立 offset 内部，不存在并发争抢冲突；同组同 token 共享状态仅供观察诊断，严禁跨 offset 累计 PNL。

---

## 7. 真实停止事实与存活窗口严格诊断

基于 `OUT/NEW_PRIMARY_STOP_FACTS.json` 真实停止事实：
- **停止事实核心指标**：
  - P4 采集进程停止时间戳：$1791427354.8268785$（进程状态：`STOPPED`）
  - 外部 outerfinish 时间戳：$1791427355.1343322$
  - 引擎基准 ready 时间戳：$1791425892.868735$
  - 缺少 inner final 与 fillsim footer：`formal_complete = False`
- **存活时间区间界定**：
  - 实测 progress engine_valid 下界：$1434.6721148439974$ 秒（约 $23.91$ 分钟）
  - outer stop 上界：$1462.2655972$ 秒（约 $24.37$ 分钟）
  - 上下界时间差值：$27.5935$ 秒
  - 快照落盘时刻与 ready 之差：$1492.2822855$ 秒（**显式拒绝并排除将其作为存活窗口**）
- **小时收益裁决与条件参考**：
  - **正式小时收益**：严格标记为 `UNKNOWN`（存活时长为不确定区间且 L1 费用未知）；
  - **条件性毛利外推参考区间**：
    - Offset+1：按上界 $1462.266$s 外推为 $1473.0235$ USD/h，按下界 $1434.672$s 外推为 $1501.3546$ USD/h；
    - Offset+2：按上界外推为 $180.1003$ USD/h，按下界外推为 $183.5642$ USD/h。

---

## 8. 综合判定与动态组装裁决

依据客观判定变量拼装的最终裁决陈述如下：

> **两档位均有效且独立核算 (禁止加总)**：
> Offset+1 毛利和为 $598.3199$ USD（$n=40$），Offset+2 毛利和为 $73.1540$ USD（$n=31$），延迟递增 1 块导致毛利差值达到 $-525.1659$ USD（衰减率 $87.77\%$）；
> 跳过率：Offset+1 为 $23.08\%$（12/52），Offset+2 升至 $40.38\%$（21/52），差值 $+17.30\%$；
> Gas 测量：成功执行均值与跳过均值差值 Offset+1 为 $369,540.22$ Gas，Offset+2 为 $371,717.36$ Gas（该数值仅为模拟分支测量值，非实际链上支付成本，禁止反事实推论为节省）；
> 目标块与代币对竞争：逐 Offset 独立去重，Offset+1 冲突组为 0，Offset+2 冲突组为 0，跨 Offset 互斥不作竞争因果；
> 存活时间与完结状态：P4 已停止（STOPPED），缺少 footer 导致 formal_complete 为 False，有效时长界定为 $[1434.672\text{s}, 1462.266\text{s}]$；
> 正式净额与小时收益裁决：均保持 UNKNOWN（原因：L1 calldata fee 未知且存活时长非确定单点）；
> 结论声明：结论包含负向与条件性诊断是预期且可接受结果，实事求是绝不粉饰。
