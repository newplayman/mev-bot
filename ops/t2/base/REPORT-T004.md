[DONE] T-004 / R019首版：PT/RLP合约清算模拟已取回数额，路线判定有限。
PT代表仓被测USR退出减偿还未扣gas−7.370741USDC；RLP费后净利unknown，不进影子。
已有源内8候选市场，日均可得净利未知；只保留1条三级，其余Morpho工作停止。
96/150begin含16错误目标请求，90success/6error/0pending，全部采集停止。
当前短报告：[REPORT-R019.md](REPORT-R019.md)及[REPORT-T010.md](REPORT-T010.md)，以下保留历史。

[ESCALATE] T-004 / R018首版：市场与当前仓位已交，精确cap子项二次验收失败。
78市场中52个低地址、26近期活跃；当前183仓37市场，交集近期低地址仅2个极小仓。
未证即时变现+净利>gas+清算者≤2联合机会；PT退出路径/费用及RLP同链赎回仍unknown。
所有T009精确cap和奖励撤回，不升级/再修该子项；175begin/0pending采集停止。
完整报告：[REPORT-R018.md](REPORT-R018.md)，交一级裁决，以下保留历史版本。

[DONE] T-004 / R-017 第二版有限证据收口：不进入影子模式准备。
小额30笔中19笔前一块仍健康，两小额桶延迟中位上界1块，低于要求2块。
四桶各20笔实际L2+L1费用完整；DEX后净額仅1笔可估，79笔未知，不能报桶净利中位数。
批量报价未逐笔写盘，177/210内存结果不验收；已按预算停止，采集全部退出。
完整报告：[REPORT-R017.md](REPORT-R017.md)；共享1205begin含1pending保留，以下保留历史版本。

[DONE] T-004 / R-016 首版，2026-10-09T00:30Z；Morpho证据不足，不正式shadow。
Base90天API3224事件/1841tx，30天2384/1249；10tx12事件链上全部匹配，新增8receipt、Alchemy0。
90天repaid现价<$100有1787事件；净利、跨线延迟unknown，现价毛差不得当历史收益。
OP18市场状态时点混合，当前无足够清算机会证据，按裁决停止追采；PoolTogether继续停投入。
当前完整报告：[REPORT-R016.md](REPORT-R016.md)，28API POST及20抽核窗口begin已收口；以下保留R015历史版本。

[DONE] T-004 / R-015 首版，2026-10-09T00:10Z；当前结论为证据不足，不进入正式shadow。
Base10,294块、4清算仓位/2独立tx；观察到相邻块健康变化，真实跨线延迟与严格净利中位数unknown。
OP冻结30天地址日志分页收口，16,217唯一日志键、Liquidate零命中；索引上界未证，不宣称全网零清算。
139 USDC是USDC/WETH 86% LLTV整批代理毛差；新增WETH/WETH条件净额代理.000412 WETH，异常oracle与资金归属未证。
完整当前版本：[REPORT-R015.md](REPORT-R015.md)，含规模桶、集中度、原始证据与598共享begin资源冻结。

## 以下为R-013及更早历史检查点

[BLOCKED] T-004 Base历史覆盖未达普查，按R013用户指示停止补采；样本不足，不能据此判定无利润。
PID 1193 于 2026-10-08T22:02:50.853280Z 以 SIGINT 停止，最后完整保存轮次41（22:01:04Z），窗口52352759–52353758。
累计覆盖独立tx（含seed）1、新清算0、连续失败0；本采样82个RPC request ID均与共享ledger匹配（41 head+41 logs），没有新raw日志（0字节）。
既有T-004 raw目录32,452字节、T-004数据目录641,420字节；`ps -p 1193` 已无进程输出，final checkpoint已更新保留停止信息。
种子交易同tx兑换代理毛差约139.025 USDC，但最终净利、可执行报价和归属仍unknown；此停采不构成机会证伪。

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
