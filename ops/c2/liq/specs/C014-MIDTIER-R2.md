unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C014-R2：中档回放验收重做——必须用 Rust engine 报价（第二轮）

首轮（8c475c0b，wt-c2liq-midtier）验收：**V2 getReserves 启动读取代码 + v2_bootstrap_tests（5 passed，c2 已复跑）+ 名单扩充 101 池：接受**。**回放与"实测覆盖率 $37.01"驳回**，原因：
1. `tools/r046_midtier_replay.py` 用 Python 浮点单区间近似（`compute_cl_amount_out`，L60–75）报价，不是 engine（Rust）的状态读取 + 报价；规格要求"用 engine 的状态读取 + 报价"。
2. L299–304：状态 sqrtPrice 取不到时**回退用链上真实 Swap 的执行后价格**（`exec_sqrt_price_x96`）——这是用答案对答案，误差分布与"可构造"失真。
3. 基准口径（$59.43"至少碰到一个中档池"）与 C012 的 $28.17（全部池在中档）不同，须两种都报。

要做（同一工作树 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-midtier`，在 8c475c0b 之上）
- 回放驱动改为调用 Rust：用 `rh_replay` 的窗口 / 状态初始化（含本分支 V2 bootstrap、V4 extsload）在创造块 c 结束态初始化对手套利涉及的全部池，用 `rh_quote`（`leg_quote.rs` 的 MODEL_V3_EXACT / MODEL_V4_EXACT / V2 模型）逐腿以对手真实输入量报价；可以写一个小的 Rust 二进制或 `#[test]` / example 读取样本 CSV、输出逐腿结果 JSON。**禁止**用任何执行后价格或真实输出量作为输入或回退；状态取不到即该腿 UNKNOWN、该笔不可构造。
- 与链上真实 Swap 事件输出量比较误差 bps；"可构造" = 全部腿状态初始化成功且误差 ≤ 10 bps（写明阈值）。
- 样本：沿用首轮 425 笔（`out/midtier/replay.csv` 的 tx_hash），另报：(a) 宽口径基准 $59.43 下的可构造 $；(b) C012 严口径（全部池在中档池集）下的可构造 $；两者都折算工作日盘中日（×6.5/2.664）与加权日均（(5×盘中 + 135.5 h×周末率)/7，周末率用 C012 tiers.json 中档 0.0519 $/h）；含 / 不含股票代币池各一。
- 链上只读：amd-mi50 家庭节点 `http://127.0.0.1:8547`（或从 Mac `ssh d3-111-claude` 转发），新鲜度闸门，并发 ≤8。

纪律：不改发送 / 签名 / nonce / 资金代码；不部署；不连 feed；禁止删除；Mac `CARGO_BUILD_JOBS=2`；amd-mi50 `nice -n 10`、≤4 GB、≤8 线程，禁止不带过滤的 ps / 读 /proc/*/cmdline；数字来自原始数据，不知道写 UNKNOWN。do NOT use run_in_background / background shells; run everything in the foreground and finish. 不要 git push；`git add <具体路径>`，message 以 `rh: C014 midtier r2` 开头。

DELIVERABLES：Rust 回放驱动 + 测试；`out/midtier/replay_engine.csv`（逐腿：池、类型、engine 报价、链上输出、误差 bps、状态来源）、`summary_engine.json`；更新 `ops/c2/liq/REPORT-C014-MIDTIER.md`（首行注明 R2；两种口径 × 含 / 不含股票的可达 $；误差分布；不可构造原因分类）。VALIDATION：`cargo test` 相关 crate 通过（贴输出）；附 3 笔逐腿实例（engine 报价 vs 链上）。
