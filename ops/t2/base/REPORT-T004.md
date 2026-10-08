[BLOCKED] 全市场普查仍未达标：现有 3 条 Liquidate 同属 1 笔 tx，不能推断集中度或长尾；已恢复有界近端采样，当前 PID 1193 存活。
机会证据：同 tx WETH/USDC 净兑换均价约 2,406.594 USDC/WETH，抵押相对偿还代理毛差 139.025 USDC，扣整笔链费后约 138.944 USDC；净利归属仍 unknown。
机制：官方 liquidate 顺序允许先收到抵押、再 callback 换 loanToken 偿还，存在零本金闭合候选；两笔小额仓位代理毛差仅 2.224 / 0.431 USDC，非独立交易证据。
数据源：R-008 Blockscout PRO 仅探测 1 次后 `URLError_SSLEOFError`、credits unknown，已依指示停止；回到已批准 `base_publicnode` 5 分钟/1,000 块近端采样，PID 1193 第 2 轮成功读取 head=`52347909` 与窗口 `52346910–52347909`，0 条新日志。
下一步：近端采样累计≤60轮/20独立tx/500请求/100MB，最晚01:00Z停止；暂无待批。

预算/留痕：首个采样 UTC=`2026-10-08T18:33:15.090217Z`；启动时共享 ledger 观察到 5 个 `base_publicnode` begin request IDs，按既有基线再保守扣64；最近离线复核 ledger 观察到10个 begin IDs（包括同 endpoint 的其他任务），故当前保守余量426。每轮预留10个、单轮请求包络4个，累计轮次从1续至2。首成功窗口 IDs=`16a87ce764504d868ef21a1a4460d351`, `7cfb583b125f417aa5b23ae7370f518d`。本进程启动至首成功轮未写入新 Liquidate raw（返回0条）；累计 T-004 数据目录62,066 bytes / 100 MiB。poll/run/checkpoint 保存在外置 `meta/morpho_recent_polls.jsonl`、`meta/morpho_recent_runs.jsonl`、`checkpoint/morpho_recent_checkpoint.json`。两项离线 guard 验证实际输出：`guard1 PASS ... near_limit_remaining=10; round_stopped=True`；`guard2 PASS ... serialized_batch_bytes=377; would_exceed=True; write_allowed=False`。净利仍 unknown：收款归属与执行前报价不明；139.025 USDC 仅同 tx 交易均价代理毛差。

本轮窗口仅覆盖区块 52345896–52346895，`base_publicnode` 成功返回 3 条、同一笔交易的 `Liquidate`；扩窗的下一段 1,000 块请求遇 HTTP 403 后停止。成功 receipt 的 3 次重复查询均按发生次数保留，gas+L1 fee 合计 0.000033741336432156 ETH。离线重读全部 15 条 ERC20 Transfer 后，确认 4,111.266280 USDC Morpho FlashLoan 在 logIndex `0x566` 由 caller 等额归还；此前报告称缺少返还 Transfer 是错误，现已更正。USDC caller 流入/流出各 8,383,976,486 raw，净值0；两笔 Swap、WETH Deposit/Withdrawal 与逐地址 signed delta 已在外置 `meta/receipt_address_deltas.json` 核算。另有899,182,993 raw USDC转至0x52aa，执行合约 native ETH 通过wrap/unwrap净流出315,864,516,508,456,037 wei；这是可见现金流，不足以确定最终利润。

数据质量偏差：本轮误将 `.jsonl` 事件账本路径传给 RpcPool 的 `ledger_path`（参数应是 snapshot `.json`，客户端另派生 `.jsonl`）；共享 ledger 可能已被覆盖。已第一时间通知 root，未修复、恢复或删除共享文件。离线更正依据是本轮外置原始 receipt 的 Transfer logIndex `0x566`，FlashLoan event logIndex `0x54a`；没有重抓链上数据。外置 raw/meta 均保留；顶层操作 6 次（head 1、logs 2、receipt 3），可复核 request IDs 5 个，失败 logs 没有返回 request ID。时间窗：约 `2026-10-08T18:11:46Z–18:13:21Z`，首时刻为保守下界。详情见 `docs/base/T004_MORPHO_CENSUS_CN.md`。

离线复核命令输出：`offline_assertions=PASS`；Transfer logs=15；FlashLoan=`4,111,266,280` raw，matching caller→Morpho transfer at log `0x566`=`4,111,266,280`；caller USDC in/out=`8,383,976,486 / 8,383,976,486`；WETH Transfer delta=`-315,864,516,508,456,037` wei，Deposit `+384,656,296,995,444,160`、Withdrawal `-68,791,780,486,988,123` 后 WETH token delta=`0`、wrap/unwrap native ETH delta=`-315,864,516,508,456,037` wei；两笔 Swap 与 Transfer 完全匹配。收款地址0x52aa获899,182,993 raw USDC，关联/估值未知。

## 本轮新增的有限核验

在修正 receipt 后，使用 RpcPool 公共端点 `base_public` 和规定的 snapshot `.json` ledger 做 20 次顶层只读方法调用：历史 decimals/balance 6 次、错误区块尝试 4 次、纠正后池 token0/token1/fee/slot0 4 次、head 4 次、前块 slot0 与 Morpho market params 2 次；未用 Alchemy。错误尝试把区块 52350754（`0x31ecf22`）误当样本块，高于当时 head，4 次均以 JSON-RPC `-32001` 失败，没有把错误返回当价格。对应 IDs=`502eebbc871148839d97374962b901c4`, `3543b2a9643b4f37b4a21b29d2d2866f`, `4e38096e5ac34edeb267d228bbe7fdba`, `0d5e92b3eb3c4e81a81356567cab88ef`；请求与修正说明见外置 `meta/same_block_pool_quote.json`。正确区块重试和市场参数均成功，IDs 见下列外置 meta 文件。

`eth_call` 核实 MarketParams 的 loanToken=USDC、collateralToken=WETH、LLTV=0.86；pool token0=WETH、token1=USDC、fee=100 (0.01%)。按两笔实际 Swap Transfer 的合计净额，WETH→USDC 执行均价为 2,406.593631 USDC/WETH。清算抵押品按此价约值 3,347.002 USDC，偿还 3,207.976138 USDC，候选毛差约 139.025 USDC；合计链费约 0.0812 USDC，代理剩余约 138.944 USDC。两个小额 borrower 对应约 2.224 / 0.431 USDC 毛差代理，但三笔都在同一 tx 共用路由与 gas，不能将这两笔写成独立已盈利交易。

作为兑现端假设，若 0x52aa 收到的 899.182993 USDC 可归属策略，则可见净 ETH 使用量 0.315864516508456037 ETH 加整笔 gas 共 0.315898257844888193 ETH；盈亏平衡阈值为 2,846.432 USDC/WETH，在实际净兑换均价下表面差额约 138.944 USDC。收款归属未知且同池执行均价不是前置可执行报价，故最终净利仍 unknown。Morpho 官方 [`Morpho.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol) 清算执行顺序为转出抵押品、调用可选 liquidate callback、最后收回 loanToken；这是不预置本金而先拿抵押品兑换偿还币的机制依据。该交易自身仍使用 USDC flash loan 并从原生 ETH 补入 WETH。

同块池 `slot0` 边界交叉核验值：前块约 2,408.990、样本块约 2,407.180 USDC/WETH。二者受区块内其他交易/样本 tx 影响，均非样本 tx 前的独立报价。decimals、池及市场参数原始结果和 IDs 保存在外置 `meta/same_block_balance_and_decimals.json`、`meta/same_block_pool_quote_retry.json`、`meta/market_and_preblock_quote.json`；首次区块错误也已补 request/attempt ID 于 `meta/same_block_pool_quote.json`。

R-008 到达后按一级指示停止仅由本任务启动的 PID `86637`（原 PID 运行至 `2026-10-08T18:36:36Z`；SIGTERM 退出码 143）。首轮 `base_publicnode` head=`52347525`，成功查询 `52346526–52347525`，返回 0 条新 Liquidate；累计独立 tx（含原样本）仍为 1，失败 0。停止原因是数据源优先级调整，不是用户停止；raw/poll/run/checkpoint 全保留，没有删除或自动重启。后续改用 RpcPool Blockscout adapter，额度与真实 credit 计量按 T-005 接口/台账记录；达到≤10页首 checkpoint或20–50独立 tx及其他预算门槛即停，不把API请求数当credit数。

历史地址页单次探测：一级验收并合入 adapter 后，按签名 `get_blockscout_pro_address_logs('base', MORPHO, page=None, return_meta=True)` 经 RpcPool 发出 1 次请求，request=`febe4e4144fd4d0e86c7d6fecb3168af`，attempt=`7b7c907e3a0441a68722840ba2650b9e`；结果 `URLError_SSLEOFError`，无 body、无 credits header。外置 `meta/blockscout_probe_01.json` 保留失败与 `credits_state=unknown`，没有 raw body。依一级指示对该来源立即停本阶段，不重试、不分页、不换 UA 或认证路径；历史样本目标未达。
