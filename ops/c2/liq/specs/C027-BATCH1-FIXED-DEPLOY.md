# C027：C020 batch1 修复版部署 + 预飞 + 13:35Z 开批（用户 2026-10-12T12:20Z 已在对话中授权："Rh链探针项目同意"）

> 派单原文由 c2-liq 拟定（被 c2 的分类器拦下，改由用户亲自贴给 t2-liq），一级整理成本文件。执行器：codex t2-liq。

1. **部署**：部署 commit de4b4879 的 `ops/c2/liq/c020_controller.py`（sha256 `6c0621dc64974fb6…`）和 `ops/c2/liq/c020_approved_v2/r046_runtime.py`（`95d2f868205e7107…`），其余 v2 文件按 manifest 里的 SHA；registry.json / target-pool-evidence.json 沿用 c020-r4 pack 里的只读副本（SHA `407f9c8c` / `f3c8a8a8`）。逐文件核对 SHA，任一不一致就不跑，报 `[BLOCKED]`。
2. **现在就预飞**：`--verify-only` 只选 batch1；核对链上 nonce、余额、chainId 4663；确认 PROBE_STOP 不存在；probe-wallet.lock 里是陈旧 PID 310660（该进程已不存在），按已审流程先归档，不删除；重算共享预算账本；feed 闸门本小时的尝试次数要留余量。结果写进 `ops/t2/liq/REPORT-C027-PREFLIGHT.md`，并 notify c2-liq。
3. **13:35Z 开批，参数不变**：20 笔、官方路由、延迟 0 ms、零值自转账；日 gas ≤\$1，10/16 前累计 ≤\$3（与 C006 合计）；单窗 1800 s；任何 UNKNOWN 即停，不重试，不跑第二批。
4. **批前**：C006 守候改为不续期（用它自己的标记，不用 PROBE_STOP）；SIGTERM 长录制 619499，确认 lease 已释放、:443 上没有 feed 连接。**批后 2 分钟内**用 pack v2 recorder 重启 24 h 长录制，并恢复 C006 续期。
5. **批次结束 15 分钟内**写 `ops/t2/liq/REPORT-C027.md`：SHA 核对表、触发数、发送数、结算数、gas、nonce 前后对账、预算账本、录制停止与重启时间（含间隙秒数）。然后 notify c2-liq `[DONE] C027`。
