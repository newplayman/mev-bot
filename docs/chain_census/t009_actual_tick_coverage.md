# T010 / T009: 实际新 Cohort 3AMM / 4Pool 已采 Bitmap+Ticks 方向必要覆盖台账

## 1. 任务背景与审计目标

本审计针对新 Cohort 捕获的 3 个 UniswapX 订单及关联的 4 个 AMM 池原始 RPC 原件（来自 `order_captures.jsonl`），开展方向必要 Tick 覆盖的独立核验与台账清算。

在前期单区间流动性诊断中，所有 4 个池均由于输入金额超出当前单区间而触碰 spacing 边界（`touches_spacing_boundary == True`），被标记为 `UNKNOWN_CROSSES_SPACING_REQUIRES_INIT_TICKS`。在实际链上采集过程中，系统已经针对这 4 个池拉取了 3 个连续的 `tickBitmap` word 以及若干个 `ticks(int24)` 状态。

本台账旨在解决核心问题：
1. **真实覆盖率**：根据各订单实际解析的 `input_token` 兑换方向，已采到的 8 个 tick 查询（硬 8-getter 预算）是否覆盖了当前方向上第一步跨 tick 所必需的最近 initialized tick？
2. **第一步可行性**：各池在当前输入金额下，是否至少能够执行跨过第一步 tick 边界所需的流动性更新（具备 `liquidityNet`）？
3. **采集调度缺陷与优先级重构**：从数学与资源约束的第一性原理出发，剖析当前采集器排序缺陷，输出基于 Nearest-First 的硬 8-getter 资源分配方案。

---

## 2. 第一性原理与判据规范

### 2.1 RPC 原件与 ABI 解码规范
严格遵循 Uniswap V3 官方规范，禁止任何主观猜测：
- `slot0()` (`0x3850c7bd`): 解码 `sqrtPriceX96` 与 `tick`（256 位补码 signed int24）。
- `liquidity()` (`0x1a686502`): 解码 `uint128`。
- `fee()` (`0xddca3f43`): 解码 `uint24`。
- `tickSpacing()` (`0xd0c93a7c`): 解码 `int24`。
- `token0()` (`0x0dfe1681`) / `token1()` (`0xd21220a7`): 解码校验和标准化地址。
- `tickBitmap(int16)` (`0x5339c296`): 参数为 signed int16（32 字节 sign-extended），返回 `uint256`。
- `ticks(int24)` (`0xf30dba93`): 参数为 signed int24（32 字节 sign-extended），返回 `(uint128 liquidityGross, int128 liquidityNet, ...)`。
- 若任何 RPC 调用为空、返回 `0x`、revert 或解码失败，显式标记 `UNKNOWN`，严禁猜测 `init=0` 或伪造 `liquidityNet=0`。

### 2.2 兑换方向与必要 Tick 查找算法
- **方向判定**：
  - 若 `resolved.input_token == token0`：兑换方向为 `zeroForOne = True`（DOWNWARD，价格下降，tick 下降）。
  - 若 `resolved.input_token == token1`：兑换方向为 `zeroForOne = False`（UPWARD，价格上升，tick 上升）。
  - 若均不匹配：显式判定 `UNKNOWN_TOKEN_MISMATCH`，标为 `DEGENERATE`。
- **Tick 空间与 Bitmap 映射**：
  - 压缩索引：`compressed = current_tick // tickSpacing`（Python 整除向负无穷 floor，与 Solidity 严格一致）。
  - 原始 Tick：`raw_tick = (word_pos * 256 + bit_pos) * tickSpacing`。
- **最近必要 Tick（Nearest Direction Tick）边界与 Floor 准则**：
  - **UPWARD 方向**（`zeroForOne = False`）：价格向上移动，必须跨越严格大于当前 tick 的下一个 initialized tick。即：
    $$\text{nearest\_up} = \min(\{t \in \text{InitializedTicks} \mid t > \text{current\_tick}\})$$
  - **DOWNWARD 方向**（`zeroForOne = True`）：价格向下移动。若当前 `current_tick` 处正好存在 initialized tick：
    - 若当前价格正好在 tick 边界上（`sqrtPrice == sqrtPriceAtTick`），向下跌时第一步立即触发该 tick 跨越并扣减 `liquidityNet`；
    - 若当前价格在 tick 内部，价格首先下跌至该 tick 并跨越它；
    - 因此，向下的候选 initialized ticks 必须满足 $t \le \text{current\_tick}$：
    $$\text{nearest\_down} = \max(\{t \in \text{InitializedTicks} \mid t \le \text{current\_tick}\})$$
  - 若在已采 bitmap 中不存在满足方向条件的 bit，显式标记 `BITMAP_WORD_TRUNCATED_OUT_OF_BOUNDS`。

### 2.3 第一步可执行性判定（First-Step Executable）
- 若 `nearest_direction_tick` 存在于实际发出的 `ticks` RPC 查询中，且解码出有效的 `liquidityNet`：
  $$\text{first\_step\_executable} = \text{True}$$
- 若不存在或未查询该 tick：
  $$\text{first\_step\_executable} = \text{False} \quad (\text{MISSING\_NECESSARY\_TICK\_NET})$$

---

## 3. 实际 4 池覆盖清算台账 (Actual 4-Pool Ledger)

### 3.1 覆盖清算总表
| 订单哈希 (Order Hash) | 池合约地址 (Pool Address) | 方向 | 当前 Tick | Spacing | 最近必要 Tick | 所在 Word | 实际获得 Net | 第一步可执行 | 诊断结论 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0x2e050c9c...` | `0xbd5cd651...` | `UP` | 109792 | 200 | 109800 | 2 | `MISSING` | **NO** | `QUERIES_SORTED_WRONG_DIRECTION; MISSING_NECESSARY_TICK_NET` |
| `0x305b19e9...` | `0x34f73f48...` | `UP` | 108566 | 60 | 108600 | 7 | `MISSING` | **NO** | `QUERIES_SORTED_WRONG_DIRECTION; MISSING_NECESSARY_TICK_NET` |
| `0x4546715a...` | `0x0652d615...` | `DOWN` | -286025 | 60 | -287460 | -19 | `218281961743545` | **YES** | `NEAREST_NOT_PRIORITIZED_FIRST; FIRST_STEP_TICK_NET_COVERED` |
| `0x4546715a...` | `0x46534760...` | `DOWN` | -286123 | 10 | TRUNCATED | N/A | `MISSING` | **NO** | `BITMAP_WORD_TRUNCATED_OUT_OF_BOUNDS; QUERIES_SORTED_WRONG_DIRECTION; MISSING_NECESSARY_TICK_NET` |

### 3.2 逐池深度数值证据与差值计算
1. **池 1 (`0xbd5cd6515ca6285941fbc177381dc8ed4844e6b8`)**:
   - 订单: `0x2e050c9cd8a857e0be39b1c1cad60200c62d249a13be5f98b93b2e7fa01617e4`
   - 输入代币: `0x98096d17e191b3da1d5f99a6d7b3584351b11e18` (token1)。兑换方向: **UPWARD** (`zeroForOne = False`)。
   - 当前 Tick: `109792`，Spacing: `200`。
   - Bitmap 覆盖范围: Word `[1, 2, 3]`，对应 Tick 区间 `[51200, 204600]`。
   - 方向最近必要 Tick: `109800` (Word 2, Bit 37)。
   - 实际已发 RPC 查询: 8 个 ticks，`[73000, 80000, 85200, 87600, 92200, 93200, 94400, 94600]`。
   - **数值差值与缺陷**：实际查询的 8 个 tick 全部小于当前 tick `109792`（完全错方向）。离目标 `109800` 最近的查询为 `94600`，绝对差值高达 `delta = -15200` ticks。
   - 状态：**缺失关键 tickNet，第一步无法执行**。

2. **池 2 (`0x34f73f488309208b8cb6012eb47ffeb086ca1c2d`)**:
   - 订单: `0x305b19e94cf72c9703596e012cee016f5f712a43b7e8345c0f7f0ae7dad8ed73`
   - 输入代币: `0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3` (token1)。兑换方向: **UPWARD** (`zeroForOne = False`)。
   - 当前 Tick: `108566`，Spacing: `60`。
   - Bitmap 覆盖范围: Word `[6, 7, 8]`，对应 Tick 区间 `[92160, 138180]`。
   - 方向最近必要 Tick: `108600` (Word 7, Bit 18)。
   - 实际已发 RPC 查询: 8 个 ticks，`[93300, 94260, 95160, 95760, 96660, 97680, 97800, 98100]`。
   - **数值差值与缺陷**：实际查询的 8 个 tick 全部小于当前 tick `108566`。离目标 `108600` 最近的查询为 `98100`，绝对差值高达 `delta = -10500` ticks。
   - 状态：**缺失关键 tickNet，第一步无法执行**。

3. **池 3 (`0x0652d61511f3a96b8721be6825680f5954d9baf3`)**:
   - 订单: `0x4546715a620b66ce09dc080440209570de110e3c3a1f52c32433b53187a8324a`
   - 输入代币: `0x39dbed3a2bd333467115de45665cc57f813c4571` (token0)。兑换方向: **DOWNWARD** (`zeroForOne = True`)。
   - 当前 Tick: `-286025`，Spacing: `60`。
   - Bitmap 覆盖范围: Word `[-20, -19, -18]`，对应 Tick 区间 `[-307200, -261180]`。
   - 方向最近必要 Tick: `-287460` (Word -19, Bit 73)。
   - 实际已发 RPC 查询: 8 个 ticks，`[-290160, -287580, -287460, -285780, -285180, -285000, -283440, -283380]`。
   - **数值差值与覆盖状态**：实际查询包含目标 tick `-287460`（差值 `delta = 0`），成功获得 `liquidityNet = 218281961743545`。
   - **缺陷诊断**：查询列表中目标 tick 仅排在第 3 位，未按最近优先（Nearest Not First）排序。
   - 状态：**第一步可执行（唯一覆盖池）**。

4. **池 4 (`0x46534760b24abe79aafdd82d4a37681dec311133`)**:
   - 订单: `0x4546715a620b66ce09dc080440209570de110e3c3a1f52c32433b53187a8324a`
   - 输入代币: `0x39dbed3a2bd333467115de45665cc57f813c4571` (token0)。兑换方向: **DOWNWARD** (`zeroForOne = True`)。
   - 当前 Tick: `-286123`，Spacing: `10`。
   - Bitmap 覆盖范围: Word `[-113, -112, -111]`，对应 Tick 区间 `[-289280, -281610]`。
   - **边界截断**：在已拉取的 3 个 word 中，唯一初始化的 tick 为 `-284420`（高于当前 tick）。在向下方向没有任何 bit 为 1，目标 tick 超出已采范围（`TRUNCATED`）。
   - 实际已发 RPC 查询: 仅 1 个 tick `[-284420]`（错方向）。
   - 状态：**Word 边界截断且错方向，缺失关键 tickNet，第一步无法执行**。

---

## 4. 统计结果与负结论通报

- **总评估有效池数**: 4
- **成功覆盖必要 Tick 池数**: 1
- **缺失必要 TickNet 池数**: 3
- **错方向查询池数**: 3
- **Bitmap 边界截断池数**: 1
- **总体方向必要 Tick 覆盖率**: **25.00% (1/4)**

> **审计声明**：
> 本台账明确接受并通报负面结论。覆盖率仅为 25.00%，证明现有节点配对采集逻辑在面对需要跨越 tick 边界的 UniswapX 订单时，存在系统性的 getter 调度错位，无法为本地报价与执行提供足够的流动性台账支撑。

---

## 5. 合成用例矩阵台账 (Synthetic Fixtures Ledger)

| 用例 ID | 描述 | 方向 | 当前 Tick | 最近必要 Tick | 获得 Net | 第一步可执行 | 诊断结论 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `syn_negative_tick_signed` | Negative tick and negative signed bitmap word resolution | `DOWN` | -150025 | -153000 | `-5000` | **YES** | `FIRST_STEP_TICK_NET_COVERED` |
| `syn_first8_wrong_direction` | Upward swap direction but 8 queries sent to far downward ticks | `UP` | 100000 | 100040 | `MISSING` | **NO** | `QUERIES_SORTED_WRONG_DIRECTION; MISSING_NECESSARY_TICK_NET` |
| `syn_nearest_not_first` | Nearest tick is present in query batch but not prioritized as first | `UP` | 100000 | 100040 | `-200` | **YES** | `NEAREST_NOT_PRIORITIZED_FIRST; FIRST_STEP_TICK_NET_COVERED` |
| `syn_missing_abi_revert` | Empty or reverted slot0 RPC response causing UNKNOWN | DEGENERATE | - | - | - | DEGENERATE | `Failed to decode basic pool parameters` |
| `syn_hash_token_mismatch` | Input token does not match either token0 or token1 of pool | DEGENERATE | - | - | - | DEGENERATE | `Input token does not match pool token0/token1` |
| `syn_word_boundary_truncated` | Nearest tick lies outside the captured 3-word bitmap window | `DOWN` | 50000 | TRUNCATED | `MISSING` | **NO** | `BITMAP_WORD_TRUNCATED_OUT_OF_BOUNDS; MISSING_NECESSARY_TICK_NET` |
| `syn_degenerate_empty_bitmap` | Degenerate case with zero initialized ticks across all captured words | DEGENERATE | - | - | - | DEGENERATE | `Zero initialized ticks found across all decoded bitmap words` |

---

## 6. 未来新单采集 Nearest-First 优先级与硬 8-Getter 资源调度计划

### 6.1 采集器缺陷根因剖析
当前采集器在拉取到 3 个 bitmap word 后，将全部 initialized ticks 仅做全局升序排序，并硬截取前 8 个（`ticks[:8]`）：
1. 在 **UPWARD** 兑换时，拉取到的全部 ticks 中，数值最小的（排在最左侧的）最先被选中，完全远离当前价格（例如 Pool 1 选中了 73000..94600，而当前价格在 109792，需要 109800）；
2. 在 **DOWNWARD** 兑换时，未按距离当前 tick 的绝对值进行优先排序；
3. 拉取 bitmap word 时盲目以 `center` 为中心固定取 `[center-1, center, center+1]`，在单边流动性或当前 tick 偏向边界时极易发生单边截断（例如 Pool 4）。

### 6.2 规范化调度策略 (Prescribed Execution Policy)
在单池硬上限 8 个 `ticks(int24)` 调用预算内，实施以下确定性调度：
1. **原子前置方向判定**：在同一个 blockHash 批次中，通过 `slot0` 与 `resolved_order.input_token` 立即计算 `zeroForOne`。
2. **非对称 Word 窗口偏移**：
   - 若 `zeroForOne == False`（UPWARD）：拉取 `[center_word, center_word + 1, center_word + 2]`；
   - 若 `zeroForOne == True`（DOWNWARD）：拉取 `[center_word - 2, center_word - 1, center_word]`；
   彻底根除单边截断问题。
3. **单向候选集过滤**：
   - UPWARD：仅保留 $t > \text{current\_tick}$；
   - DOWNWARD：仅保留 $t \le \text{current\_tick}$。
4. **严格 Nearest-First 排序**：
   按与当前 tick 的距离绝对值升序排序：
   $$\text{sorted\_candidates} = \text{sort}(candidates, \text{key} = \lambda t: |t - \text{current\_tick}|)$$
5. **硬 8-Getter 确定性配额**：
   严格选取 `sorted_candidates[:8]` 发送 `eth_call(ticks(int24))`，确保最近的 1 到 8 个关键跨 tick 节点 100% 优先入账。
6. **禁止历史区块归档重放**：
   必须且仅能在当前区块快照中完成上述决策，严禁任何依赖 archive 节点的跨区块二次回溯。

---
**Primary Auditor Verdict Status**: COMPLETE, FOREGROUND PROVEN, DEGENERATE ISOLATED.
