# T009 UniswapX Fill Venues 真实链上兑换腿与拓扑审计报告

## 1. 任务背景与核心审计原则

本审计任务针对链上捕获的 10 笔真实 UniswapX Fill 成交收据（来源于 `T009_uniswapx_receipt_inputs.json` 与 `T009_uniswapx_transaction_inputs.json`），独立解码其在交易执行过程中实际使用的 AMM 兑换腿（Swap legs）。

### 核心审计原则与约束遵从
1. **真实事实为本，结论为负预期接受**：
   - 拒绝粉饰数据。在 10 笔真实收据中，仅 4 笔（40.00%）观测到链上 AMM 兑换，多达 6 笔（60.00%）未发现任何已知 Uniswap V2/V3/V4 Swap 事件。结论为负属于完全符合链上 Fill 多元撮合特征的预期结果。
   - 严禁断言“无观测 Swap 等同于纯被动库存/无对冲”，对冲机制在缺乏私有交易跟踪时严格定性为 `UNKNOWN_OR_OFFCHAIN_INVENTORY`。
2. **严禁形容词替代计算**：
   - 所有比较与定性结论全部绑定确切计数值与差值百分比（如匹配率 78.57%，差值 21.43% 为外部未知池）。
3. **判据退化显式报告**：
   - 单跳直接兑换（direct）样本数 $n=0 < 5$，双跳兑换（2-hop）样本数 $n=0 < 5$，均判定为 `DEGENERATE`，显式排除出总裁决，不得混入总评。
4. **代币身份物理隔离**：
   - 原生代币 Native ETH（`0x0000000000000000000000000000000000000000`）与 ERC20 WETH（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）严格物理隔离，禁止自动归一化处理。
5. **复杂交易保持交易级归因（Transaction Level）**：
   - 涉及多 Swap 分流（如 Tx 1 包含 16 次 Swap）或多 Fill 订单时，保持交易级聚合，严禁主观将全局 cash 或 legs 强行分配给单一订单。

---

## 2. 官方源码 ABI 与哈希冻结证据

解码器严格依据 `T009_uniswapx_swap_sources` 提供的官方合约源码提取 Swap 事件签名：
- **UniswapV2** (`IUniswapV2Pair.sol`): `Swap(address,uint256,uint256,uint256,uint256,address)`
  - topic0: `0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822`
- **UniswapV3** (`IUniswapV3PoolEvents.sol`): `Swap(address,address,int256,int256,uint160,uint128,int24)`
  - topic0: `0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67`
- **UniswapV4** (`IPoolManager.sol`): `Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)`
  - topic0: `0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f`

### 源码 SHA256 冻结比对
| 文件名 | 期望 SHA256 (`source_manifest.json`) | 实际计算 SHA256 | 验证状态 |
|---|---|---|---|
| `IUniswapV3PoolEvents.sol` | `2c2b798ca4288dfdf746bca8516b4e725b79ca6636af3d38a5a64801e50020a7` | `2c2b798ca4288dfdf746bca8516b4e725b79ca6636af3d38a5a64801e50020a7` | **PASS (一致)** |
| `IUniswapV2Pair.sol` | `29c75e69ce173ff8b498584700fef76bc81498c1d98120e2877a1439f0c31b5a` | `29c75e69ce173ff8b498584700fef76bc81498c1d98120e2877a1439f0c31b5a` | **PASS (一致)** |
| `IPoolManager.sol` | `a98405333567e4ab344489728014795721cf0071c151536377d2fcc986e0600c` | `a98405333567e4ab344489728014795721cf0071c151536377d2fcc986e0600c` | **PASS (一致)** |

---

## 3. 真实 10 笔收据逐笔全景与拓扑分析

| 索引 | 交易哈希 (Tx Hash) | 订单输入代币 | 订单输出代币 | AMM Swap 腿数 | 拓扑分类 | 归因级别 | 对冲/执行定性 |
|---|---|---|---|---|---|---|---|
| Tx 0 | `0x11d2aa2b...8a27` | ORBIO (`0xaa07...`) | Native ETH (`0x000...0`) | 3 | `multileg` | TRANSACTION_LEVEL | OBSERVED_AMM_SWAP |
| Tx 1 | `0x33f369ed...436a` | ORBIO (`0xaa07...`) | USDG (`0x5fc5...`) | 16 | `multileg` | TRANSACTION_LEVEL | OBSERVED_AMM_SWAP |
| Tx 2 | `0x9c9b73a4...c392` | `0x6330...` | USDG (`0x5fc5...`) | 0 | `no_known_swap` | ORDER_LEVEL | UNKNOWN_OR_OFFCHAIN_INVENTORY |
| Tx 3 | `0xf13ae690...8901` | `0x39db...` | USDG (`0x5fc5...`) | 0 | `no_known_swap` | ORDER_LEVEL | UNKNOWN_OR_OFFCHAIN_INVENTORY |
| Tx 4 | `0x9977601b...2ba6` | `0x39db...` | USDG (`0x5fc5...`) | 0 | `no_known_swap` | ORDER_LEVEL | UNKNOWN_OR_OFFCHAIN_INVENTORY |
| Tx 5 | `0xfe5a84f3...71d8` | USDG (`0x5fc5...`) | `0x39db...` | 0 | `no_known_swap` | ORDER_LEVEL | UNKNOWN_OR_OFFCHAIN_INVENTORY |
| Tx 6 | `0x2cd68790...7d37` | ORBIO (`0xaa07...`) | Native ETH (`0x000...0`) | 5 | `multileg` | TRANSACTION_LEVEL | OBSERVED_AMM_SWAP |
| Tx 7 | `0xeb94cb3e...704b` | `0x39db...` | Native ETH (`0x000...0`) | 0 | `no_known_swap` | ORDER_LEVEL | UNKNOWN_OR_OFFCHAIN_INVENTORY |
| Tx 8 | `0xffafdc6c...6d09` | `0xe932...` | SPY (`0x117c...`) | 0 | `no_known_swap` | ORDER_LEVEL | UNKNOWN_OR_OFFCHAIN_INVENTORY |
| Tx 9 | `0x43c7291f...ec2d` | SPY (`0x117c...`) | NVDA (`0xd060...`) | 4 | `multileg` | TRANSACTION_LEVEL | OBSERVED_AMM_SWAP |

### 核心量化指标
- **样本收据总量 $N_{\text{total}}$**：10
- **观测到链上 AMM Swap 交易数**：4 笔（占比 40.00%）
- **无观测已知 AMM Swap 交易数**：6 笔（占比 60.00%）
- **实际执行 AMM Swap 总腿数**：28 腿
- **命中我方支持池清单腿数**：22 腿（匹配率 78.57%）
- **外部未收录池 / 自定义 Hook 腿数**：6 腿（占比 21.43%）
- **拓扑分布**：
  - Direct 单跳：0 笔（$n=0$）
  - 2-Hop 双跳：0 笔（$n=0$）
  - Multileg 多跳/分流：4 笔（占比 40.00%）
  - No Known Swap：6 笔（占比 60.00%）

---

## 4. 关键案例流向与图结构剖析

### 案例 1: Tx 9 (SPY -> NVDA 股票代币跨资产多跳)
- **订单输入**: SPY (`0x117cc2133c37b721f49de2a7a74833232b3b4c0c`)
- **订单输出**: NVDA (`0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec`)
- **包含 AMM 腿**:
  1. `V3` (`other_v3_factory_0x16494a80`, fee=40): `SPY -> USDG`
  2. `V4` (manager=`0x8366...`, pid=`0x1d6b86ca...`): 未在 watchlist 中，外部池
  3. `V3` (`uniswap_v3`, fee=500): `WETH -> NVDA`
  4. `V3` (`uniswap_v3`, fee=100): `USDG -> WETH`
- **拓扑分析**:
  Filler 接收 swapper 的 SPY，通过池 1 兑换出 USDG，再经池 4 兑换为 WETH，最后经池 3 兑换出 NVDA 交付给 swapper。各池代币流向高度吻合，构成清晰的跨资产多跳路由。

### 案例 2: Tx 0 与 Tx 6 (ORBIO -> Native ETH)
- **订单输入**: ORBIO
- **订单输出**: `0x0000000000000000000000000000000000000000` (Native ETH)
- **链上观察**:
  池子中仅有 `ORBIO -> WETH` 或 `USDG -> WETH` 的 ERC20 交互，链上收据中包含了 WETH 合约的解包转账。系统严格保留原生代币输出属性，未自动将订单输出覆写为 WETH，捍卫了数据保真度。

---

## 5. 最低报价输入池类型建议包 (Minimum Quote Input Proposals)

基于真实被调用且命中支持池的 Swap 腿，提取建议纳入高频单腿/多腿报价观察池清单：

1. **Uniswap V3 `WETH / USDG` (fee=100)**:
   - 地址: `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`
   - 特征: 极低费率基准结算中枢，多次作为跨币种桥接腿被调用。
2. **Uniswap V3 `WETH / ORBIO` (fee=3000)**:
   - 地址: `0x34f73f488309208b8cb6012eb47ffeb086ca1c2d`
   - 特征: 新长尾资产与主流币的流动性核心池。
3. **Uniswap V4 `USDG / ORBIO` (fee=8000, hooks=0x0)**:
   - PoolId: `0xea9f200e13055b82f175f44f592c4c13dd8c9d9320a66487d3c5cd90d68550ef`
   - Manager: `0x8366a39cc670b4001a1121b8f6a443a643e40951`
   - 特征: 无 Hook 纯手续费 V4 池，在 Tx 0, Tx 1, Tx 6 中多次高频承载流动性。
4. **Uniswap V3 `WETH / NVDA` (fee=500)**:
   - 地址: `0x62ab521f71431f78ac374cdbadc6cda3c8916b6c`
   - 特征: 股票代币与 WETH 的核心定价池。
5. **Ramses V3 / Other V3 `USDG / ORBIO` (fee=6000 / 10000)**:
   - 地址: `0x40521592c1698c730b85f2e0f3c1a59b33ae2f98`, `0xcf357ba92ad61d4f3a9e865d859c8492344b6266`
   - 特征: 多 DEX 分流聚集区，在 Tx 1 的拆单对冲中被并发击中。

*注：以上仅为静态入池特征与拓扑建议，严禁将历史 Fill 误判为未来正期望值（EV）。*

---

## 6. 测试套件与边界防御验证矩阵

测试文件 `tests/test_t009_uniswapx_fill_venues.py` 经 pytest 实跑检验，共 10 个测试用例，100% 通过（耗时 0.17 秒）：

| 测试项 | 验证目的 | 执行结果 |
|---|---|---|
| `test_addresspadding` | 32 字节 topic 提取与规范 20 字节地址防补齐攻击 | **PASSED** |
| `test_dirtyint` | 256 位补码与有符号负数符号扩展脏位注入拦截 | **PASSED** |
| `test_wrongparent` | 父级 tx_hash 与收据及日志哈希不匹配严格拒绝 | **PASSED** |
| `test_duplicatepoison` | 重复 logIndex 与重复 tx 注入污染防御 | **PASSED** |
| `test_missingmetadata_and_unknownclone` | 未收录池与外部自定义 Hook 严格保留 UNKNOWN | **PASSED** |
| `test_noSwapnotzeroCash` | 6 笔无观测 Swap 交易非零转账定性为未知对冲/链下库存 | **PASSED** |
| `test_2FillmultipleSwapnoattribution` | 多 Swap / 多 Fill 交易保持 TRANSACTION_LEVEL 拒绝单单归因 | **PASSED** |
| `test_nativeERC20separate` | 原生 ETH 与 ERC20 WETH 严格隔离，禁止自动归一化 | **PASSED** |
| `test_real10_output_typed_numbers` | 真实 10 笔收据数据字段、拓扑分布与退化指标一致性 | **PASSED** |
| `test_source_sha_manifest_freezing` | 官方 3 个 Solidity 源码文件与清单 SHA256 绝对一致 | **PASSED** |

---

## 7. 动态审计裁决与交接结论

> **【UniswapX Fill AMM Venues 动态审计裁决】**  
> 在 10 笔真实成交收据中，仅有 4 笔 (占 40.00%) 观测到链上 AMM Swap（共计 28 腿），其余 6 笔 (占 60.00%) 未发现已知 Uniswap V2/V3/V4 Swap 事件。对于无观测 Swap 交易，绝不能断言为零对冲或纯被动库存，其真实结算路径标记为 `UNKNOWN_OR_OFFCHAIN_INVENTORY`；在 28 条 Swap 腿中，有 22 腿 (占 78.57%) 命中我方支持池清单，6 腿属于外部未注册池或自定义 Hooks。所有涉及多 Swap 或多 Fill 的复杂交易均严格保持在 `TRANSACTION_LEVEL`，拒绝武断归因。退化指标: direct 与 2hop 样本数 $n < 5$ 触发 `DEGENERATE` 并独立排除出总判。
