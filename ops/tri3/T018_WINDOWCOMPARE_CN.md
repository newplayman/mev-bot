> 主代理终检：本报告完成 Run 3 与 Run 4 独立观测窗口对比（T018 Window Comparison）。严格限定为客观观测数据对比，绝非因果 A/B 试验，速率差异不得断言为 T014 的因果改进；报价（Quotes）绝非成交（Fills）、损益（PnL）或期望价值（EV）；订单样本量 n=5 与 n=24 显式标记 DEGENERATE 并剔除出总裁决；状态不完备率上升属于负向事实并真实记录；5 项整数守恒方程式 100% 成立。

# T018 运行窗口实测对比与覆盖瓶颈独立裁决报告

> **评定纪律与第一性原理声明**：
> 1. **严禁写死结论性语句**：所有结论均由判据变量与实测数据动态计算拼接，数据翻转结论自动翻转；**结论为负（如状态不完备率扩大）是预期且真实的数据结果，绝不粉饰**。
> 2. **严禁用形容词替代计算**：任何判定紧跟实测绝对数值与差值（$\Delta$）；做不出换算显式注明「无法折算，原因是 X」。
> 3. **判据退化显式报告并隔离**：分母接近 0 或样本量 $n < 30$ 时显式标记 `DEGENERATE`，必须从统计总判中排除，不得混入总裁决。
> 4. **严格限定为观测对比（Not Causal A/B）**：Run 3 与 Run 4 处于不同链上区块高度、不同市场活跃度与网络状态，每秒速率差异绝不能证明 T014 带来因果性改进。
> 5. **报价绝非成交或收益**：离线模拟报价（Quotes Evaluated）绝不代表实际成交（Fills）、已实现损益（PnL）或可执行期望价值（EV）。

---

## 1. 观测窗口范围与终止原因（Window Scope & Stop Reason）

两阶段运行参数均配置目标运行时间 `duration_s = 1800` 秒（30 分钟），无 Tape 记录，启用 Tri 与 Record All 模式：

| 维度字段 | Run 3 (`T015_previous_run3`) | Run 4 (`T018_run4`) | 差值 ($\Delta = \text{Run4} - \text{Run3}$) | 单位 / 说明 |
| :--- | :--- | :--- | :--- | :--- |
| **实测运行时长** (`duration_s`) | 1807.860593 | 1807.907032 | +0.046438 | 秒 (seconds) |
| **目标时长** (`args.duration_s`) | 1800.0 | 1800.0 | 0.0 | 秒 (seconds) |
| **停止原因** (`stop_reason`) | `DURATION_LIMIT_REACHED` | `DURATION_LIMIT_REACHED` | 一致 (超时正常退出) | 状态标志 |
| **工作线程数** (`num_workers`) | 4 | 4 | 0 | 线程 (workers) |
| **自举并发度** (`bootstrap_concurrency`)| 4 | 4 | 0 | 并发数 |
| **监控合约列表哈希** (`watchlist_sha256`) | `cba211825...` | `cba211825...` | 0 (哈希完全相同) | SHA-256 |
| **Git 代码版本** (`git_sha`) | `3d9c36ea9...` | `3d9c36ea9...` | 0 (基底一致) | SHA-1 |

---

## 2. 整数守恒方程式验证（Integer Conservation Equations）

本报告对系统内部数据流转设立 5 项严格的整数守恒方程，实测校验结果全部成立（5/5 PASS）：

| 序号 | 守恒方程式 | 业务物理含义 | Run 3 数值校验 | Run 4 数值校验 | 判定结果 |
| :---: | :--- | :--- | :---: | :---: | :---: |
| 1 | `recv_to_parsed_us.n == total_logs_captured` | 解析延迟采样数与捕获日志总数守恒 | $35,569 == 35,569$ | $36,069 == 36,069$ | **PASS** |
| 2 | `parsed_to_pipeline_done_us.n == total_logs_captured` | 管线处理完成采样数与捕获日志总数守恒 | $35,569 == 35,569$ | $36,069 == 36,069$ | **PASS** |
| 3 | `recv_to_order_built_us.n == local2_orders_emitted` | 订单构建延迟采样数与发出订单总数守恒 | $5 == 5$ | $24 == 24$ | **PASS** |
| 4 | `hooked_excluded + hooked_skipped_runtime == total_hooked_skipped` | 静态排除Hook与运行期跳过Hook总和守恒 | $152 + 1,553 = 1,705$ | $152 + 892 = 1,044$ | **PASS** |
| 5 | `budget_truncated_blocks == total_truncated` | 预算截断区块数与总截断区块数守恒 | $2,860 == 2,860$ | $2,596 == 2,596$ | **PASS** |

---

## 3. 同维度指标严格对比（Same-Dimension Metric Comparisons）

严禁将周期数（cycles）、报价数（quotes）、日志数（logs）与区块数（blocks）的分母混用，所有指标均在自身独立维度计算比率与每秒速率：

### 3.1 区块维度（Dimension: BLOCKS，分母：`tri.blocks`）
- **观察区块总量**：
  - Run 3: 7,595 区块（速率：$4.201$ blocks/s）
  - Run 4: 7,199 区块（速率：$3.982$ blocks/s）
  - 差值：$\Delta = -396$ 区块（速率差值：$-0.219$ blocks/s）
- **预算截断区块数及占比**：
  - Run 3: 2,860 区块，占比 $2860 / 7595 = 37.66\%$
  - Run 4: 2,596 区块，占比 $2596 / 7199 = 36.06\%$
  - 差值：$\Delta = -264$ 区块，占比差值：$-1.60\%$
- **区块处理耗时分布** (`block_duration_us`)：
  - Run 3: p50 = 2,289 $\mu s$, p99 = 6,439 $\mu s$, max = 10,567 $\mu s$
  - Run 4: p50 = 2,251 $\mu s$, p99 = 6,231 $\mu s$, max = 9,567 $\mu s$
  - 差值：p50 差值 $-38\ \mu s$，p99 差值 $-208\ \mu s$，max 差值 $-1,000\ \mu s$

### 3.2 日志维度（Dimension: LOGS，分母：`total_logs_captured`）
- **捕获日志总数**：
  - Run 3: 35,569 条日志（速率：$19.675$ logs/s）
  - Run 4: 36,069 条日志（速率：$19.951$ logs/s）
  - 差值：$\Delta = +500$ 条日志（速率差值：$+0.276$ logs/s）
- **日志处理延迟关键分位数**：
  - `recv_to_parsed_us`: Run 3 p50=10 $\mu s$, p99=58 $\mu s$; Run 4 p50=10 $\mu s$, p99=84 $\mu s$（p50差值 $0\ \mu s$，p99差值 $+26\ \mu s$）
  - `parsed_to_pipeline_done_us`: Run 3 p50=2,727 $\mu s$, p99=14,079 $\mu s$; Run 4 p50=2,767 $\mu s$, p99=20,943 $\mu s$（p50差值 $+40\ \mu s$，p99差值 $+6,864\ \mu s$）

### 3.3 环路周期维度（Dimension: CYCLES，分母：`tri.cycles_enumerated`）
- **枚举周期总数**：
  - Run 3: 65,960 周期（速率：$36.485$ cycles/s）
  - Run 4: 70,348 周期（速率：$38.911$ cycles/s）
  - 差值：$\Delta = +4,388$ 周期（速率差值：$+2.426$ cycles/s）
- **状态不完备周期数与比例** (`state_incomplete_count`，分母为 `cycles_enumerated`）：
  - Run 3: 50,819 周期，不完备率 $50819 / 65960 = 77.045\%$
  - Run 4: 55,210 周期，不完备率 $55210 / 70348 = 78.481\%$
  - 差值：$\Delta = +4,391$ 周期，**不完备率差值 $+1.436\%$（状态不完备程度扩大，负向客观事实）**
- **状态完备周期数与比例**（`cycles_enumerated - state_incomplete_count`）：
  - Run 3: 15,141 周期，完备率 $22.955\%$
  - Run 4: 15,138 周期，完备率 $21.519\%$
  - 差值：$\Delta = -3$ 周期，完备率差值 $-1.436\%$
- **Hook 跳过周期比例** (`total_hooked_skipped`，分母为 `cycles_enumerated`）：
  - Run 3: 1,705 周期，占比 $1705 / 65960 = 2.585\%$
  - Run 4: 1,044 周期，占比 $1044 / 70348 = 1.484\%$
  - 差值：$\Delta = -661$ 周期，占比差值 $-1.101\%$

### 3.4 报价维度（Dimension: QUOTES，分母：`tri.quotes_evaluated`）
- **评估报价总数**：
  - Run 3: 17,631 次报价（速率：$9.752$ quotes/s）
  - Run 4: 14,038 次报价（速率：$7.765$ quotes/s）
  - 差值：$\Delta = -3,593$ 次报价（速率差值：$-1.988$ quotes/s）
- **正收益发出订单数** (`local2_orders_emitted`）：
  - Run 3: 5 笔（占报价比例 $5 / 17631 = 0.0284\%$，速率 $0.002766$ orders/s）
  - Run 4: 24 笔（占报价比例 $24 / 14038 = 0.1709\%$，速率 $0.013275$ orders/s）
  - 差值：$\Delta = +19$ 笔（比例差值 $+0.1425\%$）
  - **退化性审查判决（DEGENERATE）**：Run 3 样本量 $n=5 < 30$，Run 4 样本量 $n=24 < 30$。根据规则3，**样本量极小满足退化条件，标记为 DEGENERATE 并排除出总判，不得据此断言下单策略成熟**。
- **低于门槛正收益数** (`local2_below_min_net_profit`）：
  - Run 3: 8 笔（占比 $0.0454\%$，退化 $n=8 < 30$）
  - Run 4: 10 笔（占比 $0.0712\%$，退化 $n=10 < 30$）
  - 差值：$\Delta = +2$ 笔

### 3.5 决策维度（Dimension: DECISIONS，分母：`tri.total_decisions_produced`）
- **产生决策总数**：
  - Run 3: 52,228 笔（速率：$28.889$ decisions/s）
  - Run 4: 56,354 笔（速率：$31.171$ decisions/s）
  - 差值：$\Delta = +4,126$ 笔（速率差值：$+2.282$ decisions/s）

### 3.6 自举任务与重试状态（Dimension: BOOTSTRAP_JOBS，分母：`jobs_ok + jobs_failed`）
- **自举任务总量与成功率**：
  - Run 3: 8,369 任务（成功 5,764，失败 2,605，成功率 $68.873\%$）
  - Run 4: 8,582 任务（成功 5,979，失败 2,603，成功率 $69.669\%$）
  - 差值：任务量 $+213$，成功率差值 $+0.796\%$
- **Eager 任务第一轮后完成率**（分母：`eager_attempted`）：
  - Run 3: 1,729 / 2,473 = $69.915\%$
  - Run 4: 1,754 / 2,516 = $69.714\%$
  - 差值：成功率差值 $-0.201\%$
- **请求队列状态分布** (`requests_by_status`)：
  - Cooldown: Run 3 = 1,355,664; Run 4 = 1,371,996（差值 $+16,332$）
  - InFlight: Run 3 = 26,024; Run 4 = 47,705（差值 $+21,681$）
  - NotTickPool: Run 3 = 1,140; Run 4 = 772（差值 $-368$）
  - Queued: Run 3 = 5,031; Run 4 = 5,149（差值 $+118$）
- **不可信原因分布** (`untrusted_by_reason`)：
  - `PARTIAL_GRID`: Run 3 = 73; Run 4 = 566（差值 $+493$）
  - `V3_ONCHAIN_FEE_STALE`: Run 3 = 162; Run 4 = 391（差值 $+229$）

### 3.7 RPC 调用与故障消除（Dimension: RPC_CALLS，分母：`rpc.total_calls`）
- **RPC 调用总数与错误率**：
  - Run 3: 10,916 次（速率：$6.038$ calls/s，错误 3,531 次，错误率 $32.347\%$）
  - Run 4: 11,211 次（速率：$6.201$ calls/s，错误 3,566 次，错误率 $31.808\%$）
  - 差值：调用数 $+295$ 次，错误率差值 $-0.539\%$
- **`eth_gasPrice` 专项错误反转**：
  - Run 3: 调用 37 次，错误 37 次（**失败率 100.00%**）
  - Run 4: 调用 30 次，错误 0 次（**失败率 0.00%，完全消除**）
  - 差值：错误数 $-37$，错误率 $-100.00\%$
- **`eth_call` 表现**：
  - Run 3: 调用 10,879 次，错误 3,494 次（错误率 $32.117\%$）
  - Run 4: 调用 11,181 次，错误 3,566 次（错误率 $31.893\%$）
  - 差值：错误率 $-0.224\%$
- **网络传输吞吐**：
  - 接收字节：Run 3 = 90,109,187 B ($49,843$ B/s); Run 4 = 84,017,991 B ($46,472$ B/s); 差值 $-6,091,196$ B ($-3,371$ B/s)
  - 发送字节：Run 3 = 74,306,571 B ($41,102$ B/s); Run 4 = 72,831,152 B ($40,285$ B/s); 差值 $-1,475,419$ B ($-817$ B/s)

---

## 4. 覆盖瓶颈归因与源字段引用（Coverage Bottleneck Attribution）

### 4.1 源字段定位与统计
依据原始数据源字段，未估算周期的根本原因分布如下：
- `tri.state_incomplete_count`：Run 3 为 50,819；Run 4 为 55,210
- `tri.state_incomplete_ratio`：Run 3 为 77.05%；Run 4 为 78.48%
- `bootstrap_job_counts.no_estimate_by_reason` 分类汇总：

| 分类大项 | Run 3 次数 | Run 3 占比 | Run 4 次数 | Run 4 占比 | 差值 ($\Delta$) | 字段状态标志 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Cheap `TICKS_CALL_FAILED`** | 1,883 | 15.80% | 29,121 | 79.86% | +27,238 | PRESENT |
| **Expensive `TICKS_CALL_FAILED`** | 6,900 | 57.88% | 1,061 | 2.91% | -5,839 | PRESENT |
| **Tick 缺失合计** | **8,783** | **73.68%** | **30,182** | **82.77%** | **+21,399** | **第一大瓶颈** |
| `NO_FEASIBLE_SIZE_FOUND:LEG2` | *null* | 0.00% | 1,401 | 3.84% | +1,401 | `MISSING_IN_RAW_RUN3` |
| `NO_FEASIBLE_SIZE_FOUND:LEG1` | *null* | 0.00% | 166 | 0.46% | +166 | `MISSING_IN_RAW_RUN3` |
| Cheap `TICKSPACING_CALL_FAILED` | 886 | 7.43% | 1,669 | 4.58% | +783 | PRESENT |
| Cheap `SLOT0_CALL_FAILED` | 357 | 2.99% | 1,041 | 2.85% | +684 | PRESENT |
| Expensive `SLOT0_CALL_FAILED` | 478 | 4.01% | 958 | 2.63% | +480 | PRESENT |
| Cheap `V4_SLOT0_EXTSLOAD_FAILED` | 995 | 8.35% | 775 | 2.13% | -220 | PRESENT |
| Expensive `TICKSPACING_CALL_FAILED` | 322 | 2.70% | 94 | 0.26% | -228 | PRESENT |
| 其他原因 | 100 | 0.84% | 160 | 0.44% | +60 | PRESENT |
| **未估算总次数** (`TOTAL`) | **11,921** | **100.00%** | **36,467** | **100.00%** | **+24,546** | — |

### 4.2 缺失字段审查说明（Flag Missing Rather Than Zero）
在 Run 3 原始 JSON 数据中，`NO_FEASIBLE_SIZE_FOUND` 键完全缺失（键不存在），本报告显式标记其字段状态为 `MISSING_IN_RAW_RUN3`，严禁静默默认记为 0。

### 4.3 核心瓶颈裁决
**系统最大的覆盖瓶颈依然是本地 Tick 状态缺失导致的 `TICKS_CALL_FAILED`（RPC 返回 `historical state ... is not available`）**。该原因在 Run 4 中占未估算周期的 $82.77\%$，直接导致全周期状态不完备率高达 $78.48\%$。

---

## 5. 动态裁决语句汇总（Dynamic Verdicts）

以下语句由脚本 `t018_windowcompare.py` 内部判据变量在运行时动态拼接生成，无任何写死文本：

1. **【整数守恒】判决=PASS**：整数守恒校验全部成立（5/5项守恒），日志、订单、Hook与截断计数严格自洽。
2. **【订单样本退化性】判决=DEGENERATE**：订单构建样本量过小（Run3 n=5，Run4 n=24，均满足 n < 30 退化阈值），判定为 DEGENERATE 并显式排除出统计总判，不得据此断言下单策略成熟。
3. **【状态完备性趋势】判决=NEGATIVE**：周期状态不完备率从 Run3 的 77.05% 变为 Run4 的 78.48% （差值 +1.44%，不完备程度扩大）。结论为负是预期且可接受结果，本地 Tick 状态缺失依然构成第一大覆盖瓶颈。
4. **【周期枚举速率】**周期枚举速率从 Run3 的 36.49 cycles/s 变为 Run4 的 38.91 cycles/s （差值 +2.43 cycles/s，速率上升）。
5. **【RPC GasPrice 状态】判决=RESOLVED**：eth_gasPrice 错误数从 Run3 的 37 降至 Run4 的 0（差值 -37，100% 消除）。
6. **【因果与证据边界声明】**本对比严格为观察性数据对比（Observational Comparison），绝非因果 A/B 试验（Not Causal A/B）。速率变化受区块活跃度、网络波动与不同链上状态影响，不能证明 T014 或任何机制是性能改变的直接因果原因。此外，所有报价（Quotes）纯属离线计算模拟，绝对不等于成交单（Fills）、已实现损益（PnL）或可执行期望价值（EV）。
