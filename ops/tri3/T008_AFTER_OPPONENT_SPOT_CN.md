# T008e 对手套利后块末残余即期价差 (After-Opponent Spot Residue) 测量与路由参与度审计报告

## 1. 测量目标、公理边界与因果性声明

- **测量目标**: 针对 T007a 确定的 3117 笔严格双腿 Uniswap V3 竞争者套利交易，评估在已知对手方（现任者）套利执行后且所在区块结束时（`END_ARB_BLOCK`），池子间是否存在残余纯 AMM 现货费后价差边际（residual pure AMM spot fee margin），并与套利发生前的区块末状态（`END_PREV`）进行对比，同时审计路由对的历史参与度。
- **微分即期边际公理**: 纯 AMM 即期费后正边际（`INFINTESIMAL_SPOT_DIAGNOSTIC`）仅为套利发生的必要条件，**绝非充分条件**。任何真实可执行策略必须考虑交易尺寸（sizing）、订单簿流动性深度（full depth）、跨 tick 穿透、代币转账税（tax）、hook 交互与 gas 成本。严禁单凭即期价格差推导期望值 (EV) 或臆造虚假可执行成交。
- **被动观察收益非因果声明**: 报告中统计的对手方历史已知净收益总和（`res_pos_known_net_usd_sum = 101.0978 USD`，折算率 `5.0549 USD/h`）为历史竞争者已经捕获的资金（already captured incumbent money），**绝非留存给新进入者的残余机会**。
- **残余机会不可知声明**: 在缺乏执行器模拟（executor sim）、深度建模与税费计算的情况下，残余真实可捕获 USD/h 明确判定为 `UNKNOWN`。
- **负向发现可接受原则**: 竞争者在执行后将价差完全吃平（`EXHAUSTED_BY_OPPONENT = 1068` 笔）属于完全合乎经济学常理的预期发现，客观事实不予粉饰。
- **状态时效与延续 (Carryforward) 边界**: `end_arb_block` 状态来自该区块末有效延续状态。若某池在该块内未发生新的 Swap，其 `source_event_block` 保持为更早的事件区块，但这并不代表价格无效（"Source slot age doesn't mean price invalid"）。必须明确区分数据源事件区块（`source_event_block`）与状态评估目标区块（`arbitrage_block`）。
- **数据源固有局限保留**: 本数据源仅追踪 Swap 事件日志，未追踪 Mint/Burn 事件对流动性的调整，且不包含有限执行深度 bitmap。两池必须具有完全一致的代币对且元数据完备，否则判定为覆盖未知（`STATE_UNKNOWN`）。

---

## 2. 输入审计与完整 SHA256 溯源

所有输入均来自只读证据源与静态清单，哈希校验如下：

| 数据源标识 | 本地绝对路径 | 文件大小 (Bytes) | 记录规模 | SHA256 校验和 |
| :--- | :--- | :--- | :--- | :--- |
| `T005_basis` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl` | 23,285,134 | 12,404 行 (1 元数据 + 12,403 交易) | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` |
| `T007_endstates` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl` | 7,589,682 | 3,117 行 | `12b9f54369fc1bbb610f9bd6e224130c221a7a3fa4e6821231071cd07452f5b5` |
| `T007_provenance` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates_provenance.json` | 913 | 5 个分段 | `a9c237f254d6701626efefdf14e9cb3ed0f87004252ed1dac90c906a92431e7f` |
| `T007_extract_py` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_extract_endstates.py` | 4,227 | 50 行代码 | `6f6f22351dd0fffaff5a4722a245d61a8694cb36b1b3a139fe6d01c472a18f76` |
| `T007a_summary` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007a_exact/t007_endstate_summary.json` | 3,502 | 4 个时序类 | `2c185f5d5a1dad2af3b7b3bbf7be29e54faa3dee8d592286eff55ed82dd2451e` |
| `T008_associations`| `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_seed_basis_associations.json` | 6,564 | 8 个种子池 | `29299634de2a06299a9c7461bbcde73a070a2c77166266f01ac82c82022c4d4c` |
| `T008_inventory` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_seed_static_inventory.json` | 5,593 | 8 个种子池 | `d4403f7ceb32cca044b75723395807deaab56a7083e058e770f7f922346a633c` |

- **总观察时间窗口**: `71999.413248` 秒 (`19.999837` 小时)。
- **基准分母**: `3117` 笔（严格双腿 Uniswap V3 样本集）。

---

## 3. 数学公式与精确有理数定义

每个 Uniswap V3 池 $i$ 的现货价格为 $P_i = \frac{(\text{sqrtPriceX96}_i)^2}{2^{192}}$。对于相同代币对的池 A 与池 B，扣除双方实际声明费率 $fee_A, fee_B$（取自实际元数据，单位 ppm，不猜值）后的往返即期汇率乘数：

$$\text{FeeFactor} = \frac{(10^6 - fee_A) \times (10^6 - fee_B)}{10^{12}}$$

$$\text{Ratio}_{A \to B} = \frac{(\text{sqrtPriceX96}_B)^2}{(\text{sqrtPriceX96}_A)^2} \times \text{FeeFactor}$$

$$\text{Ratio}_{B \to A} = \frac{(\text{sqrtPriceX96}_A)^2}{(\text{sqrtPriceX96}_B)^2} \times \text{FeeFactor}$$

$$\text{Margin} = \max(\text{Ratio}_{A \to B}, \text{Ratio}_{B \to A}) - 1$$

若 $\text{Margin} > 0$，判定存在即期正价差；若 $\text{Margin} \le 0$，判定无即期价差。全流程采用 Python `fractions.Fraction` 进行严格任意精度有理数运算。

---

## 4. 样本守恒性与单时点即期价差对比

### 4.1 样本守恒性审计

- **总评估候选样本数**: `3117` 笔
- **转移类别汇总样本数**: `3117` 笔
- **守恒性差值**: `0` 笔（守恒状态: `True`）

### 4.2 单时序切片价差对比 (`END_PREV` vs `END_ARB_BLOCK`)

| 时序评估切片 | 正价差样本数 (Margin > 0) | 占比 (%) | 非正价差样本数 (Margin <= 0) | 占比 (%) | 状态未知数 (Unknown) | 占比 (%) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`END_PREV` (对手交易前块末)** | 1,723 | 55.2775 | 359 | 11.5175 | 1,035 | 33.2050 |
| **`END_ARB_BLOCK` (对手交易后块末)** | 698 | 22.3933 | 1,419 | 45.5245 | 1,000 | 32.0821 |
| **时序演进净差值 (Arb - Prev)** | **-1,025** | **-32.8842** | **+1,060** | **+34.0070** | **-35** | **-1.1229** |

> **计算事实**: 在对手方套利交易完成后，正价差笔数由 1,723 笔骤降至 698 笔，净减少 1,025 笔，**衰减幅度为 59.4893%**。

---

## 5. 几何时序 3x3 联合状态转移矩阵与分类分布

### 5.1 3x3 状态转移矩阵

评估样本在两个时序切片的状态对齐交叉分布如下：

| `END_PREV` 状态 \ `END_ARB_BLOCK` 状态 | ARB_POSITIVE (笔) | ARB_NON_POSITIVE (笔) | ARB_UNKNOWN (笔) | 行总计 (笔) |
| :--- | :--- | :--- | :--- | :--- |
| **PREV_POSITIVE** | 655 | 1,068 | 0 | 1,723 |
| **PREV_NON_POSITIVE** | 30 | 329 | 0 | 359 |
| **PREV_UNKNOWN** | 13 | 22 | 1,000 | 1,035 |
| **列总计 (笔)** | **698** | **1,419** | **1,000** | **3,117** |

### 5.2 互斥几何时序分类分布与退化状态

| 联合时序类别 | 样本数 (n) | 占比 (%) | 退化判定 (Degenerate) | 状态定义说明 |
| :--- | :--- | :--- | :--- | :--- |
| `EXHAUSTED_BY_OPPONENT` | 1,068 | 34.2637 | NORMAL (n=1068 >= 5) | 对手套利前有正价差，套利后价差被吃平归零或变负 |
| `BOTH_POSITIVE` | 655 | 21.0138 | NORMAL (n=655 >= 5) | 对手套利前有正价差，套利后块末依然残留正价差 |
| `NEITHER_POSITIVE` | 329 | 10.5550 | NORMAL (n=329 >= 5) | 对手套利前与套利后块末均无正价差 |
| `OPPONENT_CREATED_RESIDUE` | 30 | 0.9625 | NORMAL (n=30 >= 5) | 对手套利前无正价差，套利后因对手或块内其他交易造成价差偏离 |
| `STATE_UNKNOWN` | 1,035 | 33.2050 | NORMAL (n=1035 >= 5) | 缺失任一阶段有效状态切片或元数据缺口 |
| **总计** | **3,117** | **100.0000** | **NORMAL** | **严格守恒，无类别丢失** |

---

## 6. 去重机会视图 (Unique Block-Pair Cohorts)

同一区块内同一交易对可能被多次触发套利。按 `(arbitrage_block, canonical_pair)` 去重后的分布如下：

- **独立区块-交易对唯一次数 (Unique Cohorts)**: `2,728` 个
- **去重后守恒差值**: `0` 个 (2,728 - 2,728 = 0)

| 联合时序类别 | 去重机会数 (Unique Cohorts) | 占比 (%) | 说明 |
| :--- | :--- | :--- | :--- |
| `EXHAUSTED_BY_OPPONENT` | 939 | 34.4208 | 独立机会被对手方完全吃平 |
| `BOTH_POSITIVE` | 567 | 20.7845 | 独立机会在对手方执行后仍残余价差 |
| `NEITHER_POSITIVE` | 311 | 11.4003 | 独立机会在两个切片均不具备价差 |
| `OPPONENT_CREATED_RESIDUE` | 25 | 0.9164 | 独立机会由对手方交易引发新价差 |
| `STATE_UNKNOWN` | 886 | 32.4780 | 状态缺失或覆盖不足 |

---

## 7. 历史路由对参与度与分档退化检测

在 3,117 笔候选样本中，共涉及 **296 个独立路由对 (Route Poolset)**。与全量 12,403 笔历史套利交易进行关联匹配，分档统计如下：

| 历史交易频次分档 | 独立路由对数 (Route Count) | 候选样本交易数 (Tx Count) | 退化判定 (Degeneracy) | 状态说明 |
| :--- | :--- | :--- | :--- | :--- |
| **`<=2` 档 (低频/长尾路由)** | 152 | 178 | NORMAL (route_n=152 >= 5) | 历史仅出现 1~2 次的低频路由 |
| **`3..5` 档 (中低频路由)** | 48 | 185 | NORMAL (route_n=48 >= 5) | 历史出现 3~5 次的路由 |
| **`6..20` 档 (中高频路由)** | 64 | 655 | NORMAL (route_n=64 >= 5) | 历史出现 6~20 次的活跃路由 |
| **`>20` 档 (拥挤/高频路由)** | 32 | 2,099 | NORMAL (route_n=32 >= 5) | 历史出现 >20 次的高竞争路由，占据候选交易总量的 67.34% |

- **控制器归属声明**: 尽管交易复发，**严禁断言其背后属于独立控制器**（"not claim independent controllers"），同一实体可能使用多个地址或合约。
- **种子池触及统计**: 296 个独立路由对中，共有 **12 个路由对** 包含 T008 种子池列表中的池子。

---

## 8. 双路独立候选排名 (Separated Clause Rankings)

针对对手套利后仍具备残余正边际（`end_arb_block` Margin > 0）的 698 笔交易，分别按照“残余边际最大”与“历史观察参与者最少”两条独立子句进行单独排序，不进行任何非客观混合加权。

### 8.1 子句一：残余即期边际降序前 10 (Top 10 Residual Spot Margin)

| 交易哈希 (tx_hash) | 区块 | 残余边际 (Margin Float) | 残余边际 (Exact Fraction) | 套利前边际 | 转移分类 | 历史交易数 | 独立发起人 | 触及种子池 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0x5bcc9dac...` | 81788516 | 0.025665 | `28515298.../11110617...` | 0.068450 | BOTH_POSITIVE | 91 | 57 | False |
| `0xdba48f95...` | 81800234 | 0.013100 | `57956662.../44241771...` | 0.014772 | BOTH_POSITIVE | 9 | 8 | False |
| `0x25793f72...` | 82147100 | 0.010317 | `50080287.../48540278...` | 0.012688 | BOTH_POSITIVE | 9 | 8 | False |
| `0xfbd00efc...` | 81809348 | 0.010101 | `19574458.../19378713...` | 0.015120 | BOTH_POSITIVE | 1 | 1 | False |
| `0x4fbfaf73...` | 81966524 | 0.008985 | `43615367.../48540278...` | 0.011832 | BOTH_POSITIVE | 9 | 8 | False |
| `0x89eecb79...` | 82154441 | 0.008976 | `43573715.../48540278...` | 0.011843 | BOTH_POSITIVE | 9 | 8 | False |
| `0x203597d5...` | 81800160 | 0.008945 | `39572621.../44241771...` | 0.012693 | BOTH_POSITIVE | 9 | 8 | False |
| `0xc77e4cb0...` | 82386401 | 0.008581 | `10486812.../12221295...` | 0.009367 | BOTH_POSITIVE | 4 | 2 | False |
| `0xb3a8a301...` | 82253303 | 0.008307 | `40321287.../48540278...` | 0.012574 | BOTH_POSITIVE | 9 | 8 | False |
| `0xb04149fa...` | 82260273 | 0.008272 | `40151978.../48540278...` | 0.012278 | BOTH_POSITIVE | 9 | 8 | False |

### 8.2 子句二：低观察参与发起人升序前 10 (Top 10 Low Observed From)

筛选发起人数量最少（长尾池对）、且残余边际 > 0 的案例：

| 交易哈希 (tx_hash) | 区块 | 独立发起人 | 历史交易数 | 残余边际 (Margin Float) | 转移分类 | 触及种子池 | 历史净收益 ($) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0xfbd00efc...` | 81809348 | 1 | 1 | 0.010101 | BOTH_POSITIVE | False | 0.015537 |
| `0xd57c88e7...` | 82106586 | 1 | 1 | 0.003777 | STATE_UNKNOWN | False | 0.002378 |
| `0xe1e80e4f...` | 82390026 | 1 | 1 | 0.003776 | BOTH_POSITIVE | False | 0.103885 |
| `0x5cb76f4f...` | 82181585 | 1 | 1 | 0.003331 | BOTH_POSITIVE | False | 0.006935 |
| `0xa5e70352...` | 82394025 | 1 | 1 | 0.001853 | BOTH_POSITIVE | False | 0.038165 |
| `0xa33ecf54...` | 82394032 | 1 | 1 | 0.001853 | BOTH_POSITIVE | False | 0.037597 |
| `0xd56d5e0d...` | 82061093 | 1 | 1 | 0.001691 | BOTH_POSITIVE | False | 0.007559 |
| `0x7a3db1eb...` | 82236521 | 1 | 1 | 0.001399 | BOTH_POSITIVE | False | 0.006180 |
| `0xbf8001be...` | 82236528 | 1 | 1 | 0.001399 | BOTH_POSITIVE | False | 0.006180 |
| `0x9c32f837...` | 82236531 | 1 | 1 | 0.001399 | BOTH_POSITIVE | False | 0.006180 |

---

## 9. 判据装配裁决 (Assembled Verdicts)

```text
样本守恒性审计: 总样本数=3117, 类别求和=3117, 差值=0, 守恒状态=True。
时序切片纯AMM即期正价差对比: END_PREV阶段正价差数=1723笔, END_ARB_BLOCK阶段正价差数=698笔, 差值=-1025笔 (对手套利后正价差衰减幅度=59.4893%)。
几何时序联合状态转移分布: EXHAUSTED_BY_OPPONENT=1068笔, BOTH_POSITIVE=655笔, NEITHER_POSITIVE=329笔, OPPONENT_CREATED_RESIDUE=30笔, STATE_UNKNOWN=1035笔。
去重机会数 (Unique Block-Pair Cohorts): 总计=2728个, EXHAUSTED_BY_OPPONENT=939个, BOTH_POSITIVE=567个, NEITHER_POSITIVE=311个, OPPONENT_CREATED_RESIDUE=25个, STATE_UNKNOWN=886个。
路由参与度分档退化检测: <=2档(route_n=152, degenerate=False), 3..5档(route_n=48, degenerate=False), 6..20档(route_n=64, degenerate=False), >20档(route_n=32, degenerate=False)。
残余即期边际最高案例: tx=0x5bcc9dac9713b91b121c00c6ecd96115baeddf5ebb39b231b2d686d4e27e5e9e, residual_margin=0.025665。
因果公理约束: 对手历史净收益总和=101.0978 USD (折算率=5.0549 USD/h), 此数值为对手方已捕获收益，残余可执行收益判定为 UNKNOWN (缺失执行器深度、尺寸、税率与gas建模)。
```

---

## 10. 执行交付审计与状态检查

- **工具执行路径**: `tools/chain_census/t008_after_opponent_spot.py`
- **单元与突变测试**: `test_t008_after_opponent_spot.py` (9/9 通过，包含 independent formula, bool injection, fee overflow, degenerate bins, missing state 等突变防御)
- **输出产物目录**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_residualspot/t008_residual_spot_summary.json`
- **操作原则验证**:
  * 无写死结论，由判据变量动态拼接；
  * 拒绝形容词代替数值，差值严格保留；
  * 负向发现客观呈现，收益边界严格声明；
  * 无 RPC/网络调用，无文件删除行为。
