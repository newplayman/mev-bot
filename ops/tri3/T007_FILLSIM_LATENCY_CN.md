# T007 Fillsim 时延与可用性诊断报告

## 1. 任务背景与核心准则

本报告针对链上模拟（fillsim）在目标区块槽位 $q+1$ 与 $q+2$ 的时延表现与状态可用性进行离线诊断，为执行路径与方法选择提供事实依据。所有分析严格基于不可变只读日志与离线源文件计算，杜绝任何臆造或主观粉饰。

**分析执行准则**：
1. **结论由判据变量动态装配**：脚本与报告中严禁预设写死结论性语句。所有结论句必须由判据变量计算拼装，能随输入数据翻转。**明确记录：结论为负是可接受、甚至预期的结果，绝不粉饰**。
2. **严禁用形容词替代计算**：任何数值对比必须紧跟确切测量值与计算差值；若无法换算则显式注明「无法折算，原因是 X」。
3. **自检并排除判据退化**：样本量 $n < 5$ 或分母为 0 的子集显式标注 `DEGENERATE`，必须排除出总可用性判决，不得混入总裁决。
4. **诊断相关性边界与未认证声明**：时延与模拟可用性之间的诊断相关性不构成唯一因果效应，反事实模拟收益绝不构成期望值（EV）上限。本诊断全程基于只读模拟日志，**绝不自称实际成交已验证（No actual fills validated）**，所有事件解析均属于未上链合约字节码形式化认证的声明级解析（Unattested declaration diagnostics）。
5. **诊断阈值与冻结截断窗口的本质区别**：
   - **诊断观察阈值（100.0 ms）**：为内部离线排查时延所设定的观察阈值，**不能证明策略盈利收益或链上可用性（availability）**。
   - **系统冻结硬限制（3.0 s / 3000 ms）**：为实时生产策略中监听块头超过 3 秒强制丢弃的迟到截断窗口（hard lateness limit）。两者具有完全不同的定义与性质。

---

## 2. 输入源清单（SOURCE Manifest）

本分析所引用的全部离线证据源及其 SHA-256 校验和如下：

| 证据项 | 路径 | SHA-256 校验和 | 大小 / 行数 | 状态与说明 |
| :--- | :--- | :--- | :--- | :--- |
| **只读 Fillsim 日志** | `ops/t2/p4/T018-logs/final-shadow-results/fillsim.jsonl` | `07c92404a40d1b0deb5324890a4d44966f9048149e96409d11757f20514e4cd6` | 826,931 字节 / 219 行 | 只读基准输入（包含 218 行结果记录与 1 行运行结束元数据） |
| **冻结模拟器源文件** | `ops/t2/p4/T018-logs/shadow_candidate_fillsim.py` | `0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8` | 51,403 字节 / 935 行 | 冻结时间戳打点与模拟逻辑源文件 |
| **未来 T007 运行基准** | `FUTURE_T007_BASELINE` | `None` | 缺失 | `FUTURE_BASELINE_MISSING`：未来 T007 基准数据尚未生成，按规范报告缺失，不等待且不伪造 |

---

## 3. 计数器守恒与单位隔离（Counter Conservation & Denomination Distinction）

按第一性原理划分，候选人（candidate）、偏移量评估（offset evaluation）与只读 RPC 调用（readOnlyRPC）属于三个互不混合的计量单位（Denominations）：

1. **候选人生命周期守恒**：
   $$\text{candidate\_seen} = \text{plan\_built} + \text{plan\_rejected} + \text{preplan\_unknown}$$
2. **槽位偏移展开守恒**：
   $$\text{total\_offset\_rows} = (\text{plan\_built} + \text{plan\_rejected} + \text{preplan\_unknown}) \times 2$$
3. **交易与收益隔离原则**：
   - 全程为无私钥签名只读模拟，发出交易数严密恒为 0（$\text{sent\_transactions} = 0$），禁止将模拟记录双重计入已发送交易。
   - $q+1$ 与 $q+2$ 为同一候选人在不同未来区块高度下的互斥反事实推演，禁止将 $q1 + q2$ 利润进行线性叠加计算。
4. **区块高度与槽位解析严格性**：
   - `quote_block` 与 `target_block` 必须为严格非布尔非负整数（`strictnonboolint`），拒绝浮点数与非法字符串。
   - 非法偏移量（非 1 且非 2）严格保留为 `UNKNOWN`，不计入标准 $q+1$ 或 $q+2$。

### 守恒验证结果表

| 管线（Pipeline） | 观察候选人数 ($\text{seen}$) | 构建计划数 ($\text{built}$) | 计划拒绝数 ($\text{rejected}$) | 预构建未知数 ($\text{preplan}$) | 候选人守恒验证 | 实际偏移记录数 | 理论偏移记录数 | 偏移量守恒验证 | 非法偏移数 | 发送交易数 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **block-final** | 20 | 19 | 0 | 1 | $20 = 19 + 0 + 1$ (成立) | 40 (q1: 20, q2: 20) | $19 \times 2 + 1 \times 2 = 40$ | 差值 = 0 (成立) | 0 | 0 |
| **legacy** | 89 | 89 | 0 | 0 | $89 = 89 + 0 + 0$ (成立) | 178 (q1: 89, q2: 89) | $89 \times 2 = 178$ | 差值 = 0 (成立) | 0 | 0 |

---

## 4. 状态分类分布（Status Aggregation per Offset）

按第一项要求，原始上报标签仅作为诊断参考（`raw_reported_outcome`）。严格规范分类（`canonical_category`）要求：
- `E`（执行）：必须具备原始 raw known executor 日志（地址为 `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`）、typed 3 个 topics、topic0 匹配、topic1/topic2 具备 24 个十六进制字符全 0 补齐、数据恰好 4 words（256 字符）、方向严格为 1 或 2，且 `eth_call.ok` 与 `debug_trace_call.ok` 严格为 True。缺证一律归入 `UNKNOWN`。
- `S`（跳过）：必须具备 raw known executor 日志、typed 1 个 topic（匹配跳过事件）、数据恰好 2 words（128 字符），且 `eth_call.ok` 与 `debug_trace_call.ok` 严格为 True。缺证一律归入 `UNKNOWN`。
- `revert`: 链上状态回滚 (`CHAIN_REVERT`)
- `missingtargetstate`: 目标块状态缺失 (`UNREACHED_TARGET_AT_STOP`, `UNKNOWN_BLOCK_LOOKUP`)
- `latebeforeethcall`: 在 `eth_call` 前超时 (`LATE_STATE` at `before_candidate_eth_call`)
- `latebeforetrace`: 在 `debug_traceCall` 前超时 (`LATE_STATE` at `before_debug_trace_call`)
- `errors`: 传输或 RPC 错误 (`TRACE_RPC_ERROR`, `OWNER_LOOKUP_ERROR` 等)
- `UNKNOWN`: 未分类、缺证或终端未知态 (`UNKNOWN_PREPLAN_TERMINAL`)

### 分类统计表

| 管线与槽位 | 总行数 $n$ | 规范核验 E | 规范核验 S | 回滚 revert | 目标块缺失 | eth_call前超时 | trace前超时 | 错误 errors | 未知 UNKNOWN | 原始报告分布 (raw_reported) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **block-final (q+1)** | 20 | 7 | 12 | 0 | 0 | 0 | 0 | 0 | 1 | ArbExecuted: 7, ArbSkipped: 12, UNKNOWN_PREPLAN_TERMINAL: 1 |
| **block-final (q+2)** | 20 | 7 | 12 | 0 | 0 | 0 | 0 | 0 | 1 | ArbExecuted: 7, ArbSkipped: 12, UNKNOWN_PREPLAN_TERMINAL: 1 |
| **legacy (q+1)** | 89 | 1 | 88 | 0 | 0 | 0 | 0 | 0 | 0 | ArbExecuted: 1, ArbSkipped: 88 |
| **legacy (q+2)** | 89 | 1 | 88 | 0 | 0 | 0 | 0 | 0 | 0 | ArbExecuted: 1, ArbSkipped: 88 |

---

## 5. 耗时与时延分布分析（Latency & RTT Diagnostics）

所有时延指标均基于严格非布尔有限浮点数（`strictnonboolfinite`）计算，单调纳秒必须为纯非负整数（严格拒绝浮点数如 `1.9` 及非数字字符串）。缺失时间戳保留为空，绝不补零。
时间语义阶段区分：
1. `head_to_simulation_issue_ms` (ms): 从监听到新块头（`newHeads`）至模拟请求发出的调度等待耗时。
2. `eth_call_rtt_ms` (ms): 执行 `eth_call` 检查所有者与调用的网络与处理往返耗时。
3. `debug_trace_call_rtt_ms` (ms): 执行 `debug_traceCall` 的往返耗时。
4. `simulation_elapsed_ms` (ms): 整个 RPC 模拟执行阶段从发出到完成的单调时钟耗时。
5. `head_to_simulation_complete_ms` (ms): 从监听到新块头至全部模拟完成的总耗时。

### 详细分位数与统计量分布表

| 管线与槽位 | 耗时指标阶段 | 有效样本数 $n$ | 均值 (mean) | 中位数 (p50) | 95分位 (p95) | 最大值 (max) | 退化状态标识 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **block-final (q+1)** | head_to_simulation_issue_ms | 19 | 14.4584 ms | 14.0692 ms | 26.9199 ms | 44.7557 ms | 正常 ($n \ge 5$) |
| | eth_call_rtt_ms | 19 | 3.4789 ms | 1.5964 ms | 8.7385 ms | 27.0580 ms | 正常 ($n \ge 5$) |
| | debug_trace_call_rtt_ms | 19 | 2.5219 ms | 1.9489 ms | 4.3698 ms | 6.1863 ms | 正常 ($n \ge 5$) |
| | simulation_elapsed_ms | 19 | 6.1419 ms | 3.9627 ms | 14.6786 ms | 29.3374 ms | 正常 ($n \ge 5$) |
| | **head_to_simulation_complete_ms** | 19 | 20.6002 ms | 16.9784 ms | **41.5985 ms** | 74.0931 ms | 正常 ($n \ge 5$) |
| **block-final (q+2)** | head_to_simulation_issue_ms | 19 | 15.2160 ms | 15.5779 ms | 25.3073 ms | 27.7691 ms | 正常 ($n \ge 5$) |
| | eth_call_rtt_ms | 19 | 2.1294 ms | 1.8800 ms | 3.7619 ms | 4.9044 ms | 正常 ($n \ge 5$) |
| | debug_trace_call_rtt_ms | 19 | 2.8392 ms | 2.3097 ms | 5.4141 ms | 6.3758 ms | 正常 ($n \ge 5$) |
| | simulation_elapsed_ms | 19 | 5.1167 ms | 5.2136 ms | 7.6647 ms | 10.1778 ms | 正常 ($n \ge 5$) |
| | **head_to_simulation_complete_ms** | 19 | 20.3327 ms | 20.1398 ms | **31.6327 ms** | 32.4193 ms | 正常 ($n \ge 5$) |
| **legacy (q+1)** | head_to_simulation_issue_ms | 89 | 11.3561 ms | 11.1744 ms | 20.3957 ms | 23.0516 ms | 正常 ($n \ge 5$) |
| | eth_call_rtt_ms | 89 | 1.2199 ms | 1.1209 ms | 1.6883 ms | 3.9285 ms | 正常 ($n \ge 5$) |
| | debug_trace_call_rtt_ms | 89 | 1.3563 ms | 1.1709 ms | 1.7458 ms | 5.8564 ms | 正常 ($n \ge 5$) |
| | simulation_elapsed_ms | 89 | 2.7177 ms | 2.5257 ms | 3.6522 ms | 9.9478 ms | 正常 ($n \ge 5$) |
| | **head_to_simulation_complete_ms** | 89 | 14.0738 ms | 13.9425 ms | **23.3733 ms** | 25.3124 ms | 正常 ($n \ge 5$) |
| **legacy (q+2)** | head_to_simulation_issue_ms | 89 | 11.9804 ms | 11.1605 ms | 21.4314 ms | 26.6813 ms | 正常 ($n \ge 5$) |
| | eth_call_rtt_ms | 89 | 1.2897 ms | 1.1567 ms | 1.9072 ms | 3.8478 ms | 正常 ($n \ge 5$) |
| | debug_trace_call_rtt_ms | 89 | 1.4386 ms | 1.1738 ms | 2.4527 ms | 7.4788 ms | 正常 ($n \ge 5$) |
| | simulation_elapsed_ms | 89 | 2.8638 ms | 2.4505 ms | 4.5508 ms | 10.5605 ms | 正常 ($n \ge 5$) |
| | **head_to_simulation_complete_ms** | 89 | 14.8441 ms | 14.3981 ms | **24.9998 ms** | 29.9393 ms | 正常 ($n \ge 5$) |

### 数值差值对比计算

1. **block-final 槽位对比 ($q+1$ vs $q+2$)**：
   - 完成时延 P95：$q+1$ 为 41.5985 ms，$q+2$ 为 31.6327 ms，计算差值：$41.5985 - 31.6327 = +9.9658\text{ ms}$（$q+1$ 耗时高于 $q+2$ 9.9658 ms）。
   - 完成时延最大值：$q+1$ 为 74.0931 ms，$q+2$ 为 32.4193 ms，计算差值：$74.0931 - 32.4193 = +41.6738\text{ ms}$。
2. **legacy 槽位对比 ($q+1$ vs $q+2$)**：
   - 完成时延 P95：$q+1$ 为 23.3733 ms，$q+2$ 为 24.9998 ms，计算差值：$23.3733 - 24.9998 = -1.6265\text{ ms}$（$q+1$ 耗时低于 $q+2$ 1.6265 ms）。
   - 完成时延最大值：$q+1$ 为 25.3124 ms，$q+2$ 为 29.9393 ms，计算差值：$25.3124 - 29.9393 = -4.6269\text{ ms}$。
3. **管线对比 (block-final vs legacy)**：
   - $q+1$ 完成时延 P95 差值：$41.5985 - 23.3733 = +18.2252\text{ ms}$（block-final 耗时高于 legacy 18.2252 ms）。
   - $q+2$ 完成时延 P95 差值：$31.6327 - 24.9998 = +6.6329\text{ ms}$（block-final 耗时高于 legacy 6.6329 ms）。
4. **单档执行态退化检查**：
   - 在 legacy 管线下，执行成功记录数 $E=1$。若单独对 legacy 执行态建立时延统计，样本量 $n=1 < 5$，根据规则 3 判定为 `DEGENERATE`，退化原因标记为 `SAMPLE_SIZE_BELOW_MINIMUM_5`，必须排除出总可用性判决。

---

## 6. Typed 6-word Executed ABI 解码规范与声明

在 218 行结果中，共观测并解码到 16 次 `ArbExecuted` 事件（block-final 包含 14 次，legacy 包含 2 次）。
事件签名哈希：
`topic0 = 0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1`

**结构规范**：
- `topics[1]`: `token_quote` 地址（20 字节，左侧前 24 个十六进制字符全 0 补齐至 32 字节）
- `topics[2]`: `token_base` 地址（20 字节，左侧前 24 个十六进制字符全 0 补齐至 32 字节）
- `data`: 包含 4 个 32 字节整数（共 256 字符十六进制）：
  - Word 0: `direction`（严格非零，取值 1 或 2）
  - Word 1: `amount_in`
  - Word 2: `min_profit`
  - Word 3: `realized_profit_quote_raw`

> [!WARNING]
> **安全性声明与合约认证边界**：
> 当前 Typed 6-word Executed ABI 解码仅基于调用方 ABI 声明结构进行解析校验，**并不代表合约字节码已在链上完成形式化合约认证（not contract attestation）**。解析器仅确认字段结构符合 6 词规范（2 个 indexed topics 与 4 个数据 words），不构成对合约行为不变性的链上证明。**绝无实际成交验证（No actual fills validated）**。

---

## 7. 执行方法决策诊断裁决（Execution Method Decision Verdicts）

根据动态拼装判据变量（设定诊断观察阈值：`latency_threshold_ms = 100.0 ms`，异常与缺态容忍度：`UNKNOWN = 0, errors = 0, missing = 0, late = 0`，时序覆盖约束：`timing_n == total_n`）：

### 动态裁决结果表

| 管线与槽位 | 总样本量 $n$ | 时延样本量 $n_{\text{time}}$ | 缺陷异常项 | P95 完成耗时 | 诊断阈值 | 裕度差值 | 判决状态 | 动态裁决结论说明 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **block-final (q+1)** | 20 | 19 | 时序缺失=1, UNKNOWN=1 | 41.5985 ms | 100.0 ms | 58.4015 ms | `NEGATIVE_DEFICIENT` (FAIL) | 管线 block-final 槽位 q+1 样本量 n=20，诊断发现缺陷：有效完成时序样本数=19小于总行数分母=20（缺失时序差值=+1），时序覆盖不全不得PASS; 存在未通过规范验证或未知态记录数=1（相比基准0容忍差值=+1）。依据第一性原理拼装判据，判定结论为负（负结论为可接受预期结果，不予粉饰）。 |
| **block-final (q+2)** | 20 | 19 | 时序缺失=1, UNKNOWN=1 | 31.6327 ms | 100.0 ms | 68.3673 ms | `NEGATIVE_DEFICIENT` (FAIL) | 管线 block-final 槽位 q+2 样本量 n=20，诊断发现缺陷：有效完成时序样本数=19小于总行数分母=20（缺失时序差值=+1），时序覆盖不全不得PASS; 存在未通过规范验证或未知态记录数=1（相比基准0容忍差值=+1）。依据第一性原理拼装判据，判定结论为负（负结论为可接受预期结果，不予粉饰）。 |
| **legacy (q+1)** | 89 | 89 | 0 | 23.3733 ms | 100.0 ms | 76.6267 ms | `DIAGNOSTIC_PASS` (PASS) | 管线 legacy 槽位 q+1 样本量 n=89，时序覆盖全量=89，执行成功 E=1，条件跳过 S=88，缺陷异常=0；P95完成耗时=23.3733ms，诊断阈值=100.0ms（耗时低于阈值，差值=76.6267ms）。诊断判决通过。 |
| **legacy (q+2)** | 89 | 89 | 0 | 24.9998 ms | 100.0 ms | 75.0002 ms | `DIAGNOSTIC_PASS` (PASS) | 管线 legacy 槽位 q+2 样本量 n=89，时序覆盖全量=89，执行成功 E=1，条件跳过 S=88，缺陷异常=0；P95完成耗时=24.9998ms，诊断阈值=100.0ms（耗时低于阈值，差值=75.0002ms）。诊断判决通过。 |

### 决策建议与诊断约束
1. **执行方法选择**：
   - `block-final` 存在前置未建计划直接终止的未知记录（`candidate_seq=17` 仅有 `candidate_seen`，未进入 `plan_built` 产生 2 条 `UNKNOWN_PREPLAN_TERMINAL`），导致时序覆盖不全（$19 < 20$）且存在未知记录，可用性判定为负（FAIL）。在正式采纳 `block-final` 作为生产执行方法前，必须修复该预构建生命周期丢失问题。
   - `legacy` 时延稳定性通过离线诊断验收（P95 为 23.3733 ms 与 24.9998 ms，差值分别为 76.6267 ms 与 75.0002 ms），但其执行转化率极低（$E=1, S=88$，转化率 $1 / 89 \approx 1.12\%$）。
2. **反事实数据局限**：
   - 观测数据全为只读节点 RPC 模拟，无法折算真实链上抢跑（FCFS/PGA）竞争胜率。
   - 任何由 $q+1$ 与 $q+2$ 模拟计算出的利润仅为单槽推演，严禁累加。
   - 诊断 100ms 观察阈值不能代表策略实际收益能力或链上可用性。
