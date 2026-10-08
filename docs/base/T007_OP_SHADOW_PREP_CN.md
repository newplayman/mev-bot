# T-007 OP 只读影子准备（离线规格）

状态：仅用已保存的 OP 74-pair / 30日页、R-009 801笔样本、R-010 交易详情与 T-004 已有 cap 单点整理；本文件未发起网络请求、未启动轮询器，也不构成策略/部署放行。

## 先看哪些缺口

| 优先级 | 现有证据 | 缺口与结论 |
|---|---|---|
| 1 | 3个 WETH/WETH pair 已观察129条事件；三个目标阈值 `X=0.0001/0.0003/0.001 WETH` 的零费事件毛差均为0/129。T-004 对 pair `0xe288c8a0cebaca52e68b1414b03fe0625af0698c` 在 block 157239017 读到 `maxAmountOut=4,268,565,101,411,964` raw WETH；两块后 block 157239019 成交 lot 为 `4,268,367,487,820,323`，当时多 `197,613,591,641` raw。 | 这是一个真实历史 cap 点，能证明该lot在该点容量足够；它不是同步执行报价，也没有证明当时净阈值、可用兑换路径或竞争前可提交。作为第一候选重放 `P(t)`、cap和目标lot是否同时越阈。不要误用Base pair `0xf472…4f0f` 的cap记录。 |
| 2 | R-010 的2310秒费后保本时点中位数来自全历史分层样本/固定后续lot反推；最近窗口同币129条是三个pair的不完整捕获。 | 两组的pair、时间范围、详情抽样率及统计口径不同；R-010是固定lot条件曲线，不是source cap已知的机会等待时长，T-007同币是已观察事件的`amountOut-amountIn`毛差，不是净利。二者不能直接相减或推断近期收窄。R-014要求的按月余量序列需要逐笔估值与历史费用/资产价，目前资料不足。 |
| 3 | 74个pair里71个是WETH输入、非WETH输出；T-007最近窗口有1190 unique Swap events，但异币输出大多没有同块可执行WETH价值。 | 异币池中前10 pair的逐笔同块报价、兑换费/滑点、source cap和执行路径尚未核实，当前阈值计数不代表这71个pair。R-014的前10估值应先独立确认存档日志覆盖与各pair报价路径；本影子首轮不把未知价格换算成0，也不把当前池价当历史执行价。 |
| 4 | 两笔同币receipt抽样的`tx.from`直接WETH净流扣API报告费均低于0.0001 WETH；T-004只有上述单点历史cap。 | 缺少按同一pair/lot、同区块连接起来的历史cap、TPDA价格、完整路径费用、来源/接收者余额变动。官方PoolTogether UniswapFlashLiquidation在OP的部署和相同样本成功receipt未证；WETH/WETH至少需中间资产两跳。故当前没有一笔达到“可执行且扣费后为正”的严格影子命中。 |

## 最小只读影子记录

首轮只跟踪已证 cap 的 `0xe288…698c`，单pair、单固定窗口，不新扫74地址。每条观测一行，全部字段带来源与时间：

- `observed_at_utc`、`head_number/hash/timestamp`、RpcPool request/attempt IDs；失败也记原因，但不重试熔断请求。
- pair地址与代码/工厂身份证据；不可变 `targetAuctionPeriod=T`、`tokenIn/tokenOut`、`smoothingFactor`；最近成功Swap的 `(block, timestamp=A, amountIn=L, amountOut)`。按官方整数规则算 `P(t)=max(100,floor(T*L/(t-A)))`；`t=A`按官方特殊值处理。缺前驱成功事件时 `P(t)=unknown`。
- 固定lot `B`、同观测区块 `maxAmountOut(t)`、是否 `cap>=B`。必须使用相同pair、token单位与被评估lot；最新 `cap` 不回填历史block，单点cap不外推其它pair。
- 成本分项：DEX中间路径与方向、每跳fee/规模/滑点证据、L2 gas、L1 fee、operator fee；无法实测的分项保留`null`。`P(t)`与`B`同为WETH时可比较raw WETH；异币须有同块可复核的兑换输出才准折算。不得把maker/receiver金额直接记成filler净利。
- 对后续实际winner，仅在已有事件/receipt证据时记录 `winner_block/hash/time` 与观测领先块数。秒数不能除以假定出块时间代替块数。

输出只分四类：`strict_candidate`（同pair同lot容量可用，净余量≥X，且在winner前至少2个实测区块满足）；`price_only`（曲线净阈值过线但cap未知/不足）；`cap_only`（容量足够但净阈值未过/未知）；`unknown`（任何必要输入缺失）。当前冻结数据的三档`strict_candidate=0`，不是未来机会率为零。

## 运行门槛（本文件不启动采样）

1. 先核 T-004 路径/cap 优先项与现有证据文件；不得对同一 block 重取 getter。历史 cap 只用于验证已有历史点。
2. 任何未来只读shadow须经RpcPool、共享账本、固定低频；建议先做单pair 30分钟试运行，最多20个统一ledger begin（含health/失败）、≤5MB，零Alchemy初始额度。预算不够就停止并留断点，不通过新源或提高频率补洞。
3. 只有在 `P(t)`、同块 `cap(t)`、可核兑换路径与完整费用全部可量化，且同一lot满足`B-P(t)-path_cost-fee >= X`时才记候选；尚无同路径实际receipt/成功执行证据时仍标静态可达性，不宣称真实可执行。
4. 路径门槛：先核官方 OP helper 的部署地址、runtime code、ABI及7参数calldata→callback→偿付→receiver闭环；官方部署表未列出OP helper。其他既有路径可继续只读研究，不以自定义竞品`tx.to`代替自己的可行路径证据；真实部署、签名及广播仍禁止。实际可达还要求同块`maxAmountOut(t)≥B`、`P(t)`不超过策略允许的`amountInMax`，WETH/WETH再要求`P(t)≤B`；路径每跳真实pool/fee/depth与兑换输出须覆盖偿付，费用应由同路径receipt核对L2 gas、L1数据费、operator fee及收款归属。
5. 出现任一情况即停止该pair：三次连续全池失败、HTTP 403/429进入cooldown、code/factory身份不匹配、`cap<B`、缺前驱状态/同块价格/成本字段、已超过批准预算或时窗。不得报价、模拟提交、填单、签名、部署或发交易。

现有输入：冻结coverage `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/coverage_summary_checkpoint_20261008T215734922595+0000.json`；同币gross `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/same_asset_weth_gross_summary.json`；公式与T-004 OP cap原始证据见 `docs/base/T003B_SOURCE_AVAILABILITY_CN.md`「OP-R010 单点历史 cap 探测」及其外置 `T-003b/source-availability-r010/probe_summary.json`。跨币近期估值及月度余量尚未在该影子规格内解决。
