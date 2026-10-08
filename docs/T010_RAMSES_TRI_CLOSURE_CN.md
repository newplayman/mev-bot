# T010: Ramses V3 三池三币闭环兑换数学与状态闭合审计报告

## 1. 规范修正背景与三腿闭环定义

### 1.1 历史歧义修正说明
在先前的实现（Commit `11170027455d9af9ca221f220425b37b4d52ec80`）中，存在将「Top 1」误解为在候选池中按数值 `liquidity` 选出的单池的问题。然而，不同代币对计价单位和精度的流动性（$L$）数值不具备直接可比性，且单池兑换并不能完成套利闭环。
**本次任务为同级重派与规范修正**：Top 1 是历史记录中的第一组三池三币三角套利闭环（Triangular Cycle）。

### 1.2 真实三池拓扑与代币闭环

参与闭环的真实三个 Ramses V3 池如下：
1. **Pool 0**: `0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0`
   - `token0`: `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (Token A)
   - `token1`: `0xcef9027c7d6985b85f0ba431125073529a947a68` (Token B)
   - `fee`: 10000 (1.0%), `tickSpacing`: 100
2. **Pool 1**: `0x9b977d504d94cf1efbee30531392545fa55349ab`
   - `token0`: `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (Token A)
   - `token1`: `0x9b23573b156b52565012f5ce02cdf60afbaa70be` (Token C)
   - `fee`: 10000 (1.0%), `tickSpacing`: 200
3. **Pool 2**: `0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3`
   - `token0`: `0x9b23573b156b52565012f5ce02cdf60afbaa70be` (Token C)
   - `token1`: `0xcef9027c7d6985b85f0ba431125073529a947a68` (Token B)
   - `fee`: 10000 (1.0%), `tickSpacing`: 500

固定起始与结算代币为 **Token A** (`0x5fc5360d0400a0fd4f2af552add042d716f1d168`)。

- **正向路径 (FORWARD)**:
  - Leg 1: Pool 0 (`0x6bbaaa...`), Token A -> Token B (`zeroForOne = True`)
  - Leg 2: Pool 2 (`0xcec34d...`), Token B -> Token C (`zeroForOne = False`)
  - Leg 3: Pool 1 (`0x9b977d...`), Token C -> Token A (`zeroForOne = False`)
- **反向路径 (REVERSE)**:
  - Leg 1: Pool 1 (`0x9b977d...`), Token A -> Token C (`zeroForOne = True`)
  - Leg 2: Pool 2 (`0xcec34d...`), Token C -> Token B (`zeroForOne = True`)
  - Leg 3: Pool 0 (`0x6bbaaa...`), Token B -> Token A (`zeroForOne = False`)

---

## 2. 状态同 Hash 证明与 ABI Canonical Decode

### 2.1 链与区块同 Hash 证明
- **Chain ID**: `4663` (十六进制 `0x1237`)，验证 `diff = 0`。
- **Head Block Hash**: `0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85`
- **Post Block Hash**: `0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85`
- **哈希一致性**: `head == post`，`block_hash_diff = 0`。

### 2.2 源码比对与独立重编译状态
- **34 个源码文件 SHA256 跨池比对**: 经过对 3 个池在磁盘上的全部 34 个 `.sol` 文件进行 SHA256 计算与两两集合求差，差值集合大小为 0（`diff_count = 0`），所有三池底层核心代码完全一致。
- **独立重编译状态**: 源元数据中明确标记为 `NOT_RUN`。本审计恪守事实为本原则，不进行虚假断言，忠实记录为 `NOT_RUN`。

### 2.3 feeProtocol uint24 语义与边界证明
- **ABI 定义**: `feeProtocol` 在 Ramses V3 中为单一 `uint24`（非 Uniswap V3 的 `uint8` 拆分两个 4-bit nibbles）。
- **取值与分母**: 链上实测 3 个池的 `feeProtocol` 均为 `50000`，分母为 `FEE_DENOM = 1_000_000`，即协议费率为 $50000 / 1000000 = 5.0\%$。
- **对兑换的影响**: 源码（`RamsesV3Pool.sol` 第 536-541 行）证明：协议费是从扣除的交易手续费中切分（`delta = (step.feeAmount * cache.feeProtocol) / FEE_DENOM`），从 LP 手续费增长中扣减，并不影响用户的实际输入与输出。
- **标准 V3 解码器边界**: 若使用标准 Uniswap V3 的 uint8 解码器解析 Ramses 的 `50000`，会触发溢出异常（`> 255`），必须使用专用的 `uint24` canonical decode。

---

## 3. 三腿闭环报价计算结果表 (Actual State 实证表)

- **总判决 (Master Verdict)**:
  `STATUS=EVALUATED; TOTAL_SIZES=10; SUCCESSFUL_WITHIN_BOUND=9; PROFITABLE=0; UNPROFITABLE=9; NEUTRAL=0; UNKNOWN_BOUNDARY=1; DEGENERATE=0`
- **单区间不变量 (Single Interval Invariant)**:
  只有当兑换全部 3 个 Leg 均完全落在已证 single interval 边界内时，才给出最终输出与 Gross。任何 Leg 触及或超出边界（跨界）均返回 `None` 并附带具体原因（`UNKNOWN_BOUNDARY_EXCEEDED`），绝不以 0 或负数做假亏。

### 3.1 正向 (FORWARD: A -> B -> C -> A)

| 档位 (Input) | 输出 (Final Output) | 纯数学 Gross (Final-Start) | 状态 (Status) | 拒绝/跨界原因 (Reason) |
| --- | --- | --- | --- | --- |
| 10 | 8 | -2 | COMPLETED | NONE |
| 100 | 97 | -3 | COMPLETED | NONE |
| 1000 | 972 | -28 | COMPLETED | NONE |
| 10000 | 9723 | -277 | COMPLETED | NONE |
| 10000000 | None | None | UNKNOWN_BOUNDARY_EXCEEDED | LEG_2_BOUNDARY_EXCEEDED (pool=0xcec34d..., tick=24996, bound=25000) |

### 3.2 反向 (REVERSE: A -> C -> B -> A)

| 档位 (Input) | 输出 (Final Output) | 纯数学 Gross (Final-Start) | 状态 (Status) | 拒绝/跨界原因 (Reason) |
| --- | --- | --- | --- | --- |
| 10 | 8 | -2 | COMPLETED | NONE |
| 100 | 96 | -4 | COMPLETED | NONE |
| 1000 | 968 | -32 | COMPLETED | NONE |
| 10000 | 9682 | -318 | COMPLETED | NONE |
| 10000000 | 9673608 | -326392 | COMPLETED | NONE |

*数据解读*：真实链上状态下，双向 9 档成功完成的报价中，纯数学 Gross 均为负数（因交易手续费磨损与池子实际相对价格无套利空间）。这是真实数学计算的客观体现，符合规则预期，不粉饰。

---

## 4. Synthetic Fixture 验证分表

在 Synthetic 构造环境下，对正负翻转、跨界传播与拓扑拒绝进行了全矩阵实证：

| 场景 | 方向 | 输入 (Input) | 输出 (Output) | 纯数学 Gross | 状态 | 预期判据检验 |
| --- | --- | --- | --- | --- | --- | --- |
| 构造正向盈利 | FORWARD | 1000 | 4497 | +3497 | COMPLETED | 成功检测正向盈利 |
| 构造正向盈利 | REVERSE | 1000 | 221 | -779 | COMPLETED | 对应反向呈现亏损 |
| 构造反向盈利 | FORWARD | 1000 | 221 | -779 | COMPLETED | 对应正向呈现亏损 |
| 构造反向盈利 | REVERSE | 1000 | 4497 | +3497 | COMPLETED | 成功检测反向盈利（完全翻转） |
| 跨界传播场景 | FORWARD | 100000000 | None | None | UNKNOWN_BOUNDARY_EXCEEDED | 跨界严格传播 None，未产生假亏 |
| 坏拓扑拒绝场景 | FORWARD | 1000 | N/A | N/A | REJECTED_BY_EXCEPTION | 捕获断裂拓扑异常，拒绝执行 |

---

## 5. 关键证据与免责声明

1. **纯数学 Gross 限制**：
   所有 Gross 均为代币原始单位整数减法（`final_output - start_input`），未计算 Gas 成本，未考虑代币特定转账税（`TAX_UNPROVEN_GAS_UNPRICED`），且未运行模拟执行器。**严禁将此纯数学 Gross 宣称为可执行获利或净 EV**。
2. **退化判据自检**：
   凡输入 `<= 0` 或流动性为 0 的用例，均自检并打标为 `DEGENERATE`，不混入总裁决中。
