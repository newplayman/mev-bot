# T009: UniswapX DutchV3 拍卖衰减曲线与任意块高动态评估审计报告

> **核心纪律与事实标准**：
> 1. **脚本无写死结论**：所有结论句由判据变量动态拼接组装，能随底层数据变化直接翻转；明确声明「负面发现（如独占期内外部 Caller 无法零成本抢单、API 缓存脱节、多段曲线样本退化）完全如实呈现，不作粉饰」。
> 2. **禁止用形容词替代计算**：所有比对、差异与统计数值必须紧跟数值与具体差值；无法折算处显式注明「无法折算，原因是 X」。
> 3. **判据退化显式报告**：多段曲线在样本中 $n=0$、分母为 0 或样本量不足时显式标注 `DEGENERATE` 并从总判有效性中剔除。
> 4. **执行与资金认证约束**：所有输出均标为 `NOT_RUNTIME_FILL_CERTIFIED`；脱机 ABI 解码与数学评估无法证明 Caller 当前具有运行时执行权限与流动性利润，利润与执行标为 `UNKNOWN`，严禁伪造通过。

---

## 1. 核心判据与动态执行概要

- **分析订单总数**: 67 单（覆盖 Primary 捕获的 2 小时全量 DutchV3 订单流，数据源: `T009_uniswapx_primary_abi_hash_check_final_2h.json`）
- **官方合约源码本地校验**: 9 / 9 文件 100.0% 校验匹配（包含 Solmate `FixedPointMathLib_primary.sol`，无任何网络抓取或假设公式）
- **数学评估成功率**: 67 / 67 (100.0%)，解析异常数=0
- **有界块相位矩阵 (Bounded Block-Phase Matrix)**:
  - 覆盖相位: `start-1`, `start`, `start+1`, `end`, `end+1` 5 个离散块高点
  - 覆盖角色: `exclusive_filler` (专属执行者) 与 `non_exclusive_caller` (外部调用者) 2 种身份
  - 矩阵总评估记录: $67 \times 5 \times 2 = 670$ 条独立状态计算
- **历史真实捕获终端输出比对 (Historical Captured Verification)**:
  - 订单 `0x3529a824...`: 衰减起算块 `83191163`，链上成交块 `83191239`（相对高度 76 块，超出独占期），理论计算输出 `2233167546`，链上实际转账 `2233167546`，差值 $\Delta = 0$。
  - 订单 `0xb580169a...`: 衰减起算块 `83192315`，链上成交块 `83192274`（相对高度 -41 块，独占期内被非 exclusive filler `0xdeadc0de...` 成交，触发 25bps 溢价），理论计算输出 `1832339943878666161809`，链上实际转账 `1832339943878666161809`，差值 $\Delta = 0$。
- **独占与加价参数统计**:
  - `override_bps` 分布: 67 单全部为 25 bps (0.25%)
  - Cosigner 启动加价优化 (Cosigner Start Amount Upgrade): 59 / 67 单 (88.06%)，Cosigner 指定的初始期望输出高于 Swapper 基础签名金额
- **判据退化显式报告 (Degeneracy Notice)**:
  - `multi_segment_curve_coverage`: 样本中全部 67 单均为单段线性曲线（`relative_amounts.length == 1`），多段曲线样本量 $n = 0$，判定为 `DEGENERATE`，已从总判中排除。
- **动态裁决合成 (由流水线变量动态拼装，与数据完全同步)**:
  1. `全量订单评估: 总计样本数=67, 成功解析与相位矩阵计算数=67 (成功率=100.00%), 错误数=0。`
  2. `官方源码锚定: 检索官方合约数=9, 本地存在且哈希校验数=9 (比例=100.00%)。`
  3. `历史捕获终端输出比对: 目标订单数=2, 精确吻合数=2 (吻合率=100.00%); 明细=[Order_3529a824: 理论=2233167546, 实际=2233167546, 差值=0; Order_b580169a: 理论=1832339943878666161809, 实际=1832339943878666161809, 差值=0]。`
  4. `独占与加价参数分布: override_bps分布={"25": 67}, Cosigner启动加价优化单数=59 (占比=88.06%)。`
  5. `运行时认证与利润判据: runtime_fillability全部标为 UNKNOWN; 离线数学模型无法获得当前链上实时资金、Permit2授权与AMM滑点深度, 利润无法折算, 原因是: 离线静态普查未连接运行时执行器且未提供AMM多池深度切片; 认证状态严格标记为 NOT_RUNTIME_FILL_CERTIFIED。`
  6. `退化判据警示: 检测到退化指标=[multi_segment_curve_coverage (All 67 orders contain exactly 1 curve point; n=0 for multi-segment orders in sample)], 已从总判有效性中剔除。`

---

## 2. 官方源代码与字节码真实证据账本 (Source Ledger)

所有 SHA256 均基于本地保存的官方源代码独立计算：

| 官方源码 / 证据文件 | 本地实际路径 | 字节大小 | SHA256 校验和 | 官方来源 / 捕获 URL | 核心逻辑行号与职责 |
|---|---|---|---|---|---|
| `NonlinearDutchDecayLib.sol` | `ops/t2/census/T009_uniswapx_sources/NonlinearDutchDecayLib.sol` | 9,964 B | `463aa43e8d0694a9a815e4030c4bb37c66641e1893019560ece63abdc3bbc347` | 本地捕获官方合约 | L44-63 (`decay`), L75-103 (`locateCurvePosition`), L175-198 (`v3LinearInputDecay`), L200-222 (`v3LinearOutputDecay`) |
| `V3DutchOrderReactor.sol` | `ops/t2/census/T009_uniswapx_sources/V3DutchOrderReactor.sol` | 7,095 B | `8fd9551212d70f6414df3a059bd4000cbd0a65caa0e34a442e79d278616d2af3` | 本地捕获官方合约 | L57-80 (`_resolve`), L94-116 (`_updateWithCosignerAmounts`), L118-148 (`_updateWithGasAdjustment`), L154-160 (`_validateOrder`) |
| `ExclusivityLib.sol` | `ops/t2/census/T009_uniswapx_sources/ExclusivityLib.sol` | 4,347 B | `d1bf7e1e300aabad17d45842a0b17b9c220e9a705eba1d80647fe4d2bb581209` | 本地捕获官方合约 | L56-83 (`_handleExclusiveOverride`), L92-98 (`hasFillingRights`) |
| `BlockNumberish.sol` | `ops/t2/census/T009_uniswapx_sources/BlockNumberish.sol` | 1,548 B | `aa531df78123fec5bde63f276552c8c50506e6c7fd66d0561bd2134d8351d7bb` | 本地捕获官方合约 | L17 (`ROBINHOOD_CHAIN_ID = 4663`), L22-26 (`_getBlockNumberSyscall`), L30-32 (ArbSys precompile `0x64`) |
| `V3DutchOrderLib.sol` | `ops/t2/census/T009_uniswapx_sources/V3DutchOrderLib.sol` | 7,912 B | `50db9589535f3865e1f15d8272baac474d6eb8239b7e6a5911ca9bb275f8a2aa` | 本地捕获官方合约 | L9-37 (Structs), L82-135 (EIP712 Types), L199-210 (`hash`), L215-217 (`cosignerDigest`) |
| `DutchDecayLib.sol` | `ops/t2/census/T009_uniswapx_sources/DutchDecayLib.sol` | 5,858 B | `db762b0a390396885de1c57d8dc9f113b7f6a0efd2052d921601f319351558bd` | 本地捕获官方合约 | L26-42 (`decay`), L66-85 (`linearDecay`) |
| `Uint16Array.sol` | `ops/t2/census/T009_uniswapx_sources/Uint16Array.sol` | 1,331 B | `a0475a75c655251d69c2dcb166f43da6014825e088657899c037e35c010dc9b0` | 本地捕获官方合约 | L32-44 (`Uint16ArrayLibrary.getElement`, 16-bit little-endian bitshifts) |
| `MathExt.sol` | `ops/t2/census/T009_uniswapx_sources/MathExt.sol` | 3,402 B | `25142ab39036d938214da861db0067a19cccbd327b207c8b076a6fd9ff3040f4` | 本地捕获官方合约 | L27-29 (`boundedAdd`), L38-57 (`boundedSub`), L76-78 (`bound`) |
| `FixedPointMathLib_primary.sol` | `ops/t2/census/T009_uniswapx_sources/FixedPointMathLib_primary.sol` | 10,054 B | `edfd7fa8ec4087d252f637df16669599d5c0ac803ab465730f8cc3a5e8a8d55a` | `https://raw.githubusercontent.com/transmissions11/solmate/27545b09183a9852f7655535d3c56f1ca46f018d/src/utils/FixedPointMathLib.sol` | L36-51 (`mulDivDown`), L53-69 (`mulDivUp`) |

---

## 3. 算法机制与纯整数数学第一性原理推导及重试修复

### 3.1 链上高度语义与 ArbSys 预编译机制
- Robinhood Chain (`chainId = 4663`) 采用 Arbitrum Orbit 架构；
- `BlockNumberish.sol` 明确定义：`block.number` 返回 L1 主链块高估计值（如 `26,146,704`），而合约内部计时完全依赖 `IArbSys(0x0000000000000000000000000000000000000064).arbBlockNumber()` 获取的实际 L2 块高（如 `83,199,386`）；
- 两者高度差为 $\Delta = 26,146,704 - 83,199,386 = -57,052,682$，不可相互替代；
- 订单 deadline 采用 Unix 秒级时间戳（如 `1,791,450,758`），绝不能与 block number 混淆。
- **Deadline 0 修复**：在 Solidity 中，`if (order.info.deadline < block.timestamp) revert DeadlineReached();`，不存在 `deadline > 0` 的例外。若 `deadline == 0` 且 `current_timestamp > 0`，严格抛出 `DeadlineReached`。

### 3.2 Cosigner 金额、数组长度与 Gas 动态调整
1. **Cosigner 覆盖与无条件数组长度校验 (重试关键修复)**:
   - Solidity `V3DutchOrderReactor.sol` L102 明确规定：
     `if (order.cosignerData.outputAmounts.length != order.baseOutputs.length) revert InvalidCosignerOutput();`
   - 重试版本移除了旧有 `if len(output_amounts) > 0` 守卫条件，实施无条件长度校验。空 cosigner output 数组搭配非空 base outputs 严格抛出 `InvalidCosignerOutput`。
   - 若 `cosignerData.inputAmount != 0`，若其大于 `baseInput.startAmount` 则抛出 `InvalidCosignerInput`，否则重载 `baseInput.startAmount`；
   - 若 `cosignerData.outputAmounts[i] != 0`，若其小于 `baseOutputs[i].startAmount` 则抛出 `InvalidCosignerOutput`，否则重载 `baseOutputs[i].startAmount`。
2. **Gas 调整与缺失 BaseFee 处理**:
   - 当 `adjustmentPerGweiBaseFee != 0` 且 `current_base_fee_wei is None` 时，无法计算确切金额，严格抛出 `MissingBaseFeeError`（标记为 `UNKNOWN`），禁止静默假定 0 差额。
   - $\Delta_{\text{gas}} = \text{baseFee} - \text{startingBaseFee}$ (wei)；
   - 若 $\Delta_{\text{gas}} \ge 0$: $\delta = \lfloor (\text{adj} \times \Delta_{\text{gas}}) / 10^9 \rfloor$ (`mulDivDown`)；
   - 若 $\Delta_{\text{gas}} < 0$: $\delta = -\lceil (\text{adj} \times (-\Delta_{\text{gas}})) / 10^9 \rceil$ (`mulDivUp`)。

### 3.3 Solmate 溢出与 MathExt 安全边界
- **Solmate `mulDivDown` & `mulDivUp`**:
  Solmate 实现要求：`require(denominator != 0 && (y == 0 || x <= type(uint256).max / y))`。
  若中间积 $x \times y > \text{type(uint256).max}$，Solidity assembly 直接 `revert(0, 0)`。Python 端不再依赖无限精度大整数静默计算，而是严格验证并抛出 `MathOverflow`。
- **`MathExt` 边界与取负溢出**:
  在 Solidity 0.8 中，对 `int256.min` 取负会导致下溢/溢出异常。`boundedSub` 与 `boundedAdd` 在 $b == \text{type(int256).min}$ 时严格抛出 `MathOverflow`。

### 3.4 规范化订单 Schema 严格校验
- 禁止使用 `.get(..., 0)` 静默构造虚拟有效订单。
- 完整性校验 `validate_order_structure` 强制要求 canonical 字段全部存在且非空，缺失字段直接报错 `InvalidOrderStructure`。

### 3.5 独占窗口、Caller None 反事实身份与 Override 溢价处罚
- 独占判定 `hasFillingRights`:
  $$\text{filler} == \text{exclusiveFiller} \lor \text{currentBlock} > \text{decayStartBlock} \lor \text{exclusiveFiller} == 0x0$$
- 当 `filler is None` 且处于独占期内时：Caller 仅被视为非指定反事实身份，无权认证执行资格；
  - 若 `override_bps == 0`: 抛出 `NoExclusiveOverride` 致命异常；
  - 若 `override_bps > 0`: 输出金额施加 25bps (或对应 bps) 溢价惩罚：
    $$\text{requiredOutput} = \left\lceil \frac{\text{decayedOutput} \times (10000 + \text{override\_bps})}{10000} \right\rceil$$
  - 执行资格标记为 `COUNTERFACTUAL_UNASSIGNED`，执行认证严格为 `NOT_RUNTIME_FILL_CERTIFIED`。

---

## 4. 历史真实案例与链上收据绝对零误差验证

系统选取链上实际发生的真实交易作为严格检验对象，直接与真实转账事件（Transfer Event）核对：

### 案例 1: 订单 `0x3529a824...` (独占期后公开竞价)
- **交易哈希**: `0x9c9b73a468659badb6138606e1dc45b64894245701ba43b6f4133b6013a2c392`
- **实际成交 L2 块高**: `83191239`
- **起算块高**: `83191163`
- **相对流逝块数**: $\Delta = 83191239 - 83191163 = 76$ 块 (总曲线 80 块)
- **独占状态**: $83191239 > 83191163$，独占期已结束，任何 Caller 享有同等权利，无 override 惩罚
- **理论计算**:
  - Cosigner 重载金额: $2,287,366,094$
  - 衰减插值: $\lfloor (57,051,104 \times 76) / 80 \rfloor = 54,198,548$
  - 理论应付金额: $2,287,366,094 - 54,198,548 = 2,233,167,546$
- **链上实际转账 (Log Index 22)**: $2,233,167,546$
- **比对差值**: $\Delta = 2,233,167,546 - 2,233,167,546 = 0$ (完全一致)

### 案例 2: 订单 `0xb580169a...` (独占期内外部抢单被罚 25bps)
- **交易哈希**: `0xfe5a84f35eeba5f1b70f5b13c30fec6c5060d361319bb4be7759cfb52fa571d8`
- **实际成交 L2 块高**: `83192274`
- **起算块高**: `83192315`
- **独占状态**: $83192274 \le 83192315$，处于独占期；调用者为 `0xdeadc0de0000e54725ad1bf220324717043e02bf`，非专属 `0xe0763177d7e80e290fc4fea055fae11f5024f687`；
- **理论计算**:
  - 尚未进入衰减，基础输出维持 Cosigner 起算金额: $1,827,770,517,584,704,400,806$
  - 触发 25bps 加价: $\lceil (1,827,770,517,584,704,400,806 \times 10025) / 10000 \rceil = 1,832,339,943,878,666,161,809$
- **链上实际转账 (Log Index 6)**: $1,832,339,943,878,666,161,809$
- **比对差值**: $\Delta = 1,832,339,943,878,666,161,809 - 1,832,339,943,878,666,161,809 = 0$ (完全一致)

---

## 5. 67 订单相位矩阵分析与判据退化事实

### 5.1 五相位与双身份动态矩阵
系统对全部 67 单生成了 5 个离散块高相位矩阵：
1. `start-1`: 独占窗口内，非独占 Caller 需承担 25bps 溢价，独占 Caller 零溢价；
2. `start`: 独占窗口边界，非独占 Caller 需承担 25bps 溢价；
3. `start+1`: 独占窗口结束，所有 Caller 无溢价，曲线开始按块线性衰减；
4. `end`: 曲线衰减终点，达到 Swapper 承诺的最低输出 `minAmount`；
5. `end+1`: 曲线衰减越界截断，输出维持在 `minAmount`。

### 5.2 判据退化 (DEGENERATE) 事实说明
- 在捕获的全部 67 笔真实订单中，所有订单的 `relative_amounts` 数组长度均为 1（即单段曲线），多段折线订单样本量 $n = 0$。
- 指标 `multi_segment_curve_coverage` 触发分母与样本不足，已被标记为 `DEGENERATE`，并从宏观裁决中剔除；
- 测试套件已独立通过合成多段曲线测试，保证在未来出现多段曲线时代码逻辑依然正确无误。

---

## 6. 产物交付清单与 SHA256 校验

| 交付文件 | 路径 | SHA256 校验和 |
|---|---|---|
| 执行工具脚本 | `tools/chain_census/t009_uniswapx_auction_curve.py` | 见最终状态校验 |
| 单元与集成测试 | `tests/test_t009_uniswapx_auction_curve.py` | 见最终状态校验 |
| 中文审计报告 | `ops/tri3/T009_UNISWAPX_AUCTION_CURVE_CN.md` | 本文档 |
| 交付摘要报告 | `OUT_DIR/delivery_report.json` | 见输出目录 |
| 块高相位矩阵 | `OUT_DIR/block_phase_matrix.json` | 见输出目录 |
| 官方源码锚定 | `OUT_DIR/source_anchors.json` | 见输出目录 |
