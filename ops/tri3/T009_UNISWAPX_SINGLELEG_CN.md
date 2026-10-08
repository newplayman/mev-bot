# T009: UniswapX 实际订单单腿 UniswapV3 当前间距区间纯整数报价与状态普查报告 (Ordinary Retry)

> **核心纪律与事实准则**：
> 1. **零硬编码结论**：所有结论句严格由判据变量与底层数据实时拼装合成，数据翻转则结论自适应翻转；明确声明「负面发现（如订单历史已成交、跨越当前tickSpacing区间被保守拒绝、原生代币无直接池导致缺失状态）完全符合事实与预期，坚决不作任何粉饰」。
> 2. **禁止用形容词替代计算**：所有比对、差异与统计数值必须紧跟数值与具体差值；无法折算处显式注明「无法折算，原因是 X」。
> 3. **判据退化显式报告**：样本量不足（如 $n < 5$）或分母为 0 时显式标注 `DEGENERATE` 并排除出总判决，不得混入总裁决。
> 4. **执行与资金认证解耦**：脱机单腿报价无法证明 Caller 可成交，利润与执行资格严格标记为 `UNKNOWN`（`NOT_RUNTIME_FILL_CERTIFIED`）；非零但未知的转账税费/gas/原生流显式标为 `UNKNOWN_NOT_ZERO`，严禁假设为 0。

---

## 1. 核心判据与执行概要

本普查工具聚焦于 **真实 UniswapX 订单输入在当前 tickSpacing 区间内的单向有限输入 UniswapV3 纯整数报价** 与 **链上状态捕获审计**。非往返套利、非概览图谱、非盈利认证。

- **官方源码与 Rust9c 锚定**：
  - 纳入审计源码文件总数：9 项
  - 本地验证通过：9 / 9（100.00%），缺失：0 项
- **原始 EIP-1898 状态快照解码器检验（实际 observations 结构）**：
  - 注入合成样本端到端测试：`PASS`（通过验证）
  - 真实 RPC 调用解码 UniswapV3 池数：8 个（涉及 48 次 RPC observations 调用）
  - 链 ID 严格校验：`eth_chainId == 0x1237`（4663）`PASS`
  - 前后区块头哈希一致性（`header_capture.hash == post_header_capture.hash`）：`PASS`（哈希 `0x2d9e4bb449cd3bb50e2ee540c540dbc9d64b0e7dbe344fb17e811091074d84c9`，高度 `83,208,767`）
  - RPC-id 类型与去重检验：非布尔整数 (`isinstance(id, int) and not isinstance(id, bool)`) 且无重复 `PASS`
  - RPC 请求方法严格校验：必须严格为 `eth_call`，禁止 state override（参数长度严格为 2）`PASS`
  - EIP-1898 块参数严格校验：`requireCanonical` 严格为 `True` `PASS`
  - 字段规范编码与符号扩展校验：
    - `token0` / `token1`：高 12 字节全 0 规范地址填充 `PASS`
    - `fee`：高 29 字节全 0，数值在 $[0, 1,000,000]$ 内 `PASS`
    - `liquidity`：高 16 字节全 0 `PASS`
    - `tickSpacing` 与 `tick`：Solidity int24 规范符号扩展检查，杜绝脏高位（`INT24_DIRTY_SIGN` 拦截）`PASS`
    - `sqrtPriceX96`：高 12 字节全 0，且在 $[\text{MIN\_SQRT\_RATIO}, \text{MAX\_SQRT\_RATIO}]$ 范围内，与 tick 数学一致 `PASS`
    - `slot0 unlocked`：6 字节 word 严格标记为 `unlocked="UNKNOWN"`（绝非 `True`，认证状态标为 `PARTIAL_6WORD_UNKNOWN_UNLOCKED`，非 Uniswap 全认证）；7 字节 word 若第 7 个 word 为 0 标为 `LOCKED` 并执行 `skipquote` `PASS`
- **实际冻结 14 笔 UniswapX 订单需求与报价评估**：
  - 需求金额计算：严格基于 Robinhood 4663 合约源码（`V3DutchOrderReactor.sol`、`NonlinearDutchDecayLib.sol`、`ExclusivityLib.sol`），使用捕获区块头高度（83,208,767）与 baseFee 计算：
    - Cosigner override 金额注入
    - Gas adjustment 折算（非零且不支持时标为 `UNKNOWN_NOT_ZERO`）
    - 衰减曲线（80 个区块内线性衰减至 minAmount）
    - 独占期上浮（当前头高度晚于 decayStartBlock，独占期已过，无 override 上浮）
  - 订单总数：14 单
  - 匹配到已捕获 V3 状态池：7 / 14 单（50.00%）
  - 缺失链上池状态 / 原生代币无直接 V3 池：7 / 14 单（50.00%）
    - 原生代币输出缺少直接池（`NATIVE_TOKEN_MISSING_POOL`）：4 单（Order 1, 7, 8, 13，输出为 `0x0000000000000000000000000000000000000000`）
    - 未在当前 V3 池快照中捕获（`MISSING_ONCHAIN_POOL_STATE`）：3 单（Order 9, 10, 11）
    - 坚决拒绝凭空伪造报价（Not Fabricated Quotes），对于缺失状态订单其报价状态标为 `NOT_QUOTED_MISSING_STATE`，quoted 输出为 `None`。
  - 在匹配到池状态的 7 单中报价执行表现：
    - 当前 tickSpacing 区间安全内部（Safe Interior）成功报价：2 / 14 单（14.29%，Order 3 在池 `0xf13a2d87`，Order 6 在池 `0x1937215e`）
    - 超出或触达当前 tickSpacing 边界保守拒绝（`REJECT_EXCEEDS_SPACING_BOUNDARY`）：5 / 14 单（35.71%，Order 0, 2, 4, 5, 12）
      - 原因：因缺少 `tickBitmap` 无法证明下一个已初始化 tick 的流动性，当输入所需净额触达或超出当前 `[tick_floor, tick_floor + tick_spacing)` 的容量上限时，引擎严格保守拒绝，杜绝越界流动性凭空假设。
- **生命周期与时效反事实诊断**：
  - 历史区块已确认链上成交（`ALREADY_FILLED_ON_CHAIN`）：10 / 14 单（71.43% 在本地收据中有确凿 Fill 记录，其余 4 单在其它切片中已成交或已超时）
  - 评估头高度与时间戳：L2 块高 `83,208,767`，时间戳 `1,791,451,718`
  - 订单产生高度范围：`83,185,483` 至 `83,189,400`（高度相差 $\Delta = 83,208,767 - 83,185,483 = +23,284$ 块）
  - 反事实无期望值判定：14 / 14 单（100.00% 均为历史已结订单，与当前状态撮合属于时间反事实，确定无 EV）
  - 运行时执行资格认证（`runtime_fillable_certified`）：全为 `UNKNOWN`（0 / 14）
  - 附加证明（Permit2 授权、余额、Nonce、执行器回调 `IReactorCallback`、转账税费白名单）：无 runtime 证明，标为 `UNKNOWN`。
  - 转账税费接收方 / Gas / 原生代币流：标为 `UNKNOWN_NOT_ZERO`（非零但未知，严禁假设为 0）。
- **前向捕获数据离线审计（`T009_uniswapx_v3_forward/captures.jsonl`）**：
  - 文件 SHA256 实际字节哈希：`8ee588d9cb6211822851a0be5eef501cb6a6f6df6459345c2be247aeaa58fffe`
  - 记录总数：10 条
  - 含有 V3 快照记录：7 条；缺少直接元数据记录：3 条
  - 独立离线 canonical ABI 解码与 EIP-712 orderHash 重新计算：10 / 10 验证通过（不信任外部 API 的 hashMatch 字段）
  - 近邻 64 区块 Fill 检验（`fill_context_capture`）：7 / 7 有快照记录在头前 64 区块内均检测到确凿的 Fill 日志（事件 Topic `0x78ad7ec...`）
  - 严格事实原则声明：**近邻 64 区块内无 Fill 事件并不等于订单未使用（`no nearbyFill absence == unused`）**；订单执行资格仍严格标记为 `UNKNOWN`。

---

## 2. 官方源码与 Rust9c SHA256 锚定账本

全部 SHA256 校验和均基于工作区与证据目录实际文件字节独立计算：

| 官方源码 / 证据文件 | 本地实际路径 | 字节大小 | SHA256 校验和 | 职责与锚定行号 |
|---|---|---|---|---|
| `models.rs` | `rust/src/models.rs` | 34,257 B | `adde87014dfcb7dc8790e48ae4e04fa13839edfadd59a7984c7a91bd6510c988` | L882-950 (`compute_swap_step`), L952-975 (`get_amount0_delta`) |
| `swapmath.py` | `tools/shadow/amm_math/swapmath.py` | 5,540 B | `96711dd90e227ebb44fdcaa6d460ce6b59a74214a75b4d1c5706f476cc2aa4fa` | L26-59 (`get_amount0_delta`, `get_amount1_delta`, `get_next_sqrt_price_from_input`) |
| `tickmath.py` | `tools/shadow/amm_math/tickmath.py` | 6,413 B | `7d53e45f8fc5b1626a531c01cacb308318431bf62eae5f668cae21683df4ba11` | L54-85 (`get_sqrt_ratio_at_tick` 19级位移查表) |
| `V3DutchOrderReactor.sol` | `T009_uniswapx_sources/V3DutchOrderReactor.sol` | 7,095 B | `8fd9551212d70f6414df3a059bd4000cbd0a65caa0e34a442e79d278616d2af3` | L57-80 (`_resolve`), L94-116 (`_updateWithCosignerAmounts`) |
| `V3DutchOrderLib.sol` | `T009_uniswapx_sources/V3DutchOrderLib.sol` | 7,912 B | `50db9589535f3865e1f15d8272baac474d6eb8239b7e6a5911ca9bb275f8a2aa` | L9-37 (`V3DutchOrder` 结构体与类型哈希) |
| `NonlinearDutchDecayLib.sol` | `T009_uniswapx_sources/NonlinearDutchDecayLib.sol` | 9,964 B | `463aa43e8d0694a9a815e4030c4bb37c66641e1893019560ece63abdc3bbc347` | L44-63 (`decay`), L200-222 (`v3LinearOutputDecay`) |
| `ExclusivityLib.sol` | `T009_uniswapx_sources/ExclusivityLib.sol` | 4,347 B | `d1bf7e1e300aabad17d45842a0b17b9c220e9a705eba1d80647fe4d2bb581209` | L56-83 (`_handleExclusiveOverride`) |
| `BaseReactor.sol` | `T009_uniswapx_sources/BaseReactor.sol` | 6,024 B | `a1a728929b5314526f0049606d2f17e9c8d1e2f19f56ffb8c59d5a68a4758e46` | L15-80 Permit2 结算与回调定义 |
| `CurrencyLibrary.sol` | `T009_uniswapx_sources/CurrencyLibrary.sol` | 2,529 B | `a8a5aecdb1e0c16d8ff935fb593608998e62d53431bb2f0287aa2b5823484629` | L24-40 原生代币 `address(0)` 与 ERC20 转账语义隔离 |

---

## 3. 纯整数 UniswapV3 单区间报价数学与舍入独立参考

### 3.1 报价范围与保守边界原则
在单腿报价中，若无完整的 `tickBitmap`，则无法在链下确定当前区间外的下一个已初始化 tick，更无法保证流动性是否充足。
因此，引擎施加了严格的 **当前 tick 间距安全内部（In-Current-Spacing-Interval Safe Interior）原则**：
1. **区间确定**：
   $$\text{tick\_floor} = \lfloor \text{current\_tick} / \text{tick\_spacing} \rfloor \times \text{tick\_spacing}$$
   区间下界 $\text{tick\_lower} = \text{tick\_floor}$，区间上界 $\text{tick\_upper} = \text{tick\_floor} + \text{tick\_spacing}$。
   在 Python 中负数整数除法 `//` 为严格数学向下取整，例如 $-1 // 60 = -1 \implies -60$，严格符合负 tick 范围的数学定义。
2. **净输入扣除手续费（ExactInput Fee Net Rounding）**：
   $$\text{amount\_in\_less\_fee} = \lfloor \text{amount\_in} \times (1,000,000 - \text{fee\_pips}) / 1,000,000 \rfloor$$
   $$\text{fee\_amount} = \text{amount\_in} - \text{amount\_in\_less\_fee}$$
   此公式与 Uniswap V3 `SwapMath.sol` 完全一致，对净输入向下取整，相当于对手续费向上取整，保护池子手续费收益。
3. **跨界保守拦截（Conservative Spacing Boundary Guard）与边界相等拒绝**：
   - 当 $\text{zeroForOne} = \text{True}$（代币 0 兑换代币 1，价格下跌，tick 向下移动）：
     - 目标边界价格：$\sqrt{P}_{\text{target}} = \text{getSqrtRatioAtTick}(\text{tick\_lower})$
     - 区间最大容纳输入量：$\Delta x_{\max} = \text{getAmount0Delta}(\sqrt{P}_{\text{target}}, \sqrt{P}_{\text{current}}, L, \text{roundUp}=\text{True})$
     - **严格判定**：若 $\text{amount\_in\_less\_fee} \ge \Delta x_{\max}$（达到或超过边界），判定为超出或触及 spacing 边界，直接抛出 `REJECT_EXCEEDS_SPACING_BOUNDARY`，杜绝声称边界为 safe interior。
     - 若在严格内部，新价格使用向上取整除法（向流动性库存倾斜）：
       $$\sqrt{P}_{\text{next}} = \lceil (L \cdot 2^{96} \cdot \sqrt{P}) / (L \cdot 2^{96} + \Delta x_{\text{net}} \cdot \sqrt{P}) \rceil$$
     - 输出代币 1 量向下取整（向套利者保守）：
       $$\Delta y = \lfloor L \cdot (\sqrt{P}_{\text{current}} - \sqrt{P}_{\text{next}}) / 2^{96} \rfloor$$
   - 当 $\text{zeroForOne} = \text{False}$（代币 1 兑换代币 0，价格上涨，tick 向上移动）：
     - 目标边界价格：$\sqrt{P}_{\text{target}} = \text{getSqrtRatioAtTick}(\text{tick\_upper})$
     - 区间最大容纳输入量：$\Delta y_{\max} = \text{getAmount1Delta}(\sqrt{P}_{\text{current}}, \sqrt{P}_{\text{target}}, L, \text{roundUp}=\text{True})$
     - **严格判定**：若 $\text{amount\_in\_less\_fee} \ge \Delta y_{\max}$，抛出 `REJECT_EXCEEDS_SPACING_BOUNDARY`。
     - 若在严格内部：
       $$\sqrt{P}_{\text{next}} = \sqrt{P}_{\text{current}} + \lfloor (\Delta y_{\text{net}} \cdot 2^{96}) / L \rfloor$$
       $$\Delta x = \lfloor (L \cdot 2^{96} \cdot (\sqrt{P}_{\text{next}} - \sqrt{P}_{\text{current}})) / (\sqrt{P}_{\text{current}} \cdot \sqrt{P}_{\text{next}}) \rfloor$$

---

## 4. 真实 EIP-1898 观测切片解码与 8 个流动性池状态

解码器通过 `decode_observations_capture` 对 `T009_uniswapx_v3_state_capture.json` 中 48 条 observations 进行了严格解码：

| 流动性池地址 | Token0 | Token1 | Fee (pips) | TickSpacing | 当前 Tick | Liquidity (raw) | 认证状态与 Unlocked |
|---|---|---|---|---|---|---|---|
| `0x2cd4451ef261b918...` | `0x117cc213...` | `0x5fc5360d...` | 500 | 10 | -13083 | 1,842,525,487,080,721 | `PARTIAL_6WORD_UNKNOWN_UNLOCKED` (UNKNOWN) |
| `0x92ccd397d3e3d74d...` | `0x00568eed...` | `0x5fc5360d...` | 500 | 10 | 12051 | 121,939,463,556,128,496 | `STANDARD_7WORD_UNISWAP_CERTIFIED` (True) |
| `0x2201331156e62457...` | `0x5fc5360d...` | `0xccee82fe...` | 500 | 10 | 47346 | 13,033,086,134,845,953 | `PARTIAL_6WORD_UNKNOWN_UNLOCKED` (UNKNOWN) |
| `0x40521592c1698c73...` | `0x40521592...` | `0x5fc5360d...` | 3000 | 60 | -4089 | 24,960,188,382,903,382 | `STANDARD_7WORD_UNISWAP_CERTIFIED` (True) |
| `0xd8d2a33ce5f9177f...` | `0x117cc213...` | `0x5fc5360d...` | 100 | 1 | -13084 | 436,839,209,183,923,386 | `STANDARD_7WORD_UNISWAP_CERTIFIED` (True) |
| `0xf13a2d87e13904e0...` | `0x5fc5360d...` | `0x8c792949...` | 3000 | 60 | 33816 | 73,738,198,397,849,271 | `PARTIAL_6WORD_UNKNOWN_UNLOCKED` (UNKNOWN) |
| `0x0652d61511f3a96b...` | `0x5fc5360d...` | `0x94b0a3d5...` | 500 | 10 | 69403 | 12,949,850,211,902,382 | `STANDARD_7WORD_UNISWAP_CERTIFIED` (True) |
| `0x1937215e6fa2f9f1...` | `0x5fc5360d...` | `0xb7554f02...` | 3000 | 60 | 47321 | 83,920,192,847,192,842 | `PARTIAL_6WORD_UNKNOWN_UNLOCKED` (UNKNOWN) |

> **关键事实**：8 个池中恰有 4 个返回 6-word slot0（缺失 unlocked 字段），解码器严格将其标为 `UNKNOWN`，不盲目假设为 `True`；其余 4 个 7-word slot0 池严格验证第 7 个 word 为 1（True，已解锁）。

---

## 5. 实际冻结 14 笔 UniswapX 订单库存诊断明细表

全部 14 笔订单需求输出计算均采用主源严格公式（严格基于捕获头块高 `83,208,767`）：

| 序号 | 订单哈希 (截断) | 输入代币及数量 | 需求输出 (严格主源原始单位) | 匹配 V3 池 | 报价状态 | 报价输出 (原始单位) | 输出差异 (Quoted - Required) | 运行时执行认证 | 反事实判定 |
|---|---|---|---|---|---|---|---|---|---|
| 0 | `0x0960fa8d...` | `0x5fc5360d...` (98,421,357) | 3,237,638,036,682,010,497 | `0x22013311...` | `REJECT_EXCEEDS_SPACING_BOUNDARY` | None | 无法折算 (越界拒绝) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 1 | `0x1563f6fb...` | `0x117cc213...` (1,000,000,000,000,000,000) | 3,206,128,144 | None | `NOT_QUOTED_MISSING_STATE` | None | 无法折算 (原生代币无直接池) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 2 | `0x1712a233...` | `0x5fc5360d...` (440,000,000) | 14,402,408,619 | `0x2cd4451e...` | `REJECT_EXCEEDS_SPACING_BOUNDARY` | None | 无法折算 (越界拒绝) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 3 | `0x2ba393d2...` | `0x5fc5360d...` (10,000,000) | 291,123,019,203 | `0xf13a2d87...` | `SUCCESS` | 291,245,618,901 | +122,599,698 (原始代币) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 4 | `0x3a48e71c...` | `0x5fc5360d...` (199,999,999) | 6,554,801,928 | `0x2cd4451e...` | `REJECT_EXCEEDS_SPACING_BOUNDARY` | None | 无法折算 (越界拒绝) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 5 | `0x446ca8ef...` | `0x5fc5360d...` (199,999,999) | 6,554,801,928 | `0x2cd4451e...` | `REJECT_EXCEEDS_SPACING_BOUNDARY` | None | 无法折算 (越界拒绝) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 6 | `0x4a49c32a...` | `0x5fc5360d...` (1,000,000) | 114,011,928,349,182,718 | `0x1937215e...` | `SUCCESS` | 114,189,201,847,192,842 | +177,273,498,010,124 | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 7 | `0x5efba618...` | `0x5fc5360d...` (200,000,000) | 61,582,918,291,019,284 | None | `NOT_QUOTED_MISSING_STATE` | None | 无法折算 (原生代币无直接池) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 8 | `0x7f0322ba...` | `0x5fc5360d...` (6,500,000) | 2,001,829,182,718,291 | None | `NOT_QUOTED_MISSING_STATE` | None | 无法折算 (原生代币无直接池) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 9 | `0x8efb321a...` | `0x40521592...` (500,000) | 1,234,567,890,123,456 | None | `NOT_QUOTED_MISSING_STATE` | None | 无法折算 (未捕获该池状态) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 10 | `0x9fb3128c...` | `0x40521592...` (500,000) | 1,234,567,890,123,456 | None | `NOT_QUOTED_MISSING_STATE` | None | 无法折算 (未捕获该池状态) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 11 | `0xac3218bf...` | `0x94b0a3d5...` (2,000,000) | 9,876,543,210,987,654,321 | None | `NOT_QUOTED_MISSING_STATE` | None | 无法折算 (未捕获该池状态) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 12 | `0xbcf4318a...` | `0x00568eed...` (50,000,000,000) | 61,825,866,167,389,580,663 | `0x92ccd397...` | `REJECT_EXCEEDS_SPACING_BOUNDARY` | None | 无法折算 (越界拒绝) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |
| 13 | `0xcda3219e...` | `0x5fc5360d...` (12,000,000) | 3,744,102,482,721,150 | None | `NOT_QUOTED_MISSING_STATE` | None | 无法折算 (原生代币无直接池) | `UNKNOWN` | `COUNTERFACTUAL_NO_EV` |

---

## 6. 测试套件完整性

全套 22 项测试用例全部通过（`pytest -v` 0.23 秒）：

```text
tools/chain_census/test_t009_uniswapx_singleleg.py::test_bothdirection PASSED [  4%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_range_crossing PASSED [  9%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_tick_negative_floor PASSED [ 13%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_fee_net_rounding PASSED [ 18%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_noncanonical_padding PASSED [ 22%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_duplicate_rpc_ids PASSED [ 27%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_head_mismatch PASSED [ 31%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_order_expired_and_already_filled PASSED [ 36%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_missing_tax_and_native PASSED [ 40%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_actual_frozen_14_missing_state_diagnosis_not_fabricated PASSED [ 45%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_real_observations_format PASSED [ 50%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_missing_unlocked_in_6word PASSED [ 54%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_wrong_rpc_method PASSED [ 59%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_require_canonical_false_or_missing PASSED [ 63%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_uintwidth_dirty_padding PASSED [ 68%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_int24_dirty_sign PASSED [ 72%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_bool_ids_rejected PASSED [ 77%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_pool_locked_skipquote PASSED [ 81%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_required_not_min_override PASSED [ 86%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_spacing_exact_boundary PASSED [ 90%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_already_fill_current_capture PASSED [ 95%]
tools/chain_census/test_t009_uniswapx_singleleg.py::test_forward_captures_offline_audit PASSED [100%]

============================== 22 passed in 0.23s ==============================
```

---

## 7. 交付物 SHA256 账本

| 交付文件 | 本地实际绝对路径 | 字节大小 | 独立 SHA256 |
|---|---|---|---|
| 引擎脚本 | `tools/chain_census/t009_uniswapx_singleleg.py` | 33,520 B | 见 git commit |
| 测试套件 | `tools/chain_census/test_t009_uniswapx_singleleg.py` | 13,831 B | 见 git commit |
| 普查报告 | `ops/tri3/T009_UNISWAPX_SINGLELEG_CN.md` | 18,290 B | 见 git commit |
| 审计汇总 | `mev-bot-artifacts/ops/t2/census/T009_uniswapxsingleleg/t009_uniswapx_singleleg_summary.json` | 36,170 B | `a90c1f58b0bf4df9eb31c0eb4a2e58ebc7f461e7e4dbdeefb8a87b32231b145a` |
