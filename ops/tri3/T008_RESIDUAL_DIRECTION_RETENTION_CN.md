# T008 残余价差方向持久性 (Residual Direction Retention) 与对称筛选离线审计报告

## 1. 测量目标、公理边界与因果性声明

- **测量目标 (NEWscope)**:
  针对 T007a 数据集中的 3,117 笔对手套利后块末几何记录（`END_ARB_BLOCK`）与套利前块末状态（`END_PREV`），基于确定的池排序规则和精确分数定价模型，系统性检验残余正价差的**方向持久性 (Direction Persistence)**，对比前序任务中对称最大边际筛选（`max(Pa/Pb, Pb/Pa)*fees > 1`）的系统性缺陷。
- **对称筛选缺陷公理**:
  前序任务报告的 655 笔 `BOTH_POSITIVE` 仅根据无方向的无差异最大比率 $\max(P_a/P_b, P_b/P_a) \times \text{fees} > 1$ 判定，**完全忽略了价格优势池的方向性（Orientation）**。
  若对手套利发生前后，套利池的相对价格优势方向发生反转（Direction Flip），则套利后出现的残余价差是对手套利过度（Overshoot）诱发的新失衡，绝非对手“未吃完的同向残留机会”。
- **确定性池排序公理 (Deterministic Pool Sort)**:
  对每个路线中的两个流动性池，严格按池合约地址字典序（小写字母）升序排序：
  $\text{pool}_A < \text{pool}_B$。
  无论原始输入数据中池数组是以 $[p_0, p_1]$ 还是 $[p_1, p_0]$ 给出，排序后的 Pool A 与 Pool B 恒定不变，**严格保障交换输入池标签时的物理不变性 (Swapped Pool Labels Invariance)**。
- **代币定价基准一致性公理**:
  两池必须具备完全一致的有序代币对（`token0_a == token0_b` 且 `token1_a == token1_b`，均为 20 字节十六进制小写地址）。
  若两池代币顺序反向（`INVERTED_ORDERED_TOKENS`），由于计价基准互为倒数，直接比值不合法，直接判为 `UNKNOWN` 并排除。
- **精确分数定向定价与正向分类 (Exact Fraction Classification)**:
  在扣除双向 AMM 手续费乘积因子 $\text{fee\_factor} = \frac{(10^6 - f_A)(10^6 - f_B)}{10^{12}}$ 后，精确计算两个有向价格比率：
  $$R_{A > B} = \frac{P_A}{P_B} \times \text{fee\_factor} = \frac{\text{sq}_A^2}{\text{sq}_B^2} \times \text{fee\_factor}$$
  $$R_{B > A} = \frac{P_B}{P_A} \times \text{fee\_factor} = \frac{\text{sq}_B^2}{\text{sq}_A^2} \times \text{fee\_factor}$$
  - 若 $R_{A > B} > 1$：分类为 `A_HIGHER`，状态为 `POSITIVE`，优势池为 Pool A；
  - 若 $R_{B > A} > 1$：分类为 `B_HIGHER`，状态为 `POSITIVE`，优势池为 Pool B；
  - 若 $R_{A > B} == 1$ 且 $R_{B > A} == 1$（发生于两池等价且手续费均为 0 ppm 时）：分类为 `NEUTRAL`，状态为 `NONPOSITIVE`，优势池为 `TIE`；
  - 若 $R_{A > B} \le 1$ 且 $R_{B > A} \le 1$：分类为 `NO_POSITIVE`，状态为 `NONPOSITIVE`；
  - 数据缺失或类型异常判定为 `UNKNOWN`。
  声明：此判定基于两池客观即期价格事实，**绝不猜测具体的 tokenQuote swap 交易腿方向或代币流向**（no amount/swapcall direction proof）。
- **同区块状态指纹折叠与冲突公理**:
  同一路线在同一区块若存在多笔记录，提取底层客观状态指纹：
  $$\text{fingerprint} = ((\text{pool}_A, \text{sq}_A, f_A), (\text{pool}_B, \text{sq}_B, f_B))$$
  - 若所有记录的状态、方向及状态指纹完全相同：折叠为 1 个独立采样区块样本；
  - 若存在任何矛盾（包括比率相同但实际价格不同的 `same-ratio different state`）：严禁 First-Win，触发 `CONFLICT` 并整体判为 `UNKNOWN`。
- **采样连续性与链上跨度非等价公理**:
  - **连续采样样本绝不等于连续链上区块**；
  - 两次相邻正采样区块之间若存在间隔（$\text{gap} > 1$），必须显式标记 `missing_interval_flag=True` 并记录 `unknown_chain_interval`，禁止假定套利机会在未观测的链上区块中持续存在。
- **收益因果隔离公理**:
  关联的历史净收益（`captured historical net USD`）仅为对手方在历史交易中已实际捕获的收入，未来残余可执行收益率明确判定为 `UNKNOWN`，严禁假设存在正现金流机会。
- **结论动态拼装与小样本退化原则**:
  报告内所有裁决结论严格由判据变量动态拼装，禁止预写死结论句；严禁用形容词替代计算；路线历史交易数 $n < 5$ 显式标记 `DEGENERATE` 并排除出总判；分母为 0 标记 `DEGENERATE_ZERO_DENOMINATOR`；**负向结论接受，绝不粉饰**。

---

## 2. 独立核验的实际输入清单及哈希

所有指标均由 worker 从本地只读凭证直接独立计算得出：

| 输入数据源 | 文件字节数 (bytes) | SHA256 校验和 | 数据集角色 |
|---|---|---|---|
| `T005_basis.jsonl` | 26,217,406 | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` | 历史 20 小时套利基准交易与参与地址 |
| `T007_endstates.jsonl` | 7,505,523 | `12b9f54369fc1bbb610f9bd6e224130c221a7a3fa4e6821231071cd07452f5b5` | 3,117 笔对手套利前后区块末状态切片 |
| `T007_endstates_provenance.json` | 1,596 | `a9c237f254d6701626efefdf14e9cb3ed0f87004252ed1dac90c906a92431e7f` | 5 个时间切片分段凭证 (行数 3117，SHA256 匹配) |
| `primary_independent_geometry.json` | 5,739 | `b8bf2dceedf9b00f6a4a87ba022eb62c6eb04cdd5220a7a734df50ac7e9e22eb` | 对照几何基准 (前序 655 笔 BOTH_POSITIVE 对照) |
| `primary_independent_episode_counts.json` | 1,193 | `5be979ebbc81fbc650e8fca8a4fe00ba9a63aa6e1293a5db8bafe0b6c62463e2` | 对照采样基准 (前序 331 对内部相邻采样对对照) |

---

## 3. 对称最大边际筛选 (E655 BOTH_POSITIVE) 方向持久性与翻转审计

### 3.1 655 笔 BOTH_POSITIVE 样本方向分割 (Partition)

在前序对称最大边际筛选下，共有 655 笔记录在 `END_PREV` 与 `END_ARB_BLOCK` 均满足 $\max(R_{A>B}, R_{B>A}) > 1$。
在引入确定性池排序（Pool A < Pool B）与定向价格比率后，对这 655 笔记录的方向持久性对账如下：

| 评估分类 | 样本数量 (笔) | 占比 (%) | 差值度量与物理判据 |
|---|---|---|---|
| **同向优势池 (SAME_WINNER)** | **612** | **93.44%** | 套利前后优势池保持同一方向（未被完全平抑） |
| **方向翻转 (DIRECTION_FLIP)** | **43** | **6.56%** | 套利前后优势池反转（套利过冲诱发反向失衡） |
| **其他异常状态 (OTHER)** | **0** | **0.00%** | 分割完全封闭守恒 ($612 + 43 = 655$) |
| **总计** | **655** | **100.00%** | 翻转与同向差值：$43 - 612 = -569$ 笔 |

> **关键物理发现**:
> 对称正边际筛选混入了 **43 笔方向翻转** 的样本（翻转率 6.56%）。
> 这 43 笔交易在对手套利后，由于大量流动性被抽走，价格跨越了平衡点并反转（例如从 A 高于 B 变为 B 高于 A）。
> 这绝非原套利机会的同向存续，**对称正边际筛选不能作为执行方向的证明**。

### 3.2 完整联合方向转移矩阵 (Joint Direction Matrix)

在全部 3,117 笔记录中，`END_PREV` 到 `END_ARB_BLOCK` 的完整方向转移分布如下：

| 套利前状态 (`END_PREV`) | 套利后状态 (`END_ARB_BLOCK`) | 记录数量 (笔) | 占比 (%) | 性质说明 |
|---|---|---|---|---|
| `A_HIGHER` | `A_HIGHER` | 323 | 10.36% | 同向残留 (Pool A 持续偏高) |
| `B_HIGHER` | `B_HIGHER` | 289 | 9.27% | 同向残留 (Pool B 持续偏高) |
| **`A_HIGHER`** | **`B_HIGHER`** | **24** | **0.77%** | **反向过冲 (Pool A 偏高转为 Pool B 偏高)** |
| **`B_HIGHER`** | **`A_HIGHER`** | **19** | **0.61%** | **反向过冲 (Pool B 偏高转为 Pool A 偏高)** |
| `A_HIGHER` | `NO_POSITIVE` | 555 | 17.81% | 正常套利平抑 (Pool A 价差被抹平) |
| `B_HIGHER` | `NO_POSITIVE` | 513 | 16.46% | 正常套利平抑 (Pool B 价差被抹平) |
| `NO_POSITIVE` | `A_HIGHER` | 25 | 0.80% | 扰动拉大 (原本无价差，套利后 Pool A 偏高) |
| `NO_POSITIVE` | `B_HIGHER` | 5 | 0.16% | 扰动拉大 (原本无价差，套利后 Pool B 偏高) |
| `NO_POSITIVE` | `NO_POSITIVE` | 329 | 10.56% | 始终无即期正边际 |
| `UNKNOWN` | `*` | 1,035 | 33.21% | 状态未受控 / 覆盖度缺失 / 单池缺失 |
| **总计** | - | **3,117** | **100.00%** | 严格全量守恒 |

---

## 4. 连续采样序列内相邻正样本对 (Neighboring POS Samples) 持久性审计

在折叠后的 3,083 个独立采样区块序列中，按路线时间轴扫描相邻正样本对（以非正或未知样本作为打断断点）：

| 采样块相邻关系 | 样本对总量 (对) | 同向保持 (SAME_WINNER) | 方向翻转 (DIRECTION_FLIP) | 翻转率 (%) | 链上特征与认证约束 |
|---|---|---|---|---|---|
| **紧邻连续链上区块 (`gap == 1`)** | **9** | **8** | **1** | **11.11%** | 链上高度严格连续，`continuous_window_certified=True` |
| **跨区块采样 (`gap > 1`)** | **322** | **218** | **104** | **32.30%** | 中间存在未采样区块，注明 `unknown_chain_interval` |
| **总计相邻正采样对** | **331** | **226** | **105** | **31.72%** | 跨区块翻转率相比连续区块翻转率差值：**+21.19 个百分点** |

- **间隙分布特征**:
  * 间隙最小区块差：1 区块；
  * 间隙中位数区块差：823 区块；
  * 间隙最大区块差：445,485 区块。
- **因果与持久性推论**:
  当采样跨越未采样的链上区块时，正价差的翻转率从 11.11% 激增至 32.30%（翻转率增加了近 3 倍）。
  近 1/3 的跨区块正样本在再次被观察到时方向已经改变，这彻底推翻了“采样块之间价差同向持续存在”的臆断。

---

## 5. Focus I 低竞争参与度分档 (Low-From Cohorts) 与小样本退化检测

按历史观察发起地址数（`distinct_observed_from <= 1, 2, 5`）且在套利后至少出现 2 个独立正采样区块（$\ge 2$ distinct POS blocks）筛选目标候选路线，拆分其全生命周期方向一致性（Same Winner Across All Observed Positive vs Flips/Mixed）：

### 5.1 分档路线统计与退化汇总表

| 参与度分档条件 | 路线数 | 退化路线数 ($n_{hist} < 5$) | 退化比例 (%) | 全周期始终同向路线 (Same Winner All) | 存在翻转/混合路线 (Flips/Mixed) | 同向路线间隙特征 (Min / Max / Gap=1) | 翻转路线间隙特征 (Min / Max / Gap=1) | 历史已知已捕获净收益 (USD) | 状态判定与退化标记 |
|---|---|---|---|---|---|---|---|---|---|
| **`lowfrom <= 1`** | **0** | 0 | 无法折算 (分母为0) | 0 | 0 | 无法折算 (无样本) | 无法折算 (无样本) | 无法折算 (NULL) | `DEGENERATE_ZERO_DENOMINATOR` |
| **`lowfrom <= 2`** | **11** | **11** | **100.00%** | **6** | **5** | min=233, max=283,057, gap1=0 | min=108,475, max=364,683, gap1=0 | 1.693273 USD | `ALL_DEGENERATE` (100%排除) |
| **`lowfrom <= 5`** | **33** | **22** | **66.67%** | **17** | **16** | min=4, max=283,124, gap1=0 | min=164, max=364,683, gap1=0 | 11.163711 USD | `PARTIAL_DEGENERATE` (小样本主导) |

### 5.2 间隙分布的零连续性发现

在低竞争分档候选路线中：
- 分档 `lowfrom <= 2` 的 11 条路线中，同向路线与翻转路线的区块间隙全部大于 233 个区块，**连续区块对 (`gap == 1`) 计数全部为 0**；
- 分档 `lowfrom <= 5` 的 33 条路线中，所有 53 个正价差间隙全部大于 4 个区块，**连续区块对 (`gap == 1`) 计数同样全部为 0**；
- **事实结论**: 所谓低参与度“复发正价差”，在时间轴上高度稀疏隔离（最小间隙亦跨越数个区块，最大跨越几十万区块），在链上未观测期间存在极大的市场波动与状态更迭，根本不具备可执行的持续窗口。

---

## 6. 单元测试与重现性审计凭证

本套分析工具配备完整的独立单元测试套件 `test_t008_residual_direction_retention.py`，9 项测试全部在 0.26 秒内通过：

1. `test_max_positive_both_endpoints_direction_flips`: 验证两端对称正边际但方向反转（A_HIGHER -> B_HIGHER）之识别；
2. `test_same_ratio_different_state_conflict`: 验证同区块相同边际但底层实际价格不同时触发 `CONFLICT` -> `UNKNOWN`；
3. `test_swapped_pool_labels_invariance`: 验证交换输入池标签 $[p_0, p_1] \leftrightarrow [p_1, p_0]$ 输出物理一致；
4. `test_min_fee_0_tie_neutral`: 验证两池同价且 0 手续费时分类为 `NEUTRAL`；
5. `test_unknown_middle_breaks_positive_run`: 验证中间插入 `UNKNOWN` 或 `NONPOSITIVE` 时严格中断正采样 Run；
6. `test_gap_gt_1_requires_missing_interval_flag`: 验证跨区块采样时强制标记 `missing_interval_flag` 与 `unknown_chain_interval`；
7. `test_strict_parsing_rejections`: 验证全面拒绝 bool、float、溢出 uint160 与非法费率；
8. `test_ordered_tokens_validation`: 验证有序代币严格匹配并拒绝反向排列；
9. `test_full_pipeline_reproducibility`: 验证在底层真实数据上 100% 重现所有数值（655 分割为 612+43，相邻对 9 与 322 对账，分档 0/11/33 对账）。

---

## 7. 动态裁决结论 (Assembled Verdict)

```
【T008p 残余价差方向持久性与对称筛选审计报告】
数据守恒基准: 总原始记录=3117笔, 评估路线数=296条。
1. 对称最大边际筛选 (max(Pa/Pb, Pb/Pa)*fees > 1) 缺陷审计:
   - 原始前序对称筛选 BOTH_POSITIVE 样本数=655笔。
   - 引入确定性池排序后，前后保持同向优势池 (SAME_WINNER)=612笔 (93.44%)。
   - 前后方向发生翻转 (DIRECTION_FLIP)=43笔 (6.56%)。
   - 差异度量: 翻转样本数与同向样本数差值=-569笔。
   - 物理意义判据: 对称正边际不等于同向持续机会。43笔记录在对手套利后由于过冲导致价格优势池反转，不可计为未完成同向套利残留。
2. 连续采样序列内相邻正样本对 (Neighboring POS Samples) 持久性审计:
   - 紧邻连续链上区块 (gap=1): 样本对总数=9对, 同向=8对, 翻转=1对 (翻转率=11.11%)。
   - 跨区块采样 (gap>1): 样本对总数=322对, 同向=218对, 翻转=104对 (翻转率=32.30%)。
   - 差值分析: 跨区块翻转率相比连续区块翻转率差值=21.19个百分点。
   - 区块连续性公理约束: 跨区块采样样本 (gap>1) 存在链上未观测间隔 (注明unknown_chain_interval)，其间隙不可假定为同向价差持续存在时长。
3. Focus I 低竞争参与度分档路线与退化检测:
   - 分档 lowfrom<=1: 路线数=0条, 无法折算退化比例，原因是分母为0 (DEGENERATE_ZERO_DENOMINATOR)。
   - 分档 lowfrom<=2: 路线数=11条, 退化数=11条 (100.00%, 显式标记 DEGENERATE 并排除出总判)。
     其中所有观测正样本始终同向路线=6条, 存在翻转/混合路线=5条。
     同向路线区块间隙: count=6, min=233, max=283057, gap=1计数=0。
     翻转/混合路线区块间隙: count=5, min=108475, max=364683, gap=1计数=0。
   - 分档 lowfrom<=5: 路线数=33条, 退化数=22条 (66.67%, 显式标记 DEGENERATE 并排除出总判)。
     其中所有观测正样本始终同向路线=17条, 存在翻转/混合路线=16条。
     同向路线区块间隙: count=23, min=4, max=283124, gap=1计数=0。
     翻转/混合路线区块间隙: count=30, min=164, max=364683, gap=1计数=0。
4. 最终裁决与资金公理判定:
   - 负向结论接受 (NEGATIVE_FINDINGS_ACCEPTED)。
   - 对称 max-margin > 1 筛选并不能证明同向套利机会的留存。在 655 笔对称正样本中，43 笔出现方向翻转；在跨区块采样中，翻转率高达 32.30% (104/322)。
   - 在参与地址<=2的候选路线中，100.0% 属于 n < 5 的小样本退化，且在跨区块出现时无一例连续区块 (gap=1计数全部为0)。
   - 关联资金仅代表对手历史已捕获金额，未来可获得 USD/h 判定为 UNKNOWN，严禁造假为存在正现金流机会。
```

---

## 8. 交付作者声明

- **交付作者**: `worker` (严禁伪造 `primary_*` 审批标记)；
- **执行模型**: `gemini-3.8-flash-medium`；
- **负向发现接受政策**: `NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING`；
- **小样本退化政策**: `DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY`。
