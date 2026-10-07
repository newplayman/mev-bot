# T032: 基于局部 3-Word 覆盖的有限 Uniswap V3 Tick-Aware 条件报价评估器规范与分析报告

## 1. 假设与背景

### 1.1 独立实际测量假设
在 Uniswap V3 与集中流动性做市协议的离线模拟与套利探测中，若脱离实际离散订单薄深度而仅依据全局瞬时价格（如 `slot0()` 的 `sqrtPriceX96` 与初始 `liquidity`），会严重高估大额交易的执行效率并忽略滑点导致的跨 Tick 穿透阻力。
本项 T032 提出并实现全新假设与离线报价评估器：
> **核心假设**：在经由固定区块哈希（pinned blockhash）或确定性注入的局部 3 个 Word（覆盖当前价格中心 Word 及其左右相邻各 1 个 Word，共 768 个 Tick 槽位）离散状态约束下，执行精确整数级（Q96 定点与 Q128.128 移位运算）exact-input 条件报价模拟。当交易规模推动价格触及未覆盖的 3-Word 边缘且无进一步已验证的初始化 Tick 时，模拟器**严格在覆盖边缘停滞并标记为 `PARTIAL`（部分成交）**，绝不凭空捏造未采集的 Tick 流动性。

### 1.2 认证边界声明
- **局部 3-Word 覆盖范围**：本评估仅在局部 3 个 Word（$[w_{\text{center}}-1, w_{\text{center}}, w_{\text{center}}+1]$）的有效 Tick 空间内进行仿真计算。若池内深度超出此范围或初始化 Tick 被截断，评估器在元数据与状态中显式标记为 `is_partial = True` / `PARTIAL_COVERAGE_EDGE_REACHED`，**不构成全池完整 Tick 状态证明**。
- **纯数学整数仿真与零链上执行承诺**：本评估器为确定性纯数学模型，输入注入绝不构成链上执行证明（Input injection for pure math never on-chain attestation）。纯注入数据格式恒定返回 `is_actual_state_present = False`。元数据费率与原生代币税费状态标记为 `UNKNOWN`，**不声称任何链上可执行净利润（executable EV）**。
- **事实为本与负向结论可接受性**：评估结果完全取决于实际链上采集或注入的数值分布；若在双向循环中测得非正收益（$R_{\text{out}} \le R_{\text{in}}$），此为 AMM 摩擦成本与滑点下的真实客观事实，必须如实披露，严禁粉饰。

---

## 2. 核心数学模型与计算规范

### 2.1 精确整数定点数计算
- **Q96 根号价格**：严格使用 $2^{96}$ 定点整数表示，与 Uniswap V3 官方合约 `TickMath.sol` 保持完全一致：
  - $\text{MIN\_TICK} = -887272$
  - $\text{MAX\_TICK} = 887272$
  - $\text{MIN\_SQRT\_RATIO} = 4295128739$
  - $\text{MAX\_SQRT\_RATIO} = 1461446703485210103287273052203988822378723970342$
- **毛费率分母**：严格设定为 $10^6$（即 $1{,}000{,}000$）。
  - 例如输入费率 `3000` 表示 $30\text{ bps}$（即 $0.003$ 或 $0.3\%$），扣费公式为：
    $$\Delta_{\text{fee}} = \lfloor \text{amount} \times (1{,}000{,}000 - \text{fee}) / 1{,}000{,}000 \rfloor$$
  - 与 $3000\text{ bps}$（数值为 $300{,}000$，占比 $30\%$）严格区分，禁止概念混淆。输入 $\text{fee} \ge 1{,}000{,}000$ 必须严格拒绝。

### 2.2 跨 Tick 流动性更新符号规范
在单腿 Exact-Input 交易推进中：
1. **价格下行（$\text{zeroForOne} = \text{True}$，Token 0 换 Token 1）**：
   - 价格递减，Tick 递减；
   - 跨越已初始化的 Tick 时，活跃流动性更新为：
     $$L_{\text{after}} = L_{\text{before}} - \text{liquidityNet}$$
   - 下一 Tick 步进边界设定为 $t_{\text{target}} - 1$。
2. **价格上行（$\text{zeroForOne} = \text{False}$，Token 1 换 Token 0）**：
   - 价格递增，Tick 递增；
   - 跨越已初始化的 Tick 时，活跃流动性更新为：
     $$L_{\text{after}} = L_{\text{before}} + \text{liquidityNet}$$
   - 下一 Tick 步进边界设定为 $t_{\text{target}}$。

### 2.3 舍入方向规范
严格遵循 Uniswap V3 源码准则：
- 目标所需输入计算（`amount_in_to_target`）：**向上取整（Round UP）**；
- 产出代币计算（`amount_out`）：**向下取整（Round DOWN）**；
- 未消耗输入在触碰边界时停滞，确保绝不凭空产生未抵押代币。

---

## 3. 26 阶确定性梯级点与双向闭环设计

### 3.1 26 阶输入梯级生成
评估器构造 26 个确定性离散输入金额梯级点 $A_0, A_1, \dots, A_{25}$：
$$A_i = A_{\text{base}} \times 2^i \quad (i \in [0, 25], A_{\text{base}} = 1000\text{ wei})$$
采样跨度覆盖从微额 $1{,}000\text{ wei}$ 到大额 $1{,}000 \times 2^{25} \approx 3.35 \times 10^{10}\text{ wei}$，能够完整测试池子在微额流动性与大额深度穿透下的非线性滑点行为。

### 3.2 双向闭环交易（Two Directional Cycles）
针对同一对偶代币对（Token 0 与 Token 1）的两个同块验证池 Pool A 与 Pool B：
1. **周期 0（Token 0 闭环输入输出）**：
   - Leg 1: 在 Pool A 投入 $A_i$ Token 0，获得 $R_1$ Token 1；
   - Leg 2: 在 Pool B 投入 $R_1$ Token 1，获得 $R_2$ Token 0；
   - 净代币差值：$\Delta_0 = R_2 - A_i$（严格以 Token 0 原生单位计量）。
2. **周期 1（Token 1 闭环输入输出）**：
   - Leg 1: 在 Pool A 投入 $A_i$ Token 1，获得 $R_1'$ Token 0；
   - Leg 2: 在 Pool B 投入 $R_1'$ Token 0，获得 $R_2'$ Token 1；
   - 净代币差值：$\Delta_1 = R_2' - A_i$（严格以 Token 1 原生单位计量）。

### 3.3 严格禁止跨单位折算与 USD 估算
- 严禁将 Token 0 数量与 Token 1 数量直接相加。
- 严禁假定外部 USD 价格或引入第三方无滑点兑换率。
- 报告中明确标注：“无法折算为统合法币或 USD 价值，原因是链上报价缺乏客观外部无滑点清算汇率”。

---

## 4. 数据集自洽性校验、严格 Proof 与 Fail-Closed 机制

### 4.1 独立二次数值复核与 Raw ABI 验证
评估器坚决不信任上游给出的 `final_verdict` 或预解码字段 `decoded`，而是对原始数据集进行独立二次解码与比对：
- **Raw ABI 独立验证**：对 `slot0` (448 hex), `liquidity` (64 hex), `fee` (64 hex), `tickSpacing` (64 hex), `token0/token1` (64 hex), `tickBitmap` (64 hex), `ticks` (512 hex) 均独立解码并与 decoded 比对，不一致即刻拒绝；
- **哈希与地址格式校验**：`header_hash` 必须是 66 字符合法十六进制字符（`0x` 开头后接 64 个十六进制字符），拒绝非十六进制篡改；
- **连续 3-Word 覆盖与 Bit-to-Tick 严密对齐**：必须显式提供连续的 3 个 bitmap word（$[w-1, w, w+1]$），且位图中每一个置 1 的 bit 对应的 tick 必须在 ticks 映射中完整提供（严禁 omitted setbit tick）；反之，未置位的 tick 不得虚构；
- **截断状态严密执行**：若 `is_truncated = True` 或存在深度截断，强制判定链上状态不完整，保留 `UNKNOWN`，严禁给出已认证结论；
- **纯注入格式防冒充**：纯注入数据即使数学仿真自洽，`is_actual_state_present` 必须绝对为 `False`。

### 4.2 退化判据（Degeneracy Detection）
当出现以下情况之一时，显式标记 `is_degenerate = True`，并在 `degenerate_reasons` 中记录，排除出正面裁决：
1. 评估池数量 $< 2$；
2. 输入分母为 0 或初始池流动性 $L \le 0$；
3. 局部 3 个 Word 内初始化的 Tick 数量为 0；
4. 采样梯级点数 $< 26$。

### 4.3 缺失实际采集输入时的 UNKNOWN 标记准则
当上游采集制品 `T030_tickbundle_actual.json` 未生成或包含 `actual_rpc_performed = False` / `actual_pinned_state = null` 时：
- 评估器不延长等待预算，立即启用确定性注入夹具（Injected Coherent Fixture）执行纯数学仿真；
- 真实链上采集状态显式标记为 `UNKNOWN`（真实采集就绪 `actual_collector_verified = False`）；
- 裁决结果标记为 `UNKNOWN_ACTUAL_UNAVAILABLE_INJECTED_EVALUATED`。

---

## 5. 实际测试与评估验证结果

### 5.1 自动化测试覆盖（`test_t032_tickquotes.py`）
测试套件共计 16 项独立单元与变异测试：
1. `test_fee_unit_30bps_raw_3000_vs_3000bps`: 验证 $30\text{ bps}$（数值 3000）与 $3000\text{ bps}$（数值 300000）扣费计算差 100 倍，分母严格为 $10^6$；
2. `test_negative_compressed_tick_and_net_liquidity_cross`: 验证负数 Tick（如 $-197808$）压缩索引与有符号跨 Tick 流动性更新（上行 $L+\text{net}$，下行 $L-\text{net}$）；
3. `test_both_directions_and_small_rounding`: 验证极小额输入（$1\text{ wei}$）及输入向上、输出向下舍入；
4. `test_exact_edge_stop_partial_not_invent_ticks`: 验证超大额输入推动价格到达 3-Word 边界时严格停滞为 `PARTIAL`，不凭空捏造未覆盖 Tick；
5. `test_unknown_next_ticks_and_sparse_bitmap`: 验证稀疏位图下的跳步与安全边界停滞；
6. `test_unchanged_same_pool_roundtrip_nonpositive`: 验证同池同状态闭环双向兑换扣费后净利润严格非正（$R_{\text{out}} \le R_{\text{in}}$）；
7. `test_float_bool_inputs_rejected`: 验证浮点数、布尔值输入及 fee >= 1e6 被严格类型拦截拒绝；
8. `test_mixed_hash_rejection`: 验证跨不同区块哈希的池子报价被安全阻断拒绝；
9. `test_26_deterministic_ladder_points`: 验证 26 阶梯级点的确定性与单调递增性；
10. `test_tickmath_source_anchors`: 验证 TickMath 边界常数与官方源码严格一致；
11. `test_direct_fixture_pretending_actual_always_not_present`: 验证注入夹具恒定返回 `is_actual_state_present=False`；
12. `test_mutation_raw_result_mismatched_decoded`: 验证原始 ABI 结果与 decoded 不匹配时被精准拦截拒绝；
13. `test_mutation_omitted_setbit_tick_in_bitmap`: 验证位图置位但遗漏对应 Tick 数据时精准报错拦截；
14. `test_mutation_truncated_state_fails_actual_verification`: 验证截断状态下拒绝认证为真实链上状态；
15. `test_mutation_non_hex_header_hash_rejected`: 验证非法十六进制哈希被拒绝；
16. `test_evaluator_end_to_end_and_exact_sha`: 验证端到端评估执行与 SHA256 完整性生成。

### 5.2 离线评估实测指标摘要
针对注入的典型对偶池（Pool 1 费率 $10\text{ bps}$，Pool 2 费率 $50\text{ bps}$）：
- 评估样本总数：$52$（周期 0 与周期 1 各 $26$ 个梯级点）；
- **周期 0（Token 0 闭环）**：
  - 正收益样本数：`0 / 26`（差值 = 0）；
  - 非正收益样本数：`26 / 26`（差值 = 0）；
  - 局部 3-Word 边缘截断数：`9 / 26`（在大额梯级点由于深度耗尽安全停滞为 `PARTIAL`）；
  - 净差值区间：`[-10945719, -1000]`；
- **周期 1（Token 1 闭环）**：
  - 正收益样本数：`0 / 26`（差值 = 0）；
  - 非正收益样本数：`26 / 26`（差值 = 0）；
  - 局部 3-Word 边缘截断数：`0 / 26`；
  - 净差值区间：`[-30689876, -2]`；
- **真实链上数据就绪状态**：`UNKNOWN`（上游观察期提前结束，无活跃节点 RPC 采集结果）；
- **最终裁决结果**：`UNKNOWN_ACTUAL_UNAVAILABLE_INJECTED_EVALUATED`。
