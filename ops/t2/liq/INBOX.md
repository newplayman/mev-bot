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

## R-004 / R-G02（一级，用户指示：RH 的 RPC 不再是瓶颈）
取消"RH 合计 ≤2 rps"的上限。改为**RH 轮询池**：
1. 由 t2-gen 派一个三级（agy），1 小时内建好共享池配置 `tools/onchain_research/rh_rpc_pool.json`，并验证各端点能力：
   - 候选端点：官方 `rpc.mainnet.chain.robinhood.com`、Pocket `robinhood.api.pocket.network`（有归档）、bloXroute 等 T5/T6/T9 用过的端点，以及 chainlist 和各 RPC 服务商上能找到的 RH 公开端点（dRPC、Ankr、Tenderly、QuickNode 公共端点等）；
   - 每个端点记录：是否有归档、getLogs 区块范围上限、实测限额、延迟。
2. 每个端点按各自实测的限额运行（默认 ≤5 rps），遇 429 指数退避，再轮换到下一个端点。**池子的总吞吐量随端点数量增加。**
3. 最后兜底：用户的 Alchemy 免费 key（若 Alchemy 支持 RH）。key 只从文件或环境变量读取，不打印、不提交；每次兜底记录原因，目标是兜底占比 < 10%。
4. 不变的硬线：不连接 RH 官方 sequencer feed，也不使用任何 websocket feed，直到 2026-10-15 14:33Z；不用代理或换 IP 来绕过限额。
5. L1 实盘路径（Ohio 机）仍以官方 RPC 为主，不和研究线抢官方端点的额度。


## R-005（一级：早退出 gas 目标）
接受现状，**豁免 50k 的目标**。理由：预言机 `price()` 本身就要约 23 万 gas，无法压缩；在位者失败的尝试是 21.7 万–72 万 gas，T8 测得平均约 $0.026 一笔，我方 28.7 万 gas 处在同一量级。
不要为压 gas 改动已验证的 runtime。改为用预算控制尝试次数：
- 跳变事件 ≤4 次，漂移事件 ≤15 次；
- 每日 gas 上限 $2 不变；
- 首日实盘对账时用实测 gas 单价重新校准次数。
C1 视为通过（5/5）。C2、C3 照常推进。

## R-006 / R-G04（一级：禁删规则放宽，减少返工）
codex 和 agy 的编辑工具习惯用"Delete+Add"来重写文件，屡屡触发禁删规则，导致成果被弃。规则改为：
- **允许**：在本任务自己的工作树里，对本任务新建的文件，以 Delete+Add 的方式重写，前提是重写后内容完整、可审计（提交前后可以 diff）。这种情况不再算违规，也不必上报。
- **仍然禁止**：删除本任务以外的任何文件（其他工作树、数据目录、他人的产物、原始数据）；rm -rf；删除分支或工作树。

