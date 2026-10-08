# T009 UniswapX 无直接V3单两跳路径规划与纯几何评估报告 (T009_UNISWAPX_TWOHOP_CN)

> **任务标识**：`T009_uniswapxtwohop`  
> **执行模式**：脱机前台（FOREGROUND ONLY / OFFLINE ONLY）、零网络（NO NETWORK / NO RPC / NO HTTP）、零资金/私钥（NO KEYS / NO WALLET / NO DEPLOY）。  
> **核心原则**：恪守 KISS 原则与第一性原理，事实为本。禁止预写死结论句，所有结论由判据变量动态拼装；禁止形容词代替计算，所有结论紧随数值与差值；退化指标显式标明 DEGENERATE 并独立排除。  
> **报告作者**：`worker`（所有数值由 Primary 独立复核）。

---

## 1. 任务背景与核心证据链

在观测区块高度，UniswapX Nonce-clear 订单池中存在 2 笔未被消费且未失效的订单，在观测 Head 下**完全没有直接 Uniswap V3 池**（`direct_v3_count = 0`）。  
针对该现象，本报告不重启旧有通用解码器任务，而是针对此 2 笔目标订单进行严格的两跳（Two-Hop）组合路径构建与纯几何评估：
1. 订单 1 哈希：`0x0814b9dd7de1d89ab82afb15a473fc190cec0e01e1901b7511b462bb3bddb5ca`
2. 订单 2 哈希：`0x30d7c62e40695c55cbf329392f6b51dd768bc2ff9af935e86a2c88b962f14d07`

### 只读引用证据清单
1. `census/T009_uniswapx_nonce_clear_metadata_paths.json`
2. `T009_uniswapxnoncegate/primary_independent_runtime_check.json`
3. `T009_uniswapx_primary_abi_hash_check_1033Z.json`
4. `T007b_shadowinputs/extended_watchlist.json`
5. `T009_uniswapx_weth_sources` (Sourcify 响应与 aeWETH 反编译源码)
6. `T009_uniswapx_v3_forward` (前向捕获与运行时 getter 检查)
7. `T009_uniswapxtickladder` (Primary 刷新 tick 快照)
8. `../wt-census-t009-uniswapxcallbackplan` at SHA `38c200b532b5978b0b9a42b8db44fab103330a74` (包含 `UniswapXCallbackResearchPrototype.sol`)
9. 现有 9c 纯整数 AMM 算法库 (`tools/shadow/amm_math/swapmath.py` 与 `tickmath.py`)

---

## 2. 目标订单前置条件与范围界定审计

### 2.1 订单 1 审计明细
- **订单哈希**: `0x0814b9dd7de1d89ab82afb15a473fc190cec0e01e1901b7511b462bb3bddb5ca`
- **观测 Head 区块**: `83224859`
- **输入代币**: `0x4beede2e87cc6ba3e995b01911d36269465e1e18`
- **输出代币**: `0x5fc5360d0400a0fd4f2af552add042d716f1d168`
- **签署输入数量**: `8156896061316082106880061`
- **签署最低输出数量**: `6673544281`（起始输出为 `6844660802`）
- **Swapper 地址**: `0x5c180e81f7d3fe27bae4785356fb6d2b9a53465b`
- **Swapper 余额**: `8156896061316082106880061`（与签署输入量差值 = `0`，满足）
- **授权额度 (Allowance)**: `2^256 - 1`（满足）
- **Nonce 已占用 (nonce_used)**: `False`（未被占用）
- **直接 V3 池数量**: `0` 个（**DEGENERATE**：直接单跳可行性退化为 0）
- **中间代币 (MID)**: `0x0bd7d308f8e1639fab988df18a8011f41eacad73` (WETH)
- **本地封装提案 (explicit_wrapper_proposal)**: `False`（输入输出均为 ERC20）

### 2.2 订单 2 审计明细
- **订单哈希**: `0x30d7c62e40695c55cbf329392f6b51dd768bc2ff9af935e86a2c88b962f14d07`
- **观测 Head 区块**: `83244342`
- **输入代币**: `0xa30fa36db767ad9ed3f7a60fc79526fb4d56d344`
- **输出代币**: `0x0000000000000000000000000000000000000000` (原生 ETH，Native Sentinel)
- **签署输入数量**: `10880080651571539278`
- **签署最低输出数量**: `628936872554674853`（起始输出为 `632097359351432013`）
- **Swapper 地址**: `0xb2121fab0165771583f8a146aaa1f053ef68be0e`
- **Swapper 余额**: `17605924849106883451`（与签署输入量差值 = `+6725844197535344173`，余额充足度比率 = `1.618`）
- **授权额度 (Allowance)**: `2^256 - 1`（满足）
- **Nonce 已占用 (nonce_used)**: `False`（未被占用）
- **直接 V3 池数量**: `0` 个（**DEGENERATE**：直接单跳可行性退化为 0）
- **中间代币 (MID)**: `0x5fc5360d0400a0fd4f2af552add042d716f1d168`
- **本地封装提案 (explicit_wrapper_proposal)**: `True`（**Native != WETH**）
  - 原生 ETH 无法在标准 V3 中直接交易，第二腿通过 WETH 池进行交易，随后由本地执行合约调用 `aeWETH.withdrawTo(trustedReactor, deliverableAmount)` 1:1 解包直接交付至 Reactor。该操作严格受限于同区块资金背书，绝无跨链桥调用。

### 2.3 前置条件裁决变量拼装
- `order1_prerequisites_satisfied = True` (bal_delta = 0, nonce_used = False)
- `order2_prerequisites_satisfied = True` (bal_delta = +6725844197535344173, nonce_used = False)
- `both_prerequisites_satisfied = True`
- 结论拼装：**前置条件判定为 满足：订单1(nonce_used=False, 余额差值=0), 订单2(nonce_used=False, 余额差值=6725844197535344173)。**

---

## 3. 具体实际池元组枚举与基数分析

通过对 `T007b_shadowinputs/extended_watchlist.json` 中的全量 3,101 个流动性池进行拓扑过滤，严禁因无直接池而拒绝交易对，全量枚举两跳池元组：

### 3.1 订单 1 (`0x0814b9dd...`) 两跳池拓扑
- **第一腿 (Input -> MID)**: `0x4beede...` -> `0x0bd7d3...` (WETH)
  - 候选池数量: `1` 个
  - 池地址: `0x974e4bb2c02a3764b09bf2450cc48a3aca8f5512`
  - 协议: `uniswap_v3`，费率: `10000` (1%)，方向: `zero_for_one = False`（出售 token1 换取 token0/WETH）
- **第二腿 (MID -> Output)**: `0x0bd7d3...` (WETH) -> `0x5fc536...`
  - 候选池数量: `40` 个
  - 协议分布:
    - `uniswap_v3`: 4 个（费率 100, 500, 3000, 10000）
    - `ramses_v3`: 2 个
    - `other_v3_*`: 22 个
    - `uniswap_v4`: 12 个
  - 方向: `zero_for_one = True`（出售 token0/WETH 换取 token1/5fc）
- **两跳候选路径总基数**: `1 * 40 = 40` 条路径。
- **按第一腿协议统计 (by_first_leg_protocol)**:
  - `uniswap_v3`: 40 条路径。

### 3.2 订单 2 (`0x30d7c62e...`) 两跳池拓扑
- **第一腿 (Input -> MID)**: `0xa30fa36d...` -> `0x5fc536...`
  - 候选池数量: `6` 个
  - 协议分布:
    - `uniswap_v3`: 2 个 (`0x02175608...` 费率 3000, `0x6ed11c7d...` 费率 10000)
    - `other_v3_factory_0x1ac9db4a`: 1 个 (`0x98a27fc9...` 费率 500)
    - `uniswap_v4`: 3 个 (费率 1200, 2000, 2500，hooks = 0x0)
  - 方向: `zero_for_one = False`（出售 token1 换取 token0/5fc）
- **第二腿 (MID -> WETH + Local Wrapper -> Native ETH)**: `0x5fc536...` -> `0x0bd7d3...` (WETH)
  - 候选池数量: `40` 个
  - 方向: `zero_for_one = False`（出售 token1/5fc 换取 token0/WETH）
  - 本地解包: `aeWETH.withdrawTo(trustedReactor, out.amount)`
- **两跳候选路径总基数**: `6 * 40 = 240` 条路径（与 `T009_uniswapx_nonce_clear_metadata_paths.json` 中记录的 240 完全吻合，差值 = 0）。
- **按第一腿协议统计 (by_first_leg_protocol)**:
  - `uniswap_v3`: 80 条路径 (2 * 40)
  - `other_v3_factory_0x1ac9db4a`: 40 条路径 (1 * 40)
  - `uniswap_v4`: 120 条路径 (3 * 40)

---

## 4. 确定性有界脱机请求计划 (Bounded Request Plans)

### 4.1 排序与约束规范
根据任务约束，实施确定性有界过滤：
- **最大路径限制**: 每单最多 `4` 条路径（两单合计最多 8 条路径）。
- **最大池 Getter 集合限制**: 两单合计最多 `16` 个独立池。
- **排序准则**:
  1. 协议类别：双腿均为标准 `uniswap_v3` 最优；
  2. 历史交易量：按两腿 USD Volume 之和降序排列；
  3. 费率层级：费率低者优先；
  4. 确定性平局断开：按池地址字典序严格排序。
- **严禁执行**: 本计划仅在脱机环境下生成 `eth_call` 调用参数定义，**严禁进行任何网络或 RPC 执行**。

### 4.2 订单 1 有界请求计划（4条路径）
1. **路径 1 (`0x0814b9dd-route-009`)**:
   - 第一腿: `0x974e4bb2c02a3764b09bf2450cc48a3aca8f5512` (uniswap_v3, 费率 10000)
   - 第二腿: `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` (uniswap_v3, 费率 100, 交易量 $3.62B)
2. **路径 2 (`0x0814b9dd-route-014`)**:
   - 第一腿: `0x974e4bb2c02a3764b09bf2450cc48a3aca8f5512` (uniswap_v3, 费率 10000)
   - 第二腿: `0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a` (uniswap_v3, 费率 500, 交易量 $172M)
3. **路径 3 (`0x0814b9dd-route-025`)**:
   - 第一腿: `0x974e4bb2c02a3764b09bf2450cc48a3aca8f5512` (uniswap_v3, 费率 10000)
   - 第二腿: `0xa9188730fe85be88ad499d7d52b099e800fb0334` (uniswap_v3, 费率 3000, 交易量 $6.87M)
4. **路径 4 (`0x0814b9dd-route-010`)**:
   - 第一腿: `0x974e4bb2c02a3764b09bf2450cc48a3aca8f5512` (uniswap_v3, 费率 10000)
   - 第二腿: `0x5f009e071f07e92b6c624e83f52f17bbda34680d` (uniswap_v3, 费率 10000, 交易量 $511K)

### 4.3 订单 2 有界请求计划（4条路径）
1. **路径 1 (`0x30d7c62e-route-009`)**:
   - 第一腿: `0x02175608f1b5e6b5ed221ccfdc7be197d111d915` (uniswap_v3, 费率 3000)
   - 第二腿: `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` (uniswap_v3, 费率 100) + aeWETH 解包
2. **路径 2 (`0x30d7c62e-route-014`)**:
   - 第一腿: `0x02175608f1b5e6b5ed221ccfdc7be197d111d915` (uniswap_v3, 费率 3000)
   - 第二腿: `0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a` (uniswap_v3, 费率 500) + aeWETH 解包
3. **路径 3 (`0x30d7c62e-route-025`)**:
   - 第一腿: `0x02175608f1b5e6b5ed221ccfdc7be197d111d915` (uniswap_v3, 费率 3000)
   - 第二腿: `0xa9188730fe85be88ad499d7d52b099e800fb0334` (uniswap_v3, 费率 3000) + aeWETH 解包
4. **路径 4 (`0x30d7c62e-route-010`)**:
   - 第一腿: `0x02175608f1b5e6b5ed221ccfdc7be197d111d915` (uniswap_v3, 费率 3000)
   - 第二腿: `0x5f009e071f07e92b6c624e83f52f17bbda34680d` (uniswap_v3, 费率 10000) + aeWETH 解包

### 4.4 提取器规范与有界性指标
- **总路径数**: `8` 条（上限 8 条，差值 = `0`）。
- **总不重复池数**: `7` 个池（上限 16 个，差值 = `9`，充裕度良好）。
  涉及池列表：
  1. `0x974e4bb2c02a3764b09bf2450cc48a3aca8f5512`
  2. `0x02175608f1b5e6b5ed221ccfdc7be197d111d915`
  3. `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`
  4. `0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a`
  5. `0xa9188730fe85be88ad499d7d52b099e800fb0334`
  6. `0x5f009e071f07e92b6c624e83f52f17bbda34680d`
  7. `0x6ed11c7dfd8e2ca5620eed29a7b9b53ae90dd0d2`
- **池提取器定义 (6+2 标准 V3 方法)**:
  - `slot0()`: 选择器 `0x3850c777`
  - `liquidity()`: 选择器 `0x1a686502`
  - `fee()`: 选择器 `0xddca3f43`
  - `tickSpacing()`: 选择器 `0xd0c93a7c`
  - `token0()`: 选择器 `0x0dfe1681`
  - `token1()`: 选择器 `0xd21220a7`
  - `tickBitmap(int16)`: 选择器 `0x5339c296`
  - `ticks(int24)`: 选择器 `0xf30dba93`
- **EIP-1898 块号绑定**:
  - 订单 1 目标锁定在 `{"blockNumber": "0x4f5deeb"}` (83224859)
  - 订单 2 目标锁定在 `{"blockNumber": "0x4f62b26"}` (83244342)
- **第二腿输入量派生**:
  定义为 `DERIVED_FROM_LEG1_OUTPUT`，严格遵循第一腿实际完全输出的整数守恒，严禁直接复制 baseInput。

---

## 5. 纯两跳几何评估器与观测状态审计

### 5.1 纯整数 AMM 几何求值引擎
本求值器复用已审计的 9c 纯整数 AMM 数学模型（`tools/shadow/amm_math/swapmath.py` 中的 `compute_swap_step` 与 `tickmath.py`），实现逐腿无浮点精度损失的纯整数兑换计算：
- **代币连续性**: 严格校验 `Leg1.token_out == Leg2.token_in == MID`，违规即报 `TOKEN_CONTINUITY_VIOLATION_MID_MISMATCH`。
- **整数守恒与费率舍入**: 第一腿输入扣除费率后计算中间产出 `out1`，第二腿输入严格等于 `out1`（`in2 == out1`），第二腿扣除对应费率后计算最终产出 `out2`。
- **本地封装交付**: 若为原生 ETH 订单，`out2` 即为兑换出的 WETH 数量，通过 `aeWETH.withdrawTo` 实现 1:1 等额交付原生 ETH 至 Reactor。

### 5.2 观测 Head 下的真实状态审计与退化裁决
根据只读证据 `T009_uniswapxtickladder/primary_fresh_tick_snapshot.json`：
- Primary 在观测 Head 进行的刷新捕获由于 RPC 节点在目标合约处执行回滚（`execution reverted`），未成功捕获到完整的离散 tick 阶梯数据（`ticks len = 0`）。
- **判据退化判定**: 观测 Head 处的离散 tick 数量 `n_ticks = 0`，属于 **DEGENERATE** 退化状态。
- **求值器输出规范**:
  - 严格禁止制造合成的模拟响应（No synthetic raw response）；
  - 严格禁止伪造费率或默认为 0（No default missing fee 0）；
  - 严格禁止在缺失状态时给出伪造的 0 或负利润；
  - 求值器对所有 8 条真实路径输出完整路径定义，但将报价状态明确标记为 **`UNKNOWN`**，失败原因标明为 **`MISSING_TICK_STATE_AT_HEAD_BLOCK`**，净产出与差值标记为 **`UNKNOWN`**。

### 5.3 注入基准状态下的端到端几何验证
为了独立证明几何评估器本身的正确性，在测试套件中通过注入确定性高流动性状态（`liquidity = 10^24`, `sqrt_price_x96 = Q96`）进行全量整数数学闭环验证：
- 第一腿输入: `10880080651571539278`
- 经过第一腿 (费率 3000): 中间代币产出 `out1` 为纯整数且大于 0；
- 第二腿输入严格等于 `out1`（验证差值 = 0）；
- 经过第二腿 (费率 100): 产出纯整数 `out2`；
- 原生代币解包: `deliverable_output = out2`；
- 输出差值计算: `output_delta = deliverable_output - signed_min_output`；
- 证明纯几何计算全流程零浮点泄漏、费率舍入方向与整数守恒完全成立。

---

## 6. 现有执行器源码能力审计与原型抽象义务证明

### 6.1 ArbExecutorV1 源码审计与缺失证明
对当前主执行器源码 [ArbExecutorV1.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxtwohop/contracts/ArbExecutorV1.sol) 进行选择器与函数审计：
- **IReactorCallback 选择器**: `0x585da628` (`reactorCallback(...)`)
- **源码中是否存在选择器 0x585da628**: **`False`**
- **源码中是否存在 reactorCallback 函数**: **`False`**
- **结论**: `ArbExecutorV1` 完全不具备 UniswapX Reactor 回调入口，无法接收 Reactor 派发的回调流程。

### 6.2 研究原型 UniswapXCallbackResearchPrototype 审计
对研发分支中的 [UniswapXCallbackResearchPrototype.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxcallbackplan/contracts/UniswapXCallbackResearchPrototype.sol) 进行源码审计：
- 该合约为 `abstract contract`，编译后不生成部署字节码；
- 其核心路由执行函数定义为：
  ```solidity
  function _executeOnewayAmms(bytes calldata callbackData) internal virtual;
  ```
- **函数性质**: `_executeOnewayAmms` 为纯虚函数（`virtual` 且未提供具体实现，基类默认回滚）；
- **结论**: 单向 AMM 兑换实现是派生合约的抽象义务（Abstract Obligation），该原型并未实现具体的两跳路由兑换逻辑。因此**严禁声称现有执行器与该两跳方案兼容或可立即执行**。

---

## 7. 动态裁决装配与最终交付物清单

### 7.1 裁决变量与判定明细汇总
| 判据指标 | 评估值 | 判定状态 | 规则遵循与说明 |
| :--- | :--- | :--- | :--- |
| **订单前置条件满足** | `both_prerequisites_satisfied = True` | **满足** | 订单1余额差值=0，订单2余额差值=+6.72 ETH，均未占用 Nonce |
| **直接单跳 V3 可行性** | `direct_v3_count = 0` | **DEGENERATE** | 2笔订单直接V3池数量均为0，排除出直接单跳总判 |
| **两跳组合路径构建** | `total_bounded_routes = 8` | **有界合规** | 订单1构建4条，订单2构建4条，上限8条，差值=0 |
| **池 Getter 集合规模** | `total_unique_pools = 7` | **有界合规** | 涵盖7个独立池，上限16个，差值=9，充裕度良好 |
| **观测 Head 几何报价** | `status = UNKNOWN` | **无法折算** | 原因是：观测 Head 处离散 tick 状态缺失，严禁伪造响应 |
| **现有执行器兼容性** | `executor_compatible = False` | **不兼容** | ArbExecutorV1 缺失 0x585da628，原型 _executeOnewayAmms 为抽象虚函数 |

### 7.2 产物文件交付清单
所有产物已写入 `OUT_DIR`: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxtwohop`:
1. `t009_uniswapx_twohop_plans.json` (26,703 字节): 包含 8 条有界脱机请求计划与 7 个独立池的 6+2 提取器定义。
2. `t009_uniswapx_twohop_evaluation.json` (4,140 字节): 包含针对 8 条路径的几何求值状态（因 Head 状态缺失真实标记为 UNKNOWN 及 DEGENERATE 声明）。
3. `t009_uniswapx_twohop_summary.json` (38,212 字节): 汇总前置条件、全量枚举统计（40条与240条）、执行器审计与动态装配判定。

---
> **结论声明**：本报告完全遵从事实为本原则，对无直接V3单提供了严密的两跳组合有界规划与纯几何评估体系。对链上状态缺失如实报告 UNKNOWN，对执行器能力缺失如实给出不兼容结论，绝无粉饰或预设立场。
