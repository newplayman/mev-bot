# T006e 离线精确条件喷洒成本与 EV 评估模型 (ops/tri3)

## 1. 概述与核心准则

本模块为 **T006e** 任务的离线精确成本评估组件，专注于建立高精度（`Decimal`/`Fraction`）的条件喷洒期望值（Conditional Spray EV）模型：
1. **第一性原理与零写死原则（Rule 1）**：脚本与报告中禁止预先写死任何定性结论句子；所有结论与判决均由判据变量、计算差值与状态码动态拼接装配。结论为负是可接受且符合预期的客观事实，绝不粉饰。
2. **禁止用形容词替代计算（Rule 2）**：严禁使用“一致”、“印证”、“接近”、“优于”、“充裕”、“稳健”等定性形容词替代数值。所有对比必须紧跟数值与确定差值。若无法进行折算，必须显式标注 `无法折算，原因是 X`。
3. **判据退化自检与隔离（Rule 3）**：当分母接近 0（如胜率 $w=0$ 或每小时尝试数 $A=0$）或样本量过小时，显式标记 `status: DEGENERATE`，并给出退化原因，严格排除出总判决。

---

## 2. 事实输入与精确来源核验

### 2.1 链上实盘基准源：P4 第一轮复盘
- **来源文件**：`ops/rusthot/P4_ROUND1_SUMMARY_CN.md`
- **文件 SHA256**：`7949baaf32f2dda2fee3ae60efe42481db133fe819af8f0ec437b709badf548f`
- **精确行号与数值核验**：
  - **发单总数**：Line 11 表格行 `| 发单 | 26 | 25 |` $\rightarrow$ 样本量 $n = 26$。
  - **总 gas 费用**：Line 16 表格行 `| gas 费用（wei） | 37,087,094,120,000 | 36,153,791,684,000 |` $\rightarrow$ 全轮总消耗 $37,087,094,120,000\text{ wei}$。
  - **文本确认**：Line 18 `全轮 gas 成本 0.000037087094120000 ETH；策略实际成交毛收入为 0，已确认的执行净现金流为 −0.000037087094120000 ETH。`
  - **真实平均单笔成本（Skip Fee）**：
    $$\text{mean\_fee\_wei} = \frac{37,087,094,120,000}{26} = 1,426,426,696,923.076923076923077\text{ wei}$$
    $$\text{mean\_fee\_eth} = \frac{\text{mean\_fee\_wei}}{10^{18}} \approx 1.426426696923 \times 10^{-6}\text{ ETH}$$

### 2.2 用户预估基准场景（独立对照）
- **数值**：`userapprox = 9.3e-7 ETH` = $930,000,000,000\text{ wei}$。
- **与 P4 真实值差值**：
  $$\text{差值} = 1.426426696923 \times 10^{-6} - 0.93 \times 10^{-6} = +0.496426696923 \times 10^{-6}\text{ ETH}$$
  比值：$\frac{1.426426696923 \times 10^{-6}}{0.93 \times 10^{-6}} \approx 1.5338$（P4 真实费率较用户预估高出 $53.38\%$）。

---

## 3. 数学模型与核心公式推导

### 3.1 核心净收益公式
$$\text{net/h} = \text{wins/h} \times \text{netwinningaftergas} - \text{skips/h} \times \text{skipfee} - \text{reverts/h} \times \text{revertfee} - \text{unknownothercost}$$

其中各项严格定义如下：
- $\text{attempts/h}$：每小时发单尝试次数。
- $w$：胜率（$\text{winrate} \in [0.001, 0.01, 0.1]$）。
- $r$：revert 比例（依据 P4 实盘 26 笔 0 revert 证据，基准设 $r = 0$）。
- $\text{wins/h} = \text{attempts/h} \times w$。
- $\text{reverts/h} = \text{attempts/h} \times r = 0$。
- $\text{skips/h} = \text{attempts/h} \times (1 - w - r)$。
- **Winning net basis（获胜净额基准）**：
  已扣除获胜交易自身 gas（`alreadygas`）：
  $$\text{netwinningaftergas} = \text{gross\_winning} - \text{successfulfee}$$
  **严禁双重扣除（cannot doublecount winning fee）**。
- **Skip 成本与未量化成本**：
  链上 skip 交易消耗仅反映了已确认 gas 费用。资金占用成本、库存风险、再平衡成本与未捕获机会成本目前标记为 `unknownothercost: UNKNOWN (NOT free)`，严禁视为 0 或免费。

### 3.2 条件保本毛利（Break-Even Gross Profit per Winning TX）推导
设 $\text{net/h} = 0$，在 $\text{unknownothercost} \ge 0$ 的下界约束下：
$$\text{wins/h} \times (\text{gross\_winning} - \text{successfulfee}) = \text{skips/h} \times \text{skipfee} + \text{reverts/h} \times \text{revertfee}$$
$$\text{required\_net\_winning\_eth} = \frac{(1 - w - r) \times \text{skipfee} + r \times \text{revertfee}}{w}$$
$$\text{required\_gross\_winning\_eth} = \text{required\_net\_winning\_eth} + \text{successfulfee}$$

当 $r = 0$ 时：
$$\text{required\_net\_winning\_eth} = \frac{1 - w}{w} \times \text{skipfee}$$
$$\text{required\_gross\_winning\_eth} = \frac{1 - w}{w} \times \text{skipfee} + \text{successfulfee}$$

> **重要边界提示**：胜者真实 ETH 利润未知（`Winner ETHprofit unknown`），因此该模型计算出的毛利仅构成在纯链上 gas 维度的**必要条件保本门槛（下界）**，绝不等于策略自带正期望值（not ownEV），亦不武断判定为普遍负期望值（not universal negative）。

---

## 4. 网格测算结果矩阵

### 4.1 胜率与所需单笔获胜毛利对照（Gas 下界）

假设 $\text{successfulfee} = \text{skipfee}$（基准显式假设）：

| 胜率 $w$ | 需弥补跳过单数 $\frac{1-w}{w}$ | P4 实盘费率所需净额 (ETH) | P4 实盘所需毛利 (ETH) | 用户预估所需毛利 (ETH) | 毛利差值 (ETH) | 相对比例 |
|---|---:|---:|---:|---:|---:|---:|
| **0.001 (0.1%)** | 999 | 0.0014250003 | **0.0014264267** | **0.0009300000** | +0.0004964267 | 1.5338x |
| **0.01 (1.0%)** | 99 | 0.0001412162 | **0.0001426427** | **0.0000930000** | +0.0000496427 | 1.5338x |
| **0.1 (10.0%)** | 9 | 0.0000128378 | **0.0000142643** | **0.0000093000** | +0.0000049643 | 1.5338x |

### 4.2 发单频率网格每小时 Gas 损耗（纯 Skip 极端情境）

在零胜率或极限全跳过情况下，不同尝试频率（attempts/h）下的每小时纯 Gas 支出：

| 尝试频率 attempts/h | P4 费率每小时消耗 (ETH/h) | 用户预估消耗 (ETH/h) | 每小时差值 (ETH/h) |
|---|---:|---:|---:|
| **60** | 0.0000855856 | 0.0000558000 | +0.0000297856 |
| **600** | 0.0008558560 | 0.0005580000 | +0.0002978560 |
| **3,600** | 0.0051351361 | 0.0033480000 | +0.0017871361 |
| **14,400 (每块1单)** | **0.0205405444** | **0.0133920000** | **+0.0071485444** |
| **36,000** | 0.0513513611 | 0.0334800000 | +0.0178713611 |

> [!NOTE]
> 在每块 1 单（14,400 块/小时，Arbitrum 0.25s 出块基准）的高频喷洒下，单日纯 Skip 消耗达：
> - P4 真实费率：$0.02054054 \times 24 = 0.492973\text{ ETH/天}$；
> - 用户预估费率：$0.013392 \times 24 = 0.321408\text{ ETH/天}$；
> - 单日差值：$+0.171565\text{ ETH/天}$。

---

## 5. 异构数据源与时间窗口边界警示

### 5.1 区块产生速率源（Block Rate Source）
- 若同级 `T006e_inventory/inventory_summary.json` 尚未就绪，脚本依据无阻塞原则，记录 `missing_input`，并启用动态参数 `--blocks` 与 `--duration`（默认采用 Arbitrum 典型基准 14,400 块 / 3,600 秒）。
- 若检测到 `duration_seconds <= 0`，立即触发 `DEGENERATE` 判据退化防护。

### 5.2 对手 20 小时基准隔离（Opponent 20h Basis）
- **事实声明**：对手 20 小时累计样本与 P4 实盘观测窗口（约 1.6 小时，26 单）在时间跨度上存在巨大错配（时长比达 $12.5:1$）。
- **换算禁止**：`无法折算，原因是 对手样本跨度为20h，而P4实际观测窗口约为1.6h，时间窗口不匹配且活跃度分布异构，严禁将对手样本总数除以P4时长或直接混用除数。`
- **ETH/USD 折算**：不预设当前币价假设；仅当用户主动指定可选参数 `--eth-usd` 时方进行美元估值折算，否则输出 `inconvertible_usd_reason`。

---

## 6. 产物与复验方法

- **模型脚本**：`tools/chain_census/t006e_cost.py`
- **单元测试**：`test_t006e_cost.py`
- **输出数据**：
  - `../mev-bot-artifacts/ops/t2/census/T006e_cost/t006e_cost_model.json`
  - `../mev-bot-artifacts/ops/t2/census/T006e_cost/t006e_cost_summary.json`
- **复验命令**：
  ```bash
  # 运行单元测试
  python3 -m pytest test_t006e_cost.py -v

  # 运行离线模型计算并导出结果
  python3 tools/chain_census/t006e_cost.py --out-dir "../mev-bot-artifacts/ops/t2/census/T006e_cost"
  ```
