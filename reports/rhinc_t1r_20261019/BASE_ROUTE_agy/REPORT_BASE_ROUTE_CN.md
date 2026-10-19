# Base 已部署 Morpho 清算合约退出路由能力核查报告

## 1. 核心结论

**明确结论：(A) 无需重新部署即可处理长尾抵押品！**

我方在 Base 主网已部署的 Morpho 清算合约（`0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`）**完全具备处理任意长尾抵押品（包括 cbXRP、cbDOGE、cbADA 等）经任意池卖出的能力**，不存在写死蓝筹代币或固定池的情况。

- **无需重新部署**：换币目标池、跳数、兑换方向与代币**完全由调用参数（calldata）动态传入**，无须更新合约代码。
- **无需链上 setter**：链上合约**没有任何池白名单或代币白名单**存储与限制，不需要也不存在任何 owner setter 函数来添加新池或新币。
- **业务瓶颈不在链上**：实测中 97.7% 清算发生在包装山寨币市场而未被捕获的根本原因，是**链下 S0 监控与抵押品白名单策略（如 `collateral_policy.py` 中的发行人豁免规则与 30 个蓝筹市场配置）进行了链下过滤**，而非链上合约能力受限。

---

## 2. 合约部署信息与链上只读核验

通过 Base 公共 RPC 多端点轮询（`https://base-rpc.publicnode.com`、`https://gateway.tenderly.co/public/base`、`https://mainnet.base.org`），对该合约进行了只读核查与字节码比对：

| 核查项 | 链上/文档记录实测值 | 验证状态 |
| :--- | :--- | :--- |
| **网络** | Base Mainnet (`chainId: 8453`) | 一致 |
| **合约地址** | `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF` | 一致 |
| **部署交易** | `0xbc26fa6d6d8337ca5ef5162220e5d02167ebcf681a25e4f2bca95d808bff7374` | 状态 1 (Success) |
| **部署区块** | `52512453` | 一致 |
| **部署 Gas 消耗** | `1,747,344` | 一致 |
| **Owner EOA** | `0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3` | 一致 (`eth_call owner()`) |
| **Morpho Blue 地址** | `0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb` | 一致 (`eth_call morpho()`) |
| **源码路径** | `tools/base_liq/contracts/MorphoLiquidator.sol` | 一致 |
| **源码 Commit** | 部署基线 `f161a40a300f477952d069dc3e682cb7b780ce42`（HEAD `731d6705a` 包含该祖先） | 一致 |
| **链上 Code 长度** | `7,828` 字节 | 一致 |
| **链上 Code Keccak256** | `0x2cccd106c808763a1e068791fe28c2f7de9a07cfd89c2197014d35b116b897dc` | 100% 匹配 |
| **链上 Code 原始 SHA256** | `3cf7baa1aa57d5cd6d2e028f56af8e506f2be5bcc11d05a194a1bf2a2e0d0ef7` | 已记录 |
| **屏蔽 Immutable 后 SHA256** | `f27ad9ff1a5a546b954258434dd23aca48752744ed22665f852b12cc89cc0532` | 100% 匹配编译产物 |

> 注：Solidity 中 `owner` 和 `morpho` 为 `immutable` 变量，编译产物中的槽位为占位符。依据 `deploy_s1.py` 和 `prelaunch_check.py` 规范，对 2 处 immutableReferences 共 13 个槽位（416 字节）进行零值屏蔽（masking）后，链上运行时代码 SHA256 与本地编译产物 `MorphoLiquidator.json` 完全一致。

---

## 3. 源码与字节码深入核查

### 3.1 换币目标池 / 路由器 / 代币的传入方式
**结论：完全由调用参数（calldata）动态传入，无任何写死。**

- **构造函数（行 117-121）**：
  ```solidity
  117: constructor(address owner_, address morpho_) {
  118:     require(owner_ != address(0) && morpho_ != address(0), "zero address");
  119:     owner = owner_;
  120:     morpho = morpho_;
  121: }
  ```
  构造函数仅固化了 `owner` 和 `morpho` 两个不可变地址，未设置任何池地址、代币地址或路由器。

- **入参动态定义（行 19-28，128-129）**：
  ```solidity
  19: struct RouteHop {
  20:     uint8 kind; // 0 = Uniswap V3 ABI, 1 = Aerodrome V2, 2 = reserved
  21:     address pool;
  22:     bool zeroForOne;
  23:     uint256 minOut;
  24: }
  25: struct Route { RouteHop[] hops; }
  ...
  128: function liquidate(MarketParams calldata mp, address borrower, uint256 seizedAssets,
  129:     Route calldata route, uint256 minProfit) external onlyOwner
  ```
  每次执行清算时，调用方可动态传入任意 Morpho 市场参数 `mp`（指定任意 `collateralToken` 和 `loanToken`），并在 `route` 中指定 1~3 跳的任意目标池 `hop.pool`、兑换方向 `hop.zeroForOne` 与滑点保护 `hop.minOut`。

- **回调传参（行 153-155，166-181）**：
  `liquidate` 将 `route` 打包至 `callbackData` 传给 Morpho Blue，Morpho 回调 `onMorphoLiquidate` 拆包后，根据 `route.hops` 逐跳执行兑换，代币流转自 `mp.collateralToken` 开始，逐跳兑换直至 `mp.loanToken`。

### 3.2 白名单与限制条件审计
**结论：链上无任何池白名单或代币白名单。**

全合约所有校验（`require` / `revert`）及其所在行号如下：

1. **权限与基本状态**：
   - 行 124：`if (msg.sender != owner) revert Unauthorized();`（仅 owner 可发起）
   - 行 130：`if (minProfit == 0) revert InvalidMinProfit();`
   - 行 131-133：`if (inLiquidation || borrower == address(0) || route.hops.length == 0 || route.hops.length > 3) revert InvalidRoute();`（限制路由为 1 至 3 跳）
   - 行 148：`if (debtAssets <= maxBorrow) revert NotLiquidatable();`（镜像 Morpho 清算健康度，防止非坏账浪费 gas）
2. **代币合约有效性**：
   - 行 134-135、217-218、254-255、280：`if (token.code.length == 0) revert TokenOperationFailed();`（要求参与代币必须是已部署的合约，非 EOA）
3. **池合法性与跳跃校验**：
   - 行 174-175：`if (hop.pool == address(0) || hop.pool.code.length == 0 || hop.minOut == 0 || (hop.kind != 0 && hop.kind != 1)) revert InvalidRoute();`
     - **只要 `hop.pool` 地址非零且包含合约代码（`code.length > 0`），即可被调用，完全不存在地址白名单映射比对！**
4. **路由连续性与终点代币**：
   - 行 182：`if (currentToken != mp.loanToken) revert InvalidRoute();`（最后一跳输出必须是市场的借贷代币 `loanToken`）
   - 行 219、256：`if (inputToken != currentToken) revert InvalidRoute();`（上一跳产出代币必须与当前跳输入代币一致）
5. **利润与残渣约束**：
   - 行 186：`if (collateralDust > MAX_COLLATERAL_DUST) revert ResidualCollateral();`（抵押品必须全部卖出，剩余残渣 `<= 1 wei`）
   - 行 189：`if (loanBalance < required) revert InsufficientProfit();`（净收益必须达到 `minProfit`）
6. **官方设计注释（行 79-80）**：
   ```solidity
   /// @notice Owner-operated Morpho Blue liquidator. It has no arbitrary-call or upgrade path.
   /// @dev Owner is immutable; the owner must supply only pools from its offchain route whitelist.
   ```
   **注释明确指出：“owner 必须只从其【链下路由白名单】中提供池”。即白名单策略属于链下过滤逻辑，链上合约保持通用与免许可。**

### 3.3 支持的换币场所与 DEX 类型
**结论：支持 Uniswap V3（及 Aerodrome Slipstream）与 Aerodrome V2，不支持任意 calldata 透传。**

- **`kind == 0`：Uniswap V3 ABI 兼容池**（行 210-232）：
  - 适用：Uniswap V3 原生池，以及同样遵循 UniV3 回调规范的 **Aerodrome Slipstream (CL)** 池。
  - 回调支持：行 196 的 `uniswapV3SwapCallback` 与行 200 的 `slipstreamSwapCallback` 均有实现并路由至 `_paySwapCallback`（行 234-245）。
- **`kind == 1`：Aerodrome V2 Classic 池**（行 247-265）：
  - 适用：Aerodrome V2 的 Volatile 池与 Stable 池（标准 `swap` 接口与 `getAmountOut` 预询价）。
- **calldata 透传**：
  - **不支持任意外部 calldata 透传**。合约未开放 `call(bytes)` 任意调用入口（以防私钥被钓鱼或授权被盗）。但这对于 Base 主网长尾代币（cbXRP、cbDOGE、cbADA 等）完全足够，因为它们在 Base 上的主要流动性均建在 Uniswap V3 或 Aerodrome 池中。

### 3.4 权限函数与 Setter 审计
**结论：合约无任何 Setter 函数。**

合约公开方法列表（共 7 个，见编译产物 methodIdentifiers）：
1. `liquidate(...)`（`0x2bef3c6d`）：清算主入口（`onlyOwner`）
2. `withdraw(...)`（`0xd9caed12`）：提取代币/利润（`onlyOwner`）
3. `uniswapV3SwapCallback(...)`（`0xfa461e33`）：UniV3 兑换回调（外部公开）
4. `slipstreamSwapCallback(...)`（`0x883724d8`）：Slipstream 兑换回调（外部公开）
5. `onMorphoLiquidate(...)`（`0xcf7ea196`）：Morpho 清算回调（外部公开，校验 `msg.sender == morpho`）
6. `owner()`（`0x8da5cb5b`）：查询 owner（只读 view）
7. `morpho()`（`0xd8fbc833`）：查询 morpho（只读 view）

因无白名单存储，故**无需任何 setter 新增池或代币**。

---

## 4. 判定结论及依据

| 选项 | 判定 | 依据 |
| :---: | :---: | :--- |
| **(A) 无需重新部署即可处理长尾抵押品** | **✓ 正确** | 1. `liquidate` 接收任意 `MarketParams mp` 与 `Route route`（行 128-129）；<br>2. 链上对 `hop.pool` 仅检查 `code.length > 0`（行 174），无硬编码与白名单；<br>3. 原生支持长尾主流的 UniV3 (`kind=0`) 与 Aerodrome (`kind=1`)（行 176-180）；<br>4. 链上运行时代码与编译产物比对 100% 一致。 |
| **(B) 需要 owner 调用 setter 新增** | **✗ 否** | 合约无任何 setter 函数，且链上无白名单变量需要修改。 |
| **(C) 必须重新部署** | **✗ 否** | 路由和池完全参数化，无需任何合约改动或重部署。 |

---

## 5. 若是 (B) 的调用说明
**本项不适用**。合约无需调用任何 setter。

若需触发长尾代币（如 `cbXRP`、`cbDOGE`、`cbADA`）清算，调用方只需在调用 `liquidate` 时传入对应参数：
- `mp.collateralToken`：长尾抵押品代币地址（如 cbXRP 对应 `0xcbB7...` 等）
- `mp.loanToken`：借贷代币地址（如 USDC `0x8335...`）
- `route.hops`：配置 1~3 跳的 Uniswap V3 或 Aerodrome 池地址及 `kind`
- `minProfit`：最小利润阈值（wei）

---

## 6. 后续建议与落地方向

针对 `reports/rhinc_t1r_20261019/BASE_RECALL_agy/` 实测发现 97.7% 清算发生在长尾市场的现象：
1. **合约层完全就绪**：部署于 `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF` 的合约具备完整的多跳与长尾变现能力，**时间线完全无需计入合约重新编写、测试、审计与部署的周期**。
2. **链下改造重点**：
   - 扩充 S0 监控白名单：解禁 `s0_approved_markets_30.json` 限制，将活跃的 Morpho Base 市场（包含 cbXRP、cbDOGE、cbADA 等）纳入扫描循环。
   - 扩展 `collateral_policy.py`：为 Coinbase 官方发行的长尾包装币添加豁免规则。
   - 扩充报价路由缓存：引入长尾代币在 Uniswap V3 和 Aerodrome 对应池的深度曲线与报价抓取。

---

## 7. 附录：RPC 审计与验证文件索引

- **只读核验脚本**：`reports/rhinc_t1r_20261019/BASE_ROUTE/check_base_contract.py`
- **核验数据输出**：`reports/rhinc_t1r_20261019/BASE_ROUTE/contract_verification.json`
- **RPC 只读调用日志**：`reports/rhinc_t1r_20261019/BASE_ROUTE/rpc_log.jsonl`
  - 端点：`https://base-rpc.publicnode.com`、`https://gateway.tenderly.co/public/base`、`https://mainnet.base.org`
  - 调用：`eth_chainId`、`eth_getCode`、`eth_call`（`owner()` 与 `morpho()`）、`eth_getTransactionReceipt`
  - 状态：所有调用均为 200 成功，无任何签名或写操作。
