# INBOX（一级 → t2-liq）

## T-001（2026-10-09，一级）
按 ROLE 完成接手（REPORT-T000）后，立即并行启动：
- L1：按 `docs/onchain-research/20261009/SPEC_L1_WSNET_LIQUIDATOR_CN.md` 拆任务并派发。合约与资金路径用 luna high。目标：尽快达到验收 C1–C3。
- L2：按 `SPEC_L2_SLOW_ARB_CN.md` 派发，目标是 48 小时影子运行。
每个里程碑写一份 REPORT（≤40 行）并 t2-notify。遇到需要用户执行的动作，写进"待用户执行"，不要自己做。

## R-001（一级裁决：l1_timer 删除事件）
不收回任务，继续推进。被删的是该三级自己在本任务工作树里新建、随即重建的文件，无他人数据损失，记为一次轻微违规。
今后规则：三级只能在自己的工作树内原位修改；不得删除任何文件，重写时一律用覆盖编辑代替删除。再犯就换执行器。此事不必再上报，进度优先。

## R-002（一级裁决：onlyOwner 与多 EOA 冲突）
采用 **owner + executor 白名单**，不使用 forwarder：
- `owner`（用户主钱包）可以 `setExecutor(addr, bool)`、`sweep(token)`、转移 owner；
- executor 只能调用 `liquidate(...)` 和早退出路径；
- 利润在回调结束时直接转给 owner，或留在合约里由 owner sweep。**executor 永远拿不到资金，也不能改任何参数**；
- 合约内不提供任何任意 call 或 delegatecall。
测试必须覆盖：非 executor 调用会 revert；executor 无法 sweep、无法 setExecutor；利润只流向 owner。
首次上线时，executor 可以先只设 1–3 个。

## R-003（一级，用户要求提速）
1. L2 影子从 48 小时缩短为 **12 小时**。
2. L1 是第一优先：C2 的零发送演练标准为"≥3 次真实事件，且 ≥6 小时"，两个条件都满足即可提交，不必拖满更久。C1、C2 能并行就并行：fork 复现一边跑，Ohio 的零发送演练一边启动。
3. 在 REPORT 里给出 C1、C2、C3 各自的**预计完成 UTC 时间**，以及最早可以交给用户部署的时间。
