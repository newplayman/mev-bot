# T-010 Ramses Swap 数学与费率闭包审计报告 (T010_RAMSES_SWAP_CLOSURE_CN)

## 1. 实际池源码、编译器与运行时代码哈希审计

对已捕获的三实际池（链 ID 4663，十六进制 `0x1237`）源码、Sourcify 验证报告及链上字节码进行逐一核对：

| 池地址 | 编译器版本 | 链上代码 SHA256 (`code_sha256`) | 服务报告状态 (`runtimeMatch`) | 源码文件数 | 跨池源码差异数 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0` | `0.8.30+commit.73712a01` | `96e0f322f3e70f337e4deb6111a6fce1b0ed96548a06060d3f1a7a2b0ea3f547` | `match` | 34 | 0 |
| `0x9b977d504d94cf1efbee30531392545fa55349ab` | `0.8.28+commit.7893614a` | `9b70190f854eff994a0b813fb17b14fcd25e5a71fca8129c8438e0423b3b6b6f` | `match` | 34 | 0 |
| `0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3` | `0.8.30+commit.73712a01` | `2c73476b55c38abb2234f2a414f2abe90255fc3bd66eb550bc40fc577034c527` | `match` | 34 | 0 |

- **编译器差异说明**：Pool `0x9b97...` 使用 Solidity `0.8.28`，Pool `0x6bba...` 与 `0xcec3...` 使用 Solidity `0.8.30`，因此生成的字节码哈希不同；但两版本的 34 个源码文件 SHA256 完全相同（差异文件数 = 0）。
- **独立重编译声明**：所有代码哈希直接取自服务链上验证与实际 RPC `eth_getCode` 结果，独立重编译标记为 `independent_recompile: NOT_RUN`，未冒充独立重编译。

---

## 2. Swap 核心机制、费率语义与数学差异定位

核心文件：`contracts/CL/core/RamsesV3Pool.sol` (rawSHA256: `8464bbe525d88f12248512ce2e2db6a2a5bb0d9a6ca04739fcbc2d1bfa3528b1`)

### 2.1 关键代码行与机制定位 (file:line)
1. **分母定义 (L58)**: `uint256 internal constant FEE_DENOM = 1_000_000;`
2. **动态交易费初始化与修改 (L80, L753)**:
   - 存储字段：`$.fee`（uint24）
   - 初始化由工厂传入，支持外部函数 `setFee(uint24 _fee)` 动态调整；链上当前实际值为 `10000`（即 100 bps = 1.0%）。
3. **协议费率语义 (L168, L376, L463)**:
   - `slot0.feeProtocol` 声明为单一 `uint24`，分母为 `1_000_000`（ppm，百万分比）。
   - 链上当前实际值为 `50000`，代表协议抽成比例为 $50000 / 1000000 = 5.0\%$。
   - **严格禁止拆位**：标准 Uniswap V3 中 `feeProtocol` 为 `uint8`（拆分为低 4 位与高 4 位），若盲目按 Uniswap 拆位会产生严重逻辑错误。
4. **ProtocolFee 对 Swap 输入输出的影响 (L517, L536-542)**:
   - 行 517：扣除用户输入金额 `state.amountSpecifiedRemaining -= (step.amountIn + step.feeAmount).toInt256();`
   - 行 536-542：按协议费率切分协议留存：
     ```solidity
     if (cache.feeProtocol > 0) {
         unchecked {
             uint256 delta = (step.feeAmount * cache.feeProtocol) / FEE_DENOM;
             step.feeAmount -= delta;
             state.protocolFee += uint128(delta);
         }
     }
     ```
   - **数值证明**：由于行 517 先于行 538 执行，扣除用户输入以及计算用户得到输出时所使用的 `step.amountIn`、`step.amountOut` 和 `step.feeAmount` 均由 `SwapMath.computeSwapStep` 确定。切分出的 `delta` 仅在后续更新 LP 的 `feeGrowthGlobalX128` 时减少 LP 收益并增加协议积累池。
   - **结论数值**：`feeProtocol` 对用户端 `amountIn`、`amountOut` 及结束价格 `sqrtPriceNextX96` 的影响**绝对差值 = 0**。
5. **回调函数接口 (L662, L671, L700)**:
   - Swap 回调：`IUniswapV3SwapCallback(msg.sender).uniswapV3SwapCallback(amount0, amount1, data)`
   - Flash 回调：`IUniswapV3FlashCallback(msg.sender).uniswapV3FlashCallback(fee0, fee1, data)`
   - 命名与 Uniswap V3 完全一致。
   - **执行契约约束**：代码或 ABI 中存在回调接口签名仅证明合约支持该回调规范，并不证明链上调用者在运行时必然能够成功执行，不可将接口存在性当作运行时执行证明。
6. **Pool 特殊逻辑**:
   - `periods`: Ramses 特有的周期时间加权流动性追踪（veRam 激励计量），跨 tick 时更新 `$.periods`；单 tick spacing 内不触发。
   - `setFee` / `setFeeProtocol`: 费率可动态修改。

### 2.2 数学库比对表

| 库名称 | 源码 rawSHA256 | 关键算法 / 常量 | 与标准 Uniswap V3 差异 | 状态判定 |
| :--- | :--- | :--- | :--- | :--- |
| `TickMath.sol` | `6b78349581f1...` | `MIN_TICK=-887272`, `MAX_TICK=887272`, `MIN_SQRT_RATIO=4295128739`, `MAX_SQRT_RATIO=1461446703485210103287273052203988822378723970342` | 常量与纯整数 `getSqrtRatioAtTick`/`getTickAtSqrtRatio` 差值 = 0 | `IDENTICAL` |
| `SqrtPriceMath.sol` | `e766b936d6c9...` | `getAmount0Delta`, `getAmount1Delta`, `getNextSqrtPriceFromInput`, `getNextSqrtPriceFromOutput` | 舍入规则与输入输出价格推导差值 = 0 | `IDENTICAL` |
| `SwapMath.sol` | `a91c7efb32e6...` | `computeSwapStep` (分母 `1e6`) | 纯整数步进计算差值 = 0 | `IDENTICAL` |

---

## 3. 实际 Samehash Getter 严格解码与 Canonical 重编码验证

对 `T010_primary_current_tri_state_actual.json` 中统一 blockHash（`0x9b542e75e3be5b072be11e5c4644a8fb9148dbe5591c0e3e57f0fec683b584fe`）下的 24 个 RPC 记录进行状态证明：

- **slot0 解码结果**：
  - Pool `0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3`: `sqrtPriceX96 = 276471896468895186517966672626`, `tick = 24996`, `observationIndex = 0`, `observationCardinality = 1`, `observationCardinalityNext = 1`, `feeProtocol = 50000`, `unlocked = true`。
  - 标准 V3 解码器（要求 `feeProtocol` 为 `uint8 <= 255`）解码时抛出 `REJECT_NONSTANDARD_FORK_FEE_PROTOCOL`（差值: $50000 - 255 = 49745$）；
  - Ramses 严格解码器（`uint24 <= 1_000_000`）成功解码。
- **双向 Canonical 重编码**：将解码结构体重新编码为 224 字节十六进制，与链上原始十六进制字逐字节完全一致（字符差异 = 0）。

---

## 4. Top 1 池单区间严格有限金额报价注入

- **Top 1 池定位**：`0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3`，流动性 $L = 625031604646750415559$，显著大于其余两池（$3.87 \times 10^{16}$ 与 $1.79 \times 10^{16}$）。
- **当前区间与边界**：当前 `tick = 24996`，`spacing = 500`。
  - 下界目标 `tick_lower = 24500`（`zeroForOne` 方向目标）
  - 上界目标 `tick_upper = 25000`（`oneForZero` 方向目标）
- **5 档小金额注入报价结果**：

### 4.1 token0 -> token1 方向 (`zeroForOne = True`)
| 档位输入 (raw units) | 输出金额 (`amount_out`) | 扣减手续费 (`fee_amount`) | 价格变化 (`sqrtPriceAfter`) | 状态 | 越界与退化标记 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| $10^{12}$ | 12053644342 | 10000000000 | 276471896468895186517966672462 | `COMPLETED` | 否 / 无 |
| $10^{13}$ | 120536443431 | 100000000000 | 276471896468895186517966671000 | `COMPLETED` | 否 / 无 |
| $10^{14}$ | 1205364434315 | 1000000000000 | 276471896468895186517966656372 | `COMPLETED` | 否 / 无 |
| $10^{15}$ | 12053644343154 | 10000000000000 | 276471896468895186517966410103 | `COMPLETED` | 否 / 无 |
| $10^{16}$ | 120536443431542 | 100000000000000 | 276471896468895186517961647413 | `COMPLETED` | 否 / 无 |

### 4.2 token1 -> token0 方向 (`zeroForOne = False`)
| 档位输入 (raw units) | 输出金额 (`amount_out`) | 扣减手续费 (`fee_amount`) | 价格变化 (`sqrtPriceAfter`) | 状态 | 越界与退化标记 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| $10^{12}$ | 81144080187 | 10000000000 | 276471896468895186517966672626 | `COMPLETED` | 否 / 无 |
| $10^{13}$ | 811440801875 | 100000000000 | 276471896468895186517966672626 | `COMPLETED` | 否 / 无 |
| $10^{14}$ | 8114408018753 | 1000000000000 | 276471896468895186517966672626 | `COMPLETED` | 否 / 无 |
| $10^{15}$ | 81144080187534 | 10000000000000 | 276471896468895186517966672626 | `COMPLETED` | 否 / 无 |
| $10^{16}$ | 811440801875344 | 100000000000000 | 276471896468895186517966672627 | `COMPLETED` | 否 / 无 |

- **越界与退化统计**：10 档全部处于单区间未跨界范围内，`COMPLETED = 10`，`UNKNOWN_CROSS_BOUNDARY = 0`，`DEGENERATE = 0`。

---

## 5. Actual 与 Synthetic 矩阵分表与判据自检

| 评估维度 | Actual 实际表现 | Synthetic 参照/边界表现 | 差异与判据变量 | 总裁决状态 |
| :--- | :--- | :--- | :--- | :--- |
| **ABI 兼容性** | `feeProtocol = 50000` (uint24) | 标准 uint8 拒绝 (越界 49745)；合成溢出值 1000001 拒绝 | `uint8_rejected = True`, `uint24_accepted = True` | 符合 |
| **协议费率边界** | 实际比例 5.0% | 合成 0% 与 100% 协议费率下，用户输入输出差值均为 0 | `user_out_diff = 0` | 严格不变 |
| **跨版本 diff** | 0.8.28 与 0.8.30 字节码哈希不同 | 34 个源码文件 SHA256 完全相同 | `diff_source_hashes = 0` | 源码一致 |
| **Missing Binding** | 6 项必要 getter 齐全 | 人工缺失 1~4 项时触发拒绝机制 | `missing_getters_detected = True` | 具备防跌落保护 |
| **回调契约** | `uniswapV3SwapCallback` 存在 | 仅字节码存在不构成链上执行证明 | `runtime_proven_alone = False` | 契约与执行严格分离 |
| **判据退化** | 流动性 6.25e20，非退化状态 | 流动性为 0 时显式标记 `DEGENERATE` 并剥离总判 | `degenerate_count = 0` | 退化自检正常 |

---

## 6. 产物交付与 SHA 校验

- 工具脚本：`tools/chain_census/t010_ramses_swap_closure.py`
- 测试套件：`tests/test_t010_ramses_swap_closure.py`
- 数据产物目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_ramsesswapclosure/`
  - `t010_ramses_swap_closure_summary.json`
  - `t010_ramses_math_comparison_matrix.json`
  - `t010_ramses_top1_finite_quote.json`
  - `t010_ramses_actual_vs_synthetic.json`
