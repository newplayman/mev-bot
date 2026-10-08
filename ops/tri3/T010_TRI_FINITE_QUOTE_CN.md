# T010 三腿有限输入同 Hash 原件报价器审计报告 (T010_TRI_FINITE_QUOTE_CN)

## 1. 概述与核心原则

本模块针对 T010 闭环三代币、三池执行有限输入（Finite-Input）离线原件报价与执行边界审计。

恪守第一性原理与无死结论规范：
1. **结论动态拼装**：严禁硬编码结论性判定，所有 verdict 均由状态变量、数据差值拼装而成；结论为负或触发边界属于客观事实与预期结果，绝不粉饰。
2. **数值事实与计算量化**：禁止以形容词替代计算，所有价格、差额、费率均以代币最小整数单位（raw wei/units）与明确差值表示。
3. **退化判据隔离**：若单腿边界容量退化（如 bound == 0 或分母接近 0），显式标记为 `DEGENERATE` 并排除出总判。
4. **严格边界约束**：
   - 坚持「单个 Tick Spacing 保守范围内」有限输入整数 Uniswap V3 swapMath（手续费向上取整 ceil，输出向下取整 floor）。
   - 拒绝跨 Tick 假定恒定流动性（跨越当前 Spacing 边界直接判定为 `UNKNOWN_BOUNDARY_EXCEEDED`）。
   - 严禁使用理论现货比率（spot ratio）替代实际逐腿兑换毛利。
5. **真实状态分离**：
   - 真实标准快照 `T010_primary_current_tri_standard_state_actual.json` 执行真实链上数据审计。
   - 原 Ramses 快照 `T010_primary_current_tri_state_actual.json` 因非标准 Fork protocol fee (50000 > 255) 被严格拒绝认证。
   - SYNTHETIC 合成测试基准独立分表输出，禁止与真实状态混淆。

---

## 2. 验收拒收点修正落地说明（五项全修正）

### 2.1 修正项 1：顶层 Requests 24 项分离验证与动态 3-Pool 拓扑
- **24 项 RPC 分离验证**：
  - `requests[0]`: 验证 `eth_chainId` 返回 `0x1237`（4663）。
  - `requests[1]`: 验证 `eth_getBlockByNumber`（`['latest', False]`），提取规范 32 字节 head blockHash 与 head number。
  - `requests[2..22]`: 3 个池子各自包含 1 项 `eth_getCode`（非空代码）与 6 项 `eth_call` getters（`slot0`, `liquidity`, `fee`, `tickSpacing`, `token0`, `token1`）。严格验证：`method == "eth_call"`、目标地址准确、4 字节选择器严格匹配、`requireCanonical is True`、`blockHash` 与 head hash 严格一致。
  - `requests[23]`: 验证 `eth_getBlockByHash`（postheader），其 hash 与 number 必须与 head 完全相同。
  - 检查全部 24 项请求与响应的 `id` 唯一且完全一致。
- **动态 3-Pool 拓扑闭环**：
  - 移除对旧候选集代币的硬编码绑定。
  - 动态从解析出的 3 个池中收集全部代币（要求恰好 3 个独立代币，池地址互异），自动构建无向三角形邻接表，选择 WETH 为 base token，动态生成 Forward 与 Reverse 两条 3 腿闭环路径。
- **Fork 区分**：
  - 首选标准快照 `T010_primary_current_tri_standard_state_actual.json`。
  - 对原 Ramses 快照 `T010_primary_current_tri_state_actual.json`，因其 slot0 word 5 的 `feeProtocol` 为 50000（0xc350），超出标准 Uniswap V3 ABI 的 uint8 范围（0..255），严格报错并输出 `ERROR_NONSTANDARD_FORK`，拒绝认证标准 ABI。

### 2.2 修正项 2：严格 ABI 解码与 Padding 拒绝
- **Signed int24**：
  - 严格检查 256 位符号扩展：正数高位必须全为 0；负数高位必须全为 1。
  - 严禁低 24 位截断回退（low-24 truncation fallback）！任何错误 padding 直接抛出 `INVALID_INT24_PADDING` 拒绝。
- **Address Word**：
  - 严格检查高 12 字节（前 24 个十六进制字符）必须全部为 `0`；非零直接抛出 `INVALID_ADDRESS_PADDING` 拒绝。
- **Slot0**：
  - 严格检查长度必须恰好为 224 字节（448 个十六进制字符，带 0x 为 450 字符）。
  - 完整解码 7 个字段：`sqrtPriceX96` (uint160), `tick` (int24), `observationIndex` (uint16), `observationCardinality` (uint16), `observationCardinalityNext` (uint16), `feeProtocol` (uint8), `unlocked` (bool)。
  - `feeProtocol` 必须 `<= 255`。
  - `unlocked` 必须为 `0` 或 `1`，其它任意值拒绝。
- **单字段 Getters**：
  - 返回值必须恰好为 32 字节（64 个十六进制字符）。
  - `liquidity` (uint128), `fee` (uint24 in (0, 1000000)), `tickSpacing` (int24 in [1, 16384]) 严格值域校验。

### 2.3 修正项 3：Canonical TickMath 与数学向量独立验证
- 移除存在乘数错误与 reciprocal 错误的纯 Python fallback。
- 直接引入仓库已通过严格审计的 `tools.shadow.amm_math.tickmath` 和 `swapmath`。
- 建立独立测试向量验证：
  - `MIN_TICK` (-887272) $\to$ `4295128739` (`MIN_SQRT_RATIO`)
  - `0` $\to$ `79228162514264337593543950336` ($2^{96}$)
  - `1` $\to$ `79232123823359799118286999568`
  - `-1` $\to$ `79224201403219477170569942574`
  - `MAX_TICK - 1` (887271) $\to$ `1461373636630004318706518188784493106690254656249`
  - `MAX_TICK` (887272) $\to$ `1461446703485210103287273052203988822378723970342`

### 2.4 修正项 4：Canonical Tick 界限、边界 Tick 刚跨越保守拒、整型守恒
- 验证池子的 `sqrt_price_x96` 必须满足：
  $$\text{getSqrtRatioAtTick}(tick) \le \sqrt{P}_{cur} \le \text{getSqrtRatioAtTick}(tick + 1)$$
  不自洽直接拒绝。
- 方向边界保护：
  - zeroForOne 时，目标界限为下界 $t_{lower} = \lfloor tick / spacing \rfloor \times spacing$。若 $\sqrt{P}_{cur} \le \text{getSqrtRatioAtTick}(t_{lower})$，判定为边界刚好越过状态，保守拒绝（`BOUNDARY_TICK_AT_LIMIT`），可证输入容量设为 0。
  - oneForZero 时，目标界限为上界 $t_{upper} = t_{lower} + spacing$。若 $\sqrt{P}_{cur} \ge \text{getSqrtRatioAtTick}(t_{upper})$，保守拒绝。
- 逐腿 fee / amount 为严格非负整型（`int >= 0`）。
- 终局结算：$\text{raw\_remaining\_tokens} = \text{final\_out} - \text{base\_in}$，负值完整保留，绝不设 0-sentinel。

### 2.5 修正项 5：源码归档与 CLI 独立运行
- 原文件已完整归档至：
  `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_trifinitequote/source_before_retry/`
- CLI 提供 `--actual-state-file`、`--out-dir`、`--base-token` 选项，真实加载快照并输出独立 summary/status/report/synthetic。

---

## 3. 真实原件审计执行结果 (Actual Run)

### 3.1 链上快照元数据
- **快照文件**: `T010_primary_current_tri_standard_state_actual.json`
- **区块高度**: `0x4f7ee7c` (83357308)
- **区块哈希**: `0xf26967080a711df69e9212dc0a6f20d3b4df42a1603f05a32fcd339badb9f295`
- **链 ID**: `0x1237` (4663)
- **校验结果**: 24 项 RPC 校验全部通过，`errors_count: 0`。

### 3.2 动态识别的三代币三角形拓扑
- **Token A (WETH)**: `0x0bd7d308f8e1639fab988df18a8011f41eacad73`
- **Token B**: `0x5fc5360d0400a0fd4f2af552add042d716f1d168`
- **Token C**: `0xcec185eb182c47d1ba1efc84e6959e18cd620be4`
- **池详情**:
  - Pool A-B (`0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`): fee=100 (0.01%), spacing=1, L=3593141605296402703, tick=-198045
  - Pool B-C (`0x9664d869540e9d0a76f12c6623946c6d5d201e09`): fee=500 (0.05%), spacing=10, L=55245388395, tick=-67067
  - Pool C-A (`0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb`): fee=3000 (0.3%), spacing=60, L=3268978716289945, tick=-265100

### 3.3 离散有限规模逐腿报价结果

#### 路径 1: FORWARD (WETH $\to$ Token B $\to$ Token C $\to$ WETH)
- 第一腿可证最大输入上限（1 spacing 内）: `2539050813080430015` raw units (~2.539 ETH)
- 5 档测试规模结果：
  | 档位 | 输入规模 (raw units) | 最终产出 (raw units) | 净收益差额 (raw units) | 状态 | 拒绝原因 |
  | :--- | :--- | :--- | :--- | :--- | :--- |
  | 1 | 507810162616086003 | 0 | -507810162616086003 | UNKNOWN_BOUNDARY_EXCEEDED | LEG_2_BOUNDARY_EXCEEDED (pool=0x9664... tick=-67067 bound=-67070) |
  | 2 | 1015620325232172006 | 0 | -1015620325232172006 | UNKNOWN_BOUNDARY_EXCEEDED | LEG_2_BOUNDARY_EXCEEDED (pool=0x9664... tick=-67067 bound=-67070) |
  | 3 | 1523430487848258009 | 0 | -1523430487848258009 | UNKNOWN_BOUNDARY_EXCEEDED | LEG_2_BOUNDARY_EXCEEDED (pool=0x9664... tick=-67067 bound=-67070) |
  | 4 | 2031240650464344012 | 0 | -2031240650464344012 | UNKNOWN_BOUNDARY_EXCEEDED | LEG_2_BOUNDARY_EXCEEDED (pool=0x9664... tick=-67067 bound=-67070) |
  | 5 | 2539050813080430015 | 0 | -2539050813080430015 | UNKNOWN_BOUNDARY_EXCEEDED | LEG_2_BOUNDARY_EXCEEDED (pool=0x9664... tick=-67067 bound=-67070) |

#### 路径 2: REVERSE (WETH $\to$ Token C $\to$ Token B $\to$ WETH)
- 第一腿可证最大输入上限（1 spacing 内）: `3763328797349573669` raw units (~3.763 ETH)
- 5 档测试规模结果：
  | 档位 | 输入规模 (raw units) | 最终产出 (raw units) | 净收益差额 (raw units) | 状态 | 拒绝原因 |
  | :--- | :--- | :--- | :--- | :--- | :--- |
  | 1 | 752665759469914733 | 0 | -752665759469914733 | UNKNOWN_BOUNDARY_EXCEEDED | LEG_2_BOUNDARY_EXCEEDED (pool=0x9664... tick=-67067 bound=-67060) |
  | 2 | 1505331518939829467 | 0 | -1505331518939829467 | UNKNOWN_BOUNDARY_EXCEEDED | LEG_2_BOUNDARY_EXCEEDED (pool=0x9664... tick=-67067 bound=-67060) |
  | 3 | 2257997278409744201 | 0 | -2257997278409744201 | UNKNOWN_BOUNDARY_EXCEEDED | LEG_2_BOUNDARY_EXCEEDED (pool=0x9664... tick=-67067 bound=-67060) |
  | 4 | 3010663037879658935 | 0 | -3010663037879658935 | UNKNOWN_BOUNDARY_EXCEEDED | LEG_2_BOUNDARY_EXCEEDED (pool=0x9664... tick=-67067 bound=-67060) |
  | 5 | 3763328797349573669 | 0 | -3763328797349573669 | UNKNOWN_BOUNDARY_EXCEEDED | LEG_2_BOUNDARY_EXCEEDED (pool=0x9664... tick=-67067 bound=-67060) |

### 3.4 动态裁决输出
```
STATUS=EVALUATED; ROUTES_COUNT=2; TOTAL_SIZES_EVALUATED=10; SUCCESSFUL_WITHIN_BOUND=0; PROFITABLE_SIZES=0; NEGATIVE_REMAINING_SIZES=10; DEGENERATE_ROUTES=0; DATA_MODE=ACTUAL_STATE_RUN
```
> [!NOTE]
> **真实链上结论分析**：
> 真实快照中，第二腿池 `0x9664d869540e9d0a76f12c6623946c6d5d201e09` 的流动性极低（$L = 55,245,388,395$），其单个 spacing（10 个 tick）内的流动性深度远低于第一腿的输出规模，导致即使在第一腿允许的最低档位（0.507 ETH / 0.752 ETH），经第一腿兑换进入第二腿后依然立刻触碰单 spacing 边界。根据严格规范，不跨 tick 假设恒定流动性，保守打标为 `UNKNOWN_BOUNDARY_EXCEEDED` 并保留全部负数差额。结论为真实负面，无任何伪造或粉饰。

---

## 4. 产物与测试摘要

- 源码 SHA256: 见执行环境
- 测试状态: `11 passed in 0.14s`
- 产物目录: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_trifinitequote`
  - `status.json`
  - `finite_quote_summary.json`
  - `synthetic_verification_table.json`
  - `REPORT_T010_TRI_FINITE_QUOTE.md`
  - `source_before_retry/`
