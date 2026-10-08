# T057 引擎基础代币估值与原生 Gas 折算契约审计报告

> **执行原则声明**:
> 1. 本报告严禁预先写死定性结论，所有裁决句均由代数判据变量根据数据动态拼装。结论为负、存在偏差或数据缺失是客观事实，不予粉饰。
> 2. 禁止使用无数值依据的形容词替代计算，所有指标严格跟随精确数值与差值。
> 3. 判据退化（分母接近0、样本量 $n$ 过小）显式标为 `DEGENERATE` 并从总裁决中隔离。
> 4. 所有实验夹具均为**注入式有界合成夹具 (Injected Bounded Fixtures)**，绝非历史链上执行记录 (Not Executions)。

---

## 1. 源码确切方程与真实锚点 (Exact Source Equations & Authentic Anchors)

### 1.1 源码文件哈希与真实锚点清单 (通过运行时机械校验)

| 源文件 | SHA256 哈希 | 真实行号 | 关键函数/常量 | 锚点校验状态 |
| :--- | :--- | :--- | :--- | :--- |
| `T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | L29 | `GRID_TIERS_USD: [u64; 5]` 常量定义 | 机械比对通过 |
| `T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | L285–298 | 网格尺寸换算 `grid` 生成 | 机械比对通过 |
| `T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | L300–308 | `gas_cost_in_base` 换算 | 机械比对通过 |
| `T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | L326–328 | `g_usd`, `n_usd` 换算调用 | 机械比对通过 |
| `rh_quote/src/prescreen.rs` | `009a0a1563336cd731dabca9b8e2bfb71185e3ca0ce87ce6f03bf25c6aed4cdf` | L31–50 | `quote_units_to_usd_signed` 函数体 | 机械比对通过 |
| `rh_quote/src/prescreen.rs` | `009a0a1563336cd731dabca9b8e2bfb71185e3ca0ce87ce6f03bf25c6aed4cdf` | L162–164 | `compute_net_profit_usd` 核心结算 | 机械比对通过 |
| `rh_quote/src/types.rs` | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | L160–173 | `f64_to_u256_floor` 辅助转换函数 | 机械比对通过 |
| `rh_quote/src/types.rs` | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | L275–330 | `cpython_int_div_signed` 精度除法辅助函数 | 机械比对通过 |

> **关键勘误与机械审计说明**:
> 1. 此前部分文档曾将 `GRID_TIERS_USD` 误写为 L48，实测查证为 L29（L48 属于 `TriConfig::default` 大括号）。
> 2. 此前部分文档曾将 `types.rs` 的辅助函数行号误写为 383–398 与 402–414，经真实源码核验，上述错误行号实为 `LocalLegResult` 与 `QuoteResult` 结构体，真正的 helper 函数确切位于 L160–173 (`f64_to_u256_floor`) 与 L275–330 (`cpython_int_div_signed`)。
> 3. 本工具已内置 `verify_source_anchors()` 并在运行时机械提取并校验 SHA256 与每行代码切片，并在单元测试中注入锚点突变测试（`test_source_anchors_mechanical_verification_and_mutation_failure`），保证任何行号或代码变异直接引发测试失败。

---

## 2. 源码代数方程与 Rust 舍入模拟

### 2.1 网格美元换算 (`gridsUSD -> rawbase`)
- 源码定义常量 (`tri_runner.rs` L29):
  $$\text{GRID\_TIERS\_USD} = [30, 100, 300, 1000, 3000]$$
- USDG (decimals = 6) 转换方程 (`tri_runner.rs` L286–289):
  $$\text{grid}_{\text{USDG}}(t) = t \times 10^6 \quad (\text{完全硬编码 } P_{\text{USDG}} \equiv 1.0 \text{ USD 引擎假设})$$
- Non-USDG / WETH (decimals = 18) 转换方程 (`tri_runner.rs` L291–297):
  $$\text{grid}_{\text{WETH}}(t) = \lfloor \frac{t}{\text{eth\_price}} \times 10^{18} \rfloor \quad (\text{隐含假定 } P_{\text{WETH}} \equiv P_{\text{ETH}})$$
  采用 IEEE 754 `f64` 浮点数计算后通过 `f64_to_u256_floor` 向下取整。

### 2.2 原生 Gas 折算入基础代币 (`gas_cost_in_base`) 与 Rust Ties-Away 机制
- USDG 折算方程 (`tri_runner.rs` L301–303):
  $$\text{gas\_usd} = \left(\frac{\text{median\_gas\_3leg} \times \text{base\_fee\_wei}}{10^{18}}\right) \times \text{eth\_price}$$
  $$\text{gas\_cost\_in\_base}_{\text{USDG}} = \text{U256::from}((\text{gas\_usd} \times 10^6).\text{round}() \text{ as u64})$$

> **Rust f64 舍入 vs Python 原生 round 差异说明**:
> - Rust 中 `f64::round()` 遵循 **Round Half Away From Zero (ties-away)**，即 $0.5 \to 1.0, 1.5 \to 2.0$。
> - Python 中内置 `round()` 遵循 **Round Half To Even (banker's rounding)**，即 $0.5 \to 0, 1.5 \to 2$。
> - **具名 Ties 测试实测**: 当 $\text{median\_gas\_3leg} = 1, \text{base\_fee\_wei} = 200,000,000, \text{eth\_price} = 2500$ 时：
>   $$\text{gas\_usd} \times 10^6 = \frac{1 \times 2 \times 10^8}{10^{18}} \times 2500 \times 10^6 = 0.5$$
>   - Python `round(0.5) == 0`
>   - Rust `(0.5f64).round() as u64 == 1`
> - 本工具实现了有界非负 Rust 舍入模拟器 `rust_f64_round_half_away()`，对饱和边界（$\ge 2^{64}-1$ 饱和至 $2^{64}-1$、NaN/负数饱和至 0）予以严格约束，确保与引擎行为一致。

- WETH 折算方程 (`tri_runner.rs` L305–307):
  $$\text{gas\_wei} = \text{median\_gas\_3leg} \times \text{base\_fee\_wei}$$
  $$\text{gas\_cost\_in\_base}_{\text{WETH}} = \text{gas\_wei}$$
  *假定追踪*: 源码直接将原生 ETH 的消耗数量 (`gas_wei`) 赋值给 WETH，未考虑 WETH/ETH 折溢价。

### 2.3 辅助商函数与大整数精度
- 源码 `cpython_int_div_signed` (`rh_quote/src/types.rs` L275–330):
  针对大整数除以 `u64`，内部通过 $512$ 位长整数移位、除法与尾数粘滞位（sticky bit）模拟了 CPython 的精确长整除算法。
- **与 Python 原生除法对应性**:
  在 Python 3 中，针对原生大整数调用 `units / denom` 会由底层 CPython `long_truediv` 执行精确长除并舍入至 53 位尾数浮点数，这与 Rust 的 `cpython_int_div_signed` 设计完全一致。但若直接盲目调用 `float(units) / denom`，将在除法前将 `units` 截断，导致大整数精度损失。
- **Fraction 地板舍入要求**:
  对 `fractions.Fraction` 进行向下取整时，必须严格使用纯整数运算 `f.numerator // f.denominator`，禁止使用 `math.floor(float(f))` 破坏大整数精度。

---

## 3. 精度损失事实澄清与假设追踪

### 3.1 浮点精度损失事实澄清
- **修正前述谬误**: “任何大于 $2^{53}$ 的数都会丢失精度”是**不成立**的。
- **客观事实**: IEEE 754 双精度浮点数（`f64`）拥有 53 位有效尾数位（含隐藏位）。对于大于 $2^{53}$ 的大整数，只要其有效二进制位宽跨度不超过 53 位（例如精确的 2 的幂次 $2^{54}, 2^{60}$，或最低有效位为 $0$ 的特定整倍数），浮点数依然能够**完全精确无损地表示**（如单元测试验证 $2^{54} = 18014398509481984$ 转为浮点再转整型数值完全一致）。
- 仅当整数的有效二进制位宽跨度超过 53 bits（例如 $2^{53} + 1 = 9007199254740993$）时，直接转为浮点数才会丢失最低有效位精度。

### 3.2 引擎假设追踪
1. **$P_{\text{USDG}} \equiv 1.0 \text{ USD}$**:
   此项纯系**引擎内部硬编码假定 (Engine Assumption)**，绝非发行方兑付能力或即时赎回的链上证明 (Not source evidence of issuer redemption)。代码中未接入预言机，历史二进制状态未知 (`codecheckedsourcebinaryUNKNOWN`)，历史实际价格获取器未知 (`Needgetterscurrentprioryears pricesUNKNOWN`)。
2. **$P_{\text{WETH}} \equiv P_{\text{ETH}}$**:
   引擎假设二者等价且兑换摩擦为 0。

### 3.3 同代币 Gross vs 跨币种 Net
- **同代币物理量 Gross ($\Delta \text{base} = \text{amount\_out} - \text{amount\_in}$)**:
  在首尾代币闭合的前提下，$\Delta \text{base}$ 纯粹是链上同质资产物理数量的净增量，与外部价格无关。
- **跨资产财务净额 Net**:
  必须引入原生 Gas 扣除与统一计价折算，强依赖于价格假设。

---

## 4. 独立三价格分数模型与符号临界推导

### 4.1 模型定义式
完全采用 `fractions.Fraction`：
- $P_{\text{USDG}}, P_{\text{WETH}}, P_{\text{ETH}}$ 彼此完全独立。
- $\text{grid}_{\text{base}}(t) = \frac{t}{P_{\text{base}}} \times 10^{\text{decimals}}$
- $\text{gas\_usd} = \frac{\text{median\_gas} \times \text{base\_fee\_wei}}{10^{18}} \times P_{\text{ETH}}$
- $\text{gas\_cost\_in\_base} = \frac{\text{gas\_usd}}{P_{\text{base}}} \times 10^{\text{decimals}}$
- $\text{net\_usd} = \text{gross\_usd} - \text{gas\_usd}$

### 4.2 符号反转临界阈值代数推导
对于 USDG 交易：
- 源码净利润: $\text{net\_usd}^{\text{src}} = \frac{\text{gross\_raw}}{10^6} \times 1.0 - \text{gas\_usd}$
- 独立模型实际净利润: $\text{net\_usd}^{\text{frac}} = \frac{\text{gross\_raw}}{10^6} \times P_{\text{USDG}} - \text{gas\_usd}$
- **临界脱锚比率**:
  $$P_{\text{USDG}}^{\text{crit}} = \frac{\text{gas\_usd}}{\text{gross\_raw} / 10^6}$$
- **判定边界准则**:
  1. **False Positive (假正)**: **仅当** $\text{net\_usd}^{\text{src}} > 0$ 且 $\text{net\_usd}^{\text{frac}} < 0$ 时，才构成假正误判；
  2. **Actual Net Zero (净额归零)**: 当 $P_{\text{USDG}} = P_{\text{USDG}}^{\text{crit}}$ 时，$\text{net\_usd}^{\text{frac}} = 0$，此时实际净利润为零，**不能判定为 loss**；
  3. **退化隔离**: 若 $\text{gross\_raw} \le 0$，分母 $\le 0$，判定标为 `DEGENERATE` 并剔除出总裁决。

---

## 5. 有界注入夹具实验结果 (Injected Bounded Fixtures)

> 注: 所有测试夹具均为注入合成夹具，非历史实际执行数据。

基准参数: $\text{median\_gas\_3leg} = 180,000, \text{base\_fee\_wei} = 100,000,000 \ (0.1 \text{ gwei}), P_{\text{ETH}} = 2500 \implies \text{gas\_usd} = 0.045 \text{ USD}$。

### 5.1 网格尺寸畸变测量 ($t = 30 \text{ USD}$)
采用 `correct_floor = f.numerator // f.denominator` 精确计算：
| $P_{\text{USDG}}$ | 源码 raw base | 正确模型 raw base (Fraction) | 整数取整 Floor | 绝对偏差 | 相对偏差 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 0.80 | 30,000,000 | 37,500,000 | 37,500,000 | -7,500,000 | -20.00% |
| 0.90 | 30,000,000 | 100,000,000/3 | 33,333,333 | -3,333,333 | -10.00% |
| 0.95 | 30,000,000 | 600,000,000/19 | 31,578,947 | -1,578,947 | -5.00% |
| 0.98 | 30,000,000 | 1,500,000,000/49 | 30,612,244 | -612,244 | -2.00% |
| 1.00 | 30,000,000 | 30,000,000 | 30,000,000 | 0 | 0.00% |
| 1.05 | 30,000,000 | 200,000,000/7 | 28,571,428 | +1,428,571 | +5.00% |

### 5.2 损益符号反转测试
- **USDG 边缘微利档位** ($\text{gross\_raw} = 46,000 \text{ raw} = 0.046 \text{ USDG}$):
  - 源码计算: $\text{gross\_usd} = 0.046, \text{net\_usd} = +0.001 > 0$（源码判定盈利）
  - 临界价格: $P_{\text{USDG}}^{\text{crit}} = \frac{0.045}{0.046} \approx 0.97826$
  - 测量结果:
    - 当 $P_{\text{USDG}} = 0.80, 0.90, 0.95$ 时，$\text{net\_usd}^{\text{frac}} < 0$，发生 **False Positive**；
    - 在 16 组注入测试用例中检测到 3 组正负反转，反转发生率为 18.75%。
- **WETH 边缘微利档位** ($\text{gross\_raw} = 1.84 \times 10^{13} \text{ raw}$):
  - 源码计算: $\text{net\_usd} = +0.001 > 0$
  - 临界折价率: $\text{Ratio}^{\text{crit}} \approx 0.97826$
  - 测量结果:
    - 当折价率为 0.90, 0.95 时发生 False Positive；
    - 在 12 组注入测试用例中检测到 2 组正负反转，反转发生率为 16.67%。

---

## 6. 历史 56354 原始记录数据集审计

审计目标: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T025_run4_tri_decisions.jsonl`

### 审计数据表
| 指标 | 统计值 | 状态 | 判定依据 |
| :--- | :--- | :--- | :--- |
| 数据集总记录数 | 56,354 | 已审计 | 逐行扫描 |
| `state_complete = True` 笔数 | 1,144 | 已统计 | 占比 2.03% |
| `state_incomplete = False` 笔数 | 55,210 | 已统计 | 占比 97.97% |
| 包含 `eth_price` 快照记录数 | 0 | 缺失 | 记录体未包含有效价格快照 |
| 包含 `P_USDG` / `P_WETH` 市场快照数 | 0 | 缺失 | 引擎完全写死假定 |
| **脱锚对历史决策实际影响笔数** | **UNKNOWN** | **未知** | **单纯价格字段存在无法证明实际影响笔数，缺乏实际历史执行快照** |

---

## 7. 判据退化检测与动态拼装总裁决

### 7.1 判据退化防护
当 $\text{gross\_raw} \le 0$ 时，临界阈值推导显式输出 `status: DEGENERATE` 并从总裁决中剥离。

### 7.2 动态拼装总裁决
```text
退化排除: 无退化指标混入总裁决。
测试验证表明源码假定与参数修正存在明确代数差异（最大尺寸相对偏差 20.00%）。
USDG脱锚测试中，在 16 组测试参数中发生 3 组损益正负符号反转，反转发生率为 0.1875 (18.75%)；
WETH折价测试中，在 12 组测试参数中发生 2 组损益正负符号反转，反转发生率为 0.1667 (16.67%)。
历史数据集 56354 笔记录中缺乏价格快照 (records_with_eth_price=0)，脱锚与折价历史实际影响笔数严格判定为 UNKNOWN，禁止伪造估值。
```


二级更正：受管worker已done0后，标准库Rust参考程序实际证实旧floor(f+0.5)在f=4503599627370497时错误加1。已小修f>=2**52直接保留其整数值，并新增具名回归；参考程序是标准f64行为证据，不是rh_engine完整编译。固定价格注入不能作为历史亏损或我方利润证明。
