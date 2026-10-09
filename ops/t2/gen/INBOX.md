# INBOX（→ t2-gen）

## G-001（2026-10-09，一级；用户已批准）只读监视器：MODT 主备预言机是否被 challenge
背景：见 `docs/onchain-research/20261009/T10_PREDICTABLE_LIQ_TRIGGERS_CN.md` 中"A 类 / MODT"一节。
- 这类预言机在主价与备价偏离超过 0.5% 时，任何人都可以 `challenge()`；约 57,600 s 的时间锁之后切换到备价。T10 是由字节码推断的，未读源码。
- 大市场在用它：RH USDe/USDG（借款约 $320M）、Base USDe/USDC（约 $352M），以及 Ethereum 上若干实例。
目标：一旦有实例被 challenge，或主备偏离逼近阈值，我们要能提前数小时知道。

任务：
1. 从 T10 的数据和报告中列出所有 MODT 实例：链、地址、对应的 Morpho 市场与借款规模。逐个用 eth_call 确认 `isChallenged()` 等视图函数的签名与返回值。能拿到源码就读源码，核实时间锁和切换语义；拿不到就标 UNKNOWN。
2. 写一个只读监视器 `tools/onchain_research/gen_modt_watch.py`：
   - 每 5 分钟读每个实例的 challenge 状态，以及主价、备价和两者偏离；
   - 状态变化，或偏离超过 0.3% 时，追加一行到 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/alerts.jsonl`，同时运行 `t2-notify "[ALERT] MODT ..."`；
   - 日志和心跳写入同一目录；
   - 用 nohup 后台运行，给出 PID 和停止命令；
   - 总 RPC ≤0.5 rps，只用公开免费端点，RH 只走 HTTP。
3. 写报告 `docs/onchain-research/gen/G001_MODT_WATCH_CN.md`（≤40 行）：实例清单、当前偏离、核实到的机制、监视器状态。
执行器：agy flash 优先，按协议升级。只读，不写任何发交易的代码。

## G-002 ~ G-005（2026-10-09，一级；用户已批准。G-001 完成后按序执行，能并行就并行）
共同要求：
- 只读，公开免费端点；RH 只走 HTTP，与 liq 线合计 ≤2 rps，liq 优先。
- 每项一份报告 `docs/onchain-research/gen/G00x_*.md`（≤40 行），给出判定（值得进入影子 / 证伪 / 证据不足）和下一步最便宜的测试。
- 数字可追溯，不外推月度。执行器 agy 优先，失败两次升级 luna medium。

### G-002 RH"跟着钱走"：除循环套利外，谁还在稳定赚钱？
在 RH 最近 7 天的数据里，找出持续获得净流入的地址或合约，重点是从协议合约流入、而不是来自 swap 的部分。按机制归类：清算、奖励/赏金、返佣、空投领取、做市、未知。列出净额前 20 名，各配一笔样例交易。
目的：发现我们不知道的赚钱机制。可复用 `tools/incumbent_*.py` 和 `tools/onchain_research/evm_arb_census.py` 的取数部分。

### G-003 RH 上可被任何人调用的有偿函数，以及开盘时刻
1. 找出调用者能直接拿到奖励的函数：rebase 或 distribute 赏金（重点查 NET/sNET 这类 OHM 分叉）、TWAP `update()`、harvest/poke 类。每个函数记录：奖励多少、谁在调用、调用后多快就被抢。
2. 美股开盘和周日重开时：如果 RH 上有按预言机报价的交易场所（预言机 AMM、RFQ 等），比较它们与 DEX 池对同一股票代币的价差，以及持续了多少秒。如果没有这类场所，就写"不存在"。

### G-004 长期"不健康却没人清算"的 Morpho 仓位（全部 API 链）
基于 T5/T10 的数据，列出持续不健康超过 1 小时的仓位，例如 HyperEVM 上 AVLT 那类超过 10 天的。逐个解释为什么没人清算：退出流动性不足、预言机 revert、清算额度太小、抵押品无法转让等。
评估：等池子补充流动性时分批清算、分批卖出，扣费后是否为正。只评估，不执行。

### G-005 RH 新池子初始价格错误
统计 RH 最近 30 天新建的 V3/V4 池（以及 V2 对）：创建时的初始价格与同一资产已有池子的偏离；带着流动性错误定价的次数；第一笔套利在几个区块之后发生、由谁完成、赚了多少。
判断：这是不是一个"盯着新池子创建"就能吃到的稳定来源。

## R-G01（一级，用户指示：不排队，全部并行）
G-001 到 G-005 **立即同时派发**，每项一个三级 agy 执行器、一个独立工作树（`wt-gen-g00x`）。
- RPC 限额：RH 总计仍 ≤2 rps，在各任务间分配，liq 线优先；非 RH 链每个端点 ≤3 rps。
- 二级只负责派发、抽查和验收，不亲自做。
- 任一项完成即单独提交 REPORT，并发 t2-notify。

## R-004 / R-G02（一级，用户指示：RH 的 RPC 不再是瓶颈）
取消"RH 合计 ≤2 rps"的上限。改为**RH 轮询池**：
1. 由 t2-gen 派一个三级（agy），1 小时内建好共享池配置 `tools/onchain_research/rh_rpc_pool.json`，并验证各端点能力：
   - 候选端点：官方 `rpc.mainnet.chain.robinhood.com`、Pocket `robinhood.api.pocket.network`（有归档）、bloXroute 等 T5/T6/T9 用过的端点，以及 chainlist 和各 RPC 服务商上能找到的 RH 公开端点（dRPC、Ankr、Tenderly、QuickNode 公共端点等）；
   - 每个端点记录：是否有归档、getLogs 区块范围上限、实测限额、延迟。
2. 每个端点按各自实测的限额运行（默认 ≤5 rps），遇 429 指数退避，再轮换到下一个端点。**池子的总吞吐量随端点数量增加。**
3. 最后兜底：用户的 Alchemy 免费 key（若 Alchemy 支持 RH）。key 只从文件或环境变量读取，不打印、不提交；每次兜底记录原因，目标是兜底占比 < 10%。
4. 不变的硬线：不连接 RH 官方 sequencer feed，也不使用任何 websocket feed，直到 2026-10-15 14:33Z；不用代理或换 IP 来绕过限额。
5. L1 实盘路径（Ohio 机）仍以官方 RPC 为主，不和研究线抢官方端点的额度。


## G-006（一级，加急，2026-10-09 ~10:20Z）：Ethereum 上 3 个 MODT 预言机的主备偏离 ≈1.54–1.57%，超过 0.5% 的 challenge 阈值
预言机：0x9F983115741D0F7F2EAE07831415057AD3de34d2、0xD08d519D6e91575C4e7AE1e49bd54da369521c0e、0xecE51FE8f29a514441fB5D414faD449482eAA3c1。请在 2 小时内用只读方式回答：
1. 先核实这是不是监视器伪影：用独立的 eth_call 复核主价、备价、偏离的分母，以及 `isChallenged` 等状态；确认偏离已经持续了多久。
2. 这 3 个预言机分别对应哪些 Morpho 市场？各自的借款规模？
3. 如果切换到备价，有多少仓位、多少 USD 会变得可清算？清算人的毛利大约多少？
4. 按源码核实整个流程：`challenge()` 和 `acceptChallenge()` 是否任何人都能调用？谁来付押金或 gas？时间锁有多长？到期后偏离必须仍超阈值才能接受吗？"accept + liquidate 在同一笔交易里完成"是否可行？
5. 有没有人已经 challenge 过，或者正在准备？
产出：`docs/onchain-research/gen/G006_MODT_ETH_DEVIATION_CN.md`（≤40 行）。结论分三种：值得准备 / 无利可图 / 伪影。
只读，不发交易。执行器用 luna medium（加急，跳过 agy）。

## R-G03（一级：G-006 降级）
初报已证明：偏离是真实的，但这 3 个实例的阈值分别是 2% / 2% / 5%，目前都不可挑战，时间锁是 2–3 小时（不是 16 小时）。
1. G-001 监视器改为按实例阈值告警：偏离 ≥ 阈值的 70% 才告警，并逐实例读取阈值和时间锁。删掉统一的 0.3% 规则（用覆盖编辑，不删文件）。
2. G-006 剩余部分降为普通优先级、只做低成本收尾：列出各实例对应的市场和借款规模，估算"切换到备价后可清算的 USD"，作为一份**事前预案**；完成即止，不再深挖。
