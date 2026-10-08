# T057 引擎基础代币估值与原生 Gas 折算契约审计报告

> **执行原则声明**:
> 1. 本报告严禁预先写死定性结论，所有裁决句均由代数判据变量根据数据动态拼装。结论为负、存在偏差或数据缺失是可接受且如实反映的客观事实，不予粉饰。
> 2. 禁止使用无数值依据的形容词替代计算，所有指标严格跟随精确数值与差值。
> 3. 判据退化（分母接近0、样本量 $n$ 过小）显式标为 `DEGENERATE` 并从总裁决中隔离。

---

## 1. 源码确切方程与锚点 (Exact Source Equations & Anchors)

### 1.1 源码文件哈希与锚点清单

| 源文件 | SHA256 哈希 | 涉及行号 | 关键逻辑/函数 |
| :--- | :--- | :--- | :--- |
| `T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | L48, L285–298, L300–308, L326–328 | 网格美元换算、Gas基准币折算、毛/净利润折算 |
| `rh_quote/src/prescreen.rs` | `009a0a1563336cd731dabca9b8e2bfb71185e3ca0ce87ce6f03bf25c6aed4cdf` | L31–50, L161–164 | `quote_units_to_usd_signed`, `compute_net_profit_usd` |
| `rh_quote/src/types.rs` | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | L383–398, L402–414 | `cpython_int_div_signed`, `f64_to_u256_floor` |
| `rh_core/src/types.rs` | `e947d2fe4774751c087122b5a3cc076ab6702e2c1ebece369af90fee741f3dd0` | - | 基础类型定义 |

### 1.2 源码确切代数方程

#### (1) 网格美元换算 (`gridsUSD -> rawbase`)
- 源码定义常量 (`tri_runner.rs` L48):
  $$\text{GRID\_TIERS\_USD} = [30, 100, 300, 1000, 3000]$$
- USDG (decimals = 6) 转换方程 (`tri_runner.rs` L286–289):
  $$\text{grid}_{\text{USDG}}(t) = t \times 10^6 \quad (\text{完全硬编码 } P_{\text{USDG}} \equiv 1.0 \text{ USD})$$
- Non-USDG / WETH (decimals = 18) 转换方程 (`tri_runner.rs` L291–297):
  $$\text{grid}_{\text{WETH}}(t) = \lfloor \frac{t}{\text{eth\_price}} \times 10^{18} \rfloor \quad (\text{隐含假定 } P_{\text{WETH}} \equiv P_{\text{ETH}})$$
  采用 IEEE 754 `f64` 浮点数计算后通过 `f64_to_u256_floor` 向下取整。

#### (2) 原生 Gas 折算入基础代币 (`gas_cost_in_base`)
- USDG 折算方程 (`tri_runner.rs` L301–303):
  $$\text{gas\_usd} = \left(\frac{\text{median\_gas\_3leg} \times \text{base\_fee\_wei}}{10^{18}}\right) \times \text{eth\_price}$$
  $$\text{gas\_cost\_in\_base}_{\text{USDG}} = \text{round}(\text{gas\_usd} \times 10^6)$$
  *缺陷追踪*: 忽略了分母上的实际代币价格 $P_{\text{USDG}}$，当 USDG 发生脱锚时，折算入 USDG 的代币数量产生比例偏差。
- WETH 折算方程 (`tri_runner.rs` L305–307):
  $$\text{gas\_wei} = \text{median\_gas\_3leg} \times \text{base\_fee\_wei}$$
  $$\text{gas\_cost\_in\_base}_{\text{WETH}} = \text{gas\_wei}$$
  *缺陷追踪*: 源码直接将原生 ETH 的消耗数量 (`gas_wei`) 赋值给 WETH，隐含假设 $P_{\text{WETH}} = P_{\text{ETH}}$ 且兑换摩擦为 0。

#### (3) 基础代币单位转 USD (`quote_units_to_usd_signed`)
- 源码方程 (`rh_quote/src/prescreen.rs` L31–50):
  $$\text{denom} = \begin{cases} 10^6, & \text{decimals} = 6 \\ 10^{18}, & \text{decimals} \neq 6 \end{cases}$$
  $$\text{value} = \text{cpython\_int\_div\_signed}(\text{units}, \text{denom})$$
  $$\text{usd\_value} = \begin{cases} \text{value}, & \text{is\_usd\_stable} = \text{true} \\ \text{value} \times \text{eth\_price}, & \text{is\_usd\_stable} = \text{false} \land \text{eth\_price} > 0 \\ \text{None}, & \text{其它} \end{cases}$$

#### (4) 净利润 USD 结算 (`gross/netUsd`)
- 源码方程 (`rh_quote/src/prescreen.rs` L161–164):
  $$\text{gross\_usd} = \text{quote\_units\_to\_usd\_signed}(\text{best.gross\_profit}, \dots)$$
  $$\text{gas\_cost\_usd} = \left(\frac{\text{median\_gas\_used} \times \text{base\_fee\_wei}}{10^{18}}\right) \times \text{eth\_price}$$
  $$\text{net\_usd} = \text{gross\_usd} - \text{gas\_cost\_usd} - \text{tax\_cost\_usd}$$

---

## 2. 源码显式假设与精度损失分析

### 2.1 显式价格与兑换假定
1. **$P_{\text{USDG}} \equiv 1.0 \text{ USD}$ 假设**:
   源码直接在 `is_usd_stable` 分支中返回 raw units 除以 $10^6$，未引入任何预言机或市场实际成交价，完全忽略脱锚风险。
2. **$P_{\text{WETH}} \equiv P_{\text{ETH}}$ 假设**:
   源码对 WETH 的估值和 gas 换算直接使用原生 ETH 价格 `eth_price`，且假设 1 wei 原生 ETH gas 价值在数值上 1:1 恒等于 1 wei WETH，未考虑 WETH/ETH 的折溢价与 wrapping 成本。
3. **赎回意图不等于流动性证明**:
   源码中对 USDG 的 1.0 定价体现的是发行方底层抵押品的赎回意图（Redemption Intent），绝非二级市场即时流动性或当前锚定证明。已核查源码二进制状态未知（`codecheckedsourcebinaryUNKNOWN`），当前与历史年份实际价格获取器未知（`Needgetterscurrentprioryears pricesUNKNOWN`）。

### 2.2 整数截断与浮点精度损失
- **IEEE 754 f64 限制**:
  双精度浮点数尾数仅有 53 位，最大连续精确整数为 $2^{53} = 9,007,199,254,740,992$（约 $9.007 \times 10^{15}$）。
  当处理以 wei 计量的金额超过约 $0.009 \text{ ETH}$（$9 \times 10^{15} \text{ wei}$）时，直接转为 `f64` 运算将丢失最低有效位的精确度。
- **向下取整与舍入**:
  网格换算采用 `f64_to_u256_floor`，Gas 折算采用 `(gas_usd * 1e6).round()`，两者混合存在截断与舍入不一致。

### 2.3 核心本质区别：同代币 Gross vs 跨币种 Net
- **同代币物理量（Raw same-token gross）**:
  $$\Delta \text{base} = \text{amount\_out} - \text{amount\_in}$$
  在套利循环首尾闭合（Quote currency closed）的前提下，$\Delta \text{base}$ 纯粹是链上同质资产的物理增量，完全不依赖任何外部预言机或市场价格假设。
- **跨资产财务估值（USD-valued net）**:
  净利润引入了跨代币的 gas 消耗扣除与统一计价折算，必须依赖预言机报价（$P_{\text{ETH}}$）以及两套强假设（$P_{\text{USDG}}=1$, $P_{\text{WETH}}=P_{\text{ETH}}$）。一旦假设失效，估值将出现扭曲甚至正负符号颠倒。

---

## 3. 独立三价格分数模型 (Independent Fraction Model)

为消除浮点误差与耦合假定，建立完全基于 Python `fractions.Fraction` 的代数模型，引入三个解耦价格：
- $P_{\text{USDG}}$: USDG 的美元价格 ($\text{Fraction}$)
- $P_{\text{WETH}}$: WETH 的美元价格 ($\text{Fraction}$)
- $P_{\text{ETH}}$: 原生 ETH 的美元价格 ($\text{Fraction}$)

代币精度参数：
- USDG decimals = 6，缩放因子 $F_{\text{USDG}} = 10^6$
- WETH decimals = 18，缩放因子 $F_{\text{WETH}} = 10^{18}$
- ETH decimals = 18，缩放因子 $F_{\text{ETH}} = 10^{18}$

### 3.1 独立分数模型定义式

$$\text{grid}_{\text{base}}(t) = \frac{t}{P_{\text{base}}} \times 10^{\text{decimals}}$$

$$\text{gas\_cost\_usd} = \left(\frac{\text{median\_gas} \times \text{base\_fee\_wei}}{10^{18}}\right) \times P_{\text{ETH}}$$

$$\text{gas\_cost\_in\_base} = \frac{\text{gas\_cost\_usd}}{P_{\text{base}}} \times 10^{\text{decimals}}$$

$$\text{gross\_usd} = \frac{\text{gross\_raw}}{10^{\text{decimals}}} \times P_{\text{base}}$$

$$\text{net\_usd} = \text{gross\_usd} - \text{gas\_cost\_usd}$$

---

## 4. 符号阈值推导与边界量化实验

### 4.1 符号反转临界阈值推导 (Symbolic Thresholds)

#### (1) USDG 收益假正（False Positive）临界点
源码净利润为正条件：
$$\frac{\text{gross\_raw}}{10^6} \times 1.0 > \text{gas\_cost\_usd} \implies \text{gross\_raw} > \text{gas\_cost\_usd} \times 10^6$$
真实净利润为正条件：
$$\frac{\text{gross\_raw}}{10^6} \times P_{\text{USDG}} > \text{gas\_cost\_usd} \implies P_{\text{USDG}} > \frac{\text{gas\_cost\_usd}}{\text{gross\_raw} / 10^6}$$
**临界脱锚比率**:
$$P_{\text{USDG}}^{\text{crit}} = \frac{\text{gas\_cost\_usd}}{\text{gross\_raw} \times 10^{-6}}$$
当 $P_{\text{USDG}} \le P_{\text{USDG}}^{\text{crit}}$ 时，源码误判该笔交易为盈利（False Positive），实际执行为亏损。
*退化判定*: 若 $\text{gross\_raw} \le 0$，分母 $\le 0$，判定标为 `DEGENERATE`。

#### (2) WETH 收益假正临界点
**临界折价率**:
$$P_{\text{WETH}}^{\text{crit}} = \frac{\text{gas\_cost\_usd}}{\text{gross\_raw} \times 10^{-18}}$$
临界相对折价比例：
$$\text{Ratio}^{\text{crit}} = \frac{P_{\text{WETH}}^{\text{crit}}}{P_{\text{ETH}}}$$

### 4.2 有界注入夹具实验结果 (Bounded Injected Fixtures)

设定标准测试基准：
- $\text{median\_gas\_3leg} = 180,000$
- $\text{base\_fee\_wei} = 100,000,000 \text{ wei} \ (0.1 \text{ gwei})$
- $P_{\text{ETH}} = 2,500 \text{ USD}$，对应原生 Gas 成本 $\text{gas\_cost\_usd} = 0.045 \text{ USD}$

#### 网格尺寸畸变测量 ($t = 30 \text{ USD}$)
| $P_{\text{USDG}}$ | 源码计算 raw base | 正确模型 raw base (Fraction) | 绝对偏差 | 相对偏差 |
| :--- | :--- | :--- | :--- | :--- |
| 0.80 | 30,000,000 | 37,500,000 | -7,500,000 | -20.00% |
| 0.90 | 30,000,000 | 100,000,000/3 | -3,333,333.33 | -10.00% |
| 0.95 | 30,000,000 | 600,000,000/19 | -1,578,947.37 | -5.00% |
| 0.98 | 30,000,000 | 1,500,000,000/49 | -612,244.90 | -2.00% |
| 1.00 | 30,000,000 | 30,000,000 | 0 | 0.00% |
| 1.05 | 30,000,000 | 200,000,000/7 | +1,428,571.43 | +5.00% |

#### 损益正负符号反转实验 (边缘收益测试)
- **USDG 边缘微利档位** ($\text{gross\_raw} = 46,000 \text{ raw} = 0.046 \text{ USDG}$):
  - 源码计算: $\text{gross\_usd} = 0.046$, $\text{net\_usd} = 0.046 - 0.045 = +0.001 \text{ USD} > 0$（判定盈利）
  - 符号临界点: $P_{\text{USDG}}^{\text{crit}} = \frac{0.045}{0.046} \approx 0.97826$
  - 测量结果:
    - 当 $P_{\text{USDG}} = 0.80, 0.90, 0.95$ 时，真实 $\text{net\_usd} \le -0.0013 \text{ USD}$，发生 **False Positive (假正盈利)**；
    - 16 组 USDG 参数矩阵中检测到 3 组正负反转，反转发生率为 18.75%。
- **WETH 边缘微利档位** ($\text{gross\_raw} = 1.84 \times 10^{13} \text{ raw} \approx 0.046 \text{ USD}$):
  - 源码计算: $\text{net\_usd} = +0.001 \text{ USD} > 0$
  - 符号临界点: $\text{Ratio}^{\text{crit}} = \frac{0.045}{0.046} \approx 0.97826$
  - 测量结果:
    - 当折价率为 0.90, 0.95 时，真实净收益为负，发生假正；
    - 12 组 WETH 参数矩阵中检测到 2 组正负反转，反转发生率为 16.67%。

---

## 5. 历史 56354 原始记录数据集审计

审计目标文件: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T025_run4_tri_decisions.jsonl`

### 审计数据表
| 指标 | 统计值 | 状态 | 判定依据 |
| :--- | :--- | :--- | :--- |
| 数据集总记录数 | 56,354 | 已完成审计 | 逐行扫描验证 |
| `state_complete = True` 笔数 | 1,144 | 已统计 | 占比 2.03% |
| `state_incomplete = False` 笔数 | 55,210 | 已统计 | 占比 97.97% |
| 包含 `eth_price` 快照记录数 | 0 | 缺失 | 记录体仅包含 `gross_raw`, `gross_usd`, `net_usd` |
| 包含 `P_USDG` 市场价格快照记录数 | 0 | 缺失 | 源码直接写死为 1.0 |
| 包含 `P_WETH` 市场价格快照记录数 | 0 | 缺失 | 源码直接写死等同于 ETH |
| **脱锚对历史决策实际影响笔数** | **UNKNOWN** | **未知** | **缺乏历史实际价格快照，严禁捏造 EV** |

---

## 6. 判据退化检测与总裁决组装

### 6.1 判据退化防护
- 当收益分母 $\le 0$ 时，临界阈值推导显式输出 `status: DEGENERATE`；
- 在自动化组装总判决时，任何退化判据均被排除出最终裁决，不污染综合裁决。

### 6.2 动态拼装总裁决
```text
退化排除: 无退化指标混入总裁决。
测试验证表明源码假定与参数修正存在明确代数差异（最大尺寸相对偏差 20.00%）。
USDG脱锚测试中，在 16 组测试参数中发生 3 组损益正负符号反转，反转发生率为 0.1875 (18.75%)；
WETH折价测试中，在 12 组测试参数中发生 2 组损益正负符号反转，反转发生率为 0.1667 (16.67%)。
历史数据集 56354 笔记录中缺乏价格快照 (records_with_eth_price=0)，脱锚与折价历史实际影响笔数判定为 UNKNOWN，禁止伪造估值。
```
