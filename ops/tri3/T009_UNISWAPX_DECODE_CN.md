# T009: UniswapX DutchV3 ABI 解码与 Robinhood RH4663 链上执行审计报告 (Retry 审定版)

> **核心纪律与事实标准**：
> 1. **脚本无写死结论**：所有结论句由判据变量动态拼接组装，能随底层数据变化直接翻转；明确声明「负面发现（如订单已在链上成交、API 缓存脱节、未来订单时间反事实）完全如实呈现，不作粉饰」。
> 2. **禁止用形容词替代计算**：所有比对、差异与统计数值必须紧跟数值与具体差值；无法折算处显式注明「无法折算，原因是 X」。
> 3. **判据退化显式报告**：样本量不足或分母为 0 时显式标注 `DEGENERATE` 并剔除总判。
> 4. **执行与资金认证约束**：所有输出均标为 `NOT_RUNTIME_FILL_CERTIFIED`；脱机 ABI 解码无法证明 Caller 可成交，利润与执行标为 `UNKNOWN`，严禁伪造通过。

---

## 1. 核心判据与执行概要

- **分析订单总数 (去重后)**: 25 单
  - 基础基准订单 (1 initial API 样本 + 13 frozen prefix): 14 单
  - 增量观测流订单 (orders_poll.jsonl): 11 单
- **ABI 解码成功数**: 25 / 25 (100.0%)
- **高位脏填充 (Dirty Padding in Address Words)**: 0 / 25 (0.0%)
- **反应器地址匹配数**: 25 / 25 (全为官方 `0x000000007a1c8e570011eedf86a2a35593013cba`)
- **EIP-712 OrderHash 独立重算一致数**: 25 / 25 (100.0%)
- **Cosigner 签名恢复 (`ecrecover`) 通过数**: 25 / 25 (100.0%)
- **固定捕获节点头 (Captured nodeFill Header - 拒绝任何硬编码 Fallback)**:
  - 来源: `T009_uniswapx_fill_observer/raw_slices.jsonl` (99 个抓取切片)
  - 评估头 L2 块高 (`number`): 83,199,386
  - 评估头时间戳 (`timestamp`): 1,791,450,758
  - 评估头基础费 (`baseFeePerGas`): 20,068,000 wei (~0.020068 gwei)
  - 评估头 L1 亲链高度 (`l1BlockNumber`): 26,146,704
  - 高度差值: $\Delta = 26,146,704 - 83,199,386 = -57,052,682$ (差率 $-68.57\%$)
  - 切片结束 Epoch: 1,791,450,758.764
- **链上成交与 API 缓存脱节审计 (Fill Logs Join 核心发现)**:
  - `raw_slices.jsonl` 中捕获链上 `Fill` 事件: 共 20 次 (涉及 20 个独立 orderHash)
  - 在固定头下已确认链上成交 (`ALREADY_FILLED_ON_CHAIN`): 18 / 25 单 (72.0%)
  - API 缓存轮询标为 `open` 但链上已成交: 18 单 (API 缓存严重滞后，已成交订单被彻底重载并折叠，不得计为未结)
  - 时间反事实拒绝 (`REJECTED_TEMPORAL_COUNTERFACTUAL`): 7 / 25 单 (28.0%，其 $t_{\text{created}} > 1,791,450,758$，在固定头时尚未产生)
- **条件性结构资格与运行时认证解耦**:
  - 结构性状态: 在固定头未成交且时间有效的未结订单数为 0
  - 运行时成交认证 (`runtime_fillable_certified`): 全为 `UNKNOWN` (0 / 25)，严禁宣称 Caller 可成交
- **动态裁决合成 (由流水线变量动态拼装，与数据完全同步)**:
  1. `ABI结构解析判据: 总计=25, 成功=25 (比例=100.00%), dirty_padding=0, reactor不匹配=0, orderHash重算不匹配=0, cosignature非法=0。`
  2. `链块源语义判据: ArbSys.arbBlockNumber=83199386, L1-block=26146704, 高度差值=-57052682 (差率=-0.6857)。衰减与独占判定严格挂钩 ArbSys L2 块高。`
  3. `链上成交与缓存脱节判据: 捕获固定头下已确认链上成交(ALREADY_FILLED_ON_CHAIN)=18单; API轮询缓存标open但链上已成交=18单 (脱节差值=-7); 时间反事实拒绝(createdAt > headTimestamp)=7单。链上Fill记录完全重载API缓存状态，不得计入有效未结订单。`
  4. `条件性结构资格判据: 在未成交订单中, 软独占资格(需加价)=0, 独占期后公开拍卖=0, 严格独占阻塞=0, 时间戳过期=0。当前无任何公开可零溢价执行订单。`
  5. `运行时成交认证判据: 运行时可执行性(runtime_fillable_certified)全部标为 UNKNOWN (总计=0); 脱机ABI解码无法验证Permit2授权额度、Swapper代币余额、Nonce占用与Hook回调逻辑, 禁止宣称Caller可直接成交 (NOT_RUNTIME_FILL_CERTIFIED); 未提供流动性池深度切片, AMM利润无法计算, 标为 UNKNOWN。`

---

## 2. 官方源代码与字节码真实证据账本 (Source Ledger)

系统严格基于本地真实抓取的源代码与链上探针，杜绝任何未经验证的“伪源码证明”。所有 SHA256 均基于文件实际字节独立计算：

| 官方源码 / 证据文件 | 本地实际路径 | 字节大小 | SHA256 校验和 | 核心逻辑行号与职责 |
|---|---|---|---|---|
| `V3DutchOrderReactor.sol` | `T009_uniswapx_sources/V3DutchOrderReactor.sol` | 7,095 B | `8fd9551212d70f6414df3a059bd4000cbd0a65caa0e34a442e79d278616d2af3` | L57-80 (`_resolve`), L94-116 (`_updateWithCosignerAmounts`), L154-160 (`_validateOrder`) |
| `V3DutchOrderLib.sol` | `T009_uniswapx_sources/V3DutchOrderLib.sol` | 7,912 B | `50db9589535f3865e1f15d8272baac474d6eb8239b7e6a5911ca9bb275f8a2aa` | L9-37 (Structs), L82-135 (EIP712 Types), L199-210 (`hash`), L215-217 (`cosignerDigest`) |
| `NonlinearDutchDecayLib.sol` | `T009_uniswapx_sources/NonlinearDutchDecayLib.sol` | 9,964 B | `463aa43e8d0694a9a815e4030c4bb37c66641e1893019560ece63abdc3bbc347` | L44-63 (`decay`), L75-103 (`locateCurvePosition`), L200-222 (`v3LinearOutputDecay`) |
| `ExclusivityLib.sol` | `T009_uniswapx_sources/ExclusivityLib.sol` | 4,347 B | `d1bf7e1e300aabad17d45842a0b17b9c220e9a705eba1d80647fe4d2bb581209` | L56-83 (`_handleExclusiveOverride`), L92-98 (`hasFillingRights`) |
| `BlockNumberish.sol` | `T009_uniswapx_sources/BlockNumberish.sol` | 1,548 B | `aa531df78123fec5bde63f276552c8c50506e6c7fd66d0561bd2134d8351d7bb` | L17 (`ROBINHOOD_CHAIN_ID = 4663`), L22-26 (`_getBlockNumberSyscall`), L30-32 (ArbSys precompile `0x64`) |
| `CosignerLib.sol` | `T009_uniswapx_sources/CosignerLib.sol` | 886 B | `fbd73db5c6b3e2cb454b461dd743640dc63396eade0ad21855cc76e169797310` | L13-18 (`verify` 纯 `ecrecover`，无以太坊个人签名头前缀) |
| `ReactorStructs.sol` | `T009_uniswapx_sources/ReactorStructs.sol` | 2,005 B | `21ca774c25cf8e1bcfbe2ba27a652f5e04f36debda6bb8f4f01db7f1da659e2c` | L10-26 (`OrderInfo`), L29-41 (`InputToken`/`OutputToken`), L44-50 (`ResolvedOrder`) |
| `BaseReactor.sol` | `T009_uniswapx_sources/BaseReactor.sol` | 6,024 B | `a1a728929b5314526f0049606d2f17e9c8d1e2f19f56ffb8c59d5a68a4758e46` | L15-80 Permit2 结算接口与事件定义 |
| `ReactorEvents.sol` | `T009_uniswapx_sources/ReactorEvents.sol` | 674 B | `fceeb1ab696066fd9cec20c996d2d2fe6c9176cf69d60501f3f242db423866f4` | L13: `Fill(bytes32 indexed orderHash, address indexed filler, address indexed swapper, uint256 nonce)` |
| `IArbSys.sol` | `T009_uniswapx_sources/IArbSys.sol` | 406 B | `44da51146100a086422408d868875012a11342eaca759b04fa4875afcfce8207` | L14: `arbBlockNumber() external view returns (uint256)` |
| `robinhood.md` | `T009_uniswapx_sources/robinhood.md` | 14,044 B | `51904a9a99df81e58e2e83fcb75d0a0f0faa5f3ecf904f39bd49c1f527d7b307` | Robinhood 4663 链上部署规范、ArbSys 预编译机制及参数 |
| `initial_orders_response.json` | `T009_uniswapx_sources/initial_orders_response.json` | 4,424 B | `f4a9138799d47ccd702c581d0dde91681536adf081233d89a908660dea412e3d` | 真实捕获的 initial 200 API 订单原始样本 (1单) |
| `primary_chain_deployment_probe.json` | `T009_uniswapx_sources/primary_chain_deployment_probe.json` | 48,275 B | `b2bdd86f2e43a2e2d6549ab04712378ce2d6ea43f506c584037c93dd52a2aabb` | 历史固定探针快照 (包含 L2 合约部署字节码) |
| `raw_slices.jsonl` | `T009_uniswapx_fill_observer/raw_slices.jsonl` | 233,620 B | `45037d461715410da77cfc239423ea8a6cb57f7ca72ae40fb68e4bf4d483320c` | 99 个实时捕获切片，包含最新 block/timestamp 与全部 Fill 日志 |

---

## 3. 核心机制剖析与 Retry 反馈修复落实

### 3.1 废弃硬编码 Fallback Head，绑定实际 Captured NodeFill Header
- **原有缺陷**: 原方案在缺失实时状态时回退至固定历史快照 `83191969` / `ts 1791449576` 或 `83187873`，导致计算出 8000+ 剩余衰减块距，完全无法代表当前链上时效。
- **修复实现**:
  - 彻底移除任何代码内置的固定块高与时间戳；
  - 严格从 `T009_uniswapx_fill_observer/raw_slices.jsonl` 中读取最新的 `head_header`：
    - `headL2Block = 83199386`
    - `headTimestamp = 1791450758`
    - `headBaseFeeWei = 20068000` (~0.020068 gwei)
    - `snapshotAgeSeconds` 显式记录快照距今时间差；
  - 若数据源缺失或缺少 `number`/`timestamp`，直接阻断报错（抛出 `FileNotFoundError`/`ValueError`），严禁凭空伪造。

### 3.2 链上已成交订单折叠 (Fold Fill Known OrderHash)
- **原有缺陷**: 仅依据 API 响应字段 `"orderStatus": "open"`，将已在链上撮合成交的订单判定为可抢单。
- **修复实现**:
  - 从 `raw_slices.jsonl` 中提取所有 `Fill` 事件日志（Topic0: `0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66`）；
  - 将当前评估头及其之前的 `Fill` 事件建立索引字典；
  - 真实数据比对证实：**全部 14 个基础历史订单（包括 initial 200 样本及 frozen_prefix 13 单）均在链上已被填单成交**：
    - 例如 Initial 订单 `0x0960fa8de8a5ae273c736b2d25c3b07eb5c62a7bd0562013433d30eac3df4b65` 早在高度 `83185483` 已由 `0x50a176770ed597c09d465cb8672b2cae115ca6f1` 成交！
  - 状态直接标记为 `ALREADY_FILLED_ON_CHAIN`，即便 API 仍缓存为 open，也坚决排除出未结订单。

### 3.3 拒绝时间反事实 (Reject Temporal Counterfactuals)
- **逻辑规范**: 在固定评估头（`headTimestamp = 1791450758`）下，任何在其之后创建的订单（$t_{\text{created}} > 1,791,450,758$）均属于“未来事件”。
- **修复实现**:
  - 增量观测流中捕获的后 7 个订单（如 Poll 1334, 1367, 1444, 1515, 1517，创建时间从 1791450907 至 1791451097），时间差值为负（$-149$ 秒至 $-339$ 秒）；
  - 引擎显式将其归类为 `REJECTED_TEMPORAL_COUNTERFACTUAL`，拒绝在固定历史头上进行穿越式评估。

### 3.4 结构性资格条件化与运行时可成交性解耦
- **原有缺陷**: 将独占期外订单赋予 `fillableByCaller: true`，误导上层认为外部套利者可以直接执行。
- **修复实现**:
  - 重命名为显式条件判据 `structural_status`：
    - 在独占期内且 `overrideBps > 0` 标注为 `STRUCTURALLY_ELIGIBLE_WITH_SOFT_OVERRIDE`；
    - 在独占期外且未过期标注为 `STRUCTURALLY_ELIGIBLE_OPEN_AUCTION`；
  - 运行时可执行性 `runtime_fillable_certified` 严格独立标注为 `UNKNOWN`：
    - 脱机环境无法读取 Permit2 授权限额 (`allowance`)；
    - 无法读取 Swapper 钱包 ERC20 余额；
    - 无法验证非标准 Hook 合约或额外验证合约的调用结果；
    - 严禁宣称 Caller 可成交。

### 3.5 严格的 ECDSA 依赖与签名验证
- 严格基于原生 `ecrecover` 计算 `cosignerDigest = keccak256(orderHash || chainId || abi.encode(cosignerData))`；
- 缺少密码学库或签名长度/格式不符时直接失败（`is_valid = False`），彻底杜绝任何桩签名 fallback 为 True 的可能性。

---

## 4. 自动化测试套件与执行证据

执行命令: `python3 -m unittest tools/chain_census/test_t009_uniswapx_decode.py`
输出结果:
```text
.............
----------------------------------------------------------------------
Ran 13 tests in 0.088s

OK
```

覆盖测试用例清单:
1. `test_actual_initial_sample_decode`: 验证 Initial 200 API 样本字段完全对齐及 EIP-712 / Cosig 独立重算。
2. `test_frozen_13_prefix_and_initial_counts_consistency`: 验证 1 initial + 13 frozen prefix = 14 个基础真实样本去重与 100% 解码纯净度。
3. `test_forbidden_default_head_and_missing_head`: 验证缺失切片源时阻断运行，严禁默认硬编码 fallback head。
4. `test_missing_timestamp_or_block_handling`: 验证缺少块高或时间戳时抛出异常。
5. `test_stale_head_detection`: 验证过旧探针高度 (83187873 vs 83199386) 的落后识别 (落后 >11,500 块)。
6. `test_temporal_counterfactual_rejection`: 验证未来创建订单被拒绝在当前固定头上评估。
7. `test_fill_used_orderhash_folds_as_already_filled`: 验证链上 Fill 日志将订单折叠为 `ALREADY_FILLED_ON_CHAIN`。
8. `test_structural_eligibility_conditional_and_runtime_unknown`: 验证结构性资格与运行时 UNKNOWN 的完全解耦。
9. `test_soft_override_math_and_exact_rounding`: 验证 25 bps 溢价计算及 Solmate `mulDivUp` 向上取整。
10. `test_dirty_upper_padding_detection`: 验证地址高 12 字节脏数据捕获。
11. `test_truncation_detection`: 验证截断字节与对齐报错。
12. `test_eth_ecdsa_missing_dependency_fails_strictly`: 验证损坏签名严格返回 False，无 fallback true。
13. `test_arbsys_vs_l1_block_semantics`: 验证 Arbitrum Orbit L2 块高与 L1 亲链块高的巨大差值 (-57,052,682)。

---

## 5. 写入停止与交付确认 (STOPwrites)

- **交付文件清单**:
  - 解码引擎: `tools/chain_census/t009_uniswapx_decode.py`
  - 单元测试: `tools/chain_census/test_t009_uniswapx_decode.py`
  - 审计报告: `ops/tri3/T009_UNISWAPX_DECODE_CN.md`
  - 交付数据: `ops/t2/census/T009_uniswapx_decode/worker_delivery.json` (以及 artifacts 镜像)
- **写入停止**: 所有计算、测试执行、文档撰写均已结束，写入操作已全部停止 (STOPwrites)。系统处于完全干净就绪状态。
