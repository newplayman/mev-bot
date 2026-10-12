# C018 前 2 个动态费率 hook：engine 离线支持 + 严格回放实测增量（一级 02:0xZ 开工，10/13 01:30Z 前交付）

GOAL：让 engine 支持 C016 确认的两个**纯动态费率** V4 hook，并用 C014/C015 同一管线回放，给出实测增量（替代 +$29.6/天 上界）。不涉及发送端 / 签名 / nonce / 资金；不部署。交付 `ops/c2/liq/REPORT-C018-DYNFEE.md`（≤25 行；若不能写 .md 则把正文放最终回复）。

对象（C016，`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-coverage/out/hook_gap/hooks.csv`）
- 0x08e52564bad99e05a694b4809f397edca417a080：权限 0x2080（beforeInitialize | beforeSwap），8 池 / 60 笔 / $8.49
- 0x06a889870c8f83640d6816319f72e2aa579b6080：权限 0x2080，1 池 / 4 笔 / $8.51
- 二者均可用 view `currentFee(bytes32 poolId, bool zeroForOne)` 读当期费率（C016 实测 500 / 700）。

实现（工作树 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-midtier`，在当前 tip 之上）
1. `rh_quote`：`v4_hooks_nonzero` 的拒绝逻辑改为"hook 在显式白名单内才放行"；白名单仅这 2 个地址，且运行时断言 hook 地址低 14 位 == 0x2080（含 ReturnDelta 等任何其他位一律仍拒绝，fail-closed）。
2. 费率：对白名单 hook 池，报价用 c 态 `currentFee(poolId, zeroForOne)` 的返回值（按方向取），而非 PoolKey 静态 fee / slot0 lpFee；读取失败 → 该腿 UNKNOWN，不回退。V4 动态费率标志（fee == 0x800000）需正确识别。
3. 状态读取沿用 V4 extsload；PoolKey 中 hooks 字段保留原地址（poolId keccak 校验）。
4. 单测：白名单放行 / 非白名单拒绝 / 权限位不符拒绝 / currentFee 读取失败为 UNKNOWN / 方向费率选择。

回放（与 C014/C015 完全同口径）
- 人口：C014-R2 中 leg status = UNSUPPORTED_HOOK 且 hook ∈ 白名单的交易（`out/midtier/replay_engine.csv` / `replay_engine_tx.csv` / `population_weekday.csv`）；若某笔还含其他不支持腿，仍不可构造（如实计）。
- 严格：c 态、全部腿 OK 且误差 ≤10 bps（C014 规则）。
- 漂移：误差 >10 bps 的按 C015 方法（c 态 debug_traceCall 真值）归因，DRIFT 按 c 态正净利计。
- 输出：新增可构造笔数与 $（严格）、DRIFT 增量（c 态全额 / 去掉最大 2 笔的稳健口径）、按 宽 / C012 严 × 含 / 不含股票 四口径，各给窗口 $、盘中日（÷2.664×6.5）、加权日均增量（5×盘中增量/7；周末无同类数据，周末项增量记 0 并写明）。并给出与 C014/C015 合并后的终判总表（严格 / 修复后稳健 / 上界）。
- RPC：LAN `http://192.168.3.111:8547` 只读，并发 ≤8，新鲜度闸门；可复用 C014/C015 原始缓存（只读）并另建新缓存文件。

纪律：只读链上；不改发送 / 签名 / nonce / 资金代码；不部署；不连 feed；禁止删除；Mac `CARGO_BUILD_JOBS=2`；数字来自原始数据，不知道写 UNKNOWN。do NOT use run_in_background / background shells; run everything in the foreground and finish. 不要 git push；`git add <具体路径>`（out/ 需 -f），message 以 `rh: C018 dynfee hooks` 开头。最终回复 ≤25 行摘要（commit、测试输出、四口径增量、合并终判总表）+ 报告正文。
