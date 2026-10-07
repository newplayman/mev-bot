# T033 选定目标闭环现金子集敏感性曲面与条件盈亏平衡审计报告

## 1. 审计目标与计算规约 (Scope, Methodology and Invariants)

本报告针对独立测量的选定目标合约严格闭环现金子集（Known Selected-Target Cash Subset），在扣除全部包含的 Gas 开销（ALL included gas）后，进行多维敏感性曲面（Sensitivity Surface）测算、条件盈亏平衡根（Conditional Break-Even Roots）求解及参与者集中度（Concentration & Leave-Out Analysis）审计。

### 1.1 核心准则与防伪装规约
1. **动态判据拼装（Dynamic Verdict Construction）**：
   禁止预先写死任何结论性句子。所有结论均由精确判据变量和数学计算值拼装，随输入数据翻转。**明确接受结论为负作为符合第一性原理预期的客观事实，不进行任何粉饰**。
2. **严禁形容词替代计算（Calculations over Adjectives）**：
   禁止使用主观定性词汇。所有对比必须附带精确数值、差值（Deltas）及比率；无法折算的数据明确标注「无法折算，原因是 X」。
3. **退化判据自检与隔离（Degeneracy Detection & Isolation）**：
   样本量 $n < 5$ 的档位或分母为 0 的斜率显式标注为 `DEGENERATE`，并在总裁决中实施隔离排除，不得混入总体裁决。
4. **代币独立性与符号化多变量计算（Exact Token Arithmetic）**：
   严禁跨代币原始单位直接混加（No Raw-Token Unit Aggregation）。全量原始代币现金与 Gas 采用精确整数计量，通过符号化公式与 Python `fractions.Fraction` 进行无浮点误差运算。
5. **代币身份与赎回负债隔离（Token Disambiguation & Liability Isolation）**：
   严格区分具名 WETH 代币代理合约（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`，新型 aeWETH Transparent Upgradeable Proxy 实现，赎回负债未知）与链上原生 ETH。
6. **未观察群体与全局利润定界（Unknown Unobserved Cash & Non-loss Maker）**：
   全量 4,430 个参与者中，未在已知选定目标现金子集内观察到严格闭环现金的 4,424 个参与者，其原生燃烧（Native Burn）、Uniswap V4 池交互、私有库存（Inventory）及其他目标合约收支均标记为 `UNKNOWN`。**绝对禁止仅因其消耗了 Gas 便将其标记为亏损者（Loss Makers）**；全量利润状态依法保持为 `UNKNOWN`。

### 1.2 输入源文件清单与哈希核验
- **实测时间窗口（排除已知断档）**：精确为 `7910.448097357` 秒（约 `2.1973467` 小时）。
- **输入文件 1**：`T006e_primary/actual_spray_accounting.json`
- **输入文件 2**：`T019_assetpaths_primary.json`
- **输入文件 3**：`T016_unwrap_primary.json`

---

## 2. 原始整数代币现金与 Gas 消耗精确对账 (Exact Raw Cash & Gas Accounting)

### 2.1 参与者明细与退化检测表
在实测全部 4,430 个参与者（From->To 路由对）中，共有 6 个参与者流向选定合约 `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb` 并产生严格闭环现金：

| 发送方 (From Address) | 目标合约 (To) | 尝试总笔数 (n) | 严格闭环现金笔数 (strict_n) | 原始 USDG 现金 (raw) | 原始 WETH 现金 (raw) | 包含全量 Gas (wei) | 退化自检标志 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0xad88609d8bb153ee84acb8265a4445b4fb60f6a1` | `0xa8f012fa...` | 1,551 | 131 | 3,026,676 | 106,414,273,977,919 | 3,860,914,313,118,000 | 正常 (OK) |
| `0x337c2539784f42bdf989ba8bb03d20a95c4b1b6e` | `0xa8f012fa...` | 458 | 7 | 167,940 | 9,896,138,191,198 | 652,475,916,290,000 | 正常 (OK) |
| `0x2440ba5f84f72bd1bac770fcdcac0df1633f306f` | `0xa8f012fa...` | 129 | 4 | 108,583 | 0 | 172,137,342,204,000 | `DEGENERATE (n=4 < 5)` |
| `0x56fcc8905d62ac1732ee77ebb9122f50ff9d3584` | `0xa8f012fa...` | 13 | 2 | 661,770 | 0 | 24,488,759,952,000 | `DEGENERATE (n=2 < 5)` |
| `0x296872b0b966ca2082a34c3c8095bb0e21aabc81` | `0xa8f012fa...` | 71 | 1 | 27,317 | 0 | 110,533,215,302,000 | `DEGENERATE (n=1 < 5)` |
| `0xc6d112e29a87dc7fed505ee3c1d4ff51e34ee02a` | `0xa8f012fa...` | 28 | 1 | 22,247 | 0 | 43,784,294,158,000 | `DEGENERATE (n=1 < 5)` |
| **6 参与者汇总 (Aggregate)** | - | **2,250** | **146** | **4,014,533** | **116,310,412,169,117** | **4,864,333,841,024,000** | **正常 (OK, n=146 >= 5)** |

### 2.2 T019 交叉校验结果
- 实测汇总严格闭环笔数：146 笔，T019 样本数：146 笔，**差值 = 0 笔**；
- 实测汇总 USDG raw：4,014,533，T019 USDG raw：4,014,533，**差值 = 0**；
- 实测汇总 WETH raw：116,310,412,169,117，T019 WETH raw：116,310,412,169,117，**差值 = 0**；
- 独立对账结论：**完全一致（Exact Match: True）**。

---

## 3. 条件盈亏平衡根分析 (Conditional Break-Even Analysis)

### 3.1 符号化净现金与线性展开
多变量净现金价值表达式：
$$\text{cash\_value} = \frac{\text{USDG\_raw}}{10^6} \cdot P_{\text{USDG}} + \frac{\text{WETH\_raw}}{10^{18}} \cdot P_{\text{WETH}} - \frac{\text{gas\_wei}}{10^{18}} \cdot P_{\text{ETH}}$$

在显式条件情景（**Explicit Conditional Scenario**：设定 $P_{\text{USDG}} = 1.0$ USD 且 $P_{\text{WETH}} = P_{\text{ETH}}$，不代表经验证平价）下：
$$\text{cash\_value}(P_{\text{ETH}}) = C + S \cdot P_{\text{ETH}}$$
其中：
- 常数项 $C = \frac{\text{USDG\_raw}}{10^6} = \frac{4014533}{1000000} = +4.014533$ USD
- 净 ETH 斜率 $S = \frac{\text{WETH\_raw} - \text{gas\_wei}}{10^{18}} = \frac{116310412169117 - 4864333841024000}{10^{18}} = -\frac{4748023428854883}{10^{18}} \approx -0.0047480234$ ETH

### 3.2 盈亏平衡根求解与物理意义
求解方程 $C + S \cdot P_{\text{ETH}}^* = 0$：
$$P_{\text{ETH}}^* = -\frac{C}{S} = \frac{4014533000000000000}{4748023428854883} \approx 845.516679 \text{ USD/ETH}$$

- **根分类**：`FINITE_POSITIVE_ROOT`（有限正根）。
- **动态物理机制**：
  由于 Gas 消耗（4,864,333,841,024,000 wei，约 0.004864 ETH）远超 WETH 原始现金收益（116,310,412,169,117 wei，约 0.000116 ETH），导致净 ETH 斜率**为负（$S < 0$）**。
  - 当 $P_{\text{ETH}} < 845.5167$ USD 时，Gas 支出的美元折算成本较低，被 USDG 现金收益（+4.0145 USD）完全覆盖，净现金为正；
  - 当 $P_{\text{ETH}} > 845.5167$ USD 时，Gas 支出的美元折算成本随 ETH 价格上涨而迅速膨胀，超过 USDG 现金收益，**净现金收益进入实质性亏损区间**；
  - 在当前主流市场 ETH 价格（通常 > 1,500 USD）下，该现金子集减去全量包含 Gas 的净现金**确定为负（Negative Verdict Accepted）**。

---

## 4. 示意性 ETH 价格情景敏感性曲面 (Sensitivity Surface)

> [!NOTE]
> 以下价格点（500、1000、2000、4000 USD）仅作为测算敏感性曲面斜率的示意性情景（Illustrative Scenario），绝非当前市场实时报价。

基于测量窗口时长 $T = 7910.448097357$ 秒，测算速率与差值如下表：

| 示意情景 ETH 价格 | 净现金收益 (USD) | 折算每小时速率 (USD/h) | 判定状态 | 与盈亏平衡根相对距离 ($P - P^*$) |
| :--- | :--- | :--- | :--- | :--- |
| **500 USD** | $+1.640521$ | $+0.746592$ | 正收益 (覆盖 Gas) | $-345.5167$ USD |
| **1,000 USD** | $-0.733490$ | $-0.333807$ | **负收益 (亏损)** | $+154.4833$ USD |
| **2,000 USD** | $-5.481514$ | $-2.494606$ | **负收益 (亏损)** | $+1,154.4833$ USD |
| **4,000 USD** | $-14.977561$ | $-6.816203$ | **负收益 (亏损)** | $+3,154.4833$ USD |

- **差值分析**：价格每上涨 1,000 USD/ETH，净现金价值严格缩减约 $4.7480$ USD，每小时亏损速率加剧约 $2.1608$ USD/h。

---

## 5. 集中度与留出法检验 (Concentration & Leave-Out Analysis)

### 5.1 严格代币原始现金份额
严格禁止跨代币混加，分别计算原始代币份额：

#### (1) USDG 原始现金份额 (总额: 4,014,533 raw)
1. `0xad88609d...`: 3,026,676 (75.3930%)
2. `0x56fcc890...`: 661,770 (16.4844%)
3. `0x337c2539...`: 167,940 (4.1833%)
4. `0x2440ba5f...`: 108,583 (2.7047%)
5. `0x296872b0...`: 27,317 (0.6805%)
6. `0xc6d112e2...`: 22,247 (0.5542%)
- **Top 1 集中度**：`75.3930%`
- **Top 5 集中度**：`99.4458%`

#### (2) WETH 原始现金份额 (总额: 116,310,412,169,117 raw)
1. `0xad88609d...`: 106,414,273,977,919 (91.4916%)
2. `0x337c2539...`: 9,896,138,191,198 (8.5084%)
3. 其余 4 个参与者: 0 (0.0000%)
- **Top 1 集中度**：`91.4916%`
- **Top 5 集中度**：`100.0000%`

### 5.2 剔除最大贡献者 (Leave-Largest-One Out)
剔除最大贡献者 `0xad88609d8bb153ee84acb8265a4445b4fb60f6a1`，并**严格且一致地扣除其关联的整行 Gas（3,860,914,313,118,000 wei）**：
- **剩余 USDG raw**：987,857 ($C = +0.987857$ USD)
- **剩余 WETH raw**：9,896,138,191,198
- **剩余包含 Gas wei**：1,003,419,527,906,000
- **剩余净 ETH 斜率**：$S = -0.0009935234$ ETH
- **重测盈亏平衡根**：$P_{\text{leave1}}^* = \frac{493928500000000000}{496761694857401} \approx 994.296672$ USD/ETH
- **根位移差值**：相比全量汇总提升 $+148.779993$ USD/ETH（盈亏平衡线略微右移，但斜率依然为负）。
- **情景表现**：
  - ETH = 500 USD：净现金 $+0.491095$ USD（速率 $+0.223495$ USD/h）；
  - ETH = 1,000 USD：净现金 $-0.005666$ USD（接近平价微亏）；
  - ETH = 2,000 USD：净现金 $-0.999190$ USD（速率 $-0.454726$ USD/h）；
  - ETH = 4,000 USD：净现金 $-2.986237$ USD（速率 $-1.359051$ USD/h）。

### 5.3 剔除前五贡献者 (Top-Five Contributions Out)
剔除前 5 大参与者，仅保留第 6 个参与者 `0xc6d112e29a87dc7fed505ee3c1d4ff51e34ee02a`：
- **剩余 USDG raw**：22,247 ($C = +0.022247$ USD)
- **剩余 WETH raw**：0
- **剩余包含 Gas wei**：43,784,294,158,000
- **剩余净 ETH 斜率**：$S = -0.0000437843$ ETH
- **重测盈亏平衡根**：$P_{\text{top5\_out}}^* = 508.104571$ USD/ETH（由于样本数 $n=1 < 5$，标为 `DEGENERATE` 隔离参考）。

---

## 6. 排除项、未决负债与未观察参与者界定 (Limitations & Invariants)

依据事实为本与第一性原理，必须明确区分已知子集与全局状态的边界：
1. **原生代币解包与燃烧负债 (T016 Native Burn Liability)**：
   在 T016 审计中，101 笔交易共发生 11.425 ETH 的原生代币燃烧，其代币源合约为 Transparent Upgradeable Proxy（aeWETH），其合约背后的承兑兑现负债未知。该成本在当前 ERC20 闭环现金中未予体现，其全局利润影响标记为 `UNKNOWN`。
2. **Uniswap V4 池交互成本 (V4 Pool Scope)**：
   31 笔交易因涉及 V4 复杂挂钩池而被排除在标准纯净池分析之外，其真实净收益或预期价值（EV）无法折算，记录为 `UNKNOWN`。
3. **未观察到现金的 4,424 个参与者定界**：
   在 4,430 个总参与者中，4,424 个参与者未在选定目标合约中观察到严格闭环现金记录。**无法折算全量盈亏，原因是：私有执行通道、未覆盖的目标合约交互、链下库存对冲及原生资产燃烧数据在当前观测视界之外**。严禁仅以 Gas 支出判定其亏损，全量利润总额依法保持为 `UNKNOWN`。

---

## 7. 产物与 SHA256 清单 (Artifacts Manifest)

所有产物均已由本地进程在前台完成生成并存入 `OUT_DIR`：
- `OUT_DIR`: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T033_breakeven`
  - `breakeven_surface.json` (完整多维敏感性曲面与参与者拆解数据)
  - `manifest_sha256.json` (输入与输出完整哈希清单)

### 交付清单校验
- `tools/chain_census/t033_breakeven.py`: Python 3 敏感性曲面计算引擎
- `test_t033_breakeven.py`: 6 项单测与边界测试套件（100% 通过）
- `ops/tri3/T033_BREAKEVEN_CN.md`: 中文全量审计报告（本文件）

**状态**：`COMPLETED_FOREGROUND` | **写入动作**：`STOPwrites`
