# T-007：OP TPDA 目标净收益的静态反事实（冻结窗口观测更新）

**结论：** 现有证据不足以支持 `X=0.0001/0.0003/0.001 WETH` 的正式影子策略或收入预估；仅适合有限只读验证价格与source cap是否共同跨阈。

**机会证据：** 三个WETH/WETH pair现有窗口捕获129条Swap，三档零费事件gross均为0/129；4笔异币交易详情的sender可见WETH扣reported fee proxy也均低于最小X。不能据此判全74 pair无机会。

**覆盖：** T-003b冻结窗口已处理74/74地址，窗口分页cursor为0；1190个去重事件/1175笔交易，71个异币输出的历史WETH价值未知。R-010于22:59:18Z完成801/801详情；冻结近30日120条中67条strict sender/fee。

**限制与下一步：** 已证严格样本计入额为0；全OP策略日净利无法识别。仅建议用现成免费只读数据观察 `maxAmountOut(t)` 与TPDA价格共同跨阈，不启动实现或交易。

## 方法与口径

窗口使用最终冻结值 `2026-09-08T21:13:55Z` 至 `2026-10-08T21:13:55Z`，对应冻结终点 OP block 157947629；全日分母固定为30天。R009本地801条日志区间为 blocks 149140506–157940999；与冻结头相距6630块。补取的Blockscout e288最新页50条与R009最大事件按blockHash/txHash/index精确重叠（request `d057100d7b704181b4543b41088b79a1`），因此该页未显示冻结头到已知最新事件之间的新Swap；source独立完整性仍未核。加上294a 9条与64a 0条的页面捕获，同币诊断共129条。T-003b coverage汇总截至21:58:36Z处理74/74 pair，88成功raw/89尝试、cursor为0；37空页缺索引头证据、12个最新记录早于窗、23个在窗、2个晚于截止，不能视为逐地址索引完整。coverage汇总去重后1190个Swap事件/1175个tx，其中15个跨pair多事件tx（1.2766%），1190/30=39.67条已观察事件/日但不是完整全池率。R-010于22:59:18Z完成801/801，全部status成功、transfer完整、fee等式匹配；全801 strict 550，proxy中位/P90 0.000459851236671767/0.003021276043937662 WETH。冻结近30日120条中67 strict，proxy中位/P90 0.000005465763711960/0.000025921081081413 WETH，三档均0/67。

阈值 `X` 的固定 lot 数学条件为 TPDA 输入价格 `P(t) <= amountOut - fee - X`。若 `B=amountOut-fee-X >= 100`，采用官方整数秒衰减公式的首个满足时点 `A + floor(T*L/(B+1)) + 1`；其中 `A/L/T` 来自前一笔成功事件状态。费用 ETH 按 1:1 WETH 折算。未取得详情的行不进入净阈值条件计数；本首版没有把 50 条分层样本加权外推。

“静态条件计数”要求已有严格 sender 归属、实际费用和不低于 `X` 的固定 lot 阈值在历史赢家时间前成立。它仍假设 lot 可用、价值不变，且每个事件独立重新使用同一历史状态；首个反事实成交会改变拍卖价格与 source 库存，后续真实轨迹不再成立。因此此计数只是上界场景，不是可持续策略频次。首版每档为 0 条，折合 0/30 日；这是观测事件条件计数，不是未来机会率或策略日净利润下限。

“已证严格样本”还要求至少两个**实际区块**早于历史赢家时，已证明同一目标 lot 的 `maxAmountOut`/source inventory 足够。当前没有把阈值秒数除以区块时间来推算区块数，也没有普遍历史 cap 状态。OP 一处 source 状态点在 block 157239017，目标成交 block 157239019；该笔毛差扣除实际 fee 后约 `0.000007834180324620 WETH`，低于最小目标 `0.0001 WETH`，故三档都不计入。该单点不外推至其他成交。

## 首版结果

| 目标 X | 同币观测gross ≥X | 异币4笔proxy ≥X | R-010全801历史 strict proxy ≥X | R-010近30日67 strict proxy ≥X | 已证固定lot样本/30日 | 已证严格样本/30日 | 全OP日净利 |
|---:|---:|---:|---:|---:|---:|---:|---|
| 0.0001 WETH | 0/129 | 0/4 | 366/550 | 0/67 | 0/30 | 0/30 | 无法识别 |
| 0.0003 WETH | 0/129 | 0/4 | 363/550 | 0/67 | 0/30 | 0/30 | 无法识别 |
| 0.001 WETH | 0/129 | 0/4 | 105/550 | 0/67 | 0/30 | 0/30 | 无法识别 |

上述0只表示当前已观察/已证样本的计入额，不是全OP无机会结论、策略收益保证或亏损下限。四笔异币sender可见proxy依次为0.000025380440341144、0.000004937990936099、0.000000350685987961、0.000000004582501489 WETH，均低于最小X；它们不是全体分布，也没有USD定价。其余71个非WETH输出资产未经历史估值，不能按raw amount与WETH比较。

R-010的fee-adjusted固定lot保本阈时中位2310秒（38.5分钟）、P90 14690秒，是将后续获胜lot及拍卖状态固定后向前反推的条件曲线值，不是实时可见盈利窗口。source余额可能随时间累积或到账；实时只读判断必须同时观察当时 `maxAmountOut(t)` 与TPDA输入价格是否共同跨净阈值，不能拿后来事件的 `amountOut` 倒推实时可抢机会。严格样本仍要求阈值前至少两个实测区块及对应lot的source cap；当前已证计入额为0。策略日净收益下限不可识别，非“0收益保证”。

R-010月度与近期区分、全801严选sender fee proxy细表见REPORT-T007的“R-010全801与冻结近30日费后proxy对账”；详细离线JSON保存在外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/r010_full801_monthly_recent_summary.json`。长历史全801阈值命中数不应换算为最近30日机会频率。

作为成本情景，官方V3 factory支持的常见fee档可选0.05%、0.30%、1.00%（[factory参考](https://docs.uniswap.org/contracts/v3/reference/core/UniswapV3Factory)）作敏感度假设；WETH/WETH至少需经中间资产往返两跳。未核具体池、深度和可用规模，因此这些档位不是实际费用、可执行报价或净利润，也不据此推gas。
## 可执行路径与成本限制

PoolTogether 官方 [UniswapFlashLiquidation 文档](https://dev.pooltogether.com/protocol/reference/liquidator/uniswapflashliquidation/) 和 [官方实现源码](https://github.com/GenerationSoftware/pt-v5-flash-liquidator/blob/a4c783f/src/UniswapFlashLiquidation.sol)表明：helper 先接收 pair 的 `amountOut`，经 Uniswap V3 `exactInput` 取得至少 `amountIn` 后偿还 pair，余额达到 `profitMin` 才转给 receiver；不足时整笔回滚，但调用者仍支付原生币 gas。WETH/WETH 不能用单跳 V3 pool 自我兑换，至少需 WETH→中间资产→WETH 路径，每跳手续费与深度/冲击未知。官方 [OP 部署表](https://dev.pooltogether.com/protocol/deployments/optimism/)没有确认该 helper 在 OP 的部署地址，也没有这批样本的同 helper 成功 receipt。故本报告没有把回调融资等同零成本，也不把事件差额视为真实可执行净收益。

## 异币候选：四笔已知费后 sender 观察

最初两笔抽样来自首批地址页。随后对74-pair冻结窗口中已观察Swap按WETH `amountIn` 排序，另取最大的两个未缓存交易hash做详情核验；最大者inline transfer溢出，因此只补一页token-transfers（11条、无next cursor）。两次选择都不代表总体抽样率。

| 样本事件/输入输出资产 | 交易详情 | tx.from直接WETH净流 | API reported fee（gas×price+L1匹配） | direct WETH−fee proxy | 完整性 |
|---|---|---:|---:|---:|---|
| pair `0x4ea260…0046771`，tokenOut `0x449b…f5eb33d7`（API识别为przOP），输入WETH | `0x6211…ccbdd7238`，block 157918358 | 493,950,733,973 wei | 143,264,746,012 wei | 350,685,987,961 wei（0.000000350686 WETH） | tx status ok；11条独立 transfer 页，cursor耗尽；无其他tx.from直接ERC-20净变化 |
| pair `0x30f15f…da45c80c`，tokenOut `0xa885…872296ae`（API识别为WELL），输入WETH | `0x322a…338cf5b54`，block 157301907 | 6,607,684,566 wei | 2,025,183,077 wei | 4,582,501,489 wei（0.000000004583 WETH） | tx status ok；7条inline、overflow=false；无其他tx.from直接ERC-20净变化 |

| 最大amountIn候选 | detail / 必要transfer请求 | tx.from WETH净流 | fee | 后费WETH proxy | 核验边界 |
|---|---|---:|---:|---:|---|
| `0xed5ddaea…cc7bde5c`，block 157945098，amountIn 7,727,389,057,151,951 wei | detail `4585448aa37e4c7abb5683be4504068a`；transfer `a3a74d988fd746b99a2229b460620f3e` | 25,405,954,344,765 wei | 25,514,003,621 wei | 25,380,440,341,144 wei（0.000025380440341144 WETH） | status ok、tx.value=0、transfer page complete；tx.to为verified ShareFlashLiquidatorV2 custom `flashLiquidate`，非已证官方helper |
| `0xde43b364…f862eeb03`，block 157913304，amountIn 7,293,371,175,071,949 wei | detail `acb3768cca5b466fb9bd4e72f6949799` | 5,074,615,624,361 wei | 136,624,688,262 wei | 4,937,990,936,099 wei（0.000004937990936099 WETH） | status ok、tx.value=0、inline 10 transfers完整；tx.to为未verified合约且方法解码缺失 |

新增3次PRO GET（两次detail与一次overflow必要transfer页），均走canonical RpcPool ledger，和前面4次合计7次；其中包含一笔先前误重复detail。新raw/meta存于外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/top-input-details/`。
两笔tx均 `is_pending_update=false`、`tx.value=0`、实际fee算式匹配。直接WETH−API fee proxy分别低于最小目标0.0001 WETH；它们说明这两笔历史观察不是目标规模候选，不代表全pair分布，也不构成策略净利：内部原生币流、operator与receiver的最终受益控制、helper成本、失败路径均未验证。跨币pair output raw未换算WETH/USD，不从token symbol或当前价格推历史价值。

最初四次PRO GET均走RpcPool统一ledger并成功，其中2个唯一 transaction detail、1个必要 token-transfers补页和第二个hash的一次意外重复 detail。重复项 request/attempt=`0021646e3fe14123bbbdac0458eccac3` / `8477c85c2249477fb69ce363897759f5`；因首次exec仍运行而无stdout时又发起了一次，已如实计入资源，不作第二个样本。初次抽样raw/meta见外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/selected-tx-detail/` 与 `candidate_summary.json`。

## 实际调用路径与 helper 匹配

本地保存的交易详情还含 `tx.to` / `decoded_input`：高活跃 `0x6211…` 交易的 `tx.to=0xe3d7…ec7821`，Blockscout标为合约但未verified，且没有decoded input；因此helper与ABI未知。WELL交易 `0x322a…` 的 `tx.to=0x3742…Fe6eAb470`，Blockscout标名 `ShareFlashLiquidatorV2`、`is_verified=true`；方法为 `flashLiquidate(address,address,uint256,uint256,uint256,(uint8,address,uint8,address,uint256,uint256,uint256,bytes))`，selector `0xc913e5ea`。这是6个顶层参数含custom tuple，与官方 [UniswapFlashLiquidation 七参数接口](https://dev.pooltogether.com/protocol/reference/liquidator/uniswapflashliquidation/) `flashLiquidate(ILiquidationPair,address,uint256,uint256,uint256,uint256,bytes)`不同。该交易实际fee只代表此已验证的自定义ShareFlashLiquidatorV2交易；不能拿来套用官方helper的通用gas。我们没有做bytecode/version或部署地址的链上核对。

## 覆盖缺口与重算条件

T-003b独立工作树冻结窗口汇总生成于2026-10-08T21:58:36Z：74/74地址已处理到窗口边界或不完整状态，88份成功raw/89次尝试，窗口分页cursor为0。T004离线factory manifest包含74个pair，其中3个WETH/WETH，71个WETH tokenIn到非WETH tokenOut；这是部署资产映射，不代表清算事件的实际兑换方向。异币tokenOut的symbol/decimals/历史兑换价值目前未知，不能对raw数量直接做WETH减法。去重后1190个Swap事件/1175个tx，其中15个跨pair多事件tx；37个空页缺索引头证据、12个最新记录早于窗口、23个在窗、2个晚于截止，因此API分页跨越窗口起点不等于逐地址索引完整。e288最新页与R009末条精确重叠，已补API source尾端观察；没有重复拉801条全史。R-010全801详情已完成并以全量数据重算；仍需历史source cap与至少两块区块证据才能将静态事件升级为严格样本。T004外置资产映射 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/token_pair_inventory.json`（SHA-256 `a3eca9445306f6c1194cbcd88d2e15745a7e433b7fa11f14211486c3cb89d6c6`）。

产物：T-007全801离线快照 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/op_t007_full801_r014.json`（SHA-256 `d3bb5d3c05f45f275bacc14070435ff446f936cecc9392824f70c0308fd4f6a7`）；R-010细目 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r010/analysis_full801_r014.json`（SHA-256 `cba0168b4001f7a80e6cd19e82a84b26437915d119e6b50e07f257ff5c2e3f0e`）。R-010 collector完成输出为`completed_additional=751 total_details=801 failures_stop=False`；canonical ledger对应801唯一request IDs、801 begin/801 success、无缺失/失败。PRO增量GET累计7次（6个唯一请求、1次意外重复），账本为 `shared/base_rpc_requests_20261008T1820.jsonl`。
