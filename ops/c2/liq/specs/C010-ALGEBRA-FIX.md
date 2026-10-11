unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C010 R-044G Algebra 修复实施（engine，离线测试，不部署）

GOAL：R-044G 确认 engine（源码 commit 9c89292f）的 16,362 次 `LOCAL_STATE_NOT_INITIALIZED: SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED` 100% 来自含 Algebra 池（44/429）的 cycle：Algebra 池没有 `slot0()`（revert），状态在 `globalState()`（selector 0xe76c01e4）。实现修复，使 Algebra 池能初始化本地状态；只做代码与离线测试，**不部署、不替换任何运行中的二进制**。交付 `ops/c2/liq/REPORT-C010-ALGEBRA-FIX.md`（≤25 行）。

CONTEXT
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-algebra`（分支 c2liq/algebra-fix，基于 9c89292f）。修复点：`rh_replay/src/window.rs` 约 590–630 行（slot0 子调用、`s0_rd.len() < 64` 判定、tickSpacing、liquidity、bitmap 扫描）。先 grep 全仓 `slot0` / `tickBitmap` / `ticks(` 找出所有 V3 状态读取点。
- R-044G 报告：ART 分支 `ops/t2/liq/REPORT-R044G-FINAL.md`；分叉分类与原始响应：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-r044g/out/r044g/phase2/`（clusters.json、raw/、ledger.jsonl）。Algebra 代表池 0x1dc1ff0e15f95ebbe6f065b2bd08865cb5f8872c（factory 0x16494a80…）：slot0 REVERT，globalState OK 6-word。
- Algebra 与 V3 的差异须逐项用真实池核对（只读 eth_call，amd-mi50 家庭节点 `http://127.0.0.1:8547`，或从 Mac 经 `ssh d3-111-claude` 调 curl）：globalState 字段布局（price/tick/fee/…，按 Algebra 版本 v1 / v1.9 / Integral 可能不同）、`tickSpacing()` 是否存在、`liquidity()`、位图函数名（Algebra 多为 `tickTable(int16)`）、`ticks(int24)` 返回结构、动态手续费（fee 来自 globalState 而非常量）。差异写进报告，不得凭记忆假设。

实现要求
1. 初始化：池被识别为 Algebra（factory 在 Algebra 集合内，或 slot0 失败且 globalState 成功）时，用 globalState 解出 sqrtPrice 与 tick；保持 `>=64 bytes` 判定；其余 V3 池行为不变（回归测试证明）。
2. 位图 / ticks / fee：按核对结果实现 Algebra 分支；若某部分无法在本次确认，明确返回可区分的错误码（如 `ALGEBRA_TICKTABLE_UNSUPPORTED`），不得静默用 V3 解码。
3. 不改发送端、签名、nonce 相关代码。

VALIDATION
- `cargo test`（相关 crate）全过，新增测试：Algebra globalState 解码（用真实原始响应作 fixture）、slot0 失败回退、V3 / Slipstream 回归、错误码。贴输出。
- 离线重放：用 R-044E 的失败样本池集合（`/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/R044E-root-final-review/data/tri_incomplete_rows.csv` 中涉及的 Algebra 池）对家庭节点只读调用，报告修复后初始化成功率。
- 构建在 Mac（cargo，单进程 <300 MB 不现实时用 `CARGO_BUILD_JOBS=2` 并报告峰值）；不交叉编译、不部署。

纪律：只读链上；禁止删除；do NOT use run_in_background / background shells; run everything in the foreground and finish. 不要 git push；`git add <具体路径>`，message 以 `rh: C010 algebra` 开头。
DELIVERABLES：代码 + 测试 + `ops/c2/liq/REPORT-C010-ALGEBRA-FIX.md`（差异核对表、改动文件与行、测试输出、重放成功率、未支持项）。
