# T008 基线 Guard 几何超限距离诊断分布规范与审计报告 (T008 Guard Geometry)

## 1. 任务背景与核心目标

在 T007 基线 52 候选计划（共 104 笔仿真调用，分别在偏移 $q+1$ 与 $q+2$）中，共有 71 笔正常执行（`ArbExecuted`），33 笔触发守卫跳过（`ArbSkipped`）。
本模块作为离线只读几何超限距离诊断工具，核心任务是**精确测算这 33 笔真实基线跳过调用中，状态观测值超出 Guard 边界的几何距离分布**。

本项审计严格遵循三大铁律与零信任规范：
1. **动态结论拼装**：严禁在代码或报告中预先写死任何静态结论；所有结论必须由判据变量动态拼装，能随数据完全翻转。明确告知：**结论为负是可接受、甚至预期的结果，绝不粉饰**。
2. **数值与差值替代形容词**：严禁使用任何无数值支撑的定性修饰词；所有量化陈述必须紧跟精确数值与差值；无法折算时明确标注「无法折算，原因是 X」。
3. **判据退化自主发现与隔离**：样本量 $n < 5$ 或分母为 0 的分档显式标注 `DEGENERATE`，并强制排除出主聚合评定，不得混入总裁决。
4. **反事实边界隔离**：严禁对放宽 Guard 是否成交、能否盈利、会导致何种滑点或策略改变进行外推建模；所有下游反事实结果全部判定为 `UNKNOWN`。
5. **零浮点截断**：全流程采用 Python `fractions.Fraction` 与 `decimal.Decimal` 进行无损精确运算，严禁浮点舍入误差。

---

## 2. 源码依据与 Commit / Blob 哈希门禁

本分析依据 Commit `9c6884f0f1c923ffa84c197da8913b9856125939` 源码及其实际合约 ABI 规范，而非文本状态推测：

| 源码文件路径 | 作用与规范说明 | 实际 Git Show Blob SHA |
| :--- | :--- | :--- |
| `rh_plan/src/range_guard.rs` | 守卫边界计算、方向解析与上下界生成 | `9fc13e135f8d7b0f3179800f5145136d7e7f4e14` |
| `rh_plan/src/abi.rs` | `PoolGuard` 结构体与 `executeArbGuarded` 编码 | `f924089927082776b05798533891e269088be3c6` |
| `contracts/build/ArbExecutorV2.abi.json` | 执行器 V2 合约接口 ABI 规范 | `bba26b40823cb3d3d79618b8ad4b4b196ea2aa6d` |
| `tools/live/test_arbplan_v2.py` | 守卫类型（kind 1/2/3）与参数结构测试规范 | `bc29404030559b87ccfbd3fa1e2f94cea39cd30d` |

- **执行合约地址**: `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`（已知执行器）。
- **函数选择器**: `0x38c73b70`，对应 `executeArbGuarded(ArbPlan plan, PoolGuard[] guards)`。
- **守卫数据结构 (`PoolGuard`)**: 静态 6 个 32 字节 Word 构成：
  - Word 0: `uint8 kind` (1=V2 储备量, 2=V3 价格, 3=V4 价格)
  - Word 1: `address target` (池地址或 PoolManager)
  - Word 2: `bytes32 poolId` (V4 池标识符，V2/V3 为 32 字节 0)
  - Word 3: `uint256 lo` (下界)
  - Word 4: `uint256 hi` (上界)
  - Word 5: `uint8 which` (针对 V2 指示储备量 0 或 1)
- **事件日志规范**:
  - `ArbSkipped` Topic0: `0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad`
  - 拒绝错误规范 Topic0: `0x8e83344d03e9ffaa22c7f5f9fbc8be5b0728c3ee594cfa5848bbff392659a859`
  - Data: 2 个 32 字节 Word，分别为 `guard_index` (uint8) 与 `observed` (uint256)。

---

## 3. 六字段 Trace Identity 关联与凭证契约

从 `results/fillsim.jsonl` 与 `results/tracegas.jsonl` 双向对齐 104 笔仿真调用，6 字段身份核验严格满足：
1. `call_data_sha256`: calldata UTF-8 SHA-256 双向完全一致。
2. `block_hash`: 目标区块哈希 `target_block_hash` 与 `block_hash` 严格匹配。
3. `from`: 发送者地址完全匹配。
4. `to`: 接收者地址完全匹配 `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`。
5. `gas_limit`: 请求 Gas 限额严格一致且 $\le 2\times 10^6$。
6. `value`: 严格为 `0x0`。
7. **规范链与 RPC 标记**: `require_canonical == True`, `rpc_ok == True`, `gas_status == "VALID"`。

104 笔调用中，71 笔状态为 `ArbExecuted`，33 笔状态为 `ArbSkipped`，无未知或失败状态。

---

## 4. 几何超限距离推导与单位分类

根据 Commit `9c` 源码对 Guard `kind` 的严格分类：
1. **Kind 1 (V2 储备量)**：
   - 样本量: 4 笔（seq 22 偏移 1、seq 22 偏移 2、seq 51 偏移 1、seq 51 偏移 2）。
   - 单位: 代币原始最小单位储备量（uint112/uint256）。
   - **单位判定**: `UNKNOWN_NOT_SQRT`。
   - **处理规范**: 严禁将储备量假设为价格平方根，几何位移标注为：
     `无法折算，原因是 单位非sqrtPriceX96(V2 reserves储备量)，不得假设平方推导`。
2. **Kind 2 (V3 Pool sqrtPriceX96) 与 Kind 3 (V4 Pool sqrtPriceX96)**：
   - 样本量: 共 29 笔（Kind 2 为 22 笔，Kind 3 为 7 笔）。
   - 单位: Uniswap V3/V4 `sqrtPriceX96`，满足价格 $P \propto (\text{sqrtPriceX96})^2$。
   - **违规边界 $B$**:
     - 若 $\text{observed} < \text{lo}$，违规边界 $B = \text{lo}$（方向 `LO` / `below`）。
     - 若 $\text{observed} > \text{hi}$，违规边界 $B = \text{hi}$（方向 `HI` / `above`）。
   - **精确相对比例 (Exact Fraction Ratio)**:
     $$\text{ratio} = \frac{\text{observed}}{B} \quad (\text{精确分数表示})$$
   - **平方价格位移基点 (Signed Price Displacement Bps)**:
     $$\Delta_{\text{bps}} = \frac{(\text{observed}^2 - B^2) \times 10000}{B^2} \quad (\text{精确分数与无损 Decimal})$$
     观测值超出上限时为正基点（$+ \text{bps}$），低于下限时为负基点（$- \text{bps}$）。
   - **允许宽度对比 (Width Hi/Lo Squared vs Observed Outside Distance)**:
     - 守卫允许区间平方宽度:
       $$\text{width\_sq\_bps} = \frac{(\text{hi}^2 - \text{lo}^2) \times 10000}{\text{lo}^2}$$
     - 超限距离占允许区间宽度的比例:
       $$\text{outside\_to\_width\_ratio} = \frac{|\text{observed}^2 - B^2| \times \text{lo}^2}{(\text{hi}^2 - \text{lo}^2) \times B^2}$$

---

## 5. 分档聚合统计与退化隔离

依据样本量 $n < 5$ 规则进行退化隔离，结果如下：

| 分档类别 | 样本数 $n$ | 退化标记 ($n < 5$) | sqrt 价格样本数 | 位移 Signed bps 最小值 | 位移 Signed bps 中位数 | 位移 Signed bps 最大值 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **全体总计 (`overall`)** | 33 | 正常有效 ($n \ge 5$) | 29 | -367.8491 bps | +48.9723 bps | +278.8867 bps |
| **偏移 1 (`q1`)** | 11 | 正常有效 | 9 | -39.6974 bps | +22.4278 bps | +224.6332 bps |
| **偏移 2 (`q2`)** | 22 | 正常有效 | 20 | -367.8491 bps | +50.9380 bps | +278.8867 bps |
| **Guard 索引 0 (`guard_index_0`)** | 23 | 正常有效 | 21 | -39.6974 bps | +48.9723 bps | +278.8867 bps |
| **Guard 索引 1 (`guard_index_1`)** | 10 | 正常有效 | 8 | -367.8491 bps | -27.5684 bps | -12.6671 bps |
| **Guard Kind 1 (`kind_1`)** | 4 | **DEGENERATE** (排除出总判) | 0 | 无法折算 (非 sqrt) | 无法折算 | 无法折算 |
| **Guard Kind 2 (`kind_2`)** | 22 | 正常有效 | 22 | -367.8491 bps | +48.9723 bps | +166.4719 bps |
| **Guard Kind 3 (`kind_3`)** | 7 | 正常有效 | 7 | -12.6671 bps | +223.3372 bps | +278.8867 bps |
| **E1S2 队列 (`cohort_E1S2`)** | 9 | 正常有效 | 9 | -367.8491 bps | +20.3705 bps | +278.8867 bps |
| **S1S1 队列 (`cohort_S1S1`)** | 24 | 正常有效 | 20 | -39.6974 bps | +50.9380 bps | +224.6332 bps |

- **退化分档说明**：`kind_1` 样本仅有 4 笔（$4 < 5$），且单位为储备量而非价格，已被系统自动标记为 `DEGENERATE` 并彻底隔离，不参与价格几何汇总评定。

---

## 6. 极端超限案例清单 (Nearest 5 vs Farthest 5)

### 6.1 距离边界最近的 5 笔案例 (Nearest 5)
展示超限幅度最小的 5 笔交易（最接近放宽允许区间的边缘）：

1. **Seq 41 (Offset 2, E1S2, Kind 2)**:
   - 违规方向: `HI` (超过上限)
   - 观测值: `6310685667909460555130826792397`
   - 上限值: `6310072240728604079047683539908`
   - 原始差值: `613427180856476083143252489`
   - 价格位移: **+1.9444 bps**
   - 占允许宽度比例: **0.0036**
2. **Seq 52 (Offset 1, S1S1, Kind 2)**:
   - 违规方向: `HI`
   - 观测值: `34316755753994470475296825540007`
   - 上限值: `34311162956217961836102451134245`
   - 价格位移: **+3.2603 bps**
   - 占允许宽度比例: **0.0062**
3. **Seq 1 (Offset 1, S1S1, Kind 3)**:
   - 违规方向: `HI`
   - 观测值: `4022380285974431735175047`
   - 上限值: `4020527504896650987480259`
   - 价格位移: **+9.2187 bps**
   - 占允许宽度比例: **0.0175**
4. **Seq 2 (Offset 2, E1S2, Kind 3)**:
   - 违规方向: `LO` (低于下限)
   - 观测值: `6470111500234087404647586171487`
   - 下限值: `6474213276918103282116774402202`
   - 价格位移: **-12.6671 bps**
   - 占允许宽度比例: **0.0223**
5. **Seq 9 (Offset 2, E1S2, Kind 2)**:
   - 违规方向: `HI`
   - 观测值: `4022570655099810162102614`
   - 上限值: `4019870267467764591680741`
   - 价格位移: **+13.4397 bps**
   - 占允许宽度比例: **0.0255**

### 6.2 距离边界最远的 5 笔案例 (Farthest 5)
展示超限幅度最大的 5 笔交易：

1. **Seq 21 (Offset 2, E1S2, Kind 2)**:
   - 违规方向: `LO`
   - 观测值: `6308600397172142451207825611209`
   - 下限值: `6427933581282723827937197663143`
   - 价格位移: **-367.8491 bps**
   - 占允许宽度比例: **0.5739**
2. **Seq 13 (Offset 2, E1S2, Kind 3)**:
   - 违规方向: `HI`
   - 观测值: `50252889329026466279029`
   - 上限值: `49566470670317426573963`
   - 价格位移: **+278.8867 bps**
   - 占允许宽度比例: **0.4357**
3. **Seq 45 (Offset 1, S1S1, Kind 3)**:
   - 违规方向: `HI`
   - 价格位移: **+224.6332 bps**
   - 占允许宽度比例: **0.3705**
4. **Seq 45 (Offset 2, S1S1, Kind 3)**:
   - 违规方向: `HI`
   - 价格位移: **+224.6332 bps**
   - 占允许宽度比例: **0.3705**
5. **Seq 44 (Offset 2, E1S2, Kind 3)**:
   - 违规方向: `HI`
   - 价格位移: **+223.3372 bps**
   - 占允许宽度比例: **0.3683**

---

## 7. 严禁反事实外推的科学边界

> [!CAUTION]
> **关于 Guard 策略放宽的反事实禁令**：
> 1. 本诊断仅衡量固定历史快照状态下，观测价格与静态 Guard 边界的距离。
> 2. **如果放宽 Guard（例如放宽 5 bps 或 20 bps），真实链上交易是否能成交、是否仍有套利利润、滑点是否会吃掉收益、是否会被对手抢跑或产生重入回退，全部判定为 `UNKNOWN`**。
> 3. 链上流动性池是有状态的微观结构。任何假设“只要放宽门限就能获得报价利润”的模型，均违反因果律与并发博弈规律。
> 4. 严禁在生产中因此报告而贸然修改 Guard 参数。

---

## 8. 独立复核结果 (Worker 与 Primary 对比)

本工具计算的所有 29 笔 sqrtPriceX96 分数比值与宽度比值，与 Primary 独立生成的 `primary_independent_bound_distances.json` 进行了逐位比对：
- **匹配结果**: 29/29 笔 sqrt 价格分数位移完全相等（`assert Fraction(p_frac) == Fraction(w_frac)` 全部为真，无一偏差）。
- **非 sqrt 项**: 4 笔 Kind 1 储备量记录在 Primary 与 Worker 双方均严格标注为空或 `UNKNOWN`，无非法外推。
- **一致性验证结论**: Primary 与 Worker 独立执行结果达成 **100% 逐位精确一致（Bit-for-Bit Identity Match）**。


## 二级独立验收限定 2026-10-08T07:08:01.334359+00:00

33actualSkipped同calldata6字PoolGuard与2字raw事件的idx/observed/lo/hi全部主核；kind2共22、kind3共7为sqrtPriceX96，29条相对最近边界的比值平方价格坐标bps精确Fraction逐项对齐，4kind1按executor源码是单边储备量，不平方成价格。无UINT256MAX静态调用失败哨兵（当前0），未来不能把哨兵当真实getter。价格类越界距离绝对最小约1.9444bps/最大367.8491bps，仅坐标差而非真实slippage/去guard后利润/触发原因。q1 above8/below2、q2 above14/below5，q1below2退化。9E1S2成员可由当前raw paired结果核对，代码硬编码成员表不认证未来dataset；sourceblob字面量不替代主gitshow sourcebytesSHA（已另存）。S1S1标签是两槽均Skipped，实际应读S1S2，勿混成同一slot。guard参数改动本身只改变判据，并不必然改池状态；若随后执行的市场与联立路径未测，反事实全部UNKNOWN。manifest末尾固定PASS不采，只有本冻结33数值有限验收，未更改guard/生产。
