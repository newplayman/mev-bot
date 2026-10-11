unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C001-LH1-BIND-R2：L-H1 卖腿口径更正后重算（二级规格更正，不算执行器失败）

上一轮（提交 3f8ccf8b，`ops/t2/liq/REPORT-LH1-BIND.md`）绑定部分**已接受**：3/3 个 V4 池由 trace PoolKey + keccak 绑定（`tools/onchain_research/lh1_trace_poolkey*.py`），保留不改。
需要更正的两点：
1. **卖腿口径（二级规格写窄了）**：清算人拿到 wsNET 后先解包成 NET 再卖。卖腿 = 清算 tx（含 tx.from / tx.to 及其调用的合约）中**把 NET 或 wsNET 卖成 USDG（或 ETH）**的那一跳，主要是 USDG/NET V4 池 `0x0d662a58…db33deb3`（fee 9000，tickSpacing 90，无 hook），以及报告中提到的 9 个 V2 USDG/NET swap。
2. **BalanceDelta 符号读反了**：V4 `PoolManager.swap` 返回的 BalanceDelta 是**调用方视角**：负数 = 调用方付给池子，正数 = 调用方从池子收到。样本 1（tx 0x0239ef38…）amount0(USDG)=+329,987,641、amount1(NET, 9 位精度)=−1,641,752,308 → 调用方**付出 1.64 NET、收到 329.99 USDG = 卖出 NET**，这正是卖腿。V4 Swap 事件（`Swap(bytes32 indexed id, address indexed sender, int128 amount0, int128 amount1, ...)`）的 amount0/amount1 同样是从 swapper 视角（负 = swapper 付出）；用 Swap 事件就按此规则；两处来源对一笔交易必须一致，不一致标 UNKNOWN。写单测锁定这个符号约定（用样本 1 原值）。

GOAL
在 USDG/NET V4 池（以及作为对照的 V2 USDG/NET 池）上，按一级 13:20Z 规格重算 28 笔已核实 wsNET 清算的"预置集中流动性"模拟，给出有数字的结论。

方法（沿用 13:20Z 规格，池子换成卖腿实际所在池）
- 对每笔：识别卖腿（上面的口径）；记卖出量（NET）、所在池、路由占比（V4 vs V2，同一 tx 拆单要分别记）。
- 卖腿池在 T−60 s（约 −528 块）与清算前一块的 slot0（V4 用 StateView `getSlot0(poolId)`）、liquidity、±5% 内 initialized ticks 与 liquidityNet。家庭节点 archive 只覆盖块 ≥约 80,000,000：早于此的块状态取不到就标 UNKNOWN，不得用 latest 替代历史状态。
- 模拟：T−60 s 价格 P（USDG per NET），在 [P×(1−x), P]（x=1/2/5%）预置 $1k/$5k/$20k 单边流动性，持 USDG 一侧（接住卖单）为主；也算持 NET 一侧作为对照。清算人卖单的 V4 部分按我方流动性在区间内占比分成交量（单区间近似，写明）；手续费 = 成交量 × 0.9%；仓位按清算后 10 min（约 +5,280 块）的池价估值，与"持有原始资金不动"比较得净盈亏。V2 路由的卖单我方吃不到，记为漏单。
- 汇总：逐笔 + 每档（中位 / 合计 / 胜率，n<5 标 DEGENERATE）；30 天清算频率（从已有 28 笔的时间分布估，写清分母）；日均净额 = 单次净额中位 × 日均次数。
- 一句话可行性判断（结论为负是可接受的，不要粉饰）。

运行与纪律
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-lh1-bind`（分支 c2liq/lh1-bind，tip 3f8ccf8b）。远端 `ssh d3-111-claude` 目录 `~/mev-research/liq/lh1-bind-c2/`（上一轮你建的，可续用），RPC `http://127.0.0.1:8547`，新鲜度闸门（`eth_syncing==false` 且最新块距今 ≤10 s，否则每 60 s 重试）。`nice -n 10`，单作业 ≤4 GB，≤4 线程；禁止不带过滤的 `ps`/`ps aux`/读 `/proc/*/cmdline`。
- 只读，不发交易，不碰钱包/私钥。禁止删除。数字来自原始数据，不知道写 UNKNOWN，不当 0。
- do NOT use run_in_background / background shells; run everything in the foreground and finish.
- 不要 git push；`git add <具体路径>`，message 以 `liq: LH1 bind r2` 开头。输出 rsync 到 `/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/lh1_bind_c2_r2/`，含 manifest SHA256。

DELIVERABLES
1. 更新工具与测试（新增：BalanceDelta 符号约定单测、卖腿识别单测——卖 NET→USDG 判为卖腿、买 wsNET 不是卖腿）。全部测试通过。
2. 逐笔表 `sell_legs.csv`（tx、块、卖出 NET 量、V4/V2 分量、池、T−60 与清算前 slot0 价）、`scenarios.csv`、`summary.json`。
3. 覆盖更新 `ops/t2/liq/REPORT-LH1-BIND.md` ≤25 行：第一行 `[DONE]`/`[BLOCKED]`；卖腿分布；模拟汇总；日均净额；可行性判断；UNKNOWN 清单。附录：样本 1 的 BalanceDelta 原值与解读。

VALIDATION
- pytest 输出贴报告。抽 2 笔，在附录列卖腿 swap 原始 log（topics/data）与换算后的卖出量、价格。
