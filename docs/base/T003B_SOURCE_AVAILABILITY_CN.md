# TPDA WETH/WETH source 可用量：历史可达性核验

结论：目标 pair `0xe288c8a0cebaca52e68b1414b03fe0625af0698c` 的 source 是 VaultBooster `0xB233C584CfB92b8C2065e111af2A162ca9042Fd9`。已存的 801 条 `SwappedExactAmountOut` 可重建 TPDA 价格状态，却不足以重建历史 `maxAmountOut(t)`：VaultBooster 的结果还受可累积 boost、WETH 实际余额、owner 提现，以及（配置时）Vault 的 TWAB 影响。故此前固定 `amountOut` 推导出的中位净 break-even 2183 秒，只是“该 lot 在更早时点仍可用且估值不变”条件下的价格阈值；不是历史可成交性证据。

## 官方实现与 source 映射

已存官方 Factory `PairCreated` 记录（外置 `T-003b/OP-r009/factory_address_logs_page1.json`，block 148870810）解码为：pair `0xe288…698c`、source `0xB233…42Fd9`、tokenIn/tokenOut 均为 OP WETH、`targetAuctionPeriod=21600`、初始价格 `4268000000000000`、smoothingFactor `500000000000000000`。这些字段给 TPDA 初态和参数，不包含 VaultBooster 的 WETH 余额或 boost 存储。

核对的官方源码：

- [VaultBooster.sol](https://github.com/GenerationSoftware/pt-v5-vault-boost/blob/main/src/VaultBooster.sol)：`liquidatableBalanceOf` 调 `_accrue`；`_computeAvailable` 取 boost 存储、按时间/TWAB 累积并以 token `balanceOf` 封顶；deposit/withdraw、`transferTokensOut` 会更新 boost 与余额。
- [VaultBoosterFactory.sol](https://github.com/GenerationSoftware/pt-v5-vault-boost/blob/main/src/VaultBoosterFactory.sol)：创建 VaultBooster 并发出 `CreatedVaultBooster`，供追溯实例身份。
- [TpdaLiquidationPair.sol](https://github.com/GenerationSoftware/pt-v5-tpda-liquidator/blob/main/src/TpdaLiquidationPair.sol)：`maxAmountOut()` 返回 `_availableBalance()`，对 `source.liquidatableBalanceOf(tokenOut)` 应用 immutable smoothingFactor；该 pair 没有本处所述的 emission 上限。
- `VaultBooster.sol` 对官方 `ILiquidationSource` 接口的实现（`liquidatableBalanceOf`、`transferTokensOut`、`verifyTokensIn`）也直接构成 source 与 pair 间的调用契约；其接口导入来自该仓库的 Solidity submodule。

源码对应关系仍有一个版本假设：地址来自已存 PairCreated，而 GitHub 链接指向官方仓库当前 `main`；本次没有取得该 OP 部署地址的 verified source/build metadata 来证明运行字节码与当前 main 完全一致。因此下面的精确状态公式是对该官方实现的推导，部署版本一致性需以同地址 verified source 或部署 artifact 再确认。

## 官方 VaultBooster 的可用量状态

源码中 `Boost` 至少包含 `multiplierOfTotalSupplyPerSecond`、`tokensPerSecond`、`available` 和 `lastAccruedAt`。令最近 source 状态为 `(A, V, m, r)`，在候选时间 `t`：

1. 若 `m=0`，`accruedAt=t`、`Δ=t-A`。若 `m>0`，先用 TWAB controller 将 `t` 量化为 `q=periodEndOnOrAfter(t-PERIOD_LENGTH)`；只有 `q>A` 才累积 multiplier 部分，`Δ=q-A`，否则 `Δ=0` 且 `accruedAt=A`。
2. `gross(t)=V + r·Δ + multiplierAccrual(m, Δ, totalSupplyTwabBetween(vault,A,q))`。PRB 定点乘法及 Solidity 整数舍入按部署实现逐步复现，不能用浮点近似代替边界判断。
3. `liquidatableBalanceOf(t)=min(W(t), gross(t))`，其中 `W(t)=WETH.balanceOf(VaultBooster)`。
4. pair 的可售量不是 emission cap 的 min。官方 `_availableBalance()` 直接返回 `floor((1e18-smoothingFactor)·liquidatableBalanceOf(t)/1e18)`。本 PairCreated 的 smoothingFactor 为 0.5e18，因此 source 计算可用余额后仅允许其中约一半（整数向下取整）作为该次 swap 的 output cap。成功 Swap 的 `amountOut` 证明该 lot 在成交时没有超过 cap，不能单独推出更早时刻的 cap。

源码中的状态转换也重要：`deposit` 先 `_accrue` 再 `transferFrom`，相当于先结算 boost、再增加 WETH 实际余额；`withdraw` 先 accrue，随后将可用 boost 截到提现后的余额再转出；成功 `transferTokensOut` 重新计算 accrued，要求 `amountOut<=accrued`，将存储 available 设为 `accrued-amountOut`、更新时间并把输出 token 转给接收者。`SetBoost`/`UpdatedBoostRates` 等事件改变参数，`BoostAccrued` 给出结算后的 available。历史上这些调用顺序与 ERC-20 Transfer 的先后顺序必须保留。

## 现有 raw 能证明什么

现有外置 `T-003b/OP-r009` 保存该 pair 801 条 Swap logs（从 block 149140506 至 157940999）和少量 receipt/metadata。对任意样本 swap，只要样本内前一条成功 Swap 状态齐全，TPDA 的 `lastAuctionAt/lastAuctionPrice` 可从相邻事件还原；但这 801 条 pair logs 不包含 VaultBooster 的 `SetBoost`/`UpdatedBoostRates`/`BoostAccrued`/`Deposited`/`Withdrawn`、WETH 对 Booster 的完整 `Transfer` 流，也不包含 vault/TWAB 历史。PairCreated 只给 source 地址，不提供上述初始及后续状态。单靠相邻 `amountOut` 和 timestamp，不能判定 earlier `maxAmountOut(t)` 是否大于固定目标 lot。

## 最小可证明路径

要把“固定 lot 的数学保本时刻”升级为“当时可执行”，最小直接证据是在目标历史 block（timestamp 与 break-even 时点对应）对该 pair 的 `maxAmountOut()` 做 archive `eth_call`，确认返回值 `>=B`；该方法实际执行 source `liquidatableBalanceOf` 的模拟调用并应用 immutable smoothingFactor。若要覆盖一段历史时窗而不逐 block 查询，则至少需要：

- 该 VaultBooster 的创建/初始化起点与匹配部署版本；从 `SetBoost` 开始，按时间顺序收齐 `UpdatedBoostRates`、`UpdatedBoostLiquidationPair`、`BoostAccrued`、`Deposited`、`Withdrawn` 及成功 pair `transferTokensOut` 造成的状态变更。
- WETH 合约对 VaultBooster 地址的完整 `Transfer` logs（含 Booster 收入和支出），从已知余额锚点累计得到 `W(t)`。若无法证明历史起点余额为零，必须有 archive `balanceOf` 锚点，不能仅从首条观测 transfer 假定初值。
- 对 multiplier rate 非零的时段，得到与合约相同的 `periodEndOnOrAfter`、`PERIOD_LENGTH` 及 `getTotalSupplyTwabBetween(vault,A,q)` 输入。可用完整 Vault/TWAB 可重放事件链重建并复现合约舍入；若用 archive call，可在候选历史 block 调 pair `maxAmountOut()` 直接得到包含 TWAB 和 smoothing 的执行时上限，或调 VaultBooster `getBoost`、WETH `balanceOf` 和 TWAB controller 区间查询自行复算。缺任一关键状态，保留 `maxAmountOut(t)=unknown`。
- 检查固定 B 是否满足 `B<=maxAmountOut(t)`；随后另用 TPDA 价格公式检查 gross/net break-even。手续费、链上 gas/L1 fee、回调资金流仍需独立计入，cap 可达并不等于净利润。

如果 multiplier 为零且有完整 boost 配置/事件和准确余额锚点，source replay 可简化为 `min(W(t), V + r·(t-A))`（保持定点/整数精度）；之后仍需应用 pair 的 `floor((1e18-S)·sourceBalance/1e18)` smoothing。缺余额流或 configuration history 时仍不能由 Swap logs 单独恢复。对当前样本，以上缺项未被已有 raw 覆盖，因此历史可达性应标记 unknown，而不是将 2183 秒中位数宣称为实际可执行窗口。
