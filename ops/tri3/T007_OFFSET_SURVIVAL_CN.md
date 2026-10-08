# T007 Fillsim 槽位存活与收益留存诊断报告（q+1 -> q+2）

## 1. 任务背景与核心准则

本报告针对链上模拟（fillsim）在**同一未签名计划（SAME unsigned plan）**下，从目标区块槽位 $q+1$ 到 $q+2$ 的执行存活状态（execution survival）与收益留存（payout preservation）进行离线诊断。本任务不同于裸价格模型（not candidate price bare model），亦不同于 T007G 的时延分布诊断（distinct T007G latency），而是聚焦于未来相差一个区块槽位时，同一套未签名套利参数在链上状态演化中的鲁棒性与价值衰减规律。

**分析执行准则**：
1. **结论由判据变量动态装配**：脚本与报告中严禁预设写死结论性语句。所有结论句必须由判据变量计算拼装，能随输入数据翻转。**明确记录：结论为负是可接受、甚至预期的结果，绝不粉饰**。
2. **严禁用形容词替代计算**：任何数值对比必须紧跟确切测量值与计算差值；若无法换算则显式注明「无法折算，原因是 X」。
3. **自检并排除判据退化**：执行样本量 $n < 5$ 或分母为 0、负数的子集显式标注 `DEGENERATE`，必须排除出总可用性判决，不得混入总裁决。
4. **严格资产隔离与互斥约束**：
   - 不同代币禁止跨资产使用假假设汇率汇总（Different token no aggregate fake USD）。
   - $q+1$ 与 $q+2$ 为互斥的反事实模拟，绝对禁止将两者收益进行线性相加（mutually exclusive don't sum PNL）。
   - 同计划持有输入（same plan holding inputs）：不作因果触发器/控制器或 qb0 fill 的因果归因声明。
   - 无私钥只读模拟，发出交易数恒为 0（$\text{sent\_transactions} = 0$）。

---

## 2. 输入源清单（SOURCE Manifest）

本分析引用的全部离线证据源及其 SHA-256 校验和如下：

| 证据项 | 路径 | SHA-256 校验和 | 大小 / 记录数 | 状态与说明 |
| :--- | :--- | :--- | :--- | :--- |
| **只读 Fillsim 日志** | `ops/t2/p4/T018-logs/final-shadow-results/fillsim.jsonl` | `07c92404a40d1b0deb5324890a4d44966f9048149e96409d11757f20514e4cd6` | 826,931 字节 / 219 行 | 只读基准输入（包含 218 行结果记录与 1 行运行结束元数据） |
| **只读 Manifest** | `ops/t2/p4/T018-logs/final-shadow-results/download-manifest.json` | `72a0934075f94174a6700b895576ff4625c14cc6a317a61d3164c247cd5474d3` | 4,155 字节 / 129 行 | 包含全量文件 SHA 与元数据声明 |
| **BF 候选人诊断日志** | `ops/t2/p4/T018-logs/final-shadow-results/block-final/diag/shadow_candidates.jsonl` | `316379962b2872addc2af47a2d9dfeaf3cb0cf29f6bd56e195ae34dac1e2e9e8` | 371,833 字节 / 58 行 | block-final 候选人生命周期诊断日志 |
| **Legacy 候选人日志** | `ops/t2/p4/T018-logs/final-shadow-results/legacy/diag/shadow_candidates.jsonl` | `6209aadfe021ff0805b42f31e2fc58e03e895a473761b368ab8a690e7a70a9a7` | 1,691,068 字节 / 267 行 | legacy 候选人生命周期诊断日志 |
| **冻结模拟器源码** | `ops/t2/p4/T018-logs/shadow_candidate_fillsim.py` | `0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8` | 51,403 字节 / 935 行 | 冻结执行器事件与模拟逻辑源文件 |
| **未来 T007 运行基准** | `FUTURE_T007_BASELINE` | `None` | 缺失 | `FUTURE_BASELINE_MISSING`：未来 T007 基准数据尚未生成，按规范报告缺失，不等待且不伪造 |

---

## 3. 候选人配对与槽位独立计数守恒

### 3.1 配对规则与键定义
候选人唯一性由四元组确定：
$$\text{CandidateKey} = (\text{pipeline}, \text{order\_id}, \text{candidate\_seq}, \text{quote\_block})$$
每个候选人精确关联两个未来目标槽位：
$$\text{offset} = \text{target\_block} - \text{quote\_block} \in \{1, 2\}$$
解析过程强制实行类型卫兵校验，任何 `bool` 类型（如 `quote_block = True`）或非整型值均严格拒绝。

### 3.2 独立计数而非主观假定（Actual 10? vs 7 Computed）
在早期设想中，曾有关于“block-final 实际执行是否为 10 个？”（Actual 10?）的疑问，亦有直接盲目假设“两个 offset 必然是同一组 7 个 plan”的主观猜测。
本分析对每个 offset 的 raw count 进行了完全独立的离线真实计算：
- **block-final**：
  - $q+1$ 槽位独立统计：总候选人记录数 = 20，`ArbExecuted` 独立计算值 = **7**。
  - $q+2$ 槽位独立统计：总候选人记录数 = 20，`ArbExecuted` 独立计算值 = **7**。
  - 双方执行计划集合交集计算：共 7 个计划重合，且 $q+1$ 执行计划集合与 $q+2$ 执行计划集合完全相等（布尔恒等为 `True`）。真实执行数为 7 而非 10。
- **legacy**：
  - $q+1$ 槽位独立统计：总候选人记录数 = 89，`ArbExecuted` 独立计算值 = **1**。
  - $q+2$ 槽位独立统计：总候选人记录数 = 89，`ArbExecuted` 独立计算值 = **1**。
  - 双方执行计划集合交集计算：共 1 个计划重合，布尔恒等为 `True`。

### 3.3 计划不变性（Immutability）校验
针对已构建计划（built plan），同一未签名计划在 $q+1$ 与 $q+2$ 槽位下的调用载荷必须保持不可变。对全部 109 个候选人进行逐字段校验：
- `calldata_sha256` 匹配率：$109 / 109 = 100.0\%$，违规数 = 0。
- `from` 地址匹配率：$109 / 109 = 100.0\%$，违规数 = 0。
- `to` 地址匹配率：$109 / 109 = 100.0\%$，违规数 = 0。
- `gas` 限制匹配率：$109 / 109 = 100.0\%$，违规数 = 0。
- 重复冲突数（`duplicate_conflicts`）：0。
- 缺失槽位数（`missing_offsets`）：0。
- 越界多余槽位数（`extra_offsets`）：0。

---

## 4. 严格 rawExecuted ABI 解码与验证

依据冻结模拟器声明的 declared ABI，不单纯盲信日志自带的 self labels，必须从原始 root trace logs 解码验证：

- **已知执行器**：`KNOWN_EXECUTOR = 0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`
- **执行事件 Topic0**：`0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1`
- **跳过事件 Topic0**：`0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad`

**Typed 6-word 解码规范验证**：
1. `topics` 长度严密为 3：
   - `topics[1]`：`token_quote` 地址（32 字节对齐，提取后 20 字节）
   - `topics[2]`：`token_base` 地址（32 字节对齐，提取后 20 字节）
2. `data` 长度严密为 256 字符十六进制（4 个 32 字节 word）：
   - Word 0: `direction`
   - Word 1: `amount_in`
   - Word 2: `min_profit`
   - Word 3: `realized_profit_quote_raw`

全部 16 次 `ArbExecuted` 事件（block-final 14 次，legacy 2 次）均成功通过 6-word ABI 严格验证，地址对齐与数据长度校验通过率为 100.0%。

---

## 5. 槽位状态转移矩阵（Transition Matrix Table）

各管线在同一候选计划下，$q+1 \to q+2$ 的状态转移分布如下表所示。未知状态（`UNKNOWN_PREPLAN`）完整保留于表格中，严禁为了造分母而假造数据。

### 状态转移分布表

| 管线（Pipeline） | 总候选计划数 $n$ | $E \to E$ (存活) | $E \to S$ (衰减跳过) | $E \to \text{revert}$ (回滚) | $S \to S$ (保持跳过) | $S \to E$ (恢复执行) | $\text{UNKNOWN} \to \text{UNKNOWN}$ | 执行存活率计算值 | 样本退化判定 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **block-final** | 20 | 7 | 0 | 0 | 12 | 0 | 1 (`UNKNOWN_PREPLAN`) | **100.0%** ($7 / 7$) | 正常样本 ($n=7 \ge 5$) |
| **legacy** | 89 | 1 | 0 | 0 | 88 | 0 | 0 | **100.0%** ($1 / 1$) | **DEGENERATE** ($n=1 < 5$) |

### 数值跃迁分析
1. **block-final 转移特征**：
   - 在 7 个 $q+1$ 执行计划中，7 个在 $q+2$ 维持执行状态，存活率达到 $7 / 7 = 100.0\%$，衰减至跳过数 $E \to S = 0$。
   - 12 个计划保持跳过 $S \to S = 12$。
   - 1 个预构建未知项保持不变（`candidate_seq=17` 因生命周期在建计划前终止，产生 $1$ 条 `UNKNOWN_PREPLAN -> UNKNOWN_PREPLAN`，分母保留，未伪造分母）。
2. **legacy 转移特征**：
   - 执行数仅 1 个（$E \to E = 1$），跳过保持数 $S \to S = 88$。
   - 由于执行样本量 $n=1 < 5$，触发 `DEGENERATE` 阈值，排除出总可用性判决。

---

## 6. 收益留存对比（Payout Preservation Deep Dive）

仅对双槽位均成功执行（$E \to E$）且代币资产完全一致的计划进行收益比较。
整数差值定义：
$$\Delta_{\text{profit\_raw}} = \text{profit}_{q+2,\text{raw}} - \text{profit}_{q+1,\text{raw}}$$
留存比例定义（分母 $q_1 > 0$ 时）：
$$\text{retained\_fraction} = \frac{\text{profit}_{q+2,\text{raw}}}{\text{profit}_{q+1,\text{raw}}}$$

### 6.1 逐计划明细对照表

| 管线 | 候选序号 (Seq) | 报价区块 (quote_block) | 报价代币 (token_quote) | 标的代币 (token_base) | $q+1$ 收益 (raw) | $q+2$ 收益 (raw) | 整数差值 $\Delta$ (raw) | 留存率计算值 | 退化标识 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **block-final** | 4 | 82845404 | `0x5fc536...` (USDG) | `0x83a49b...` | 256,534 | 256,534 | 0 | 100.0000% | 正常 |
| **block-final** | 5 | 82845420 | `0x5fc536...` (USDG) | `0x83a49b...` | 233,618 | 233,618 | 0 | 100.0000% | 正常 |
| **block-final** | 6 | 82845432 | `0x5fc536...` (USDG) | `0x83a49b...` | 269,876 | 269,876 | 0 | 100.0000% | 正常 |
| **block-final** | 7 | 82845449 | `0x0bd7d3...` (WETH) | `0x232cdf...` | 73,761,990,689,414 | 73,761,990,689,414 | 0 | 100.0000% | 正常 |
| **block-final** | 13 | 82857174 | `0x5fc536...` (USDG) | `0x83a49b...` | 973,414 | 915,481 | **-57,933** | **94.0485%** | 正常 |
| **block-final** | 14 | 82857176 | `0x5fc536...` (USDG) | `0x83a49b...` | 915,481 | 915,481 | 0 | 100.0000% | 正常 |
| **block-final** | 16 | 82857181 | `0x5fc536...` (USDG) | `0x91a2da...` | 380,238 | 380,492 | **+254** | **100.0668%** | 正常 |
| **legacy** | 14 | 82845449 | `0x0bd7d3...` (WETH) | `0x232cdf...` | 73,761,990,689,414 | 73,761,990,689,414 | 0 | 100.0000% | **DEGENERATE** ($n=1<5$) |

### 6.2 资产隔离与跨代币计算说明
在 block-final 的 7 个执行计划中：
- **USDG 资产组**（`0x5fc5360d0400a0fd4f2af552add042d716f1d168`，精度为 6 位小数）：
  - 包含 6 个有效计划（Seq 4, 5, 6, 13, 14, 16）。
  - 整数差值求和：$0 + 0 + 0 - 57,933 + 0 + 254 = -57,679$ 原始单位（折合 $-0.057679$ USDG）。
  - 衰减来源定位：Seq 13 产生了 $-57,933$ raw units 的衰减（留存率 $94.0485\%$）；Seq 16 产生了 $+254$ raw units 的增益（留存率 $100.0668\%$）；其余 4 个计划保持零差值。
- **WETH 资产组**（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`，精度为 18 位小数）：
  - 包含 1 个有效计划（Seq 7）。
  - 整数差值为 $0$ 原始单位，留存率为 $100.0000\%$。
- **无量纲比率聚合**：
  - 全部 7 个计划留存率均值为 **99.1593%**，极值区间为 $[94.0485\%, 100.0668\%]$。
  - **杜绝跨资产加总**：严禁将 USDG 的整数差值（单位 $10^{-6}$）与 WETH 的整数差值（单位 $10^{-18}$）混为一谈相加，亦不引入外部假定汇率进行伪造汇总。

---

## 7. 判据退化检测报告（Degeneracy Assessment）

依据核心准则 3，自检退化情形并报告：
1. **分母退化检查**：
   - 全部 8 个执行候选人（7 bf + 1 legacy）的 $q+1$ 实现收益均为严格正整数（最小值为 USDG 233,618，最大值为 WETH 73,761,990,689,414），无分母为零或负数的情形（`DENOMINATOR_ZERO_OR_NEGATIVE = 0`）。
2. **小样本量退化检查**：
   - **block-final**：有效执行样本量 $n=7 \ge 5$，属于有效样本，进入总裁决。
   - **legacy**：有效执行样本量 $n=1 < 5$，显式标注为 `DEGENERATE`，退化原因记录为 `EXECUTED_SAMPLE_SIZE_BELOW_MINIMUM_5`，已排除出总执行判决。

---

## 8. 动态装配执行裁决与生产建议

以下结论完全由工具基于计算变量动态装配生成，无预先写死静态断言：

### 动态装配裁决原句
> **block-final 裁决**：
> `【block-final】共评估 20 个候选人计划。偏移槽位独立计算值：q+1 执行数=7（总记录=20），q+2 执行数=7（总记录=20）。双槽位均执行计划数=7，状态转移分布：E->E=7，E->S=0，E->revert=0，S->S=12，S->E=0。样本量判据：有效执行样本量 n=7 >= 5，非退化样本。q+1->q+2 执行存活率计算值：100.0%（7/7）。收益留存度量（共 7 个同币种有效对）：留存率均值=99.1593%（极值区间 [94.0485%, 100.0668%]），各代币原始整数差值=[0x0bd7d308f8e1639fab988df18a8011f41eacad73: 0, 0x5fc5360d0400a0fd4f2af552add042d716f1d168: -57679]，严格资产隔离禁止跨资产汇总假USD。`

> **legacy 裁决**：
> `【legacy】共评估 89 个候选人计划。偏移槽位独立计算值：q+1 执行数=1（总记录=89），q+2 执行数=1（总记录=89）。双槽位均执行计划数=1，状态转移分布：E->E=1，E->S=0，E->revert=0，S->S=88，S->E=0。判据退化提示：有效执行样本量 n=1 < 阈值 5，标为 DEGENERATE 并排除出总执行判决（退化原因：EXECUTED_SAMPLE_SIZE_BELOW_MINIMUM_5）。q+1->q+2 执行存活率计算值：100.0%（1/1）。收益留存度量（共 1 个同币种有效对）：留存率均值=100.0%（极值区间 [100.0%, 100.0%]），各代币原始整数差值=[0x0bd7d308f8e1639fab988df18a8011f41eacad73: 0]，严格资产隔离禁止跨资产汇总假USD。`

### 工程建议与约束
1. **槽位鲁棒性结论**：
   - 在 block-final 管线下，未签名计划在 $q+1$ 与 $q+2$ 槽位间表现出高达 100.0%（7/7）的状态执行存活率与 99.1593% 的高价值留存率，这表明一旦计划成功通过 $q+1$ 的安全门禁，下一个区块状态往往仍具备足够的套利空间容差。
   - 但必须注意：Seq 13 存在 $-57,933$ 单位的收益衰减，证明延迟一个区块可能导致流动性池深度受损；热路径在延迟兜底策略上应严格限制最大重放槽位不超过 $q+2$。
2. **缺陷阻断提示**：
   - 尽管执行存活表现良好，block-final 仍遗留 1 个前置未知终止计划（`candidate_seq=17`），必须在消除生命周期预构建丢弃后方可正式解除试验状态。

二级修正：topics必须32字节且地址前12字节零；direction按uint8声明验证而不是0/1布尔；block仅int非bool、两RPC ok仅true。原始T018逐候选同calldata/from/to/gas/value/config身份与7组原生收益另经主独算。所用ABI仍声明而非独立部署字节码认证；未来数据必须另核collector与输入SHA，不从输出标签推出canonical或收益。

二级补正V1 calldata：9c contracts/ArbExecutorV1.sol ArbPlan声明amountIn是plan字段5，动态plan顶层一字偏移后在calldata word6；原word4实际上tokenBase。真实V1候选calldata与declared plan amount独立回归，不影响本次均使用V2 word7的fillsim数值。
