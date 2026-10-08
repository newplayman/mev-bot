# TPDA WETH/WETH source 可用量：历史可达性核验

结论：pair source 可用量不能从 Swap amountOut/timestamp 单独恢复；直接 archive `maxAmountOut()` 单点读在 OP 证明一笔完整 lot 于成交前两块可用，在 Base 则证明 cap 比后续 fill lot 少 `114,526,805,809` wei。Base cap 仍比该时点官方 TPDA 输入价高 `5,090,455,231,136` wei，故仅“更小 lot”有条件毛可达证据。两点都不证明历史gas quote或USD净利润，也不能把条件 break-even 中位数外推为整段可执行。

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

如果 multiplier 为零且有完整 boost 配置/事件和准确余额锚点，source replay 可简化为 `min(W(t), V + r·(t-A))`（保持定点/整数精度）；之后仍需应用 pair 的 `floor((1e18-S)·sourceBalance/1e18)` smoothing。缺余额流或 configuration history 时仍不能由 Swap logs 单独恢复。对当前样本，以上缺项未被已有 raw 覆盖，因此历史可达性应标记 unknown，而不是将 2310 秒条件中位数宣称为实际可执行窗口。

## OP-R010 单点历史 cap 探测

在 50 笔均匀时间样本中，选了 2026-09-22 的交易 `0x1a2b47f4a4122930a8af0939a4fa1b59b15777f2721c818880777bb90d97e960`（fill block `157239019`）。样本显示 tx.from 的直接 WETH 净变化恰等于 pair `amountOut-amountIn`，无其他直接 ERC-20 变化、无 native value、transfer overflow=false；fill receipt 实际 fee 为 `47,608,095,505` raw ETH。仅对此单笔，在 fill 前两块 `157239017`（Alchemy OP 同 provider header timestamp `2026-09-22T11:33:31Z`）经 RpcPool archive `eth_call` 调官方 Solidity `maxAmountOut()` selector `0x7ed9038b`，实际返回 `4,268,565,101,411,964` raw WETH。目标 lot 是 `4,268,367,487,820,323`，cap 多 `197,613,591,641` raw WETH。

前一条成功 pair Swap 在 block `157228219`、`2026-09-22T05:33:35Z`，amountIn=`4,259,696,720,566,976`。按官方价格公式在 header 时间戳（elapsed `21,596s`）计算，TPDA 输入价=`4,260,485,699,400,198` raw WETH；同一 lot 的条件毛差=`7,881,788,420,125` raw WETH。若仅把四秒后的成交 receipt fee 原样作为早时点 fee proxy 且假设 ETH=WETH，则代理余量=`7,834,180,324,620` raw WETH。这个结果证明该特定 block 的真实 `maxAmountOut` 足以覆盖该 lot，且公式价低于其 output；它不是当时真实执行/报价或手续费报价。无 USD 估值、无同一时刻gas估计，不能称净利润已证。

公网探测先经 OP PublicNode archive cap call 得 HTTPError_403（request `35b4320a47d3410892cf5229ed8a733f`）；OP 官方 public endpoint 的 chainId call 得 URLError（request `fe8e5eb6a38b4c0dae51f95e40ca9235`），未对其发 cap call。之后只用一个 Alchemy OP archive `eth_call` 兜底成功（request `94a12af6c2894f99950d3eb160e9608a`），并对同一 provider、同一块读 header（request `7140d10225244b2f8cf561420511752f`）。包含 provider chainId 健康检查，本任务 public 请求共4次，Alchemy共4次（两个 chainId 校验、一个 `eth_call`、一个 header），没有 history logs sweep。每个 RPC 均由统一 RpcPool 发出；仅进程内给指定 endpoint 临时设定了精确 archive probe block 和 header 方法能力，未修改全局 endpoint manifest/capabilities。完整 raw/meta、尝试 IDs 和派生计算保存在外置 `T-003b/source-availability-r010/`，索引文件 `probe_summary.json`。

## Base-R010 单点历史 cap 探测

对 Base 同币 pair `0xf472bbd523fd0ee07f1350748be2a2cdec3e4f0f`，选已有样本中 fill tx `0x45b4c65066722b0ff550cc4764aa205f072ce2116479fa619f77c1e656171b6e`（block `52324970`），在其前两块 `52324968` 用 Base public pool 的 `base_public` endpoint 经 RpcPool 调官方 `maxAmountOut()` selector `0x7ed9038b`。历史 cap call 成功，返回 `2,474,260,715,421,052` raw WETH；同 provider block header 为 `2026-10-08T06:01:23Z`，fill 在 `06:01:27Z`。

fill lot `2,474,375,242,226,861` raw WETH，因此 cap 少 `114,526,805,809` raw WETH：原 fill 完整 lot 两块前不可证明可用。紧邻前一笔 swap 在 block `52314169`、时间 `2026-10-08T00:01:25Z`，amountIn=`2,468,941,633,313,973`。该 probe 时间 elapsed=`21,598s`，按官方 TPDA 公式输入价为 `2,469,170,260,189,916` raw WETH。较小 lot 若取 cap，其同币差额=`5,090,455,231,136` raw WETH。复用四秒后的实际 receipt known fee subtotal `1,248,214,905,151` raw ETH 作代理并假设 ETH=WETH，剩余条件代理差额=`3,842,240,325,985` raw WETH。该点只显示 cap 范围内的更小 lot 毛差为正；更小 swap 的 gas、历史执行报价、订单/操作者归属及 USD 净利没有实际证明。

Base 本次 public 请求共4个 begin：`base_public` 的两次 chainId guard、一次 archive `eth_call`（request `3d0467432e594b919ac6c30da9543e18`）、一次同 provider header（request `325a704965574cb08460dfe4bc4d5e63`）。首个 archive endpoint 成功即停止，Alchemy 0 请求，未碰其他 Base endpoints。进程内只对 `base_public` 设定该精确历史 probe block 与 header 方法能力，不修改共享 manifest/caps。fill 样本/receipt detail来自已有外置 raw；本次读取与派生值保存在 `T-003b/source-availability-base-r010/probe_summary.json` 和同目录 `raw_public.jsonl`/`meta_header.json`。
