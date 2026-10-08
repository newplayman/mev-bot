# T008f: 同一确定性目标状态跨规模（Cross-Size）计划对比与 Guard 边界审查报告

> **核心声明与交付者身份**：
> - **交付作者**：`worker`（独立执行与零信任复核，无任何虚假 primary_* 审批签字）。
> - **无写死结论**：所有结论句严格由判据变量动态组装生成；结论为负、样本退化属客观事实，不作任何粉饰。
> - **数值与差值至上**：拒绝以形容词代替计算，所有比对必须列出精确整数及 Decimal 换算差值；不可折算项明确标记为 `UNKNOWN` 并说明原因。

---

## 1. 源码、输入与 ABI 规范锚定 (Source 9c & Input Checksums)

- **9c Commit SHA**: `9c6884f0f1c923ffa84c197da8913b9856125939`
- **`rh_plan/src/abi.rs` SHA**: `8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344`
- **`rh_plan/src/range_guard.rs` SHA**: `2e47204b7abad152afc90a659e81c3a3b2b08ab214f56ede82782987472994aa`
- **`rh_plan/src/plan.rs` SHA**: `daad0bc09852fd0b52affb9e3bc8d31bc9eb2bb03dcb4de0ce87a8150e35d44b`
- **`rh_signer/src/abi.rs` SHA**: `09ea633f613b62ad3236b74521267a6df81a978d0beb742cb99bac7e24211326`
- **执行器选择器**: `0x38c73b70` (`executeArbGuarded`)
- **真实事件 Topic0**:
  - `ArbExecuted`: `0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1`
  - `ArbSkipped` (实盘与模拟真实 9c 签名): `0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad`
  - `ArbSkipped` (旧规格/草案错误拼写): `0x8e83344d03e9ffaa22c7f5f9fbc8be5b0728c3ee594cfa5848bbff392659a859`（出现次数：0）

---

## 2. 模拟全集（104 笔）同状态聚类与跨计划分类

- **总模拟记录数 (Denominator)**: 104 条
- **TraceGas 记录数**: 104 条（104 笔精确 1-to-1 关联，`exact_trace_join_pass` = True，calldata SHA、block_hash、from、to、root_gas_used_raw 与 int 均 100% 校验一致）
- **严格唯一目标状态数 `(target_block, target_block_hash)`**: 69 个
- **存在跨 Quote 重合模拟的目标状态数**: 35 对
- **双向 RPC 状态**: 全部 `eth_call.ok == True` 且 `debug_trace.ok == True`
- **脏补位 (Dirty Padding) 出现数**: 0 处

### 35 对重合目标状态之计划分类
| 分类 | 数量 | 占比 (分母=35) | 性质说明 |
| :--- | :--- | :--- | :--- |
| **同路径、同金额 (Same Route, Same Amount)** | 19 对 | 54.29% | T007t 同金额分析子集，不计入本次跨规模统计 |
| **不同路径 (Different Routes)** | 15 对 | 42.86% | 路径不同（包含不同池子或不同代币循环），不构成同一路径对比 |
| **同路径、不同金额 (Same Route, Different Amount)** | **1 对** | **2.86%** | **T008f 核心目标：跨规模（Cross-Size）样本** |

---

## 3. 跨规模案例详析：Target 82970216 (Seq 31 vs Seq 32)

### 3.1 目标状态与计划基本属性
- **目标区块高度**: `82970216`
- **目标区块哈希**: `0xe4223af01a0ee852092fde58d3f48df3093c07c94189f802d02f2aca649c3355`（严格同一确定性状态）
- **旧计划 (Seq 31)**: Quote Block `82970214`, Offset `2` (q+2 模拟) -> **`ArbSkipped`**
- **新计划 (Seq 32)**: Quote Block `82970215`, Offset `1` (q+1 模拟) -> **`ArbExecuted`**

### 3.2 路径一致性验证（证明为严格同一路径，而非标签推断）
- **Token Quote**: `0x0bd7d308f8e1639fab988df18a8011f41eacad73` (WETH on Arbitrum)
- **Token Base**: `0x39dbed3a2bd333467115de45665cc57f813c4571`
- **Direction**: `2`（两计划完全一致）
- **LegA SHA-256**: `e5568b9b424d6b65278784d0b171b6e3a6222348b98eaff1e3855996f5321c1b`（长度 20 字节，完全一致）
- **LegB SHA-256**: `63a622c130ffff1c141d6a1afdafd834348266f62df7a0f41d9af35cc6a0ac4d`（长度 20 字节，完全一致）
- **守卫池列表**:
  - Guard 0: V3 Pool `0x9990de5a2eadfa50112077dae6630864d29ac309` (kind=2)
  - Guard 1: V3 Pool `0x51b6ca77deae9f17c1d89edfb301ae50053c57a5` (kind=2)

### 3.3 参数变动与 Guard 边界审查
- **输入金额 (amount_in)**:
  - 旧计划: `38785110888534816` wei (~0.038785 ETH, 约 100 USD)
  - 新计划: `9696277722133704` wei (~0.009696 ETH, 约 25 USD)
  - 金额差值: `-29088833166401112` units
  - 缩减比例: `0.25` (刚好 1/4 规模)
- **最低利润阈值 (min_profit)**:
  - 旧计划: `44185533266561`
  - 新计划: `44185533266561`
  - 差值: `0` (完全一致)
- **Deadline**:
  - 旧计划: `1791427075`
  - 新计划: `1791427075`
  - 差值: `0` (完全一致)
- **Max Block Number**:
  - 旧计划: `82970239`
  - 新计划: `82970240`
  - 差值: `+1` 块 (松弛窗口 +1)
- **实际观测值 (Observed sqrtPriceX96 at Block 82970216)**:
  - `6364474599670517000000000000000`
- **旧计划 Guard 1 边界**:
  - `[6376605204774047541203190068761, 6547897052918529859534546223771]`
  - 判定: 观测值低于下界，触发 **`BELOW_LO`** 越界
  - 违约差值: `12130605103530541203190068761`
- **新计划 Guard 1 边界**:
  - `[6358014671424091533141241319292, 6521185909873160680439434423456]`
  - 边界变化: 下界下移 `18590533349956008061948749469`，上界下移 `26711142304536891509511801315`
  - 判定: 相同观测值在新计划边界中 **`落入有效区间`**
  - 距新下界裕度: `+6459928246425466858758680708`
  - 距新上界裕度: `+156711310202643680439434423456`

### 3.4 财务收益与 Gas 消耗（严格 Decimal 计算）
- **新计划执行事件毛利润 (raw realized profit)**: `82178494098674` wei (Quote Token: WETH, 18 decimals)
- **基准公开报价价格**:
  - ETH/USD: `2578.3089878843375`
  - Gas Price: `31000000` wei (0.031 Gwei)
- **毛利润折算**:
  - Native ETH: `0.000082178494098674` ETH
  - 毛利润 USD: `0.2118815499454111630082241185000` USD
- **Gas 消耗与 L2 根费用**:
  - 旧计划模拟消耗 Gas: `54350` (`0xd44e`)，折合 L2 费用 `0.0043440638982369260368750` USD
  - 新计划真实执行消耗 Gas: `464191` (`0x7153f`)，折合 L2 费用 `0.0371016626492455737623375` USD
- **扣除 L2 根费用后净利润**:
  - `0.1747798872961655892458866185000` USD
- **未定项声明 (UNKNOWN)**:
  - L1 数据批处理费用 (Data Gas Fee): `UNKNOWN`（离线模拟未记录真实 L1 calldata posting cost）
  - 实盘对抗性竞价与前置排队磨损: `UNKNOWN`（无实盘 mempool 竞价数据）

---

## 4. 严谨因果关系排查与退化审查 (No 'Size Reduced Caused Success')

### 4.1 混淆变量与因果不成立论证
虽然旧计划（100 USD 规模）被跳过而新计划（25 USD 规模）执行成功，但**绝不可归因于“缩小资金规模导致执行成功”**：
1. **Quote 区块不同导致的价格基准平移**：旧计划由区块 `82970214` 报价生成，新计划由区块 `82970215` 报价生成。新区块带来了新的现货观察价格 `s0`。
2. **Guard 下界自适应重算**：新计划 Guard 1 下界从 `6376605204774047541203190068761` 降低到了 `6358014671424091533141241319292`。即使价格观测值 `6364474599670517000000000000000` 丝毫未变，它之所以能通过 Guard 验证，主要原因是**报价更新带来的下界门槛下移**，而非资金规模变小。
3. **资金规模与价格冲击**：资金变小确实会减小滑点，但在本合约架构中，Guard 拦截发生在套利执行**之前**（前置静态价格/储备检查）。因此，决定计划是跳过还是执行的直接机制是 Guard 边界，而非事后执行滑点。

### 4.2 样本退化判定 (DEGENERATE)
- 同状态跨规模比对样本数: `n = 1`
- 最小有效统计阈值: `5`
- 结论: **`DEGENERATE (n < 5)`**。样本严重不足，属于单个孤立观测案例，不可外推为通用统计规律，必须严格排除出系统级总判。

---

## 5. 反例清单审查 (Counterexamples & Edge Cases)

1. **同区块不同哈希 (Same Block Different Hash)**: `0` 笔（未发生分叉或节点状态裂变）。
2. **同状态不同路径 (Different Routes)**: `15` 对（重合目标状态中多路径探索）。
3. **同状态同金额 (Same Route Same Amount)**: `19` 对（属于 T007t 范围，不计入跨规模）。
4. **代币反向循环 (Reversed Assets)**: `0` 笔（资产顺序严格一致）。
5. **RPC 或原始数据缺失 (Missing Raw)**: `0` 笔（104 笔全部具备完整 raw calldata 与 tracegas）。
6. **假冒 ArbSkipped 事件 (Fake S Topic `0x8e833...`)**: `0` 笔（全部符合 9c 实际事件 `0xdabaccf...` 共 33 笔）。

---

## 6. 后续离线反事实前向模拟 (Counterfactual Forward Simulation) 规格

为在无 RPC 环境下彻底解耦“规模变化”与“Guard 变化”的因果贡献，需要实施受控反事实模拟：
- **测试矩阵设计**:
  1. **Control A (原始旧计划)**: Amount=38785110888534816, Guard=Seq31边界 -> 预期: Skip
  2. **Control B (原始新计划)**: Amount=9696277722133704, Guard=Seq32边界 -> 预期: Execute
  3. **Counterfactual 1 (大金额 + 新Guard)**: Amount=38785110888534816, Guard=Seq32边界 -> 检验大金额是否因通过Guard而执行、执行毛利是否盈利
  4. **Counterfactual 2 (小金额 + 旧Guard)**: Amount=9696277722133704, Guard=Seq31边界 -> 检验小金额是否同样被旧Guard拦截
- **涉及 9c 源码锚点与代码跨度**:
  - `rh_plan/src/range_guard.rs:90-140` (`compute_v3_v4_bounds`)
  - `rh_plan/src/range_guard.rs:13-20` (`is_valid_excess_bps`)
  - `rh_plan/src/range_guard.rs:22-60` (`resolve_plan_leg_direction`)
  - `rh_plan/src/plan.rs:141-170` (amountIn 解析与校验)
  - `rh_plan/src/plan.rs:330-365` (`compute_gross_min_profit`)
  - `rh_plan/src/plan.rs:411-440` (`residual_cap_bps`)
  - `rh_plan/src/plan.rs:490-560` (Guard 动态构建循环)
  - `tools/shadow/sizing.py:25-50` (Morpho 借贷上限与 Gas 扣除)

---

## 7. 动态组装裁决文本 (Dynamic Assembled Verdict)

> 在观察到的 104 次模拟（对应 52 个候选计划）中，存在 69 个严格唯一的 (target_block, target_block_hash) 目标状态。 其中共有 35 个目标状态存在跨 Quote 的重合模拟：19 组同路径同金额计划（same route same amount），15 组不同路径计划（different routes），相同路径而金额不同（guards与maxBlock亦改变）的跨规模计划（cross-size）数量为 1 组。 【DEGENERATE】同状态跨规模对比样本量 n=1 < 5，样本退化，不可外推为通用统计规律，必须严格排除出总判。 唯一同状态跨规模案例位于 Target Block 82970216（Hash 0xe4223af01a0ee852092fde58d3f48df3093c07c94189f802d02f2aca649c3355）：旧计划 Seq 31（输入金额 38785110888534816 units）被跳过 ArbSkipped；新计划 Seq 32（输入金额 9696277722133704 units，规模缩减为原来的 0.25）成功执行 ArbExecuted。 因果关系审定：在金额缩减的同时，新计划基于新鲜 Quote 区块使 Guard 1 下界由 6376605204774047541203190068761 调整至 6358014671424091533141241319292（下移 18590533349956008061948749469），使实际观测值 6364474599670517000000000000000 从越界状态（低于旧下界 12130605103530541203190068761）落入新有效区间（高于新下界 6459928246425466858758680708 且低于新上界 156711310202643680439434423456）。由于金额调整伴随 Guard 阈值自适应重算，无法单独归因于‘缩减规模导致成功’（NO 'size reduced caused success'），亦严禁据此推导未来 EV 或制定宽松准入策略。 新计划固定末态模拟返回毛利润 82178494098674 units（折合 0.2118815499454111630082241185000 USD），消耗 Root Gas 464191（折合 L2 根费用 0.0371016626492455737623375 USD），毛利减声明L2根费用情景余量为 0.1747798872961655892458866185000 USD；L1 数据费用与实盘竞价磨损状态记为 UNKNOWN。


二级限定验收：独立raw built/calldata匹配52计划/104fillsim；trace用UTF8calldataSHA+targethash+from/to+gas/value六字段唯一join，104/104 roothex==typedint≤gas，canonicaltrue；独立分组69state/35double，19same-route-sameamount/15diffroutes/1crossamount，与worker逐项同。独立4源SHA确认，workerplan.rs旧19bb…错误，改实际daad…（仅常量与文档）。seq31/32 minProfit、deadline不变，amount1/4且guards/maxBlock同时变，不能归因amount。此前已独核rawS emitter/topic与rawE amount/floor，费用小数差<1e-20USD。script泛用zip少row守恒/targetgasvalue验证、decodederror未隔离、main events不给expectedemitter、价格与gasprice写死为此实际case、配置缺decimals默认18；future输入不可用其认证。worker actualquoteUSD本例与rawpublic确同，主接受仅冻结n1案例，不放宽guard、不认证新getterobserved，不当真实到账或未来净EV。主canonicaltrace是记录声明，不新独立链头证明。
