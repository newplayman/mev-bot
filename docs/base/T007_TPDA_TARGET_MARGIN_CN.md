# T-007：OP TPDA 目标净收益的静态反事实（首版）

**结论：** 3 个 WETH/WETH pair 的现有冻结窗口捕获共 129 条（e288 120、294a 9、64a 0）；三档零费毛差计数均为0。e288仍缺冻结头前6630区块，另外两页已越过窗口起点但独立完整性未核。

**机会证据：** 4 条严格归属事件均未达到三档目标的固定 lot 净收益阈值；已捕获记录中三档静态条件计数均为0。事件数/30日是固定分母下的部分窗口观测，不是完整频次或收益率。

**下一步：** 继续有限只读影子验证；当前证据不足以放行策略实现。截至2026-10-08T21:38:11Z，T-003b首屏已完成53/74，21个待首屏；R-010详情快照为364/801（21:34:15Z）。待分页/详情采集完成后再更新；factory清单其余71个输出为非WETH资产，需有可核历史价值才能纳入WETH口径。

**限制：** 历史 `maxAmountOut`、目标 lot 在阈值前的库存、阈值前至少两块的实测区块映射均不足；严格样本数为 0。这个 0 只表示已证样本计入额为 0，不是策略收益保证或风险下限。

## 方法与口径

窗口使用最终冻结值 `2026-09-08T21:13:55Z` 至 `2026-10-08T21:13:55Z`，对应冻结终点 OP block 157947629；全日分母固定为30天。801条本地日志区间为 blocks 149140506–157940999，终点之前缺少最近6630个区块的日志覆盖（约3小时40分，但不据此换算区块条件）。因此窗口内e288的120条仍是**部分窗口已观察数**；加上另外两个同币pair目前页面跨过窗口起点的9条及0条，现有捕获合计129条，不能视为独立验证过的完整总数。零费毛差三档计数均为0。T-003b首屏覆盖状态截至2026-10-08T21:38:11Z为53/74，21个待首屏；R-010详情快照截至21:34:15Z为364/801，T-007分析使用当时全部已捕获详情。120条窗口内事件中8条已有详情，其中4条满足严格 `tx.from` 直接WETH净流等于pair毛差、无其他ERC-20变化、无原生币 `tx.value`、转账记录完整、非pending、status成功且API fee与执行gas加L1 fee相符。

阈值 `X` 的固定 lot 数学条件为 TPDA 输入价格 `P(t) <= amountOut - fee - X`。若 `B=amountOut-fee-X >= 100`，采用官方整数秒衰减公式的首个满足时点 `A + floor(T*L/(B+1)) + 1`；其中 `A/L/T` 来自前一笔成功事件状态。费用 ETH 按 1:1 WETH 折算。未取得详情的行不进入净阈值条件计数；本首版没有把 50 条分层样本加权外推。

“静态条件计数”要求已有严格 sender 归属、实际费用和不低于 `X` 的固定 lot 阈值在历史赢家时间前成立。它仍假设 lot 可用、价值不变，且每个事件独立重新使用同一历史状态；首个反事实成交会改变拍卖价格与 source 库存，后续真实轨迹不再成立。因此此计数只是上界场景，不是可持续策略频次。首版每档为 0 条，折合 0/30 日；这是观测事件条件计数，不是未来机会率或策略日净利润下限。

“已证严格样本”还要求至少两个**实际区块**早于历史赢家时，已证明同一目标 lot 的 `maxAmountOut`/source inventory 足够。当前没有把阈值秒数除以区块时间来推算区块数，也没有普遍历史 cap 状态。OP 一处 source 状态点在 block 157239017，目标成交 block 157239019；该笔毛差扣除实际 fee 后约 `0.000007834180324620 WETH`，低于最小目标 `0.0001 WETH`，故三档都不计入。该单点不外推至其他成交。

## 首版结果

| 目标净额 X | 已捕获成交毛差 ≥ X（零费乐观观察） | 详情覆盖 | 严格 sender+fee 行 | 静态条件事件 | 条件事件 × X / 30（WETH/日情景） | 已证严格计入额 / 30 日 |
|---:|---:|---:|---:|---:|---:|---:|
| 0.0001 WETH | 0/129 | 8/129 | 4 | 0 | 0 | 0 |
| 0.0003 WETH | 0/129 | 8/129 | 4 | 0 | 0 | 0 |
| 0.001 WETH | 0/129 | 8/129 | 4 | 0 | 0 | 0 |

零费毛差计数0表示现有捕获的129条记录都未见达到目标的实际事件毛差；对未有交易详情的记录，这个判断可由公开事件的 `amountOut-amountIn` 得出，但e288缺失尾段仍可能含未观察事件。294a与64a页面已跨过起点，但独立完整性未核。固定 lot 曲线静态零费条件计数同为0。R-010最初50条均匀样本跨越2026年3月至10月，不代表最近30日；其中net proxy中位数不能解释为最近30日收益规模。当前可见窗口事件毛差低于最小目标，故不能由较早样本较宽的毛差推断近期盈利规模。`X×条件计数/30` 是零值的独立事件情景，不是持续路径日利。严格条件数0是当前已证明计入额；策略真实日净收益下限仍为“不可识别”，机会遗漏、真实路由滑点和失败gas均未闭合，策略也可能亏损。没有同块USD价格，不换算美元。

## 可执行路径与成本限制

PoolTogether 官方 [UniswapFlashLiquidation 文档](https://dev.pooltogether.com/protocol/reference/liquidator/uniswapflashliquidation/) 和 [官方实现源码](https://github.com/GenerationSoftware/pt-v5-flash-liquidator/blob/a4c783f/src/UniswapFlashLiquidation.sol)表明：helper 先接收 pair 的 `amountOut`，经 Uniswap V3 `exactInput` 取得至少 `amountIn` 后偿还 pair，余额达到 `profitMin` 才转给 receiver；不足时整笔回滚，但调用者仍支付原生币 gas。WETH/WETH 不能用单跳 V3 pool 自我兑换，至少需 WETH→中间资产→WETH 路径，每跳手续费与深度/冲击未知。官方 [OP 部署表](https://dev.pooltogether.com/protocol/deployments/optimism/)没有确认该 helper 在 OP 的部署地址，也没有这批样本的同 helper 成功 receipt。故本报告没有把回调融资等同零成本，也不把事件差额视为真实可执行净收益。

## 异币候选的两笔已知费后 sender 观察

在T-003b首批地址页中，WETH→非WETH pair `0x4ea260744d793c8963a3c63819359f00ee046771` 显示29条窗口内swap，`0x30f15f01855aec17c3d2ece226cc15ddda45c80c`显示8条。各选一笔不同hash，按RpcPool取 transaction detail；高活跃候选inline转账溢出后，只补了一次 token-transfers 资源页（11条、没有next cursor）。

| 样本事件/输入输出资产 | 交易详情 | tx.from直接WETH净流 | API reported fee（gas×price+L1匹配） | direct WETH−fee proxy | 完整性 |
|---|---|---:|---:|---:|---|
| pair `0x4ea260…0046771`，tokenOut `0x449b…f5eb33d7`（API识别为przOP），输入WETH | `0x6211…ccbdd7238`，block 157918358 | 493,950,733,973 wei | 143,264,746,012 wei | 350,685,987,961 wei（0.000000350686 WETH） | tx status ok；11条独立 transfer 页，cursor耗尽；无其他tx.from直接ERC-20净变化 |
| pair `0x30f15f…da45c80c`，tokenOut `0xa885…872296ae`（API识别为WELL），输入WETH | `0x322a…338cf5b54`，block 157301907 | 6,607,684,566 wei | 2,025,183,077 wei | 4,582,501,489 wei（0.000000004583 WETH） | tx status ok；7条inline、overflow=false；无其他tx.from直接ERC-20净变化 |

两笔tx均 `is_pending_update=false`、`tx.value=0`、实际fee算式匹配。直接WETH−API fee proxy分别低于最小目标0.0001 WETH；它们说明这两笔历史观察不是目标规模候选，不代表全pair分布，也不构成策略净利：内部原生币流、operator与receiver的最终受益控制、helper成本、失败路径均未验证。跨币pair output raw未换算WETH/USD，不从token symbol或当前价格推历史价值。

四次PRO GET均走RpcPool统一ledger并成功，其中2个唯一 transaction detail、1个必要 token-transfers补页和第二个hash的一次意外重复 detail。重复项 request/attempt=`0021646e3fe14123bbbdac0458eccac3` / `8477c85c2249477fb69ce363897759f5`；因首次exec仍运行而无stdout时又发起了一次，已如实计入资源，不作第二个样本。完整raw/meta见外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/selected-tx-detail/` 与 `candidate_summary.json`。

## 实际调用路径与 helper 匹配

本地保存的交易详情还含 `tx.to` / `decoded_input`：高活跃 `0x6211…` 交易的 `tx.to=0xe3d7…ec7821`，Blockscout标为合约但未verified，且没有decoded input；因此helper与ABI未知。WELL交易 `0x322a…` 的 `tx.to=0x3742…Fe6eAb470`，Blockscout标名 `ShareFlashLiquidatorV2`、`is_verified=true`；方法为 `flashLiquidate(address,address,uint256,uint256,uint256,(uint8,address,uint8,address,uint256,uint256,uint256,bytes))`，selector `0xc913e5ea`。这是6个顶层参数含custom tuple，与官方 [UniswapFlashLiquidation 七参数接口](https://dev.pooltogether.com/protocol/reference/liquidator/uniswapflashliquidation/) `flashLiquidate(ILiquidationPair,address,uint256,uint256,uint256,uint256,bytes)`不同。该交易实际fee只代表此已验证的自定义ShareFlashLiquidatorV2交易；不能拿来套用官方helper的通用gas。我们没有做bytecode/version或部署地址的链上核对。

## 覆盖缺口与重算条件

T-003b当前在独立工作树补充OP 74-pair同一冻结窗口日志；截至2026-10-08T21:38:11Z，首屏53/74已完成，21个待首屏。T004离线factory manifest包含74个pair，其中3个WETH/WETH，71个WETH tokenIn到非WETH tokenOut；这是部署资产映射，不代表清算事件的实际兑换方向。异币tokenOut的symbol/decimals/历史兑换价值目前未知，不能对raw数量直接做WETH减法。正式重算需报告74地址分页覆盖、失败/游标缺口、冻结终点、唯一事件和hash数；当前已请求用一页补本地WETH/WETH pair的冻结尾部，而非重复拉801条全史。R-010 801笔交易详情完成后，用全量详情覆盖重算；仍需历史source cap与至少两块区块证据才能将静态事件升级为严格样本。T004外置资产映射 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/token_pair_inventory.json`（SHA-256 `a3eca9445306f6c1194cbcd88d2e15745a7e433b7fa11f14211486c3cb89d6c6`）。

产物：外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/T-007/op_t007_interim.json`，由 `research/base/analyze_op_t007.py` 离线生成。此次分析没有发公共RPC、Alchemy或订单API请求；T-007期间另有4次已记录的Blockscout PRO GET（2个distinct详情、1次必要transfer补页、1次意外重复详情），详见本报告请求记录。
