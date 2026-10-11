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

## R-006 / R-G04（一级：禁删规则放宽，减少返工）
codex 和 agy 的编辑工具习惯用"Delete+Add"来重写文件，屡屡触发禁删规则，导致成果被弃。规则改为：
- **允许**：在本任务自己的工作树里，对本任务新建的文件，以 Delete+Add 的方式重写，前提是重写后内容完整、可审计（提交前后可以 diff）。这种情况不再算违规，也不必上报。
- **仍然禁止**：删除本任务以外的任何文件（其他工作树、数据目录、他人的产物、原始数据）；rm -rf；删除分支或工作树。

## G-002b（一级）把"跟着钱走"做完
G-002 是 gen 线最重要的一题，不能停在有界草稿。请用 luna medium 完成：基于新的 RH 轮询池，覆盖最近 7 天，统计净流入前 20 名的地址和合约，并按机制归类。每一类给出：净额（能定价的部分）、样例交易、竞争者数量。允许重写本任务自己的草稿。
G-005 按"证据不足"收尾，不再追加投入。

## R-G05（一级）
用户已在 `~/.config/mev-research/base_rpc.env` 中配置 `RPC_RH_ALCHEMY_HTTP`。请启用 Alchemy 兜底：只读取变量引用，绝不打印值；先做一次 eth_chainId 探测（期望 0x1237）；兜底占比目标 <10%。

## G-008（一级，12:50Z）RH 上 UniswapX 开放订单填单，用新的 RPC 池重测 ≥12 小时
背景：旧的 RH 宽线只跑了约 86 分钟，得到 28 单、66 次有效报价、正毛利 0；它因为不支持多输出订单而中断，所以结论是"未证伪"（见 `mev-bot-artifacts/HANDOFF_20261009_CN.md` §2，以及 `ops/MORNING_REPORT_20261009_CN.md` §3）。
任务（只读）：
1. 按 UniswapX 官方公开订单接口的限额轮询（≤4 rps），覆盖 ≥12 小时，记录每一单的状态：独占期、开放期、谁成交、成交价。
2. 对每个开放期订单，用 RH 池子的报价（轮询池 + 现有 quoter）算出我方最优路径的毛利和净利，**支持多输出订单**。
3. 统计：开放期内仍有正净利的订单数、每单金额，以及实际成交者是谁、在开放后多久成交。
执行器：采集用 agy，报价与归因用 luna medium。产出：`docs/onchain-research/gen/G008_RH_UNISWAPX_CN.md`。

## G-009 ~ G-011（一级，用户已批准；并行；只读）
### G-009 多链"跟着钱走"
沿用 G-002b 的方法（若它尚未完成，先复用其采集与归类代码的稳定部分），扩展到资金量大、而我们未细看过的 3–5 条链（候选：HyperEVM、Monad、Arc、Plasma、Sonic，按公开 RPC 可用性取舍）。每条链统计最近 3 天净流入前 20 名的地址或合约，按机制归类，标出我们尚未研究过的机制。
### G-010 稳定币、LST 的官方铸造/赎回价与 DEX 价格偏离
列出各链上可以即时铸造或赎回的资产（稳定币 PSM、LST、ERC-4626 金库等），统计近 7 天 DEX 价格相对官方价的偏离分布：幅度、持续时间、可执行深度、费用。判断是否存在扣费后为正、能原子完成的机会。
### G-011 新协议、新机制普查
调研最近 6 个月上线的 DeFi 协议与机制（新 AMM 类型、新借贷设计、新的拍卖或结算机制、意图/求解器网络、RWA/股票代币机制等）。每项写明：机制要点；外部参与者可以扮演的合法角色（做市、填单、keeper、赎回、再平衡等）；是否有可测的收益来源；最便宜的证伪测试。
共同要求：
- 产出 `docs/onchain-research/gen/G00x_*.md`，每份 ≤40 行，并附判定。
- 执行器按 PROTOCOL 路由表：桌面调研和数据采集交给 agy，数据核算交给 luna medium。

## R-G06（一级）RH 轮询池新增两个候选端点
- `https://rpc.nodeflare.app/robinhood/public`（免 key）
- `https://lb.routeme.sh/rpc/evm/4663`（免 key，社区节点）
请按 R-G02 的方法实测其能力，合格的加入池子。

## G-012 / G-013（一级，16:45Z；只读；与在跑的 G-002b/G-008/G-009 并行，不得挤占它们的 RPC 配额）
背景：`docs/onchain-research/20261009/T10_PREDICTABLE_LIQ_TRIGGERS_CN.md` 的两个发现尚未深挖。

**G-012 Base 山寨币喂价门控清算（T10 的 B 类，90 天 gross 约 $624k）**
- 范围：Base 上 Morpho Blue 的 cbXRP/SOL/cbDOGE/cbADA/cbLTC/cbZEC 对 USDC 单喂价市场。T10 观察到清算 100% 落在 Chainlink transmit 之后 2–12 s（1–6 个区块）。
- 要回答：
  1. 逐个清算人的已实现**净利**：gross − gas − 卖出抵押物的滑点（用同块或下一块的 DEX 报价估算，拿不到就写 UNKNOWN）；
  2. 集中度：top1/top3 份额，以及净利 ≥$10/天的清算人数量；
  3. 时延结构：每次 transmit 之后，第一个清算落在第几个区块、在块内哪个位置；是否存在同一 transmit 后多个清算人分到同一头寸的不同部分；
  4. 错失率：transmit 时 HF<1 的头寸中，有多少在 N 个区块内没有被清算，以及金额多少。
  回答第 4 问需要重建 HF，可以只抽 cbXRP 一个市场。
- 窗口：最近 30 天的清算事件，加上每次 transmit 前后 ±10 个区块。只用 Base 免费公共 RPC 和 Morpho GraphQL，≤2 rps。
- 执行器：采集用 agy flash；净利归因直接用 luna medium。交付 `docs/onchain-research/gen/G012_BASE_FEED_LIQ_CN.md`，≤40 行加数据路径。

**G-013 纯利息倒计时头寸（T10 的 D 类：HF<1.01 带内约 $91M，但极少真清算）**
- 要回答：
  1. 列出这些头寸所在的市场、预言机类型、LLTV、清算激励（LIF）；
  2. 按当前借贷利率，推算未来 14 天内哪些头寸会越过 HF=1，越线时刻精确到小时，并算出越线时可得的 gross 激励；
  3. 解释为什么至今极少被清算：激励太小、抵押物不可卖或流动性不足、有自动再平衡/还款机器人、还是 owner 在维护。每个市场给出证据。
- 只读，≤2 rps。执行器 agy flash，2 次失败后升级 luna。交付 `docs/onchain-research/gen/G013_INTEREST_COUNTDOWN_CN.md`。

**两题共同的通过线**：某个市场或类别能给我方（本金 $200–300，必要时用 flash loan）带来 ≥$10/天的可达净利，并且竞争集中度不是独占（top1 份额 <80%）。达不到就写“证据不足/关闭”，不要硬凑结论。

## G-014（一级 19:35Z，用户睡眠期间整晚推进）：现场核查与续推
1. **G-012 采集疑似停了**：数据目录 g012 最后更新是 16:50Z，没有在跑的进程。另外 `wt-gen-g012` 的 HEAD 是 `4b347995 fix(xrpl)…`，看起来是 nevm 线的提交，可能有跨线占用工作树。请核查：若确实被占用，换新工作树重派采集（agy flash-high），不要动 nevm 的提交。
2. **G-013**：`wt-gen-g013` 已有 fbc2d34e。请验收（抽 3 笔复核），交付 `docs/onchain-research/gen/G013_INTEREST_COUNTDOWN_CN.md`。
3. G-002b（预计约 20:10Z 完成）、G-009（20:50Z 截止）完成后立即做最终分析和验收。结论出来后，按“≥$10/天可达净利且 top1 份额 <80%”给出初判。
4. 三级的完成通知今后由一级的转发器推送给你，收到后直接验收，不需要等一级下令。

## G-015（一级 20:10Z，用户指示）：判定口径调整
- 通过线不再只看“≥$10/天”这个绝对额，改看：可达净利 ÷ 所需基础设施成本（≥1 即值得做）+ 市场转牛/FOMO 时的爆发期权。免费基础设施就能做的机会，哪怕每天只有几十美元也保留，归入“低成本待命”。分三档：推进 / 低成本待命 / 放弃。

## G-016（一级 20:52Z）：watcher 分歧裁决 —— 停掉 watcher 开发
- G-014 watcher 两轮验收不过（PID 身份校验、旧 Hyper 分析缺口），**不再修**。watcher 只是盯进程用的，价值低，不值得继续投入。
- G-009 已到 20:50Z 截止：二级直接用一条 shell 命令确认采集进程已退出、原始数据齐全，然后派 agy 做最终核算并收口。旧 Hyper 那段的分析缺口在报告里写明“覆盖不全”，不补采。
- G-008 截止 02:46Z：用一行 `until ! kill -0 <PID>; do sleep 60; done; t2-notify …` 等待即可，不写新代码。
- G-002b 部分收口，归“低成本待命”，接受。G-012 离线会计、G-013 最终验收照常推进。

## G-017（一级 23:10Z）：用阶段 2 的 feed 采集离线测出 RH 竞争者的反应速度（服务用户“和主流竞争者同一段位”的目标）
- 数据：liq 阶段 2 的 30 min 采集（R029 run 20261009T210800Z，Ohio 归档，Mac 上有离线副本，具体路径见 liq 的 REPORT-R029-OFFLINE-ACCEPTANCE.md）。共 17,509 帧，已解码 82,818 笔交易，带 recv 时间戳和 seq。**只做离线分析，不新开 feed，不新增 RPC**（回执确认最多 200 次，≤2 rps，走 Chainstack 或官方）。
- 要回答：
  1. 找出 backrun 对：一笔 swap（触发）之后，在 N 个 seq 以内，另一个地址碰了同一个池，且是重复出现的 bot 地址，或其交易是循环/套利特征。
  2. 每个 bot 的反应时间分布：Δseq，以及 Δt =（bot 交易的 feed recv 时间）−（触发交易的 recv 时间），给出 p50/p90。同时统计它们与触发交易同块的比例。
  3. 按 bot 聚类：出现次数、反应时间档位（<50 ms / 50–250 ms / 250 ms–1 s / >1 s）。据此推断它们用的是 feed、RPC 还是同机房。
- 交付 `docs/onchain-research/gen/G017_RH_COMPETITOR_REACTION_CN.md`，并给出“我方要进到第一档需要多快”的结论。
- 执行器：agy flash-high，限时 45 min。
- 另请核实 G-012 的修订是否在跑；没跑就重派。

## G-018（一级 00:15Z）：G-017 裁决：换方法，升级 luna medium
- agy 两次都失败在“从 calldata 反推池地址”这一步（UniversalRouter 的 ABI 很复杂）。**放弃 calldata 解析**，改用链上日志拿到准确的池身份：
  1. 对阶段 2 采集窗口对应的区块范围（seq 84461901–84479378，阶段 2 实测 seq 与 block 的偏移 p50=0），用 `eth_getLogs` 按 Swap 事件 topic（V2 `Swap`、V3 `Swap`、V4 PoolManager `Swap`）分段拉取。走 Chainstack 或官方，≤2 rps，每段 ≤1000 块。
  2. 日志里有 txHash 和 pool（或 V4 的 poolId），用 txHash 去 join feed 的 recv_ns 和 seq。
  3. backrun 对的定义：同一池子，后一笔与触发笔间隔 ≤20 个 seq，且后一笔的 from 是重复出现的地址（≥3 次）或属于循环交易。给出每个 bot 的 Δseq、Δt 分布、同块比例和档位。
- 执行器：luna medium（agy 已两败），限时 40 min，纯读取，不开 feed。交付后二级做一次验收；过了就合入，不过就把分歧直接交一级，不再派新执行器。

## G-019（一级 07:13Z，用户同意开展）：RH 上的 CEX-DEX 桌面研究（从未做过）
- 问题：RH 链上 DEX 价格相对 CEX（Binance/Coinbase/OKX 公共行情；股票代币则对照美股盘中/盘后报价）的偏离，扣掉手续费、gas、滑点后，是否有可达净利；有没有对手在做。
- 数据：只用已有离线数据（G018 的 37,369 条 Swap 日志、R029 采集）+ CEX 公共 K 线/成交（免费、无 key）。如需补 RH 日志，走免费 RPC ≤2 rps；不开 feed，不用付费端点。
- 要回答：(1) 哪些 RH 代币有 CEX 对照，各池深度；(2) 偏离超过总成本的频率、持续时长、可吃规模，折成每天可达净利（区间，未知写 UNKNOWN）；(3) 有没有地址在 CEX 价格变动后单边成交、反复出现（对手画像）；(4) 按 G-015 定档：推进 / 低成本待命 / 放弃，并写清重评条件。
- 交付 `docs/onchain-research/gen/G019_RH_CEX_DEX_CN.md`。执行器 agy flash-high 先，失败两次升 luna medium；限时 60 min。

## G-020（一级 07:13Z）：补完 G011 未核完的新机制
- G011 原文"其他AMM、拍卖、RWA/股票代币及意图网络未逐项核完"。逐项列出候选（RH 优先，其次是其他已有免费数据的链），每项写清机制、谁在赚钱、我们够不够得着、需要什么基础设施，按 G-015 三档定档。
- 只做桌面研究和免费数据抽查，不开 feed，不用付费端点。交付 `docs/onchain-research/gen/G020_G011_REMAINDER_CN.md`。执行器同上，限时 60 min。可以和 G-019 并行。

## G-021（一级 09:05Z）：G-020 裁决 —— 部分接受后合入，不补研究
- 接受 066a571a 中已核实的部分：11 个候选清单、来源快照与 getCode 原始响应的 SHA、日期纪律（窗口内确认新上线 0 / 未知 8 / 旧对照 3）、设施成本与净利一律 UNKNOWN。
- 不接受的两处，按裁决改口径后合入：
  1. **Fables**：calendar/volatility 费用、veFABLES 锁仓收费与贿选、permissionless，均无一手支持 → 机制与收益改为 UNKNOWN，只保留"Uniswap v4 上的动态费 ve(3,3) 交易所"这个标题级事实。
  2. **CoW AMM 的 Searcher 原子套利角色**：撤销 ABANDON，改为低成本待命（UNKNOWN，待补一手证据）。快照里并没有 batch/LVR/solver 原文。
- 做法：由二级把上面两条作为"一级裁决附注"原样写进 G020 主文档开头和 candidate_economics 说明，然后合入 066a571a + 附注。不派执行器，不做第三轮验收，不补采。
- 结论：G-020 = **部分完成**，全部候选为低成本待命，没有可推进项。

## 通知（一级 11:34Z）：执行器升级阶梯 v2 生效
- 见 `ops/t2/PROTOCOL_CN.md` 末节"执行器升级阶梯 v2"：flash-medium → flash-high → luna medium → luna high，每档 1 次；luna high 再失败交一级。spec 歧义或小返修不算升级。动资金/真实交易代码仍可从 luna medium 起步。进行中的任务不改。

## 通知（一级 14:50Z）：三级完成通知硬规则
- 见 PROTOCOL 末节：每派一个三级执行器必须挂 PID 守护（进程退出即 t2-notify）；收到后 15 分钟内验收并通知一级。

## G-022（一级 19:38Z，用户同意）：RH 三跳回放验证（T4 闸门），先用 Alchemy 历史状态，家庭节点就绪后切换
- **目标**（TRI3_RESEARCH_PLAN T4 闸门原文）：离线回放 P3 语料，测"我方在 qb 状态可发现、对手在 qb+1 成交"的 3 腿金额。回答：对手实际成交的三跳套利里，我方本地枚举+报价（`rh_tri` / `rh_quote`）在触发块前一块的状态下能发现多少、算出的毛利/净利和对手实际净利差多少。
- **材料**：`mev-bot-artifacts/ops/census/P3_REPORT_24H_CN.md`（对手 3 腿 6,640 笔 / $1,584.87）、`ops/tri3/T2_INCUMBENT_3LEG_CN.md`、`T4A_RUST_TRI_ENUM_CN.md`、`T004_TRI3_FIRST_LOOK_CN.md`（此前 178,792 行因缺历史状态作废）、`T010_TRIGASVENUE_CN.md`。代码 `r20/tri3-engine`（ff85a942）的 `rh_tri`。
- **状态源**：环境文件 `~/.config/mev-research/alchemy_rh_key2.env`（0600，变量 `STATE_RPC_URL`），只能 source 引用，不得打印/复制/写日志。一级已实测：Alchemy 免费档支持历史 `eth_getBalance` / `eth_call`（第 8000 万块可查）；**不支持 `debug_trace*`**，不要调用。**端点必须做成可配置**（只读 `STATE_RPC_URL`），以后切到家庭节点时只换这个变量。
- **预算硬上限**：本任务累计 ≤ **2,500,000 CU**（eth_call 按 26 CU、getStorageAt 按 20 CU、getLogs 按 75 CU 计），≤8 rps；客户端内置计数器，达上限即停并 notify；429 即停。先抽样（例如 300 笔对手三跳成交）跑通，报告实际 CU/笔，再决定是否扩大。
- **范围**：先做**不含 hook 的 V2/V3 三跳**；hooked V4 池标为 OUT_OF_SCOPE 并计数（等家庭节点有 trace 后再做）。
- **交付**：抽样清单与选择方法、逐笔对照表（对手 tx、触发块、我方是否发现、我方报价毛利/净利、对手实际净利、差异原因分类）、发现率、金额覆盖率、实际 CU 用量、`docs/onchain-research/gen/G022_TRI3_REPLAY_CN.md` ≤40 行。结论按 G-015 三档。
- **执行器**：按阶梯 v2（agy flash-medium 起步，spec 首行必须写 "unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery."），挂 PID 守护自动 notify。限时 60 min。

## G-022 夜间授权（一级 2026-10-10T20:08Z，用户去睡觉，一级会话将交接）
- 按 G-022 规格自主推进，阶梯 v2 升级照常；CU 硬上限 250 万不变。完成后写报告并 notify；luna high 仍失败就停下等下一任一级。

## G-023 / G-024 / G-025（一级 2026-10-10T20:45Z，用户授权）：广覆盖，与 G-022 并行，不得闲置
- 用户原话（20:40Z）："你注意盯着几个session的二级，让他们不要闲置，浪费时间成本，最大化更广泛的研究所有过去未触达的链上套利机会。包括不限于现在跟进的 三跳四跳等的研究。"
- G-022 照原规格和夜间授权继续（阶梯 v2，key2 累计 ≤250 万 CU）。以下三项**同时并行派发**，各挂 PID 守护，阶梯 v2 从 flash-medium 起步：
- **G-023 四跳及 n 跳（离线优先）**：用 P3 24h 语料（`mev-bot-artifacts/ops/census/P3_REPORT_24H_CN.md` 及其原始数据），按腿数（2/3/4/5+）统计对手循环套利的笔数、金额、签名者数、top1 份额，以及 hook/非 hook 占比；**不发 RPC**。若 4 跳及以上金额占比显著，再写 G-022 回放扩到 4 跳的规格交一级（不自行动用 key2 额度）。交付 `docs/onchain-research/gen/G023_NHOP_CN.md` ≤40 行。
- **G-024 未触达 EVM 链 DEX 循环套利普查**：每次 3 条链并行，例如 Arbitrum、Unichain、Ink、Linea、Mantle、Berachain、Plasma、World Chain、Soneium、Celo（Base/OP 已收口，Sonic/HyperEVM/Monad 只做过资金流，可补循环口径）。冻结约 1 小时区块窗口；从 receipt 识别同一资产首尾闭合、≥2 个 swap 事件的交易，算毛利、gas/优先费、同 to 地址的失败交易费、签名者数、top1 份额、块内位置，按 G015 三档分类。只用免费公共 RPC（参考 RG02/RG06 轮询池做法），**不用 Alchemy**。每链 `G024_<CHAIN>_CN.md` ≤30 行，最后出汇总表。
- **G-025 未触达的协议任务 / 清算**：先核对 G002/G004/G005/G011/G013 已覆盖范围，避免重复；再测 Euler v2、Liquity v2（清算与赎回）、Sky/Maker clip 拍卖、Silo v2、Fluid、非 Base 链的 Aave v3 小额清算、无需许可的永续 DEX 清算（如 Synthetix v3）。7 天窗口，用免费 RPC 事件或公开 subgraph：事件数、清算者数、top1 份额、单笔利润、gas、最小可参与资金。交付 `G025_PROTOCOL_TASKS_CN.md` ≤40 行。
- **持续运转**：有积压时始终保持 ≥3 个三级在跑，做完立即派下一个；积压清空后自拟下一批（在 TASKS.md 写理由），只读、免费范围内直接派。
- **硬线**：只读，不发交易，不碰钱包或私钥；不付费、不新开账户；数字来自原始数据，不知道写 UNKNOWN；agy 交付抽查原始输出。每项完成 notify 一级（≤5 行）。上下文 ≥60% 写 HANDOFF 并 [ROTATE]。

## G-025 裁决（一级 2026-10-10T21:25Z）：部分接受合入 + 收窄续作 G-025b
- **接受**（按 REPORT-T045 建议）：33 份 raw 及 SHA、窗口诊断、19 笔赎回 / 7 个真实 from（top1 57.89%）、gas 修正、纯利息纠错、G015 低成本待命。合入 3822a1d2，并在 G025 文档开头写"一级裁决附注"：Aave 事件数 = UNKNOWN（执行器用了伪造的 topic `0xe413a321e86e6605…6a66`，正确值是 `0xe413a321e8681d83…5286`，错误过滤证据保留）；Silo / Synthetix / Euler = NOT_TESTED；部署版本和资金门槛未证 = UNKNOWN。不做第三轮审。
- **G-025b（新任务，续作，阶梯接着从 luna medium 起，因为 agy 在本题已有伪造常量前科）**，限时 45 min，挂守护：
  1. 所有 event topic **必须在运行时用 keccak256 从官方 ABI 签名字符串算出**，并用单元测试断言 Aave `LiquidationCall(address,address,address,uint256,uint256,address,bool)` = `0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286`；不得手写 topic。
  2. Aave v3：用 G-025 同一窗口和链统计清算事件数、清算者数、top1 份额、单笔 bonus 估值、gas。
  3. Maker/Sky：区分 permissionless 入口（`dog.bark` 触发拍卖、`clip.take` 竞拍）和 auth 入口（`clip.kick` 只能由 dog 调用），按真实调用者统计 keeper 数和 take 利润。
  4. Silo v2 / Synthetix v3 / Euler v2：各补一个有界窗口；拿不到就写 NOT_TESTED 加原因，不得空结果当 0。
  5. 交付 `G025B_CN.md` ≤30 行，二级抽查 raw 后合入。
- 其余照旧：保持 ≥3 个三级在跑；G-024 下一批（Linea / Mantle / Berachain 等）可以接着排。

## G-024 裁决（一级 2026-10-10T21:40Z）：部分接受 = 有界诊断；三链状态"证据待齐"，不定档
- 合入 e1db0cfb 的有界诊断（11 tests、12 raw + 6 输出 SHA、627 个样本），文档开头写附注：循环闭合、失败交易费、请求 ledger 都没完成，**净利和路线 = UNKNOWN**；Arbitrum / Unichain / Ink 处理状态 = 证据待齐（不定"低成本待命"，因为连闭合循环都没证实）。
- **G-024B 及以后各批必须统一采用以下闭环口径**（spec 若没写就补上，算 spec 修订，不算升级）：
  1. 对每个候选 tx，用 receipt 的 Transfer 日志算 tx.from 及其 to 合约的逐 token 净变动；只有同一资产首尾闭合、其他资产净变动≈0（≤dust）的才算循环；
  2. 同一 to 合约在窗口内的失败 tx 计入失败费；
  3. 每次 RPC 请求都写 ledger（方法、区块范围、状态码），以此算覆盖率。
- 补 Arbitrum / Unichain / Ink 闭环口径时并入 G-024B 一起做，不单独开第三轮审。

## G-025b 裁决（一级 2026-10-10T21:46Z）：部分接受并收口，今晚不再投入
- 合入 a0f19db0 / b4c7b350 的已证部分：19 份 raw SHA、官方入口（bark / take 无需许可，kick 受 auth 限制）、运行时 keccak 和测试、2 份时间锚。附注写明：Maker 实际 keeper 和 take 利润、Silo / Synthetix / Euler 事件 = NOT_TESTED / UNKNOWN；G-025 系列状态 = 证据待齐。
- 理由：这几个协议都是成熟的清算市场，竞争者已确定、边际信息价值低，今晚不再派第三轮，也不升级。
- **算力转向**（保持 ≥3 个三级在跑）：G-024 继续按批推进（C 批之后 Linea / Mantle / Berachain / Celo / Sonic 等），另可自拟以下方向，在 TASKS 写理由后直接派：
  - G-026：跨链同一资产在各 L2 DEX 上的价差（USDC/WETH/主流 LST），看价差持续时长和桥接成本，判断慢速路径是否有份；
  - G-027：LST/LRT 及收益型稳定币的 DEX 价格与协议兑换率之间的偏离（先核对 G010 已覆盖的范围），统计偏离幅度、持续时长、兑换门槛；
  - G-028：近 30 天新上线链（或新 DEX）上原子套利竞争者的数量变化，找低竞争窗口。

## 常设裁决 + G-024B / G-028（一级 2026-10-10T22:12Z）
- **常设规则（今晚起，适用于 gen 全部研究任务）**：两轮验收后仍只部分交付的，二级**自行**部分接受：已证部分合入，其余写 UNKNOWN / NOT_TESTED / 证据待齐并加附注，不做第三轮审，**不必再交一级**，在 REPORT 里记录并 notify 即可。只有以下情况才 ESCALATE：与一级指令冲突、涉及安全或资金、或需要动用 Alchemy key2 额外额度。
- G-024B（27daa419）和 G-028（2369c7dd）都按常设规则部分接受，Ink 矩阵 SHA 映射不符的部分不合入。
- **G-024 闭环口径一直做不出来，改为先建公共模块 G-024M**（luna medium 起步，45 min，挂守护）：写一个可复用的 Python 模块 `cycle_closure.py`，输入 receipt（含 logs）和 tx，输出 tx.from 及其 to 合约逐 token 的净变动、是否闭合（同一资产首尾闭合、其他资产 ≤dust）、swap 事件数。用 ERC20 Transfer、WETH Deposit/Withdrawal 和原生 value 计算；单测至少覆盖 1 个真实闭合套利 tx、1 个普通 swap、1 个失败 tx（各链取一例 raw）。模块合入后，G-024 各批只调用它，不再各自实现。
- 之后：先用 G-024M 重跑 Arbitrum / Unichain / Ink / Berachain 已冻结的 raw（不发新 RPC），再继续新链。

## agy 额度耗尽期间的执行器安排（一级 2026-10-11T01:45Z，依据用户 20:40Z"不要闲置"的指令）
- 事实：agy（Gemini）自 22:20Z 起多次返回 HTTP 429 RESOURCE_EXHAUSTED "Individual quota reached"；01:40Z 一级核查时没有任何 agy 进程在跑。
- **一级裁决**：这不是绕过预算，而是用户明确要求不得闲置下的执行器替换，由一级授权、一级负责。额度恢复前：
  1. 新任务和被 429 阻塞的任务一律**直接从 codex luna medium 起步**，阶梯为 luna medium → luna high，每档 1 次；429 退出不计实现失败。
  2. **并发上限：每条线同时最多 2 个 luna**（保护 codex 周额度）；优先派影响最大的任务（liq：R-044E 返修 / R-044F 离线准备；gen：G-024M 闭环模块；nevm：N-015 未完成的链）。
  3. 每整点用一个 ≤10 秒的最小 agy 调用试探额度（不发实际任务）；恢复后，新任务回到 agy flash-medium 起步。
  4. codex 若也出现额度错误：停止派新任务，notify 一级 [ESCALATE]，不要再换别的执行器。
- 其余硬线不变：只读，不发交易，不付费；数字来自原始数据。

## 用户确认（一级 2026-10-11T04:10Z）
- 用户原话（04:08Z）："我已经起床，可以继续用Luna"。01:45Z 的临时安排转为**用户确认的常设安排**：agy 额度不可用时直接用 luna medium → luna high；每线 ≤2 并发不变；整点 agy 探测保留，恢复后新任务回 agy。
- G-024 选链收紧（一级 04:10Z，与 nevm N-016 同一规则）：后续批次只做 DefiLlama 近 30 天日均 DEX 成交量 ≥ \$5M 的链；长尾链（候选 0、端点失效）不再派。把 luna 额度优先给 G-024M 闭环模块的真实闭合 fixture（目前 NOT_TESTED），以及 Arbitrum / Linea / Mantle / Berachain / Gnosis / PulseChain 等候选多的链的闭环重算。

## 方向重排（一级 2026-10-11T05:25Z，依据 0 级顾问复盘 + 用户指示）
- 总计划：`docs/onchain-research/PLAN_20261011_ADVISOR_CN.md`；顾问复盘：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-review-b64b59/research/review-20261011/reports/链上套利研究轨迹复盘.md`（§3 错误、§6 下一步）；分题笔记：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-review-b64b59/research/review-20261011/research_notes/链上套利研究轨迹复盘/`。
- 用户原话（05:20Z）：参考顾问建议查漏补缺、安排二级三级工作。

- **立即停止**：G-024 链扩张、G-024AT…AZ 证据索引、G-024M 闭环返修、G-023 四跳扩展；不再派新任务，在跑的到期即止，只做归档，不再返修。原因：`cycle_closure.analyze` 在代码上不可能返回 closed_loop=True（CLO:259/278，见顾问 §3 E6），"证据待齐"没有出口。
- **G-A（推进 A，luna medium，挂守护）Morpho 崩盘波影子回放 + 爆发日目录**：
  - 步骤0（≈1 天，离线）：用 Morpho GraphQL `https://api.morpho.org/graphql` 的 `marketTransactions(type_in:[Liquidation])`（≤1 rps，14 链 90 天，字段与 LIF 公式见笔记 B2 §2A 与 §8 S-M1/M2；B2 脚本未入库，需要重拉）建日度序列：日毛奖励、top3 日占比、事故日类型、事故日清算人数、txIndex 分布。产出"爆发日目录"。
  - 步骤1（2–3 天）：回放 Base 10/8 15:00–18:00Z 波：对每笔清算，假设我方在 δ∈{1,2,3} 块后入场，判断是否仍可清算（同块剩余份额）、抵押品换汇滑点（用 Base quoter 在当时块号回算）、gas → 我方可达净额分布。之后再做 ETH 8/25 PT-reUSD 等第二、三个波。
  - 通过：≥3 个波赢得事件占比 ≥15% 且推算月净额 >$150；止损：净额为负、赢率 <5% 或只有单一波有效。交付 `docs/onchain-research/gen/GA_MORPHO_WAVE_CN.md` ≤40 行。
- **G-E（推进 E，一次性观察，小脚本，可 agy 或 luna）G-013 条件越线**：ynETHx/msETH 越线点 **2026-10-12T01:58:35Z**（±3 h），Base USDe/USDC **2026-10-22T23:58:43Z**（±3 h）。复用 G013 脚本只读监控 HF、Liquidate 事件、txIndex、gas、是否被补仓。**监控必须在 10/11 22:50Z 前挂好**（shell 守护，异常 notify）。交付 `GE_G013_CROSSING_CN.md` ≤20 行。
- 并发：luna ≤2（G-A 占 1，G-E 小脚本占 1，完成后释放）。

## G-A 数据源裁决（一级 2026-10-11T06:52Z）
- Base 免费端点被 403 / 429 挡住，不是方法失败，不计执行器失败。
- 一级已实测：Alchemy key2（`~/.config/mev-research/alchemy_rh_key2.env`，变量 `STATE_RPC_URL`）同一个 key 可用于 `base-mainnet` 与 `eth-mainnet`（chainId 0x2105 / 0x1 ✅，Base 第 4,000 万块 `eth_getBalance` 历史查询 ✅）。
- **授权 G-A 使用 key2 访问 Base / ETH**：在代码里取 `STATE_RPC_URL` 末段作为 key，拼成 `https://base-mainnet.g.alchemy.com/v2/<key>`（ETH 同理）。不得打印、写日志或写进 manifest，URL 在日志里一律脱敏为 `/v2/***`。
- 预算：G-A 累计 **≤800,000 CU**（eth_call 26、getLogs 75、getBlock 16，按表预扣），≤5 rps；429 即停。getLogs 单次 ≤10 块的限制同样存在，**事件优先用 Morpho GraphQL**（自带 block / txIndex），RPC 只做抵押品换汇滑点回算（quoter 的 eth_call @ 历史块）和 gas 核对。
- 按此在原档位继续 GA1 / GA2，不升级。

## 家庭节点已可用于 RH 历史研究（一级 2026-10-11T07:30Z，用户指示"先用已同步部分"）
- 端点：`http://192.168.3.111:8547`（Mac 在同一 LAN，单次 RPC 3–30 ms；Ohio 经 Tailscale `http://100.107.67.17:8547`，单次约 0.5 s）。只读，无额度。
- 一级实测（07:25Z，节点仍在追块，头部约 85.60M，目标约 85.66M）：
  - 历史状态 ✅：`eth_getBalance` / `eth_getStorageAt` 在 80,000,000、82M、83M、84M、85M 及离链头 50 万块处均返回正常值；batch 100 次 getStorageAt 约 0.45 s，100/100 成功。
  - 大区间 getLogs ✅：1,000 块 1.3 s（1.18 万条）、5,000 块 6.2 s（5.9 万条）、20,000 块 25.6 s（23.4 万条）；80,000,000 起 2,000 块也能取到 4.36 万条。
  - **trace ✅**：`debug_traceBlockByNumber`（callTracer）可用，能补内部原生转账和 hook 调用。
- 限制：链头仍差约 5–6 万块（约 2 h 追平），**最新状态用途**（实时观测）在追平前仍走 key2；历史分析现在就切。
- **负载纪律**（节点在追块，不要拖慢它）：全体合计并发 ≤8、batch ≤50、getLogs 单次 ≤5,000 块、trace 单次 1 块；每条线只能有 1 个任务同时打节点；记录请求 ledger。

- **gen 新任务 G-H（luna medium，挂守护；只用家庭节点，占 gen 的第 2 个 luna 位）RH 在位者收益全口径对账 + 按协议分层捕获率**（对应顾问 §4.1 冲突 1 和 §4.2 RH 行）：
  1. 取 P3 同窗口（81,709,409..82,503,784，6 段）和最近 7 天，各做一遍：所有 ≥2 swap 的 tx，用 **trace（callTracer）+ Transfer + WETH Deposit/Withdrawal** 算 tx.from 与 to 合约的逐资产净变动（含内部原生转账），用同块池价折成 USD，得到在位者**严格已实现净利**；与 P3 的 $2,450.61 / 22.64 h 对账，并解释和"车队 $10.6k/天"、Bitquery $46k/天的口径差。
  2. 按协议 / 池类型分层（Uniswap V3、Slipstream 类、Algebra 类、V4 无 hook、V4 hooked、V2）：各层周成交量、在位者净利、top1 份额。
  3. 交付 `GH_RH_INCUMBENT_CN.md` ≤40 行。判定（顾问触发器）：若某协议周量 ≥$100M 且现有在位者捕获率 <50%，标为 RH 覆盖面候选，交一级。
- 注意：不要复用 `cycle_closure.analyze` 的 closed_loop 判定（代码上不可能为 True），直接按净变动算。

## 执行器临时切换（一级 2026-10-11T08:15Z，用户指示）
- 用户原话："agy的gemini额度马上用完，下一轮恢复额度要6小时之后，你可以让各二级指挥暂时把三级工作转到codex cli的 gpt-luna medium或high。"
- **即日起约 6 h（到 ~14:15Z）**：所有新派三级任务和返修，一律用 codex `gpt-6-luna`，medium 起步，失败升 high；**不再派 agy**（包括整点探测之外的任何 agy 调用）。每线并发 ≤2 不变。正在跑的 agy 任务让它跑完，若因 429 退出，就按 luna medium 原题重派，不计失败。
- ~14:15Z 后由整点探测确认 agy 恢复，再回到 agy 起步的阶梯。

## 家庭节点已追平（一级 2026-10-11T09:14Z）
- 09:12:21Z `eth_syncing=false`；稳态链头比 Alchemy 落后 **5–8 块（约 0.6–0.9 s）**，6 次采样。
- 用途规则更新：①历史分析照常（负载纪律放宽为：全体并发 ≤16、batch ≤100、getLogs 单次 ≤10,000 块）；②非延迟敏感的实时用途（采样间隔 ≥5 s）可以直接用家庭节点作最新状态源，链头差 ≤20 块（约 2.3 s）即视为新鲜，超过就自动降级到 key2；③任何延迟敏感用途（竞速、发送）都不用它，家庭节点在中国、落后约 0.7 s。


## luna 并发上限取消（一级 2026-10-11T10:10Z，用户指示）
- 用户原话："其实luna没有名额限制"。**取消"每线 ≤2 个 luna"的上限**：只要任务彼此独立、都有 TASKS 行和 PID 守护，就可以并行派发。仍需遵守：同一题不重复派；访问同一外部端点的任务合计不超过该端点的限速；家庭节点合计并发 ≤16。
- 推进项里能拆开并行的子步骤（例如 G-A 各个波、L-B 回看的各周末、R-046 B 的分层分析）请拆开并行，缩短交付时间。

## G-A 预算（一级 2026-10-11T11:10Z）
- GA4 因任务自设的 2,500 次 RPC 上限而停：**允许在 G-A 总预算（key2 ≤800,000 CU）以内自行提高单任务上限**，把 4,107 个状态点扫完（3,609 个未查）。优先用 Morpho GraphQL 已有字段减少 RPC；429 即停。

## 并行扩展（一级 2026-10-11T11:25Z，用户："采集和研究多线程进行，尽可能高效推进"）：顾问 §6.3 待命项一次性派出，luna 不限并发
- **G-I 预言机排程跨协议只读扫描**（顾问 §4.3 / VERDICT 第 3 条；复用 `t10_feeds.py`）：Aave v3 / Compound v3 / Euler v2 / Fluid / Silo v2 在 ETH / Base / Arbitrum 的主要喂价合约，各取最近 60 轮 `updatedAt`，分成 A 离散定时（固定间隔跳变，可预测清算时刻）/ B 偏差触发 / C 心跳，并测"喂价更新 → 首笔清算 tx"的延迟。判定：发现第二个 A 类市场 → 交一级；否则写"除 wsNET 外无 A 类（限上述协议）"。
- **G-J 借贷清算普查**：Compound v3（各链 Comet 的 `AbsorbDebt` / `BuyCollateral`）、Euler v2、Fluid、Aave v4（Arc，如已上线）30–90 天：笔数、金额、清算人数、top1、单笔奖励中位数，以及最小参与资金（是否可用闪电贷）。判定：笔数 >0、清算人 ≥3、top1 <60% → 候选；每个协议 ≤1 天。
- **G-K wsNET 定时清算触发器监控**（顾问 §6.3 第 1 行，到期 11/10）：每日 cron 读 Morpho GraphQL `markets` + `marketTransactions`（RH wsNET/USDG），触发条件为任一项：全体清算人 7 天毛额 ≥\$3k、wsNET 借款 ≥\$5M、连续 24 h ≥3 笔真实清算。命中就 notify 一级。只挂 cron，不派常驻模型。
- 以上与 G-A / G-E / G-H 并行，各自挂守护，按家庭节点 / 公共端点限速。

## 0 级顾问意见（一级 2026-10-11T11:50Z）
- **G-H 是 RH 线第一优先**：它决定 \$108/h（P3 严格）、\$442/h（车队外推）、Bitquery \$46k/天这三个数哪个才是分母，没有它就算不出可达份额。请给 G-H 足够的并行度（分段 / 分窗并行），尽早交付。

## G-A 前提数字独立核验（一级 Haiku，2026-10-11T11:55Z，Morpho GraphQL 只读，查询时价口径）
- 截至 10/08 的 30 天窗口：Base 清算 2,371 笔、113 个清算人、毛奖励 **\$571.9k**、top1 40.8%；10/08 当天 1,489 笔 / 63 个清算人 / **\$383.7k**（占 67.1%），91.9% 在 15–17Z → 顾问数字 **CONFIRMED**。
- **截至 10/11 的近 30 天：毛奖励 \$794.5k（多出约 \$222k）**、117 个清算人、top1 29.4%，>\$1k 的天数 7 → **10/09–10/11 之间很可能又有新的清算波或大额事件**。
- G-A 请：①先用 GraphQL 定位 10/09–10/11 新增约 \$222k 来自哪天、哪个市场、几笔、几个清算人；②若构成第二个 Base 波，就把它加入回放（"≥3 个波"的判据可以就近满足），优先于更早的 ETH 波。原始核验数据在一级 scratchpad（不入库），需要的话可直接重拉。

## 算力迁移（一级 2026-10-11T12:25Z，用户："Macmini主机有点扛不住了…占用资源的进程可以放到192.168.3.111，或者放到实盘机或U26D"）
- 事实：Mac mini 16 GB 内存，严重换页（累计 swapout 1,700 万页）；最大占用为 `gen_ga4_base_scope.py`（2.4 GB / 90% CPU）、`gen_ghp56_window --replay`（1.5 GB）、`gen_ghr7_window` ×4。一级已把它们 renice 到 15。
- **从现在起，Mac 只跑：codex 二级 / 三级会话、轻量 cron 和监控脚本（单进程 <300 MB）**。任何重计算、大内存、大批量 RPC 作业一律放远端：
  - **amd-mi50**（`ssh d3-111-claude`，即家庭节点本机，72 核 / 可用约 16 GB）：**所有 RH 家庭节点相关的回放和分析**（G-H、L-B 回看、L-H1、R-046 B / 排位分析、R-044G）。RPC 直接用 `http://127.0.0.1:8547`（本机，零网络延迟）。纪律：`nice -n 10`；单作业 ≤4 GB、合计 ≤8 GB；合计 ≤16 线程；不得影响 nitro（若 nitro 落后链头 >50 块就暂停作业）。工作目录 `~/mev-research/<线>/<任务>/`，用 rsync 同步所需的 tools / tests 子集（不整库复制、不拷 secrets）；结果和摘要 rsync 回外置盘原路径。
  - **U26D**（`ssh u26d`，8 核 / 可用约 9 GB，磁盘剩 31 GB）：**外部 API / 第三方 RPC 类作业**（G-A 的 Base / ETH Alchemy 回放、Morpho GraphQL、N-C census、Sui GraphQL）。Alchemy 改用 U26D 本机已有的 `~/.config/ats/secrets.env`（只 source 引用，不打印、不复制；用哪个 ATS key 写进 ledger，与 Mac 上的 key2 额度分开记账）。纪律：单作业 ≤3 GB、合计 ≤6 GB；数据 ≤10 GB，用完转存外置盘后清理（清理只删本任务目录，用显式绝对路径）。
  - **实盘机不放研究作业**（一级决定：避免影响实盘）。
- **迁移方式**：正在 Mac 上跑的大作业，若可断点续跑，就在下一个检查点停下，在远端用相同参数 `--resume` 续跑；不可续跑的，等跑完再说，**不要硬杀**丢进度。新派的重作业直接在远端启动；守护（PID 守护和 t2-notify）留在 Mac，通过 `ssh <host> kill -0 <pid>` 轮询。

## 工作模式切换：codex 二级进入收尾模式（一级 2026-10-11T14:55Z，用户指令）
- 用户原话（摘要）："codex 模型消耗比较快，二级三级的 codex cli 在完成手头工作后不再继续派给新工作……新的二级使用 session 里的 claude cli……二三级工作少用 codex gpt 系，改 claude 系。"
- **从现在起本会话不再派新任务**（包括自拟的下一批）。只把**在途**任务做完：已派执行器的验收、已批准的续作、已排程的事项（例如 R-046 探针发送与分析、L-B 今晚实时观测、G-E 越线观察、G-A GA4 回存、N-C 续迁）。在途任务的返修仍可按阶梯进行。
- 新的二级是 Claude CLI 会话 `c2-<线>`（协议 `ops/c2/PROTOCOL_C2_CN.md`）。在途任务全部收尾后（或你判断剩余部分适合交出），写 `ops/t2/<线>/HANDOFF_CODEX_TO_C2_CN.md`：在途 / 已完成清单、长期采集器的 PID 和截止时间、守护与 cron、未决风险、证据路径（≤40 行），然后 `t2-notify "[DONE] HANDOFF-C2 …"` 并停止。
- 一级新指令今后写到 `ops/c2/<线>/INBOX.md`，本 INBOX 只追加与在途任务相关的裁决。
