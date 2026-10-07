> 二级验收更正：下文 worker 原报告为原始交付记录，任何原裁决措辞不作最终结论。T008a 的费率→tickSpacing表（含2500→50）仅是条件几何假设，未经本批链上认证；最近可初始化边界也不代表实际已初始化tick。Swap事件L不能排除后续Mint/Burn，实际有限执行EV全部UNKNOWN，文件存在不能变成证明。T008c没有资产源码输入，已证候选0不是已证路线不存在；38个周期资产保持UNKNOWN。T008d实际最多20次RPC（含初末head），只有初末head，未逐调用测head/未做重组核对；块头缺失不算可读，1s/90s预算不可放宽。实际结果与主验见artifacts/ops/t2/census/REPORT-T008*.md。

# T008a 有限尺寸非跨界确定性界限模型研究报告

## 1. 独立假说与问题定义

- **独立假说陈述**：
  在恒定流动性双池套利几何中，通过费用调整后的无穷小边际诊断（fee-adjusted infinitesimal diagnostic passed），在**严格不跨越最近允许的已初始化 tick spacing 边界（WITHOUT crossing nearest allowed initialized tick spacing boundary）**的保守约束下，是否蕴含正的有限尺寸套利利润（positive finite-size profit）？
- **负面结论接受准则**：
  科研准则明确定义：结论为负是可接受、甚至预期的科学结果，严禁任何形式的粉饰与过度外推。若由于整数截断损失（integer rounding truncation）、价格冲击（price impact）或深度受限导致有限规模利润为零或负数，必须如实记录数值。
- **与 T006/T007 的边界隔离**：
  本任务属于纯理论几何与确定性界限模型，独立于 T006 严格因果拆分任务，**绝对不得将 T006a 标记为完成**。本模型所测算出的条件几何空间不代表实盘已实现利润（realized profit），亦不代表自营预期时薪（our $/h）。

---

## 2. 数学公式与本地源码依据

本模型中所有兑换计算均采用纯整数（Pure Integer）运算，杜绝任何浮点数引入的精度失真。公式与代码严格对标主仓库本地已有 V3 数学实现：
- 核心参考源码：
  - [swapmath.rs](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-finitebounds/rust_fastpath/src/swapmath.rs#L3-L100)（`get_amount0_delta`, `get_amount1_delta`, `get_next_sqrt_price_from_input`, `compute_swap_step`）
  - [tickmath.rs](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-finitebounds/rust_fastpath/src/tickmath.rs#L43-L70)（`get_sqrt_ratio_at_tick`, 20阶位移常数阶梯 `LADDER_CONSTANTS`）

### 2.1 精确价格与边界换算
给定池子当前活跃 tick $t$ 与 tick spacing $ts$：
- 最近下界 tick：$t_{\text{lower}} = \lfloor t / ts \rfloor \cdot ts$
- 最近上界 tick：$t_{\text{upper}} = t_{\text{lower}} + ts$
- 下界价格：$\sqrt{P}_{\min} = \text{getSqrtRatioAtTick}(t_{\text{lower}})$
- 上界价格：$\sqrt{P}_{\max} = \text{getSqrtRatioAtTick}(t_{\text{upper}})$

### 2.2 保守非跨界输入上限（Conservative Non-crossing Bound）
为了确保两腿兑换均处于常数流动性 $L$ 区域、不跨越任何已初始化 tick：
- 在 zeroForOne 方向（输入 token0，价格下降）：
  价格不得跌破 $\sqrt{P}_{\min}$。允许的最大净输入为：
  $$\Delta x_{\max} = \left\lceil \frac{L \cdot (\sqrt{P} - \sqrt{P}_{\min}) \cdot 2^{96}}{\sqrt{P} \cdot \sqrt{P}_{\min}} \right\rceil$$
  扣除整数 pips 费率 $f \in [0, 1000000)$ 后的税前最大输入容量为：
  $$\text{max\_in}_0 = \left\lceil \frac{\Delta x_{\max} \cdot 10^6}{10^6 - f} \right\rceil$$
- 在 oneForZero 方向（输入 token1，价格上升）：
  价格不得涨破 $\sqrt{P}_{\max}$。允许的最大净输入为：
  $$\Delta y_{\max} = \left\lceil \frac{L \cdot (\sqrt{P}_{\max} - \sqrt{P})}{2^{96}} \right\rceil$$
  扣除费率后的税前最大输入容量为：
  $$\text{max\_in}_1 = \left\lceil \frac{\Delta y_{\max} \cdot 10^6}{10^6 - f} \right\rceil$$

### 2.3 状态隔离与缺失处理准则
- **完整 Tick 位图缺失**：因输入数据未提供全量 TickBitmap，任何企图穿越最近 tick spacing 边界的跨界流动性推导均无数据支持，一律裁决为 `UNSUPPORTED_CROSSING` / `UNKNOWN`，严禁外推。
- **状态混合禁止**：缺失状态、流动性 $L \le 0$、费率超出 $[0, 1000000)$ 时，严格返回 `UNKNOWN`，绝不回退至 latest 状态或进行跨块状态混合。
- **新鲜流动性证明缺失**：输入中未提供任何证明证实快照流动性仅由 Swap 产生且未发生 Mint/Burn，因此实际有限执行期望值状态确立为 `actual_finite_ev_status: UNKNOWN`（原因：`MISSING_FRESH_LIQUIDITY_PROOF`）。

---

## 3. 实测数据覆盖率与分类计数

基于真实输入源：
- 基础数据集：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl`（12,403 笔 incumbent 记录）
- 终态数据集：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl`（3,117 笔 endstates 记录）

### 3.1 一级互斥分类统计（严格守恒为 3,117 笔）
- **总处理记录数**：$3,117$ 笔（$100.0\%$）
- **UNKNOWN 状态记录数**：$2,134$ 笔（占比 $2134 / 3117 = 68.463266\%$）
  - 细分原因 1（`MISSING_END_PREV_STATE`）：$1,035$ 笔（占比 $1035 / 3117 = 33.205005\%$）
  - 细分原因 2（`TICK_SPACING_UNKNOWN`）：$1,099$ 笔（占比 $1099 / 3117 = 35.258261\%$，非标准费率池缺乏显式 tickSpacing 元数据）
- **边际无穷小诊断未通过（`INFINITESIMAL_DIAGNOSTIC_FAILED`）**：$222$ 笔（占比 $222 / 3117 = 7.122233\%$）
- **边际无穷小诊断通过（`INFINITESIMAL_DIAGNOSTIC_PASSED`）**：$761$ 笔（占比 $761 / 3117 = 24.414501\%$）

### 3.2 有限尺寸梯队模拟结果（针对 761 笔已通过无穷小样本）
对 761 笔样本在非跨界保守上限内建立 8 档输入阶梯（$[1\%, 5\%, 10\%, 25\%, 50\%, 75\%, 90\%, 99\%]$），并在双代币起点（token0-start 与 token1-start）下进行两腿精确整型兑换模拟：
- **存在正套利利润（`FINITE_POSITIVE_PROFIT`）**：$759$ 笔（分式精确值：$759 / 761$，浮点比率：$0.997372$）
- **无正套利利润（`FINITE_NON_POSITIVE_PROFIT`）**：$2$ 笔（分式精确值：$2 / 761$，浮点比率：$0.002628$）
- **差值分析**：
  - 存在正收益样本与评估总量的差值：$759 - 761 = -2$ 笔；
  - 无法取得正收益的 2 笔样本中，无穷小边际乘积仅微弱大于 1（例如比率介于 $1.00001 \sim 1.00010$），但在有限规模兑换中，由于整数除法向下舍入损耗与两腿深度不对称引发的价格冲击，净利润被完全吞噬，产生零利润或微小整数负差。

---

## 4. 数据队列（Cohort）与资本/可捕获性边界

### 4.1 数据队列分析
- **独立 `(block_number, pair)` Cohort 总数**：$2,728$ 个（覆盖全部 3,117 笔记录）
- **包含多笔交易的重复 Cohort 数**：$283$ 个
- **单笔交易独占的 Cohort 数**：$2,445$ 个
- **独立性约束声明**：同一区块及代币对下的多笔套利交易共享链上池子初始状态，相互之间存在因果排他性，**绝对不可视为独立套利机会**。

### 4.2 理论规模边界与钱包资本边界区分
- **理论规模界限（Theoretical Amount-Bound）**：完全由单 tick 内的流动性深度与最近 tick spacing 几何边界决定；
- **钱包资本边界（Wallet Capital Boundary）**：模型未施加机器人自身代币库存限制；实际捕获受制于机器人实时可用头寸；
- **可捕获性（Our Capturability）**：标为 `UNKNOWN`。本测算不包含私有中继优先级、竞争者抢跑（frontrunning）排挤以及自营打包 Gas 成本；
- **法币换算（USD Conversion）**：由于缺乏链上经过验证的高频外部喂价，**USD 利润严格置为 null**，所有收益保留为原生最小单位（native integer units）。无法折算为 USD 的原因是：未提供与当前块严格同步的高精度外部基准汇率证据。

---

## 5. 判据退化检查与动态裁决装配

### 5.1 判据退化（DEGENERATE）监控
- **退化判定规则**：若评估样本量 $n < 5$ 或分母为 0，显式标为 `DEGENERATE`，必须被排除在总裁决之外；
- **本次实测状态**：本次评估样本量 $n = 761 \ge 5$，`is_degenerate: False`，样本量充足，判据未发生退化。

### 5.2 动态裁决语句装配（禁止硬编码，随数据翻转）
依据 `tools/chain_census/t008_finite_bounds.py` 的判据变量组装逻辑：
```text
VERDICT_AFFIRMATIVE_PARTIAL: 759/761 (0.997372) yielded positive finite profit, while 2/761 (0.002628) yielded non-positive profit
```
- **数据翻转机制**：在单元测试的对抗性变异组（`TestGroup4_AdversarialMutationAndVerdictFlip`）中，当人为注入浅深度对抗样本时，裁决字符串即时自动翻转为 `VERDICT_NEGATIVE: 0/10 (0.0%) yielded positive finite profit...`，系统完全杜绝任何静态写死文本。

---

## 6. 测试集与保留 Fixture 清单

测试文件：[test_t008_finite_bounds.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-finitebounds/test_t008_finite_bounds.py)
测试结果：10 个测试用例全部通过（Ran 10 tests in 0.411s, OK）。
- **Group 1**：Uniswap V3 精确整型位移数学与符号校验；
- **Group 2**：最近 tick spacing 边界区间划分与非跨界截断校验；
- **Group 3**：未提供 fresh liquidity proof 标记 UNKNOWN 与 $n < 5$ 退化剔除机制；
- **Group 4**：对抗性变异种植与裁决动态翻转验证；
- **Group 5**：真实数据集全量 3,117 笔守恒性断言与 759/761 比率精确匹配。
- **Fixture 保留机制**：测试运行过程中所有生成的 fixture 文件均存放于外部系统环境临时目录（如 `/tmp/t008_fixtures_*`），脚本中无任何 `unlink`、`rmdir` 或 `TemporaryDirectory` 清理行为，严格满足审计保留要求。
