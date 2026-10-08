# T070 观测健康度驻留时间诊断报告（T070 Health Dwell-Time Diagnostic）

## 1. 任务背景与执行准则

本诊断针对 180 秒观测窗口采集的真实遥测数据（`T069_actual/health_samples.jsonl`，关联观测器状态 `T069_observer_state.json`）执行离线健康度驻留时间（Dwell-Time）与守门语义诊断。
本项工作为独立诊断工具，绝对不修改任何生产代码、网关路由或观测器运行源。

### 核心审计准则：
1. **禁止预先写死结论性语句**：所有结论性表述必须由变量与判据直接拼装，能够随输入数据动态翻转。若结论为负或指标不达标，属于预期且完全可接受之客观事实，严禁粉饰；
2. **禁止用形容词替代计算**：严禁出现脱离数值的定性断言；所有比较均紧跟精确数值与差值（如无法换算，则显式注明“无法折算，原因是 X”）；
3. **判据退化自动发现与隔离**：当样本数不足（$n < 5$）或分母接近零时，显式标识为 `DEGENERATE`，并彻底排除出总判决，不得混入最终裁决。

---

## 2. 观测数据源与采样特征概览

- **观测数据源路径**：`T069_actual/health_samples.jsonl`
- **采样总记录行数**：718 行（有效采样点 709 点，异常/冷启动点 9 点）
- **首个采样时刻（Unix Epoch）**：`1791421512.2347643`
- **末个采样时刻（Unix Epoch）**：`1791421692.070782`
- **总时间物理跨度**：$1791421692.070782 - 1791421512.2347643 = 179.8360\text{s}$
- **快照刷新统计**：
  - 唯一观测器快照时间戳数：691 个
  - 相邻重复采样快照数：26 点（采样周期 $\approx 0.25\text{s}$，部分周期与观测器刷新重叠）
- **退化判定（Degeneration State）**：
  - `is_degenerate`: `false`
  - `reasons`: `[]`（样本总量 $718 \ge 5$，有效时长 $177.398\text{s} > 0.001\text{s}$，分母充足）

---

## 3. 强类型解析与异常隔离分类

根据第一性原理，观测解析器执行强类型断言，严禁将未经验证的布尔伪装（如字符串 `"false"`、数字 `1`/`0`）混入有效状态：
- **读取错误（Read Error）**：第 0 行因文件尚未生成抛出 `FileNotFoundError`（1 点），隔离保留为 `UNKNOWN`；
- **初始化退化（Degenerate Initialization）**：观测器启动前 8 个采样周期（第 1 至 8 行）因样本不足（$n < 2$）输出 `status=DEGENERATE`，隔离保留为 `UNKNOWN`；
- **数据源/头部缺失（Missing Head / Failed Source）**：前 9 行因处于未就绪状态缺失 `head_gap_blocks`，归入 `UNKNOWN`；
- **节点日志异常（Node Log Failure）**：第 9 至 100 行期间，因镜像日志为空或未就绪（`configured_log_absent_fail_closed` 76 点，`configured_log_empty_fail_closed` 16 点），触发守门拦截，归入 `UNHEALTHY`（92 点）；
- **快照陈旧性（Stale Snapshot Guard）**：所有采样点快照在采样时刻年龄均满足 $\le 1.0\text{s}$。在区间积分时，有 0.1811s 因跨度末端快照达到 1.0s 超期上限，被精确截断并归入 `UNKNOWN`。

---

## 4. 独立观测健康度分类（Observational Health Categorization）

在严格保留全部基线防护网的前提下，将状态正交划分为独立观测标志：
1. **完全对齐（ALIGNED）**：$head\_gap\_blocks \le 0$ 且所有防护网完全健康；
2. **瞬时抖动（TRANSIENT）**：$head\_gap\_blocks > 0$ 且未到达最老块等待时间 $oldest\_unreached\_wait\_s \le 1.0\text{s}$，且所有防护网完全健康；
3. **非健康（UNHEALTHY）**：任何防护网破损（节点日志不健康、持续落后 $> 1.0\text{s}$、P4 暂停、主动 fail_closed）；
4. **未知（UNKNOWN）**：读取异常、冷启动退化、快照过期截断、采样间隙中断。

### 计数维度统计（Counts）
- **总采样样本数（$N_{\text{total}}$）**：718 点
- **有效分类分母（$N_{\text{valid}} = N_{\text{aligned}} + N_{\text{transient}} + N_{\text{unhealthy}}$）**：709 点
- **完全对齐（ALIGNED）样本数**：609 点（占比 = $609 / 709 = 85.90\%$）
- **瞬时抖动（TRANSIENT）样本数**：8 点（占比 = $8 / 709 = 1.13\%$）
- **非健康（UNHEALTHY）样本数**：92 点（占比 = $92 / 709 = 12.98\%$）
- **异常隔离（UNKNOWN）样本数**：9 点（占总样本数比例 = $9 / 718 = 1.25\%$）

---

## 5. 左区间时间加权停留积分与时间守恒律

### 时间加权积分规则（Time-Weighted Dwell Rules）：
- 区间步长 $\Delta t_i = t_{i+1} - t_i \le 1.0\text{s}$ 时定义为有效时间；若 $\Delta t_i > 1.0\text{s}$ 则整段计入采样间隙（GAP_UNKNOWN）；
- 区间有效状态维持时长受快照新鲜度约束：截止时刻为 $T_{\text{cutoff}} = T_{\text{wall}, i} + 1.0\text{s}$。若 $t_{i+1} > T_{\text{cutoff}}$，有效时长积分至 $T_{\text{cutoff}}$，超出部分截断计入陈旧超期（STALE_EXPIRED_UNKNOWN）；
- 终端尾巴（End-tail）排除：最后一个样本 $S_{N-1}$ 之后无右端点，持续时长为 0，不进行外推。

### 时间加权停留结果（Durations in Seconds）：
- **物理总跨度（$T_{\text{span}} = t_{717} - t_0$）**：$179.8360\text{s}$
- **有效时长分母（$T_{\text{valid}} = T_{\text{aligned}} + T_{\text{transient}} + T_{\text{unhealthy}}$）**：$177.3980\text{s}$
- **完全对齐（ALIGNED）驻留时长**：$152.4972\text{s}$（有效时间占比 = $152.4972 / 177.3980 = 85.96\%$）
- **瞬时抖动（TRANSIENT）驻留时长**：$2.0069\text{s}$（有效时间占比 = $2.0069 / 177.3980 = 1.13\%$）
- **非健康（UNHEALTHY）驻留时长**：$22.8939\text{s}$（有效时间占比 = $22.8939 / 177.3980 = 12.91\%$）
- **未知/截断时长（UNKNOWN）**：
  - 采样间隙中断时长（GAP）：$0.0000\text{s}$（采样未发生超过 1s 的中断）
  - 快照超期截断时长（STALE_EXPIRED）：$0.1811\text{s}$
  - 冷启动/读取错误左区间时长：$2.2569\text{s}$
  - UNKNOWN 合计：$2.4380\text{s}$

### 时间守恒律检验（Duration Conservation Law）：
$$\sum T_{\text{durations}} = 152.4972 + 2.0069 + 22.8939 + 2.4380 = 179.8360\text{s}$$
$$| \sum T_{\text{durations}} - T_{\text{span}} | = |179.8360 - 179.8360| = 0.000000\text{s}$$
严格满足守恒律（差值小于 $10^{-6}\text{s}$）。

---

## 6. 假设准入模型对比（Hypothetical Classification Comparison）

本对比仅为纯假想观测评估，所有安全守门指标保持激活，不构成任何部署决策。

| 模型类别 | 假想准入定义 | 样本计数 | 计数占比 | 停留时长（秒） | 停留时长占比 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **严格对齐模式（Strict-Aligned-Only）** | 仅 ALIGNED 允许准入 | 609 点 | 85.90% | 152.4972s | 85.96% |
| **门限分类模式（Healthy-with-Threshold）** | ALIGNED + TRANSIENT 均允许准入 | 617 点 | 87.02% | 154.5041s | 87.09% |
| **绝对差异（Delta = Threshold - Strict）** | TRANSIENT 增量部分 | **+8 点** | **+1.13%** | **+2.0069s** | **+1.13%** |

### 守门不变性（Guard Invariants）：
无论采用何种假想准入模型，以下 5 项基线防护网全部保持强制生效，绝不放宽：
1. 快照新鲜度必须满足 $\le 1.0\text{s}$；
2. P4 暂停标志必须为 `False`；
3. `fail_closed` 门禁必须为 `False` 且 `healthy == True`；
4. 节点日志健康检查必须为 `True`；
5. 持续滞后门限必须满足 $oldest\_unreached\_wait\_s \le 1.0\text{s}$。

---

## 7. 时钟混淆与网络抖动约束（Clock & Network Jitter Boundary）

1. **时钟混淆受控**：本次观测中，`timestamp_monotonic` 与 `timestamp_wall` 差值保持高度稳定，未发生未来时钟超限（未来时间戳容差 $\le 0.5\text{s}$），非单调区间数量为 0；
2. **严禁推断网络抖动同步性**：网络到达抖动（WebSocket arrival jitter）导致的区块头部间隙，不得被假定为节点与定序器之间存在时钟同步；
3. **禁止声称错失利润或吞吐损失**：本诊断仅评估时序驻留概率分布，严禁由观测器短暂处于 TRANSIENT 或 UNHEALTHY 状态推导或声称导致了任何错失利润或吞吐损失。

---

## 8. 自动化裁决输出（Dynamic Verdict Assembly）

> **自动化装配结论**：
> 有效观测总时长=177.398s，有效采样点数=709点；完全对齐（ALIGNED）驻留时长=152.497s（占比=85.96%，计数=609点）；瞬时抖动（TRANSIENT）驻留时长=2.007s（占比=1.13%，计数=8点）；非健康（UNHEALTHY）驻留时长=22.894s（占比=12.91%，计数=92点）；假想准入对比：严格对齐模式驻留时长=152.497s vs 门限分类模式驻留时长=154.504s，时长差值=+2.007s（相对有效时间比例差值=+1.13%）；快照刷新统计：唯一快照时间戳=691个，重复采样快照=26点；时间守恒检验：区间积分总时长=179.8360s与总跨度=179.8360s差值=0.000000s（符合守恒律）。
