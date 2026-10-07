# T009b 跨块端点价格源事件年龄分布与条件套利机会分析报告

> **评定纪律与第一性原理声明**：
> 1. 本报告严守第一性原理与链上真实事实，所有结论句必须由判据变量与实测数据动态拼装，数据翻转结论自动翻转；**结论为负是可接受、甚至预期的结果，绝不粉饰**。
> 2. **严禁用形容词替代计算**。任何判定必须紧跟实测数值与差值；做不出换算显式注明「无法折算，原因是 X」。
> 3. **判据退化显式报告**。分母接近 0、某档位样本量 $n < 10$ 时显式标 `DEGENERATE` 并排除出总判，不得混入总裁决。
> 4. **物理常识与因果边界**：carry-forward 在无新链上事件时延续端点价格是客观状态的准确延续，输入完备代表价格区间源覆盖（priceintervalsourcecoverage），而非全新流动性位图（fresh L/statebitmap）。不可因源事件陈旧而声称 carry-forward 价格无效，亦不可重新分类 qb 因果。所有关联净收益均为被动观察到的历史对手收益，**明确声明非自身策略可捕获利润率（explicitly not own $/h）**。

---

## 1. 真实数据源谱系（Source Lineage）与环境核对

### 1.1 输入基准文件元数据与 SHA256 哈希
- **基础套利数据库**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl`
  - **SHA256 哈希值**：`2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1`
  - **观测窗口**：$71,999.413248$ 秒，折合 **$19.999837$ 小时**。
  - **严格 2-Leg V3 准入样本**：全量 12,403 笔中，排除非 2 腿、触碰 Hook 及非 V3 组合后，严格准入 **3,117 笔**。
- **端点状态文件**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl`
  - **全量记录数**：**3,117 笔**。
  - **对应 T007a 分类基准**：
    - `SPOT_PASSED_END_PREV`: 1,723 笔
    - `ONLY_PRETX_B`: 48 笔
    - `BOTH_ABSENT`: 311 笔
    - `UNKNOWN`: 1,035 笔
- **输出文件**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009b_price_freshness.json`

---

## 2. 跨块端点价格源事件比对机制（Task 1）

### 2.1 边界判定与公式定义
对于套利发生块 $b$（`arbitrage_block`）：
1. **有效跨块前置边界**：$\text{effective boundary} = b - 1$。
2. **源事件块检查**：池状态中的 `source_event_block` 须满足 $lastsourceeventblock \le b - 1$。
3. **事件年龄定义**：$age = (b - 1) - source\_event\_block$。
4. **异常值保留原则**：
   - 若池端点状态缺失或 `source_event_block is None`，显式标记为 `UNKNOWN`，保留不丢弃。
   - 若 `source_event_block` 非合法整型（如 NaN / 非数值），显式标记为 `INVALID`。
   - 若 $source\_event\_block > b - 1$，即差值 $< 0$，显式标记为 `FUTURE`。
   - 双池配对年龄：$paired\_max\_age = \max(age_0, age_1)$。若任一池为 `UNKNOWN`，则整体为 `UNKNOWN`；若任一池为 `FUTURE/INVALID`，则整体为 `INVALID_OR_FUTURE`。

### 2.2 全量 3,117 笔池级端点实测数据
- 全量 3,117 笔套利交易共涉及 **6,234 个池端点**：
  - 合法有效状态（`VALID`）：**5,118 个**
  - 缺失状态（`UNKNOWN`）：**1,116 个**（由 1,035 笔存在单池或双池状态缺失的交易构成）
  - 未来异常状态（`FUTURE`）：**0 个**
  - 非法数据状态（`INVALID`）：**0 个**

---

## 3. 年龄区间分箱分布与条件套利机会（Task 2 & Task 3）

### 3.1 年龄区间分箱（Age Bins）实测数据表

分箱区间按照指令严格定义：`0`、`1`、`2-8`、`9-32`、`33-128`、`129+`、`UNKNOWN`、`INVALID_OR_FUTURE`。
观测时间窗口 $T = 19.999837$ 小时。

| 年龄分箱 (Age Bin) | 交易笔数 ($n$) | 样本占比 (%) | 独立机会群组 (Unique Cohorts) | 已知净额 ($) | 未知净额笔数 | 对手被动净额速率 ($/h)* | T007a 分类分布 ($n$) | 统计退化状态 |
|---|---|---|---|---|---|---|---|---|
| **0** | 206 | 6.61% | 184 | $64.996973 | 1 | $3.249875/h | SPOT: 174, PRETX: 25, ABSENT: 7 | `NORMAL` ($n \ge 10$) |
| **1** | 138 | 4.43% | 129 | $33.640600 | 0 | $1.682044/h | SPOT: 125, PRETX: 8, ABSENT: 5 | `NORMAL` ($n \ge 10$) |
| **2-8** | 224 | 7.19% | 205 | $34.342608 | 0 | $1.717144/h | SPOT: 210, PRETX: 5, ABSENT: 9 | `NORMAL` ($n \ge 10$) |
| **9-32** | 232 | 7.44% | 214 | $19.942867 | 1 | $0.997151/h | SPOT: 203, PRETX: 3, ABSENT: 26 | `NORMAL` ($n \ge 10$) |
| **33-128** | 252 | 8.08% | 247 | $10.473218 | 7 | $0.523665/h | SPOT: 211, PRETX: 1, ABSENT: 40 | `NORMAL` ($n \ge 10$) |
| **129+** | 1,030 | 33.04% | 993 | $43.989536 | 15 | $2.199495/h | SPOT: 800, PRETX: 6, ABSENT: 224 | `NORMAL` ($n \ge 10$) |
| **UNKNOWN** | 1,035 | 33.21% | 989 | $32.810801 | 3 | $1.640553/h | UNKNOWN: 1,035 | `NORMAL` ($n \ge 10$) |
| **INVALID_OR_FUTURE** | 0 | 0.00% | 0 | $0.000000 | 0 | 无法折算，原因是样本为0 | 无 | `DEGENERATE: 样本笔数 n=0` |
| **全量总计** | **3,117** | **100.00%** | **2,728 (去重)** | **$240.196602** | **27** | **$12.009928/h** | **全项守恒** | **差值 = 0** |

*\* 注：对手被动净额速率仅为被动观察到的历史对手净收益，explicitly not own $/h，绝非自身策略可捕获利润。*

---

## 4. 机会去重与群组重叠剖析（Cohort Deduplication & Overlap）

### 4.1 独立 Cohort 守恒验证
- **聚合键定义**：$\text{Cohort Key} = (b, \text{canonical\_pair})$，其中 $\text{canonical\_pair} = \text{tuple}(\text{sorted}([token0, token1]))$。
- **实测总群组数**：全量 3,117 笔交易聚合为 **2,728 个** 独立 Cohort，与 T007a 准入结果完全一致，差值为 **0**。
- **多分档跨度群组（Mixed-bin Cohorts）**：
  - 单一分档群组数（Single-bin）：**2,523 个**
  - 多分档重叠群组数（Multi-bin）：**205 个**
  - **成因第一性原理剖析**：同一块 $b$ 内针对同一对代币，存在不同池子组合（例如不同的费率池或不同工厂来源），各池的历史事件活跃度不同导致成对最大年龄落在不同分档；统计时已显式隔离去重，各分档展示自身独立出现的去重群组数，无重复机会虚增。

---

## 5. 条件机会分布核心结论（动态判据拼装）

根据自动化脚本 `t009_price_freshness.py` 实测变量拼装之总裁决：

1. **【样本守恒检验】** 全量候选交易总数=3117，各分箱计数之和=3117，数量差值=0 (守恒状态=True)；总去重机会群组 (Unique Cohorts)=2728。
2. **【新鲜度分布数值】** 前置紧邻块极度新鲜档 (age in [0, 1]) 交易数=344 (占比=11.04%)；陈旧延迟档 (age >= 129) 交易数=1030 (占比=33.04%)；状态缺失 UNKNOWN 档交易数=1035 (占比=33.21%)。陈旧档与极度新鲜档数量差值=686 (比率=2.99x)。
3. **【条件机会分布检验】** SPOT_PASSED_END_PREV 总数=1723；其中处于极度新鲜档 (age in [0, 1])=299 (占比=17.35%)；处于陈旧延迟档 (age >= 129)=800 (占比=46.43%)。陈旧档与极度新鲜档 SPOT 机会差值=501。
4. **【统计退化警示】** 存在退化分档 (n < 10): `['INVALID_OR_FUTURE']`，已显式标 DEGENERATE 并排除出总判。
5. **【因果与物理边界声明】** carry-forward 在无新事件时延用端点价格是客观链上状态的正确延续，输入完备代表价格区间源覆盖，不代表全新流动性位图。所有分档关联净额均为被动观察到的历史对手净收益，explicitly not own $/h，严禁宣称为自身可捕获套利收益。

---

## 6. 测试与因果隔离验证（Task 4）

单元测试套件 `test_t009_price_freshness.py` 验证通过，覆盖：
1. `stale`: 历史陈旧事件精确落入 `129+` 档位。
2. `future`: 块序逆向事件被标记为 `FUTURE` 并隔离至 `INVALID_OR_FUTURE`。
3. `null`: 缺失输入无损保留为 `UNKNOWN`。
4. `boundarydifferentfromsource`: 覆盖 $boundary \ne source$ 的各离散点边界。
5. `txintrablk causal isolation`: 块内 $before\_tx$ 修改与跨块端点 $end\_prev\_block$ 严格物理隔离，无因果污染。
6. `fixture retention`: 遵从无删除原则，所有测试夹具均保留在磁盘目录中。
