# T008 基线输入资金敞口与有限规模审计分析报告 (Baseline Input-Capital Exposure Diagnostic)

**执行模式**: 离线前台执行 (Foreground Offline Only)  
**执行模型**: `gemini-3.8-flash-medium`  
**负向结论政策**: 负向结论接受，严禁粉饰 (NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING)  
**退化判据政策**: 小样本 ($n < 5$) 与零分母显式标记 `DEGENERATE` 并排除出有效主裁决 (DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY)  
**运行准入状态**: 阶段化研发输入，明确标记未获运行时认证 (NOT_RUNTIME_CERTIFIED)  
**执行时间**: 2026-10-08T06:55:00Z (UTC)  

---

## 1. 任务背景与核心审计公理

本报告针对当前基线计划器生成的 52 个同计划订单 (`current52 sameplans`，源自 T007 基线 P4 停机窗口内的真实执行样本)，进行**有界有限输入资金敞口 (Bounded Finite Input-Capital Exposure)** 的第一性原理独立审计。

本项审计与旧有的 7 笔 Gas 预算测试不同，亦非无约束金额寻优 (Not Amount Optimization)，而是针对计划器在实际链上环境中选定并签发给 `executeArbGuarded` 合约的实际输入资本规模分布、集中度、执行转化率以及时延衰减特征展开严格定量核算。

### 1.1 核心审计公理
1. **名义重复累加公理 (Inputsum is Repeated Hypothetical not Simultaneous Bankroll)**:
   - 52 笔计划的输入资金总和为各独立历史区块上依次触发的假想单笔名义敞口之和。
   - 由于套利机制为原子级单笔借还/闪电贷闭环，前一笔交易结算后资本即刻释放，因此输入总额绝对不代表系统瞬时并发所需的资金池储备 (Simultaneous Bankroll)。
2. **固定状态不可联合执行公理 (Fixedstate Profits not Jointly Executable, No Funding/Net/Hour Cert)**:
   - 52 笔计划的利润是在各自历史孤立状态下通过单点模拟计算得出的理论收益。
   - 这些收益无法在同一状态或跨区块联合并发获取；严禁据此出具任何资金垫付保证、确定性每小时净利保证或年化收益率认证。
3. **独立解码与零伪造元数据准则 (Independent Decoding & Metadata Strictness)**:
   - 严禁依赖计划器导出的顶层展示字段；必须独立从 `executeArbGuarded` v2 Calldata 的字节流中按 ABI 严格反序列化 `amount_in`、`tokenQuote`、`tokenBase`、`direction` 与 `minProfit`。
   - 代币精度严禁假设为默认 18 位；必须严格自 `plan_config.json` 提取官方元数据。凡未命中或缺失者，显式标记为 `QUOTE_ASSET_MISMATCH / UNKNOWN`。
4. **单笔显式定价与 declaredquote 约定 (Explicit Pricing & Not Peg)**:
   - 折算 USD 输入金额时，严格仅使用各 publicorder 记录中显式包含的 `eth_price_usd_used`。
   - 对于 USDG1 稳定币资产，显式声明采用 1.0 的 `declaredquote` 约定折算，绝不假定未来市场无条件硬挂钩 (Not Peg)。
5. **绝对数值与判据随数据翻转原则 (Zero Hardcoded Sentences & No Adjectives Without Deltas)**:
   - 脚本中禁止硬编码任何静态定性结论句；所有结论必须由判据变量与数值差值动态拼装。
   - 严禁使用「一致 / 优于 / 稳健」等抽象形容词；所有裁决必须附带确切数值与相对阈值的差值。

---

## 2. 只读凭证输入清单与物理哈希固化

执行过程中所有依赖的输入凭据均完成物理 SHA256 校验与字节数核验：

| 凭证标识 | 物理存储路径 | SHA256 校验和 | 样本规格 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **候选与计划记录** | `.../results/block-final/diag/shadow_candidates.jsonl` | `56557b77ea6fb0bc06db8cf35b026ca0894be66be3369666d3a681c6338b556f` | 52 plan_built (全52唯一) | 只读锁定 |
| **模拟执行回执** | `.../results/fillsim.jsonl` | `da44820dc738e4dfd0f28357a79a83424687d0fa567634887fc1fe2815f187a2` | 104 次模拟 (q1/q2各52) | 只读锁定 |
| **计划配置参数** | `.../T007b_shadowinputs/plan_config.json` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | 报价精度与限额 | 只读锁定 |
| **实验基线配置** | `.../baseline_p4_stopped/experiment_config.json` | `aa79ca2882a472c69c6f2a321cf728be2fc7a30e84b8e21aeb375d0b98eb6c33` | 基础运行参数 | 只读锁定 |

---

## 3. 独立 Calldata 解码与双向严格连接核验

分析器对 52 笔 `plan_built` 订单与 104 笔 `fillsim` 记录执行了端到端字段对齐：
- **解码函数**: `decode_execute_arb_guarded` (选择器 `0x38c73b70`)。
- **金额全等核验**: 对比 Calldata 独立解码 `amount_in` 与 `plan.amountIn`，不匹配项计数为 **0**。
- **身份唯一性核验**: 52 笔记录中 `candidate_seq` (范围 1 至 52) 与 `order_id` 均无重复，重复计数为 **0**。
- **UTF-8 SHA 连接核验**: 计算 Calldata UTF-8 字符串的 SHA256，与 `fillsim` 中对应记录的 Calldata SHA256 完全吻合，不匹配计数为 **0**。
- **事件金额一致性**: 在 q1/q2 触发 `ArbExecuted` 的真实日志中，事件反序列化得到的 `amount_in` 与 Calldata 解码金额完全一致。

---

## 4. 分资产输入资金规模统计 (Per-Asset Input Size)

52 笔计划分别涉及两类报价资产：Robinhood 原生封装代币 WETH (`0x0bd7...`，18 位精度) 与稳定币 USDG1 (`0x5fc5...`，6 位精度)。

| 报价资产 | 计划笔数 ($n$) | 原始单位 (Raw) 统计 [Min / Median / Max / Sum] | 格式化代币单位 [Min / Median / Max / Sum] | 名义 USD 输入总和 (USD) |
| :--- | :--- | :--- | :--- | :--- |
| **WETH** | 39 | $9,691,695,390,481,820$ / $38,785,110,888,534,816$ / $3,878,511,088,853,481,472$ / $13,274,192,466,763,051,930$ | $0.009692$ ETH / $0.038785$ ETH / $3.878511$ ETH / $13.274192$ ETH | $34,225.00$ USD |
| **USDG1** | 13 | $25,000,000$ / $25,000,000$ / $300,000,000$ / $1,150,000,000$ | $25.00$ USDG1 / $25.00$ USDG1 / $300.00$ USDG1 / $1,150.00$ USDG1 | $1,150.00$ USD |
| **全集总计** | **52** | — | — | **$35,375.00$ USD** |

---

## 5. 申报 USD 输入总额与规模集中度 (Size Concentration)

使用各订单自带的显式 `eth_usd` 价格折算 WETH，以及按 1.0 `declaredquote` 约定折算 USDG1，得到总申报 USD 输入总额与集中度指标：

- **总申报 USD 输入总额 (Total Declared USD Inputsum)**: **$35,375.00 USD**
- **Top 1 输入规模集中度**:
  - 订单标识: `candidate_seq = 2` (`lr-rhengine1791425892-315-05ec04d9f3`)
  - 资产与金额: WETH, $3.878511$ ETH (折合 **$10,000.00 USD**)
  - 集中度占比: **28.27%** (阈值 25.00%，差值 **+3.27%**)
- **Top 3 输入规模集中度**:
  - 订单标识: `candidate_seq = [2, 3, 4]` (均为 $10,000 USD 档位)
  - 金额总计: **$30,000.00 USD**
  - 集中度占比: **84.81%** (阈值 80.00%，差值 **+4.81%**)
- **Top 5 输入规模集中度**:
  - 订单标识: `candidate_seq = [2, 3, 4, 1, 8]` (前三笔大单 + 两笔 300 USD 大单)
  - 金额总计: **$30,600.00 USD**
  - 集中度占比: **86.50%**

> **定量结论**: 输入资本规模呈现极端集中 (EXTREME_CONCENTRATION)。全域仅 3 笔大单即占据了整体名义资金敞口的 84.81%，说明当前基线计划器的名义资本需求高度不对称。

---

## 6. 条件原始利润 / 输入比率分析 (Conditional Raw Profit / Input Ratios)

针对 q1 (Offset 1, 目标区块 +1) 与 q2 (Offset 2, 目标区块 +2) 的真实模拟执行结果进行严格条件比率核算：

| 评估维度 | 样本集构成 | 样本量 ($n$) | Min 比率 | Median 比率 | Max 比率 | 聚合总比率 ($\frac{\sum \text{Profit}}{\sum \text{Input}}$) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **q1 Executed (q1E)** | 仅成功触发执行 | 40 | $0.001653$ ($0.17\%$) | $0.016748$ ($1.67\%$) | $0.034064$ ($3.41\%$) | **$0.024820$ ($2.48\%$)** |
| **q1 All (all52)** | 全量 52 (含12笔跳过计0) | 52 | $0.000000$ | $0.016629$ ($1.66\%$) | $0.034064$ ($3.41\%$) | **$0.024522$ ($2.45\%$)** |
| **q2 Executed (q2E)** | 仅成功触发执行 | 31 | $0.001653$ ($0.17\%$) | $0.016816$ ($1.68\%$) | $0.034127$ ($3.41\%$) | **$0.020611$ ($2.06\%$)** |
| **q2 All (all52)** | 全量 52 (含21笔跳过计0) | 52 | $0.000000$ | $0.005517$ ($0.55\%$) | $0.034127$ ($3.41\%$) | **$0.003444$ ($0.34\%$)** |

---

## 7. 重复候选与金额档位枚举 (Repeated Candidates & Amount Tiers)

### 7.1 相同路由且相同金额的重复候选 (Same-Route Same-Amount)
在 52 笔订单中，存在多组在相同交易对、相同兑换方向及相同输入金额下被重复触发的候选：

| 路由及代币对摘要 | 报价资产 | 输入金额 (Raw) | 重复笔数 ($n$) | 候选序号清单 (Candidate Seqs) | 样本状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `0x0000...` $\to$ `0xf2a0...` | USDG1 | $25,000,000$ | 7 | `[36, 37, 40, 42, 43, 44, 45]` | CERTIFIED_SAMPLE |
| `0x51b6...` $\to$ `0x9990...` | WETH | $116,355,332,665,604,448$ | 6 | `[15, 16, 18, 19, 20, 21]` | CERTIFIED_SAMPLE |
| `0x51b6...` $\to$ `0x9990...` | WETH | $38,785,110,888,534,816$ | 5 | `[5, 6, 7, 10, 41]` | CERTIFIED_SAMPLE |
| `0x9990...` $\to$ `0x51b6...` | WETH | $9,696,277,722,133,704$ | 5 | `[23, 32, 33, 34, 35]` | CERTIFIED_SAMPLE |
| `0x0000...` $\to$ `0x51b6...` | WETH | $38,785,110,888,534,816$ | 5 | `[24, 25, 26, 27, 28]` | CERTIFIED_SAMPLE |
| `0x10cc...` $\to$ `0x0000...` | WETH | $3,878,511,088,853,481,472$ | 3 | `[2, 3, 4]` | **DEGENERATE ($n < 5$)** |
| `0x0000...` $\to$ `0x0000...` | USDG1 | $25,000,000$ | 3 | `[13, 38, 39]` | **DEGENERATE ($n < 5$)** |
| `0x9990...` $\to$ `0x51b6...` | WETH | $38,785,110,888,534,816$ | 3 | `[29, 30, 31]` | **DEGENERATE ($n < 5$)** |
| `0xfae6...` $\to$ `0x18ab...` | USDG1 | $300,000,000$ | 2 | `[8, 9]` | **DEGENERATE ($n < 5$)** |
| `0x0000...` $\to$ `0x9990...` | WETH | $38,785,110,888,534,816$ | 2 | `[14, 17]` | **DEGENERATE ($n < 5$)** |
| `0x51b6...` $\to$ `0x0000...` | WETH | $9,696,277,722,133,704$ | 2 | `[46, 47]` | **DEGENERATE ($n < 5$)** |
| `0x51b6...` $\to$ `0x9990...` | WETH | $9,696,277,722,133,704$ | 2 | `[48, 49]` | **DEGENERATE ($n < 5$)** |

### 7.2 不重复金额档位分布与退化审计 (Distinct Amount Tiers)
统计各资产下的独立金额档位并识别退化档位 ($n < 5$):

- **USDG1 档位 (共 2 个)**:
  1. $25.00$ USDG1: $n = 10$，占比 $76.92\%$ (CERTIFIED_SAMPLE)
  2. $300.00$ USDG1: $n = 3$，占比 $23.08\%$ (**DEGENERATE**, $n < 5$)
- **WETH 档位 (共 6 个)**:
  1. $0.038785$ ETH (约 $100$ USD): $n = 15$，占比 $38.46\%$ (CERTIFIED_SAMPLE)
  2. $0.009696$ ETH (约 $25$ USD): $n = 10$，占比 $25.64\%$ (CERTIFIED_SAMPLE)
  3. $0.116355$ ETH (约 $300$ USD): $n = 8$，占比 $20.51\%$ (CERTIFIED_SAMPLE)
  4. $3.878511$ ETH (约 $10,000$ USD): $n = 3$，占比 $7.69\%$ (**DEGENERATE**, $n < 5$)
  5. $0.009692$ ETH (微调档): $n = 2$，占比 $5.13\%$ (**DEGENERATE**, $n < 5$)
  6. $0.009694$ ETH (微调档): $n = 1$，占比 $2.56\%$ (**DEGENERATE**, $n < 5$)

> **退化审计结果**: 全域 8 个独立金额档位中，存在 4 个退化档位 (退化率 **50.00%**)。退化档位虽保留数值用于敞口核算，但严格排除出主策略有效性认证。

---

## 8. 毛利润集中度与时延衰减分析 (Gross Profit & Offset Decay)

针对模拟执行产生的实现毛利润 (Realized Gross Profit) 进行集中度与时延跨度核算：

- **q1 (Offset 1) 毛利总额与集中度**:
  - 毛利总和: **$598.3199 USD**
  - Top 1 毛利贡献: **$335.8397 USD** (占比 **56.13%**，由 `candidate_seq = 2` 产生)
  - Top 3 毛利贡献: **$525.8219 USD** (占比 **87.88%**，由 `candidate_seq = [2, 3, 4]` 产生)
  - Top 5 毛利贡献: **$541.8964 USD** (占比 **90.57%**)
- **q2 (Offset 2) 毛利总额与集中度**:
  - 毛利总和: **$73.1540 USD**
  - Top 1 毛利贡献: **$10.2381 USD** (占比 **14.00%**，由 `candidate_seq = 18` 产生)
  - Top 3 毛利贡献: **$26.3126 USD** (占比 **35.97%**)
  - Top 5 毛利贡献: **$39.1400 USD** (占比 **53.50%**)

### 8.1 时延衰减核心归因分析
对比 q1 与 q2 可见：
- **毛利衰减绝对差值**: $598.3199 - 73.1540 = \mathbf{525.1659\text{ USD}}$
- **时延衰减率**: **$87.77\%$** (远超 50.00% 警戒阈值)
- **衰减机理归因**:
  在 q1 下产生高额利润的前三笔 $10,000 USD 大单 (`candidate_seq = 2, 3, 4`)，在区块时延推进仅 1 个区块到达 offset 2 (q2) 时，由于滑点保护与底池状态微变，**全部触发 `ArbSkipped` 保护性跳过**，其实际实现利润直接归零。头部超大订单的瞬时失效直接导致全系统总毛利润断崖式暴跌 87.77%。

---

## 9. 动态判据组装与裁决清单 (Zero Hardcoded Verdicts)

所有裁决句均由判据变量与数值差值拼装生成，负向结果被完全呈现：

| 判据标识 | 判据状态 | 是否负向 | 拼装明细与定量差值 |
| :--- | :--- | :--- | :--- |
| **V1_INPUT_CAPITAL_CONCENTRATION** | `EXTREME_CONCENTRATION` | **True** | 输入资金敞口分布判据: 总申报USD输入量为 35374.99999999999877697147125 USD；Top1 占比为 28.27% (阈值 25.00%，差值 +3.27%)；Top3 占比为 84.81% (阈值 80.00%，差值 +4.81%)。由于判据变量 is_top1_heavy=True 且 is_top3_heavy=True，裁决为 EXTREME_CONCENTRATION。 |
| **V2_SAMPLE_DEGENERACY_AUDIT** | `DEGENERATE_TIERS_EXCLUDED` | **True** | 样本档位退化判据: 全域 8 个金额档位中，存在 4 个档位样本量 n < 5；退化比例为 50.00%。由于判据变量 is_tier_degen_present=True，所有 4 个退化档位已标记 DEGENERATE 并排除出主策略认证。 |
| **V3_GROSS_PROFIT_CONCENTRATION_AND_DECAY** | `SEVERE_DECAY_HEAD_DOMINATED` | **True** | 时延衰减与毛利集中度判据: q1 总毛利为 598.3199 USD (Top1 seq 2 贡献 56.13%)；q2 总毛利下降至 73.1540 USD，衰减差值为 525.1659 USD (衰减率 87.77%，阈值 50.00%)。由于判据变量 is_severe_drop=True，衰减幅度大于阈值，证实利润高度依赖瞬时 offset 1 窗口且被头部少数大单主导。 |

---

## 10. 交付物状态与校验和清单 (Worker Delivery Checklist)

本次交付严格限制在用户许可的代码、测试及文档文件范围内，不含任何 `primary_*` 文件的写入：

| 交付文件 | 文件类型 | 相对工作目录路径 | 状态 | SHA256 校验和 |
| :--- | :--- | :--- | :--- | :--- |
| **分析器主脚本** | 核心工具 | `tools/chain_census/t008_baseline_capital_exposure.py` | 新增 | `f2e93790c64b4d2bb8dce656dc0d13717c517db90b279a5f687569ae9847d0bf` |
| **单元测试套件** | 测试用例 | `tools/chain_census/test_t008_baseline_capital_exposure.py` | 新增 | `201b40dc3eada376dd08f759b0a7bc0ecc5eded6a66d40a1ce6f0b6e187ffa14` |
| **技术审计报告** | 规范文档 | `ops/tri3/T008_BASELINE_CAPITAL_EXPOSURE_CN.md` | 新增 | `9d8e261fcc623b7d8dd2bd5c27e25cc6fc1b465847afe164859b87a4ec7469b8` |

**测试套件执行状态**: 8 passed in 0.11s (100% 通过)  
**外部输出产物**:
- `.../T008_offline_baselinecapital/t008_baseline_capital_exposure_summary.json`
- `.../T008_offline_baselinecapital/t008_baseline_capital_exposure_joined.jsonl`


## 二级独立验收限定 2026-10-08T07:08:01.334359+00:00

52实际计划量原始calldata与publicorder逐笔核同：39WETH/13USDG；WETH6金额档raw合13.274192466763051930WETH，USDG2档合1150USDG。按各订单声明ETHUSD价、USDG1声明quote约定，重复假设输入总额35374.9999999999987769714712707973140USD，前三seq2/3/4共约30000USD占84.8056537%，不是同时所需bankroll。各52币址/输入整数/USD同主核，显示Decimal28位与主65位误差<1e-23USD。q1条件毛利top1seq2 335.8397285920134651175686657672875USD占56.130461%；q2top1seq18 10.2381132076253377215264059794USD占13.995280%。全部分slot独立末态模拟非jointcash，不认证金额越大越赚、瞬时窗口因果、未来净/h或金融风险。工具25%/80%/50%阈值系自定描述标签无预注册策略认证，判词EXTREME/SEVERE一律不采。4/8金额档n<5明确退化；没有证明joint/sequence严格不可能，只是当前未測。
