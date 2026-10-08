# T010 三腿有限输入同 Hash 原件报价器审计报告 (T010_TRI_FINITE_QUOTE_CN)

## 1. 概述与核心目标

本模块实现 T010 闭环三代币、三池（Top 1 候选三元组 `5fc5/9b235/cef902`，涉及池 `0x6bba...`、`0x9b97...`、`0xcec3...`）的有限输入（Finite-Input）离线原件报价器与执行边界审计器。

遵循第一性原理与无死结论规范：
1. **结论动态拼装**：严禁硬编码结论性判定，所有 verdict 均由状态变量、数据差值拼装而成；结论为负或未运行属于正常预期结果。
2. **数值事实与计算量化**：禁止以形容词替代计算，所有价格、差额、费率均以代币最小整数单位（raw wei/units）与明确差值表示。
3. **严格边界约束**：
   - 坚持「单个 Tick Spacing 保守范围内」有限输入整数 Uniswap V3 swapMath（手续费向上取整 ceil，输出向下取整 floor）。
   - 拒绝跨 Tick 假定恒定流动性（跨越当前 Spacing 边界直接判定为 `UNKNOWN_BOUNDARY_EXCEEDED`）。
   - 不使用理论现货比率（spot ratio）替代实际逐腿兑换毛利。
4. **真实状态分离**：
   - 当前主节点 RPC 状态原件 `T010_primary_current_tri_state_actual.json` 尚未执行采集，状态明确记录为 `NOT_RUN` / `None`，严禁假设 0 价差。
   - SYNTHETIC 合成测试基准独立分表输出，禁止与真实状态混淆。

---

## 2. 离线严格 JSON-RPC 解析机制

报价器对来自同 Hash 原件（对应 `primary_corrected_21rpc_fixedhash_diagnostic_plan.json` 规划的 18 个状态调用）进行严格离线解码：

### 2.1 相同区块快照与 Hash 验证
- **EIP-1898 强制校验**：检查所有池子调用的 `params[1].blockHash` 与 `requireCanonical: true`。若出现跨 Hash 调用，立即拒绝为 `REJECT_CROSS_HASH`。
- **免网络执行**：完全离线运行，无 RPC/HTTP/SSH/Node 网络调用。

### 2.2 ABI 宽度与字段解码
| Getter 签名 | Selector | ABI 编码宽度与类型 | 验证规则与拒绝条件 |
| :--- | :--- | :--- | :--- |
| `slot0()` | `0x3850c7bd` | 7 字 (224 字节): `sqrtPriceX96` (uint160), `tick` (int24), ..., `unlocked` (bool) | 若 `len < 448 hex` 拒 `MALFORMED_SLOT0`；若 `unlocked == false` 拒 `POOL_LOCKED`（防重入锁） |
| `liquidity()` | `0x1a686502` | 1 字 (32 字节): uint128 | 若数据截断拒 `MALFORMED_LIQUIDITY`；若 `L <= 0` 标 `DEGENERATE` |
| `fee()` | `0xddca3f43` | 1 字 (32 字节): uint24 | 必须满足 `0 < fee < 1,000,000`，否则拒 `INVALID_FEE_PIPS` |
| `tickSpacing()` | `0xd0c93a7c` | 1 字 (32 字节): int24 (signed) | 必须满足 `tick_spacing > 0`（如 10, 60, 200），不猜测 spacing；非正拒 `INVALID_TICK_SPACING` |
| `token0()` | `0x0dfe1681` | 1 字 (32 字节): address (uint160) | 右对齐 20 字节，若与 token1 相同拒 `IDENTICAL_TOKENS` |
| `token1()` | `0xd21220a7` | 1 字 (32 字节): address (uint160) | 右对齐 20 字节规范化小写地址 |

---

## 3. 拓扑校验与双向三腿闭环图

针对候选 Top 1 三元组代币：
- Token A (`tA`): `0x5fc5360d0400a0fd4f2af552add042d716f1d168`
- Token B (`tB`): `0x9b23573b156b52565012f5ce02cdf60afbaa70be`
- Token C (`tC`): `0xcef9027c7d6985b85f0ba431125073529a947a68`

对应 3 个独立池：
- Pool 1: `0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0`
- Pool 2: `0x9b977d504d94cf1efbee30531392545fa55349ab`
- Pool 3: `0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3`

### 3.1 闭环验证判据
1. **池互异性**：`len(set(pools)) == 3`。若有重合池直接拒 `REJECT_SHARED_POOL`。
2. **代币集合匹配**：池子内代币全集必须严格等于候选三元组集合。
3. **图连通性**：基准代币邻居数必须为 2，且邻居代币间必须存在第三个池连通；若存在断边拒 `UNCLOSED_GRAPH`。

### 3.2 双向路径构建
- **顺时针 (FORWARD)**: Token A $\to$ Pool(A, B) $\to$ Token B $\to$ Pool(B, C) $\to$ Token C $\to$ Pool(C, A) $\to$ Token A
- **逆时针 (REVERSE)**: Token A $\to$ Pool(C, A) $\to$ Token C $\to$ Pool(B, C) $\to$ Token B $\to$ Pool(A, B) $\to$ Token A

---

## 4. 单 Tick Spacing 保守有限输入整数 SwapMath

### 4.1 单 Spacing 边界推导
对于每条路径的第一腿池（以当前价格 $\sqrt{P}_{cur}$ 与当前 Tick $t$ 为基准）：
- Spacing $S$：
  - 若 `zero_for_one`（价格下行）：下界 Tick $t_{target} = \lfloor t / S \rfloor \times S$；若当前价格已在该点或下方，保守向下一档 $t_{target} - S$。
    目标 $\sqrt{P}_{target} = \text{TickMath.getSqrtRatioAtTick}(t_{target})$。
    区间内最大净输入量：
    $$\Delta x = \text{getAmount0Delta}(\sqrt{P}_{target}, \sqrt{P}_{cur}, L, \text{round\_up}=\text{True})$$
  - 若 `one_for_zero`（价格上行）：上界 Tick $t_{target} = (\lfloor t / S \rfloor + 1) \times S$；若当前价格已在该点或上方，保守向上一档 $t_{target} + S$。
    目标 $\sqrt{P}_{target} = \text{TickMath.getSqrtRatioAtTick}(t_{target})$。
    区间内最大净输入量：
    $$\Delta y = \text{getAmount1Delta}(\sqrt{P}_{cur}, \sqrt{P}_{target}, L, \text{round\_up}=\text{True})$$

计入手续费向上取整后，保守最大可证输入上限：
$$\text{GrossBound} = \Delta \text{in} + \left\lceil \frac{\Delta \text{in} \times \text{fee}}{1,000,000 - \text{fee}} \right\rceil - 1$$

### 4.2 离散 5 档测试输入与逐腿模拟
在 $[1, \text{GrossBound}]$ 范围内选取最多 5 档等分整数规模：
$$S_i = \left\lfloor \frac{\text{GrossBound} \times i}{5} \right\rfloor \quad (i \in \{1, 2, 3, 4, 5\}, S_i > 0)$$

对每档规模执行逐腿模拟：
1. **Leg 1**: 输入 $S_i \to$ 输出 $\text{Out}_1$。若触发边界或未完全消化输入，标 `UNKNOWN_BOUNDARY_EXCEEDED`。
2. **Leg 2**: 输入 $\text{Out}_1 \to$ 输出 $\text{Out}_2$。若触发边界，标 `UNKNOWN_BOUNDARY_EXCEEDED`。
3. **Leg 3**: 输入 $\text{Out}_2 \to$ 输出 $\text{Out}_3$。若触发边界，标 `UNKNOWN_BOUNDARY_EXCEEDED`。
4. **终局毛利结算**：
   $$\text{RawRemainingToken} = \text{Out}_3 - S_i$$
   - **负值保留**：若 $\text{RawRemainingToken} < 0$，原样输出负整数，绝不使用哨兵 0 掩盖。
   - **状态打标**：一律标记为 `SOURCE_CONDITIONAL_TAX_UNPROVEN_GAS_UNPRICED`。

---

## 5. 真实数据审计结论 (Actual Run)

执行指令：
```bash
python3 tools/chain_census/t010_tri_finite_quote.py \
  --diagnostic-plan "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_tripackets/primary_corrected_21rpc_fixedhash_diagnostic_plan.json" \
  --out-dir "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_trifinitequote"
```

### 5.1 审计凭证
- **状态**: `NOT_RUN`
- **实际原件是否存在**: `False` (`actual_state_file_found = false`)
- **实际原件 SHA256**: `FILE_NOT_FOUND`
- **诊断计划 SHA256**: `21cffe8d53f9c88bb48703e10ac719dfc399c8a7e4d5bc3e432c97c9de6c2c64`
- **总裁决变量**:
  `ACTUAL_STATE_NOT_RUN: source file None not found; primary collection pending; NO_ASSUMED_ZERO_SPREAD`

> **事实陈述**：
> 当前主节点健康检查 Gate 尚未捕获 `T010_primary_current_tri_state_actual.json`。依据规范，绝不擅自假设 0 价差或编造执行结果，如实报告 `NOT_RUN`。

---

## 6. 合成注入基线分表 (Synthetic Fixture Table)

在未采集到真实链上快照前，报价器使用注入合成数据（3 池同 Hash 快照，包含正常 Tick 与流动性）独立运行分表验证（已单独保存至 `synthetic_verification_table.json`）：

### 6.1 FORWARD 路线 (Base $\to$ tB $\to$ tC $\to$ Base)
- **Token 路径**: `0x5fc5...` $\to$ `0x9b23...` $\to$ `0xcef9...` $\to$ `0x5fc5...`
- **池路径**: `0x6bba...` $\to$ `0x9b97...` $\to$ `0xcec3...`
- **单 Spacing 保守最大输入上限**: `11318445828150315` wei
- **退化状态**: `is_degenerate = false`

| 档位 | 输入基准 (wei) | 兑换输出 (wei) | 终端毛利 (raw wei) | 是否盈利 | 状态 | 拒绝/越界原因 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 1 | 2,263,689,165,630,063 | 4,549,824,276,513,616 | +2,286,135,110,883,553 | True | SUCCESS | 无 |
| 2 | 4,527,378,331,260,126 | 9,096,266,533,988,174 | +4,568,888,202,728,048 | True | SUCCESS | 无 |
| 3 | 6,791,067,496,890,189 | 13,639,330,541,954,937 | +6,848,263,045,064,748 | True | SUCCESS | 无 |
| 4 | 9,054,756,662,520,252 | 0 | -9,054,756,662,520,252 | False | UNKNOWN_BOUNDARY_EXCEEDED | Leg 3 超过当前 Spacing 边界 (tick=-3500, bound=-3490) |
| 5 | 11,318,445,828,150,315 | 0 | -11,318,445,828,150,315 | False | UNKNOWN_BOUNDARY_EXCEEDED | Leg 2 超过当前 Spacing 边界 (tick=1500, bound=1490) |

### 6.2 REVERSE 路线 (Base $\to$ tC $\to$ tB $\to$ Base)
- **Token 路径**: `0x5fc5...` $\to$ `0xcef9...` $\to$ `0x9b23...` $\to$ `0x5fc5...`
- **池路径**: `0xcec3...` $\to$ `0x9b97...` $\to$ `0x6bba...`
- **单 Spacing 保守最大输入上限**: `14900876249788610` wei
- **退化状态**: `is_degenerate = false`

| 档位 | 输入基准 (wei) | 兑换输出 (wei) | 终端毛利 (raw wei) | 是否盈利 | 状态 | 拒绝/越界原因 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 1 | 2,980,175,249,957,722 | 1,477,384,885,897,897 | -1,502,790,364,059,825 | False | SUCCESS | 逆向费率损耗，亏损保留 |
| 2 | 5,960,350,499,915,444 | 2,954,051,510,066,582 | -3,006,298,989,848,862 | False | SUCCESS | 逆向费率损耗，亏损保留 |
| 3 | 8,940,525,749,873,166 | 4,430,000,396,175,822 | -4,510,525,353,697,344 | False | SUCCESS | 逆向费率损耗，亏损保留 |
| 4 | 11,920,700,999,830,888 | 5,905,232,067,386,445 | -6,015,468,932,444,443 | False | SUCCESS | 逆向费率损耗，亏损保留 |
| 5 | 14,900,876,249,788,610 | 7,379,747,046,350,963 | -7,521,129,203,437,647 | False | SUCCESS | 逆向费率损耗，亏损保留 |

> **分表对照分析**：
> - 顺向 1~3 档出现正向毛利（如 1 档输入 2.26e15，输出 4.55e15，差值 +2.286e15）；
> - 顺向 4~5 档由于第 2 或第 3 腿的传导输入突破单 Spacing 边界，直接被拒绝，绝不冒进外推；
> - 逆向 5 档全部处于单 Spacing 内成功报价，但由于汇率倒挂与 3 腿费率损耗，产生确定性亏损（如 1 档亏损 -1.502e15），亏损数值未被 0 哨兵置零。

---

## 7. 单元测试覆盖率与验证结果

执行测试套件：`pytest tests/test_t010_tri_finite_quote.py -v`

测试覆盖清单（11/11 项全部通过，用时 0.03s）：
1. `test_positive_and_negative_quote_flip`: 验证正向套利与逆向亏损翻转，确保负值保留且不被 0 覆盖；
2. `test_rounding_and_fee_conservation`: 验证 Uniswap V3 手续费向上取整（ceil）、输出向下取整（floor）以及每腿输入与手续费守恒；
3. `test_cross_hash_rejection`: 验证不同 blockHash 拒绝（`REJECT_CROSS_HASH`）；
4. `test_missing_or_invalid_tick_spacing`: 验证缺失或非正 tickSpacing 拒绝（`INVALID_TICK_SPACING`）；
5. `test_malformed_word_abi`: 验证短字节/畸形 ABI 数据拒绝（`MALFORMED_SLOT0`）；
6. `test_shared_pool_rejection`: 验证重复池地址拒绝（`REJECT_SHARED_POOL`）；
7. `test_closed_graph_validation`: 验证非闭合三角图拓扑拒绝（`UNCLOSED_GRAPH`）；
8. `test_cross_spacing_boundary_rejection`: 验证超出单 Spacing 边界时拒绝（`UNKNOWN_BOUNDARY_EXCEEDED`）；
9. `test_uint_bounds_and_degeneracy`: 验证流动性为 0 及退化边界判定（`DEGENERATE`）；
10. `test_native_vs_wrapped_eth_differentiation`: 验证 Native ETH (`0x0000...0000`) 与 WETH (`0x0bd7...`) 独立性，严禁隐式包装；
11. `test_synthetic_vs_real_not_run_separation`: 验证真实原件缺失时输出 `NOT_RUN`（不等待），与合成 fixture 模式严格解耦。

---

## 8. 执行器与经济学免责声明

1. **未执行 Sim / Executor 免责**：
   当前仓库中 `contracts/ArbExecutorV2.sol` 仅支持 2 腿套利（`legA` 与 `legB`），缺乏 3 腿原子执行 Calldata 接口。无实际 Sim 或链上 Executor 回执支持，**不得声称 fillable 或具有正向 netEV**。
2. **币种与 Gas 隔离**：
   毛利仅以基准代币 `0x5fc5360d0400a0fd4f2af552add042d716f1d168` 原始整数计价。严禁跨币种直接扣减 Gas Wei，不假设 USD 换算率。
3. **税率未证明声明**：
   所有结果统一打标 `SOURCE_CONDITIONAL_TAX_UNPROVEN_GAS_UNPRICED`。
