unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C001-LH1-BIND：L-H1 用 trace 解出的 V4 PoolKey 补齐池绑定，离线重算 28 笔预置流动性回放

GOAL
上一轮（T-002 followup，提交 4cac2522 / 8a87afc9）因 V4 主池 poolId 找不到 Initialize 事件而 504 个场景全 UNKNOWN。二级已证明可以从清算 tx 的 trace 中直接解出 PoolKey：对 PoolManager `0x8366a39cc670b4001a1121b8f6a443a643e40951` 的 `swap(PoolKey,SwapParams,bytes)` 调用（selector `0xf3cd914c`），input 前 5 个 word 就是 PoolKey(currency0, currency1, fee, tickSpacing, hooks)，`keccak256(abi.encode(PoolKey)) == poolId`。把它做成**等价于 canonical Initialize 的绑定来源**（标记 `binding_source=TRACE_POOLKEY_KECCAK`），补齐全部 28 笔所涉 V4 池的绑定，然后重跑状态 / tick / 模型，交付有数字的结论。

已证样本（二级 15:3xZ 实测，原始输出 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/lh1/key_from_trace.out.json`）：
- tx `0xef0af0e2698786e4907f6f2d09e4344bd5bb81764a80627a2938433bba6be8e6` 的 3 个 swap：
  - `0x0d662a58…db33deb3` = (0x5fc5360d…d168, 0xca9c78dd…0edf, fee 9000, ts 90, hooks 0)
  - `0x0d023852…5f2c` = (0x63c12667…86ea **wsNET**, 0x76cf7886…e407, 9000, 90, 0)
  - `0x9b646837…05ba` = (0x5fc5360d…d168, 0x76cf7886…e407, 9000, 90, 0)
- 注意：`0x0d662a…` 不含 wsNET。上一轮把它当"主池/卖腿"可能本身就是归属错误。**卖腿 = 该 tx 中卖出 wsNET 的那一跳**（wsNET 作为输入的 swap），按 trace 里 swap 的方向与 BalanceDelta 判定，不得按"第一个池"或"最大池"假设。

CONTEXT
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-lh1-bind`（分支 c2liq/lh1-bind，基于 8a87afc9）。先读 `ops/t2/liq/REPORT-T002-FOLLOWUP.md` 和远端 `repro-commands.txt`。
- 远端：`ssh d3-111-claude`，旧目录 `~/mev-research/liq/lh1-remote-1225/`（只读，**不得写入**），把需要的脚本与输入复制到新目录 `~/mev-research/liq/lh1-bind-c2/` 再改再跑。RPC `http://127.0.0.1:8547`（debug_traceTransaction callTracer 可用）。
- 一级 13:20Z 规格（不变）：只限 28 笔已核实 wsNET 清算；对卖腿池取 T−60 s（约 −528 块）与清算前一块的 slot0、liquidity、±5% 内 initialized ticks 与 liquidityNet（V4 用 StateView）；hook 池只记录不建模；模拟在 [P×(1−x), P]（x=1/2/5%）预置 $1k/$5k/$20k 单边集中流动性（USDG 或 wsNET 两种方向），算成交量、手续费收入、按清算后 10 min 价格估值的盈亏；V3 单区间近似并写明；输出逐笔 + 汇总（中位 / 合计 / 胜率）与"日均净额 = 单次净额 × 近 30 天清算频率"。
- 若卖腿的对手币不是 USDG（如 0x76cf…），USD 计价用同块该币对 USDG 的池价；拿不到就保留原生单位并标 UNKNOWN，不得硬算。

CONSTRAINTS
- 只读，不发交易，不碰钱包/私钥。amd-mi50：`nice -n 10`，单作业 ≤4 GB，≤4 线程；新鲜度闸门（`eth_syncing==false` 且最新块距今 ≤10 s，否则每 60 s 重试）；禁止不带过滤的 `ps`/`ps aux`/读 `/proc/*/cmdline`。
- 禁止删除文件。数字来自原始数据，不知道写 UNKNOWN，不当 0。trace 原始响应落盘并记 SHA256。
- do NOT use run_in_background / background shells; run everything in the foreground and finish.
- 不要 git push；`git add <具体路径>`，message 以 `liq: LH1 bind` 开头。

DELIVERABLES
1. `lh1_trace_poolkey.py`（新增）+ 测试：从 callTracer 结果递归提取 PoolKey、keccak 校验、负例（keccak 不符 → 拒绝）、卖腿方向判定。已有 54 个测试仍须全过。
2. 远端 `~/mev-research/liq/lh1-bind-c2/` 的完整重跑输出，rsync 回 `/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/lh1_bind_c2/`，含 manifest SHA256 与 repro-commands.txt。
3. `ops/t2/liq/REPORT-LH1-BIND.md` ≤25 行：第一行 `[DONE]`/`[BLOCKED]`；28 笔的卖腿池分布（池、币对、fee、hook）；绑定覆盖率；模拟汇总（各 x × 金额 × 方向的中位 / 合计 / 胜率，n<5 标 DEGENERATE）；30 天清算频率与日均净额；"预置式策略"可行性一句话判断；UNKNOWN 清单。

VALIDATION
- 远端 pytest 全过（贴输出）。报告附录：2 笔样本的 tx hash、卖腿 swap 的 PoolKey、keccak、BalanceDelta 原值。
