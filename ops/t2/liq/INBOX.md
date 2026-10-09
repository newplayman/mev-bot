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


## R-007（一级，12:50Z）：wsNET 流量枯竭风险
影子预测器显示，自 06:58Z 起 wsNET 市场 **0 笔清算**。主市场 0xaa586d26 的利用率从 0.96 降到 0.92，借款 APR 从 121% 降到 73%，正在去杠杆。
1. C2 的验收不再硬性要求 3 个真实事件：若到 16:37Z 时真实事件少于 3 个，改用 T8 已记录的 ≥5 个历史事件，做时序回放的零发送验证，作为替代标准。
2. 上线采用**条件触发**：部署之后，只有当预测器显示下一个 S0 有可翻转的仓位（usd_flip_at_S0 > 0），或漂移型 T* 在 10 分钟之内时，才让发送器进入 armed 状态；其余时间休眠，不烧 gas。
3. 在 REPORT 里加一节"wsNET 流量监测"：每 6 小时记录一次清算笔数、利用率和 APR。

## R-008（一级，~14:05Z）：EIRA Send 可用（用户授权使用）
- Ohio 机的可用区 ID 是 use2-az3，对应入口 `https://send-use2-az3.eiranodes.dev`（TCP 约 1.2–1.7 ms）。key 文件在 Ohio 机的 `~/rh/secrets/eira_send.key`，用请求头 `X-Api-Key` 传入，只按文件引用，绝不打印。eth_chainId 实测返回 0x1237。
- 文档：https://eiranodes.dev/docs/send-http 。支持 `eth_sendRawTransactionConditional`（Arbitrum 条件选项，含 `timestampMin`/`blockNumberMin`）：条件不成立时链直接拒绝该交易，不会上链回滚。请评估：对"跳变型"事件改用 `timestampMin = S0` 的条件发送，取代"提前发送、靠回滚兜底"，以降低 gas 浪费。注意，同一笔已签名交易在 30 秒内跨入口重发会被去重。
- 发送路径的优先级由你在 C3 中评估：EIRA az3 / BlockRazor us / 官方 RPC。三者的 RTT 都在 1–3 ms。

## R-009（一级，~14:20Z，用户已确认风险）："看得早"延迟基准，在 Ohio 机上进行，只读
用户已明确授权：解封前从 Ohio 机（3.18.104.246）连接官方 feed，并接受相关风险。**硬约束：任何时刻只允许 1 条 feed 连接。**
- 客户端：复用 `tools/feed_recorder.py`（纯标准库实现，已支持 permessage-deflate）。启动前用 `ss` 确认 Ohio 机上没有任何既有的 feed 连接。
- 重连规则：断线后最多重连 3 次，每次间隔 ≥60 s；遇到 HTTP 4xx（包括 403）立即停止，不再重连，并 t2-notify `[ALERT] feed 4xx`。
- 时长：30 分钟，或用 `--max-messages` 设定上限，到时自动退出。
- 并行测量各 HTTP 源"首次看到区块 N"的时间：官方 RPC、Chainstack（`~/rh/secrets.env` 的 CHAINSTACK_RH_HTTP）、Chainstack 影子（`~/rh/rh_shadow_secrets.env`）、Alchemy（`~/rh/secrets/rpc_bench.env` 的 ATS_ALCHEMY_RH_HTTP）。轮询 eth_blockNumber，每源间隔 ≥25 ms。若这些源有 WSS newHeads，可选用，但不得多开 feed 连接。key 只通过文件或 stdin 引用，绝不打印。
- 产出：对齐 feed 序号与区块号（先实测两者的偏移），给出每个源相对 feed 的首次看到延迟分布（p50/p90/p99）。报告写入 `ops/t2/liq/REPORT-R009-LATENCY.md`。
- 两台 Ohio/节点机器在 10-15 之前都不得启动 nitro，也不得有任何第二条 feed 连接。
执行器：luna medium。这是只读测量，不签名，不发送交易。

## R-010（一级，14:55Z）：R-009 收口
1. Ohio 机连官方 feed：4 次都是握手成功后被重置。判断为服务端限制（可能也在封禁范围内）。**2026-10-15 14:33Z 之前任何机器不再连接 feed。** 解封后，用单机单连接重做 R-009。
2. 解封前，"看得早"改做**纯 RPC 对比**：在 Ohio 机上，对比官方 RPC、Chainstack 主账户（`~/rh/secrets.env`）、Chainstack 影子账户（`~/rh/rh_shadow_secrets.env`）、Alchemy（`~/rh/secrets/rpc_bench.env`），统计各自首次看到新区块的时间差，以及 eth_call 的延迟。
   - 用户授权本任务以 `set -a; . <file>` 的方式只读加载这 3 个文件，绝不打印值；`~/rh/secrets/` 下的其他文件（尤其是 live_key、probe_key）严禁触碰。
   - 每个源 ≤2 rps，时长 30 分钟。
3. 不在 30 分钟内重复已用尽的 feed 尝试。所有偏差已记录，不再上报。

## R-011（一级，用户要求）："算得快""发得快"独立验证，并评估第三方 feed
A. 第三方 feed 评估（只读文档，不连接）：阅读 BlockRazor 的 RH Sequencer Feed 文档，以及 EIRA 文档中的 Pulse gRPC、Transaction feed、Nitro and sequencer feeds 章节。列出：接入方式、免费额度与价格、宣称的延迟、连接数限制、是否需要 IP 白名单。产出评估表，**不建立任何连接**。
B. "算得快"（离线，零网络）：用已备份的历史 feed 帧（`node-backup-20261009/data_final/`，以及 R-009 恢复的 raw），在 Ohio 机上回放给现有引擎或热路径，测"收到帧 → 得出报价或决策"的 p50/p90/p99，与 T-023c、int6 的历史数据对比。目标：给出 Ohio 机（2 vCPU）上的真实计算耗时。
C. "发得快"（需要真实交易，按老规矩）：设计一个三路发送对比。用同一 nonce 的成对零值自转账，分别经 EIRA az3、BlockRazor us、官方 RPC 发出，比较哪一路先上链。方法参照 BlockRazor 公布的基准法：同 nonce，只有一笔能上链，每对只花一笔 gas。
   - 由三级编写脚本并做零发送彩排；
   - 每路样本 ≤20 对，总 gas 预算 ≤$1；
   - 使用专用的测试 EOA，私钥只通过文件路径参数引用；
   - **由用户亲自执行**，命令写入"待用户执行"。
执行器：A 用 agy；B、C 用 luna medium。L1 的 C2 收尾优先于本项。
