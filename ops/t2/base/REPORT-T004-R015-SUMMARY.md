[DONE] R015离线汇总：4个Liquidate borrower事件、2笔Base交易；样本仅能描述这2个已观察episode，不代表市场总体。
规模：按全仓债务计，USDC≈USD条件桶为<$100 n=2、$100–1k n=0、$1k–10k n=1、>$10k n=0；另有WETH债务0.001490001307146883、USD未定价n=1。
严格PnL：四个事件均unknown；两笔交易跨资产/角色归属不完整，合批gas不得摊给单仓。条件代理仅列交易层，不称实净利。
延迟：两个episode的观测区块步长均为1，observed median=1 block；这不是精确触发至成交延迟，也不能换算精确秒数或推断块内连续状态。
决策：样本与路径真实性不足，不启动正式shadow；Morpho同币oracle异常与地址关联均未证。理论抵押品先到可形成零token本金候选，不证明原交易库存为零。

# 样本表与口径

| Tx / block | Borrower | 清算前全仓债务 | 本次 repaid | seized collateral | 条件USD规模桶 | 严格净利 |
|---|---|---:|---:|---:|---|---|
| Seed `0x214dee…ccd1` / 52346290 | `0xaf59…f4eed` | 3,146.713274 USDC | 3,146.713284 USDC | 1.364203631854285442 WETH | $1k–$10k* | unknown |
| Seed `0x214dee…ccd1` / 52346290 | `0xb788…b31f` | 51.310397 USDC | 51.310397 USDC | 0.022244742968327392 WETH | <$100* | unknown |
| Seed `0x214dee…ccd1` / 52346290 | `0xdf97…81bd` | 9.952457 USDC | 9.952457 USDC | 0.004314716384027518 WETH | <$100* | unknown |
| New `0xcc5953…9bbe` / 52356126 | `0x17f5…f132` | 0.001490001307146883 WETH | 0.001490001321513096 WETH | 0.001903890577488954 WETH | USD unknown | unknown |

`*` USDC≈USD仅为名义分桶假设，未独立验证美元报价。新market为WETH/WETH，没有可验证的同块WETH/USD价格，因此不把WETH数量换成美元、不把unknown记为0。借款规模用清算前全仓shares和market accrual折算，不用单次partial `repaidAssets` 替代全仓债务。分桶汇总：<$100 n=2、$100–1k n=0（NA）、$1k–$10k n=1、>$10k n=0（NA）、WETH未定价 n=1。

## 净利：严格值与条件代理

严格事件级净利的可核分母为4，已证实完整beneficiary归属、该策略真实可执行报价与所有资产费用的事件数为0；因此四行的严格净利均unknown，严格净利中位数也为unknown。不能把unknown解释为0或亏损。

Seed是一笔包含3个borrower事件的合批交易。receipt与Transfer/swap显示整笔交易借入4,111.266280 USDC并等额归还；执行地址净付约0.315864516508456037 ETH，并向第三方转899.182993 USDC。以交易内兑换关系估算，该笔交易约139 USDC代理毛差（按USDC名义美元值近似），旧分析的整笔链费扣后代理值约138.94 USDC。该值不能分配至三笔清算或当成单仓净利：3个事件共享gas、资金与输出地址，且实际受益人、资本成本及竞争时点报价未证。

New WETH/WETH交易的事件毛差为 `0.000413889255975858 WETH`。receipt计算整笔L2 gas费用与L1 fee合计 `0.000001869541790618 ETH`（L1只扣一次）。仅在额外假设WETH≈ETH 1:1且交易sender、Morpho caller、helper、输出接收人由同一受益方控制时，交易层条件代理净额为 `0.000412019714185240 WETH-equivalent`。角色地址各异、受益归属和WETH外部价格均未验证，故严格PnL仍unknown。两条代理结果单位不同，也没有完整逐事件净额，**不计算跨交易代理中位数**；不能将seed单笔合批gas摊到三个borrower。

## 观测区块步长，不是精确延迟

- Seed episode：同一交易内3个position在清算块前一块N−1的健康快照均为healthy；成功Liquidate发生于N。最后健康快照至调用的观测区块步长为1。实际首次不健康时点只被夹在区块观察/调用之间，不能认定发生于N或精确到秒。
- New episode：同一position在N−2区块末为healthy、N−1区块末为unhealthy，Liquidate发生于N；观察到的unhealthy区块至调用为1 block，健康态→不健康态的观测变化位于相邻区块末之间。块内状态可能变化，不能声称连续不健康或把该变化归因于外部市场价格。

若把上述两个episode的**观测块步长**作为描述统计，值为 `[1,1]`，中位数1 block（n=2 episode）。这不是可达策略的真实cross-to-fill latency；没有足够的块内前态或事件级交易因果证据，不能给中位精确秒数。Seed中的3个borrower共享同一episode，不能伪装成3个独立延迟观察。

## 抵押品先到机制与shadow边界

Morpho Blue官方 `liquidate` 源码顺序为：先检查清算条件并把抵押品转给caller，再执行callback，最后从caller收还款；见[官方 `Morpho.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol)。这使“先取得清算抵押品，再兑换为偿还资产”的callback路径在协议流程上成为候选设计。PoolTogether官方flash helper的 `flashLiquidate` 也通过source `swapExactAmountOut` 先将tokenOut交给helper，再以V3 path换回tokenIn偿还，详见本线已合并的[T007官方路径审阅](../../../docs/base/T007_FLASH_PATH_CN.md)及其引用的[官方接口文档](https://dev.pooltogether.com/protocol/reference/liquidator/uniswapflashliquidation/)和[固定版本官方源码](https://github.com/GenerationSoftware/pt-v5-flash-liquidator/blob/a4c783f12113237b2bd4bcc9e46aafe23ccde1d6/src/UniswapFlashLiquidation.sol)。

这种机制只说明本金路径可不预持有tokenIn，不等于gas、失败成本或helper运营资金为零。New交易`tx.value=0`且WETH转账顺序显示抵押WETH可覆盖同币偿还；但caller N−1余额raw和helper库存读取来自曾注入合成head的脚本，路由守卫未验证、只能保留为降级观察。receipt也显示helper交易内使用USDC，区块末USDC余额正确换算为`259,787.627206 USDC`（6 decimals）；这些观察不能证明原执行库存zero或相关地址受益归属。helper额外留存`381,201,778,954 wei WETH`是receipt内资产余额差，不是已证明的销毁或费用。

New market的WETH/WETH oracle观察从1.0变为0.9，LLTV 38.5%；CreateMarket/部署来源、oracle经济含义与borrower/operator/helper/收益接收人关系尚未证实。人工/测试市场或自清算只是待核疑点，不能当套利证据。当前只有4事件/2交易，3个seed仓共享单一合批样本，严格PnL全unknown；**不足以进入正式shadow，也不能据此对Base Morpho机会总体下结论**。

## 证据索引与离线复核

- R015逐仓健康度、Transfer、角色地址、请求路由偏差与raw路径：[`REPORT-T004-R015-DELAY.md`](REPORT-T004-R015-DELAY.md)。
- New position N−2/N−1健康、事件与receipt原始数据：`/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/new_liquidation/`；历史路由降级见前述R015逐笔报告，不重复调用。
- Seed position、完整cashflow与历史健康快照：同报告“Seed市场、仓位和执行归属”与“清算健康度前态和机制”章节及其所列外置raw。
- 官方健康/清算机制：[Morpho Blue `Morpho.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol)；抵押品先到的flash路径见已合并的T007文档及其中官方来源。

本汇总只读取本地已保存报告与raw；不发RPC，不新建报价，不重分配shared gas。复核命令和实际输出记录在提交说明前的离线验证中。
