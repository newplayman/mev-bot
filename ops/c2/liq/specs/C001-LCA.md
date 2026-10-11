unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C001-LCA：RH 新股票代币上线窗口历史扫描（重做版，只读）

GOAL
对最近 30 天在 RH 上新上线的股票代币，统计上线后 72 h 内：池数、池间最大价差及持续时间、最先套平价差的地址。判定：上线窗口池间价差持续 >1 h 且套平者 ≥3 家 → 候选。交付 `ops/t2/liq/REPORT-LC-A2.md`（≤25 行）+ 数据。

为什么重做
旧实现（`wt-liq-lc-a-1125`，只读参考，**不要改它的文件**）走"先找官方 factory 注册表 → 再按 factory 扫事件"，因公共 registry 闸门要求 VERIFIED_MANIFEST 而把主链池全部误拒，30 天只扫了 3.2%。本版改为**按代币地址做 topic 过滤**，绑定靠链上自洽校验，不依赖任何注册表。

方法
1. 代币清单：RH 官方 `GET https://api.robinhood.com/rhj/assets`（≤1 req/s，只调 1–3 次）取全部股票代币地址与 multiplier；也可复用 LC-B 冻结包 `/Volumes/My Passport/Local-Migrations/codex-t2/lc-b-20261011/frozen-pkg-lc-b-v4/` 里的 baseline assets（读，不改）。上线时刻 = 该代币合约首次 Transfer（from=0x0）所在块的时间戳（用 getLogs + topic 过滤找最早一条）。只保留上线时刻在最近 30 天内的代币；更早的列入"老代币"计数。
2. 找池（对每个新代币 X，topic 过滤，不限 emitter）：
   - V3 类 `PoolCreated(address indexed token0, address indexed token1, uint24 indexed fee, int24, address)`：topic1==X 或 topic2==X 各查一遍。
   - V2 类 `PairCreated(address indexed token0, address indexed token1, address, uint256)`：同上。
   - V4 `Initialize(bytes32 indexed id, address indexed currency0, address indexed currency1, ...)`：topic2==X 或 topic3==X。
   - 如有 Algebra 类 `Pool(address indexed token0, address indexed token1, address pool)` 也查。
   - 绑定校验（每个池都做）：对池地址 eth_call `factory()`、`token0()`、`token1()`，要求 factory()==事件 emitter 且 token 对一致 → `BOUND_ONCHAIN`；不一致或调用失败 → `UNBOUND`（单列，不进价差计算）。V4 以 PoolManager emitter + poolId 为键，记 hooks 地址，hook≠0 的只记录不建模。
3. 价格序列：上线后 72 h 内各 BOUND 池的 Swap 事件（V3/V4 Swap 含 sqrtPriceX96；V2 用 Sync reserves），换算成"每 1 X 的报价资产价格"；报价资产不同的池（USDG / WETH 等）若无法同块换算到同一单位 → 该池对 UNKNOWN，不得硬算。
4. 价差：在同一报价单位的池对之间，按事件时间轴构造分段常值价格，计算 |p_i/p_j − 1| 的时间序列；给出最大价差、价差 >50 bps 与 >100 bps 的**最长连续时长**（不是累计时长）与累计时长，缺数据区间记 UNKNOWN 缺口、不得跨缺口拼接。
5. 套平者：在两个池都有 swap 的同一 tx 视为跨池套利 tx；记 tx.from、tx.to、该 tx 前后价差变化；统计每个代币的不同套平地址数、前 3 名占比、首个套平 tx 距上线的秒数。

运行位置
- 全部 RPC 在 amd-mi50：`ssh d3-111-claude`，RPC `http://127.0.0.1:8547`，远端目录 `~/mev-research/liq/lca2-c2/`，只 rsync 本任务脚本。getLogs 单次 ≤10,000 块，并发 ≤4。家庭节点 archive 状态只覆盖块 ≥约 80,000,000：更早块的 eth_call 用 `latest` 调 factory/token0/token1（这些是不可变字段，latest 即可）。
- 新鲜度闸门：`eth_syncing==false` 且最新块距今 ≤10 s，否则暂停 60 s 重试。

CONSTRAINTS
- 只读，不发交易，不碰钱包/私钥。`nice -n 10`，单作业 ≤4 GB，≤8 线程；amd-mi50 上禁止不带过滤的 `ps`/`ps aux`/读 `/proc/*/cmdline`。
- 不得停止或修改 LC-B 轮询进程（Mac PID 29815）及其目录。禁止删除文件。数字来自原始数据，不知道写 UNKNOWN。
- do NOT use run_in_background / background shells; run everything in the foreground and finish.
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-lca2`。不要 git push；`git add <具体路径>`，message 以 `liq: LC-A2` 开头；>20 MB 原始数据放 `/Volumes/My Passport/Local-Migrations/codex-t2/lc/lca2-c2/`，manifest 记路径与 SHA256。

DELIVERABLES
1. `tools/lc_launch_scan.py` + `tests/test_lc_launch_scan.py`（覆盖：topic 编码/补零、绑定校验通过与不通过、sqrtPrice→价格、最长连续时长不跨缺口、套平 tx 识别）。
2. `out/lca2/tokens.csv`（代币、上线块/时间、池数 BOUND/UNBOUND）、`out/lca2/pairs.csv`（池对、最大价差、>50/>100 bps 最长与累计时长、缺口）、`out/lca2/arbers.csv`、`out/lca2/manifest.json`。
3. `ops/t2/liq/REPORT-LC-A2.md` ≤25 行：第一行 `[DONE]`/`[BLOCKED]`；新代币数；每个新代币一行关键数字；是否有满足"价差持续 >1 h 且套平者 ≥3 家"的候选；UNKNOWN 清单。

VALIDATION
- `python3 -m pytest -q tests/test_lc_launch_scan.py` 全过，输出贴报告。
- 抽 2 个池：报告附录列 PoolCreated 原始 log（块号、tx hash、topics）和 factory()/token0()/token1() 原始返回。
