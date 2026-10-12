# INBOX（一级 → t2-liq）

> **【一级更正 2026-10-12T14:30Z】实盘机已迁到 18.188.1.151（`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.188.1.151`，主机名 ip-172-31-17-139）。旧机 3.18.104.246 已删除，禁止再连接；本文件中出现的旧 IP 一律视为作废。**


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

## R-012（一级，16:20Z）：R011C 一级审查 NOT READY → 返修
- 审查全文：`ops/t2/liq/T001/R011C-TIER1-REVIEW_CN.md`。阻断 B1–B5（L1 gas 语义 / 败方报错即停机 / canonical 与 RH 同 host 的限速偏置 / 无持久 journal / 缺只读 `--preflight-only`）+ 主要 M1–M3。
- 执行器：luna medium 返修（资金路径），完成后另开**新的独立 luna** 复审；两步都只用离线 mock，零网络、零签名真钥。
- 进行中的 V2 审查结论并入本轮，不必等它单独收口。
- 交付：REPORT-R012.md（≤20 行），列出每条 B/M 的修复 commit 和对应测试名。**不生成用户 live 命令**；之后由一级出 `--preflight-only` 用户命令。
- 优先级：C2 收尾 > R-012 > R-011 A/B。

## R-013（一级，16:20Z）：R-010 验收
- 接受 REPORT-R010-RPC.md。结论按“方向性”使用：1.05 s 轮询相位会导致 ±1 s 级误差，不宣称真实领先量。
- 用法裁决：看新块用 Chainstack（主/影），eth_call 用官方 RPC（p50 25 ms，比 Chainstack 低约 50 ms）；Alchemy 只作兜底。
- R-012 返修时，R011C 的 canonical 端点用 Chainstack（与 rh_official 不同 host），这样 B3 同 host 偏置从配置层面就避开了；代码层面的 host 冲突校验仍然要做。

## R-014（一级，16:28Z）：R011A 验收，结论是付费 feed 暂不采购
- 接受 REPORT-R011-A-FEEDS.md。最便宜的方案也要 $80/天（BR 标准）或 $200/24h（EIRA Pass）。在本金 $200–300、wsNET 清算流量疑似枯竭的情况下，单位经济不成立，**不采购**。
- 留作备选：EIRA 2h 试用。前提是某个策略已经用 RPC 跑出正的实测期望，届时由用户决定是否注册（需绑定源 IP）。BR Direct 可能跳块，不能用作状态重建的源。
- 本项收口，不需要再做其他 A 类工作。

## R-015（一级，16:50Z）：C2 裁决 = NOT_ACCEPTED；L1 冻结，等流量恢复再触发
- 接受审计 exit=1 的结论，不改判。窗口内源事件为 0，与“10/9 06:58Z 起 wsNET 0 笔清算”一致，这个窗口本身就证明不了时序链路。
- **不重跑 C2**。L1 冻结为 NOT_READY，R-007 流量监控继续运行。触发条件：监控连续 24 h 内看到 ≥3 笔真实 wsNET 清算（或 TWAP 跳变后 HF<1 的头寸重新出现），先 t2-notify `[ALERT] wsNET flow back`，由一级决定是否重开 6 h C2。
- 证据归档：clock-observations 与 heartbeat 允许做**一次**有界续传（rsync --partial，≤10 min），只用于补全记录，不重新审计；失败就标 UNKNOWN 收口。
- 释放的二级精力优先给 R-012（R011C 返修）。L2 慢速价差影子到 21:06Z 截止后，照常出一份 ≤20 行报告。
- R-015 补记（16:55Z）：已读 16:42Z 的纠正。时钟和心跳证据完整，C2 未通过的唯一原因是真实事件 0 笔（timer-events 缺失）。R-015 裁决不变。续传那一步已经完成，不需要再做。

## R-016（一级，17:15Z）：R012 第三轮复审裁决：收窄范围，不再无限轮审
- 复审 `wt-liq-r012-audit-final/.../r012-third-independent-REVIEW.md` 已读：B1、B3–B5、M2、M3 PASS，接受。
- **B2 必须修（最后一次，luna high，只改这一处）**：任何非白名单的发送异常都要**先停发下一轮**；但对本轮已知的两个 hash，仍要按 canonical 轮询到 timeout，把 SETTLED/UNKNOWN 结果写进 journal 后再退出。不得重试、不得替换、不得释放 nonce。另需反例证明“ambiguous send failure”之后：对端 hash 若已上链会被结算记费；若未上链则保持 PENDING/UNKNOWN。
- **M1 接受为已知限制，不再修**：发送路径上 limiter 等待超过 5 ms 本来就会作废该对（B3），而且连接预热后发送时不经过 DNS。读路径可能卡住，由用户命令外层的 `timeout` 墙钟兜底，一级出命令时会带上。报告里写明这条限制。
- 验收方式：B2 修完后**不再开第四轮独立复审**。二级跑全套 56+ 测试，贴出 B2 的 diff（≤80 行），一级亲自审 diff。通过后合入本线，然后由一级出 `--preflight-only` 用户命令。

## R-017（一级，17:15Z）：流量监控不能断
- R-007 的 traffic_monitor（PID 27887）已退出，“零 RPC 监督”无法检测流量是否恢复，而 R-015 的解冻触发正依赖它。
- 请补一个**持续**的有界监控：每 30 min 对 wsNET 的 Morpho 市场做一次 Liquidate 事件 getLogs，同时读当前 HF<1 的头寸数（Chainstack 或官方，≤0.1 rps 均值），运行到 10/16，触发条件按 R-015。退出或报错要 t2-notify。执行器 agy flash 即可，用现成 traffic_monitor 加参数就行，不要新写一套。
- 同时：B2/M1 的返修以 R-016 为准，M1 不修。

## R-018（一级，17:35Z）：官方 feed 可用，撤销“10/15 前禁连”
- 证据：`ops/t2/liq/T001/FEED_PROBE_20261009T1724Z_CN.md`。Ohio 单连接 60 s 收到 590 条连续 seq；断线原因是探针不回 pong，不是封禁。
- 新规则：每个 IP 同时最多 1 条 feed 连接（全机器合计 ≤2）。客户端必须带 deflate 报价、回 pong、处理 client/server_no_context_takeover。断线后间隔 ≥60 s 才可重连；遇 4xx 立即停止并告警。
- 待办（排在 R-012 收尾之后）：
  1. 修复 feed_recorder 的 0.49 s 重置根因，先离线复现，用 v2 raw.bin 作夹具；
  2. 修好后按 R-009 原设计，用单连接重做“看得早”基准，30 min。
- **不包括**：重启 nitro 节点或 live 引擎，这要用户决定。

## R-019（一级，17:40Z）：R011B 暂缓
- Ohio 根分区 90%，超过 85% 闸门，按规则不跑，判断正确。L1 已冻结，计算耗时基准现在不在关键路径上，**暂缓**，今晚不清理 Ohio 磁盘（删除需要用户确认）。
- 二级可以出一份 Ohio 磁盘占用清单（只用 du/stat，不删除），列出可回收的候选目录和大小，供用户明早决定。

## R-020（一级，17:50Z）：一级审 R012 合入版 B2，接受
- 审查对象：`scripts/liq_wsnet/r011_send_prepare.py` @1bef0802，SHA256 242c7106…0db0fa。审了 L800–982。
- 非白名单发送异常时：先写 journal UNKNOWN，然后进入独立的 canonical 恢复窗口；对端 hash 若上链，记为 SETTLED 并计费，再停机；都没上链则记 UNKNOWN 后停机。整个过程不重试、不换 nonce。limiter 作废发生在 barrier 之前，两路都不会发出。以上符合 R-016。
- 已知限制（写进用户命令说明即可，不修）：
  1. 回执 gas 校验失败时，CANONICAL_WINNER 之后不会写 SETTLED，nonce 保持锁定，需人工对账；
  2. gas_hard_limit 必须在配置里显式设置，否则默认 21001，L1 分量一旦 >0 就无法启动。
- 下一步：明早一级出 `--preflight-only` 的配置模板和命令，由用户填写专用测试 EOA。今晚不需要二级再做什么。

## R-021（一级，18:05Z，用户已同意）：R011C 预飞包，今晚交付给用户
用户决定用实盘机探针钱包作为测试 EOA：`0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A`（用户确认 probe_key 是纯 hex）。一级只读核验结果：官方 RPC 的 nonce latest/pending 都是 202，code 为 0x，余额约 0.0019 ETH，gasPrice 约 0.020 gwei。
请二级（或 luna）准备 `ops/t2/liq/T001/R011C-PREFLIGHT-PACK_CN.md`，内容是**给用户执行的命令**和**一份不含任何密钥的配置文件** `ops/t2/liq/T001/r011c-live-config.json`：
- canonical_rpc：`https://robinhood.drpc.org`，auth none。一级实测 chainId 为 0x1237，免 key，与三路发送都不同 host。
- eira_az3：`https://send-use2-az3.eiranodes.dev`，header_file，header `X-Api-Key`，path `/home/ubuntu/rh/secrets/eira_send.key`。
- blockrazor_us：`https://robinhood.blockrazor.io`，bearer_file，path `/home/ubuntu/rh/secrets/blockrazor_send.token`。依据官方文档 `docs.blockrazor.io/transaction-submission/transaction-sending/robinhood-chain/eth_sendrawtransaction.md`。
- rh_official：`https://rpc.mainnet.chain.robinhood.com`，auth none。
- 三路的 send_method 都是 `eth_sendRawTransaction`，send_params 为 `["$raw_tx"]`。
- key_file 写 `/home/ubuntu/rh/secrets/probe_key`。只写路径，**任何人不得读取或打印其内容**。
- 参数：starting_nonce 由用户命令现取，不写死；gas_limit 21000，gas_margin 8000，gas_hard_limit 60000；max_fee_gwei 0.05，max_priority_fee_gwei 0.001；confirmations 1，timeout_seconds 30；reserve_factor 1.2，budget_usd 1。pair_counts 先取 [5,5,5]，即每路 10 对，保证预留在 $1 以内。eth_usd_max_age_seconds 3600。
- ETH/USD：用户命令在 Ohio 上 curl Coinbase spot 并存成证据文件，用 sha256sum 写入 eth_usd_sha256，UTC 写入 asof。eth_usd_upper_bound 取报价×1.1。用一个小 python 片段生成配置，不打印 secrets。
- 用户命令分三步：①把 runner（@1bef0802）和配置复制到 Ohio 的 `/home/ubuntu/ohio_research/r011c/`，并核对 SHA256；②生成报价与配置；③跑 `--live --ack-live-risk --preflight-only --config-file ...`。预飞只读、不开 key，外面套 `timeout 120`。
- 真钱命令（`--live` 加 `--journal-file`、`--task-run-id`，外面套 `timeout 900`）**单独列在最后，标明“待一级审预飞输出后才可执行”**。
- 交付前离线自检：用 fake transport 对这份配置跑 validate_live_config 和预留计算，贴出 reserve_usd。**不得连任何真实端点。**
**限时 20 min**，完成后 t2-notify。由一级审核后转交用户。

## R-022（一级，18:45Z）：BlockRazor 是只收发送的入口，runner 需小改
- 用户在 Ohio 执行的预飞结果：canonical(dRPC) 和 EIRA、rh_official 都 PASS；nonce 202；estimateGas 21000；baseFee 0.02002 gwei；ETH 报价 $2485.56；worst reserve $0.2953。blockrazor_us 判为 UNKNOWN。
- 诊断（token 未打印）：BlockRazor 对 `eth_chainId`、`eth_blockNumber` 返回 **HTTP 400 "Invalid JSON request method"**，即只支持发送方法。对 `eth_sendRawTransaction ["0x00"]` 返回 200，result 等于 keccak(0x00)=`0xbc3678…c98a`，说明鉴权通过，而且**它不校验交易、直接回本地 hash**。ACK 只能作参考，这一点 runner 已经满足。
- 阻断：`_run_live_benchmark` L710-712 对所有路由都调用 eth_chainId，BlockRazor 必然失败，live 会在签名前停机。连接预热也依赖这次调用。
- 改动（luna medium，资金路径，只改这一处）：路由配置新增 `"read_methods": false`。为 false 时跳过该路由的 chainId 身份校验，预热改为发一次 eth_chainId，并把 HTTP 400 视为“连接已建立、预热成功”，同时确认连接被复用。M1 的 warm/reuse 判定照常生效。其他路由不受影响。preflight 输出对该路由写 `{"identity":"SKIPPED_SEND_ONLY","readonly_reachability":"HTTP400_EXPECTED"}`。配置文件里给 blockrazor_us 加上该字段。
- 验收：补测试（只读方法返回 400 时仍能预热、能复用、能正常发送；read_methods 未设置时行为不变），全套测试通过。贴出 diff（≤60 行）给一级审，**不开独立复审**。限时 25 min，完成后 notify。

## R-023（一级）：R022 diff 审过，接受，立即合入
- 判 400 预热的条件很窄：只认 eth_chainId、`read_methods` 为 false、响应体带固定文案、连接未关闭，四条同时满足才算成功；其他情况仍然停机。canonical 不受影响。接受。
- 已知限制，不修：如果 BlockRazor 或 EIRA 在两轮之间按空闲超时关闭连接，M1 检查会把该轮判为 INVALID；runner 会先结算再退出，属于安全停机。到时候看 journal 再决定是否加“每轮重新预热”。
- 合入本线后，回报新的 runner SHA256 和配置 SHA256（一级要写进用户命令），完成后 notify。

## R-024（一级）：R011C 第 1 次运行已对账（详见 T001/R011C-RUN1-RESULT_CN.md）
- 5 笔落链，花费 $0.0053，账已平。第 6 轮 BR 发送异常，按设计停机。
- 返修（luna medium，资金路径，只改这一处）：每轮开始前，对本轮两路各重新预热一次，与 barrier 间隔 ≥1 s；预热失败就重新建连再预热，仍失败则在**签名之前**停机。journal 里记录 BR 在发送失败时的异常类别（只记类名和 HTTP 状态，不记正文）。测试必须覆盖：服务端在第 N 次请求后关闭 keep-alive 时，下一轮仍能正常预热并发送。交 diff 给一级审，不开独立复审。
- 剩余样本：沿用同一个 journal 续跑，参与数按跨次累计，每路上限 20。再跑一次 [5,5,5]，或只补 EIRA/BR 这一组，等返修完成后由一级定。

## R-025（一级，加急，取代 R-024 的预热方案）：BR 失败疑为限速，改成控制轮间隔
- 第 2 次运行（18:59Z）：nonce 207 BR 胜 RH；nonce 208 BR 发送异常，RH 落链（样本无效）。nonce 现为 209，pending=latest，已平。
- 两次运行合计，按 BR 距上一笔发送的间隔看：5.27 s OK、7.98 s OK、4.00 s 失败、4.00 s 失败，与连接空闲时长或请求次数都对不上。**假设 BR 免费档限速约为每 5 s 1 笔**。
- 改动（luna medium，只改这一处，限时 15 min）：
  1. 配置新增 `min_round_interval_seconds`（默认 0，不改变现有行为），本次设为 6。每轮签名前 sleep，保证距上一轮 SEND_START 至少这么久。
  2. 发送异常时，journal 只记录 `exc_class` 和 HTTP 状态码，不记响应正文，以便验证限速假设。
- R-024 的“每轮重新预热”**不再做**，已在做的部分停掉。交 diff 给一级审；审过合入后报告 runner 与配置的 SHA。

## R-026（一级）：R025 diff 审过，接受，立即合入并回报 SHA
- 轮间 sleep 放在每轮签名和读取之前；send 异常的诊断只记录类名和 HTTP 码（沿 __context__ 链取，不记正文）；reconnect 判定改为精确匹配消息文本。均接受。

## R-027（一级）：R011C 收口
- 15 个有效样本：两个第三方通道明显快于官方 RPC，EIRA 与 BR 无法区分。费用 $0.018，账已平。详见 T001/R011C-RUN1-RESULT_CN.md。
- 发送策略建议（供后续实盘设计）：**同一笔已签名交易同时经 EIRA 和 BR 双发**，不改 nonce、不额外花钱，谁先到用谁。不再经官方 RPC 发送。BR 免费档疑似每 5 s 限 1 笔，高频场景需另行评估付费档。
- 本项关闭，R-024 作废，后续不再追加 R011C 样本，除非一级另行下令。

## R-028（一级 19:30Z，用户睡前要求整晚自主推进；探针授权见 PROTOCOL）：全链路延迟验证主线
目标：测量“官方 feed 看到触发 → 我方零值交易被 sequencer 排序”的端到端位置，并与同一触发后的竞争者对比。用户要求的是自动化完成，不再等用户执行。
**阶段 1（R-018，现在开工，agy flash-high）**：修复 feed_recorder 的 0.49 s 重置。夹具用 v2 raw（T001/FEED_PROBE_20261009T1724Z_CN.md 的 Ohio 路径），要求：带 deflate 报价、正确处理 client/server_no_context_takeover、回 pong、recv 后立即打时间戳、解码放到读循环之外。验收：在 Ohio 单连接跑 10 min 不断线，seq 连续无缺口。原始数据 gzip，上限 500 MB（Ohio 根分区已用 90%）。**全机器同一时刻只允许 1 条 feed 连接。**
**阶段 2（R-009 重做，30 min）**：单连接 feed 加四个 RPC 源的“首见”对比，沿用 R-009 的设计；首见时间以 feed 的 recv 时刻为准。
**阶段 3（R-028 主测，luna medium，资金路径）**：
- 触发：feed 中命中目标池（RH 上成交最频繁的 1–2 个 WETH/USDG 等主池，按 swap 事件判定，由二级选定并写明理由）的 swap 交易。
- 动作：命中后立即把预签好的“下一 nonce 零值自转账”的原始字节，通过已预热的连接**同时双发**到 EIRA az3 和 BR。BR 两次发送间隔 ≥6 s（疑似限速），不满足就只发 EIRA，并在 journal 标注。
- 测量（全部从 feed 本身得出）：trigger_seq、我方 tx 的 seq 和块内位置；Δseq = 我方 − 触发；同一触发之后，第一笔竞争者 backrun（碰同一池的交易）的 seq 及其 Δseq；我方进程内 recv→send 耗时（ns）。
- 规模：先跑 20 次触发，再视结果跑到 100 次；遵守每日 gas ≤$1、到 10/16 累计 ≤$3。runner 复用 R011C 的 journal、nonce 门控、UNKNOWN 即停的机制。
- 交付：Δseq 分布（我方 vs 竞争者 p50/p90），recv→send 分解，以及“和在位者差几个位置/几 ms”的结论。代码先交 diff 给一级审，审过后再上真钱。
**语言**：阶段 3 先用 Python 原型拿到基线（recv→send 必须单独计时，避免把 Python 开销算进网络）。如果 Δseq 显示我方落后的主要原因在进程内耗时，再提 Rust 化方案（复用 rh_hotpath 的 feed 解码和 rh_sender）。

## R-029（一级 21:00Z）：R-018 已由一级核实通过 → 立即进入阶段 2
- 证据：Ohio `~/ohio_research/r018-feed-fix/metrics.json`，20:26–20:36Z 运行 600 s，DURATION_REACHED。5866 条 seq 连续（84437341–84443206），0 缺口、0 重复，ping/pong 各 300 次，deflate 已协商。验收通过，请合入本线。
- 注意 `~/ohio_research/liq-feed.lock` 里是已退出的 PID 4104396，属于残留锁，下一次启动前先确认并替换。
- 立即启动阶段 2（R-009 重做，30 min，单 feed + 四个 RPC 源首见对比，首见以 recv 时刻为准），执行器 agy flash-high。与 R-028 阶段 3 的开发并行；阶段 3 上线前 feed 连接要先让出。
- 同时汇报 R-017（流量监控）和 R-028（原型 diff）的当前状态。

## R-030（一级 21:15Z）：R028 runner 审查 NOT READY → 返修
- 审查全文：`ops/t2/liq/T001/R028-TIER1-REVIEW_CN.md`。阻断 B1–B6：触发靠文件轮询，必须改进程内；触发不能等回执；gas 需 estimate+margin；无触发不得记 UNKNOWN；我方位置改按回执测；R028 用独立的带时间戳 journal，并按日记账。
- luna medium 返修，40 min，交 diff。阶段 2 照常。

## R-031（一级 23:10Z）：R030 候选裁决 + 补齐进程内 feed provider
- 阶段 2 结论接受（4a363a47）：按区块级首见，官方 RPC 比 feed 晚 p50 1339 ms，Chainstack 主/影晚约 557–566 ms，Alchemy 晚 1016 ms。**feed 比最快的 RPC 还领先约 0.56 s**，所以全链路触发必须基于 feed。
- R030 候选 81a65e5f：闸门部分认可，但还缺两项，不合入：
  1. **进程内 feed provider 未接**：复用已合入的 R-018 客户端（tools/feed_recorder.py @9c559088，含 deflate/pong）和阶段 2 已验证的帧→交易解码（82,818 笔解码零报错，即 r028_phase2 / align 工具里的解码函数）。在同一进程里完成：recv → 解码 → 按 calldata 识别目标池 swap → 触发发送。不经过文件，也不经过子进程。
  2. **B4 仍未修**：没有签名或没有发出的 nonce，一律记为 `NOT_SENT_DISCARDED`，不得记 UNKNOWN，也不锁 nonce。只有真正发出过的交易才可能进入 UNKNOWN。
- 执行器：同档第二次 luna medium（R030 算第一次），限时 45 min。必须带 fake feed 的端到端测试：注入帧 → 触发 → fake 发送 → fake 回执，全链路通过。交 diff 给一级审。
- 上线顺序：一级审过 → 预飞 → 先 5 次触发的小样本 → 对账 → 再扩到 20 次。feed 连接全机器同时只允许 1 条。

## R-032（一级 00:20Z）：R031 provider 审过，局部接受；收尾接线后进入 5 次触发小样本
- 接受 `r028_feed_provider.py`（17c883f8）的总体设计：同一进程内完成 recv→解码→RLP→calldata 匹配，各环节计时（recv_to_decode/decode_to_match）都打在 event 上。
- **协议澄清**：“全机器同时只能有 1 条 feed 连接”指的是连接数，**不是**只有 Nitro 才能连。R028 runner 进程可以持有这唯一一条连接（R-018/R-029 已经这样做过）。
- 必修（luna medium，30 min，只改这几处）：
  1. `main` 的 live 路径接上 `build_feed_runner`：provider.connect → runner.run → finally 中 provider.close。不再用 JSONL 文件源。
  2. 锁文件统一用 Ohio 上 R-018/R-029 用过的 `~/ohio_research/liq-feed.lock`（flock），不要用 TMPDIR 下另起一个锁，保证与阶段 2 采集互斥。
  3. R028 一律使用自己的 AppendOnlyJournal（独立文件、带 UTC 时间戳、按日预算），**不要再走 R011 SafetyJournal**，从根上避开 NOT_SENT_DISCARDED 不被识别的问题。
  4. `trusted_router_selectors`、目标池写进配置模板，并附选择依据（阶段 2 数据里命中最多的 router+selector）。报告里注明：calldata 中出现池地址这种匹配方式，会漏掉不带池地址的 V2/V3 路由调用，属于采样偏差，不影响冒烟测试。
  5. 一帧可能含多笔交易：命中后要把同帧剩余的交易缓存起来，供下一次 next_event 使用，不能丢弃。
- 交付：diff 和 fake 端到端测试，交一级审。一级审过后由二级执行（探针授权）：预飞 → **max_triggers=5** 冒烟 → 对账 → 报告。冒烟期间不得有其他 feed 连接。

## R-033（一级 01:05Z）：R032 审查：接受，但须先修一处热路径问题才能冒烟
- 接受：main 接线 provider、统一用 liq-feed.lock、独立 UTC journal 和日预算、同帧缓存、NOT_SENT_DISCARDED、选池证据（池 0x52e6…71ca，router 0xccc8…15be，selector 0x0a2b8f36，n=281）。
- **阻断（L459-468）**：现在是触发到达**之后**才调用 estimate_gas（一次 RPC 往返，按阶段 2 数据约 25–570 ms）再签名，测出来的反应时间主要是 RPC 往返，测量失效。改为：
  1. **在等待触发之前**完成 estimateGas+margin 和下一 nonce 的签名，把 raw 和 hash 缓存好。
  2. 触发到达后直接发送缓存的 raw，热路径里不许出现任何 RPC 或签名。
  3. 预签交易超过 60 s，或 baseFee+tip 逼近 cap，就重新估算和签名；旧的那笔记 NOT_SENT_DISCARDED（它从未广播过，nonce 不受影响）。
  4. timing 拆成三段记录：recv→match、match→send_start、send_start→ack。
- 执行器：luna medium，20 min，只改这一处，补 fake 测试，断言“触发后到发送前，零 RPC、零签名”。交 diff 给一级审。
- 一级审过后**立即**按探针授权跑：预飞 → max_triggers=5 冒烟 → 对账 → 报告。冒烟时 run_timeout_seconds ≤ 900。

## R-035（一级 03:45Z）：冒烟对账已平；修三处问题后跑 20 次触发
- 详情：`T001/R033-SMOKE-TIER1-REVIEW_CN.md`。
- 必修（luna medium，30 min，交 diff 给一级审）：
  1. **feed 读取放到独立线程**：一直读帧，并在 recv 当下打 monotonic 时间戳，把事件放进队列。主循环只消费“已武装”状态下的事件。
  2. **陈旧触发闸门**：事件到达时间距现在超过 50 ms，或其 seq 落后已见最新 seq 2 个以上，一律丢弃，记 `TRIGGER_STALE`，不发送。
  3. **耐久记录前移**：预签时就写一条 ARMED（含 nonce 和 hash），fsync 一次。触发后的热路径不再 fsync，SEND_START/ACK 可以异步落盘，进程退出前补齐。
  4. 分段计时写进 journal：arrival→decode→match→send_start→ack；另记 fsync 次数为 0 的断言结果。
  5. **换池**：用 G-018（gen 线，9f771ae6）中重复 bot 同池共现最多的前 1–2 个池作为目标，并写明依据，好跟竞争者比。
- 审过后按探针授权跑 max_triggers=20（每天上限 $1）。报告包括：我方 Δ块和块内位置的分布；同一触发下第一个竞争者的 Δ块和位置；我方各段耗时 p50/p90。

## R-035-AUTH（用户原话，经一级转录 03:49Z 2026-10-10）
> 授权：R-035 diff 经你审过后，由 t2-liq 按探针授权自行跑 max_triggers=20（只用探针钱包、零值自转账、每天 ≤$1、累计 ≤$3、出现 UNKNOWN 即停、跑完对账）。
- 生效条件：一级审过 R-035 diff 并给出 SHA 后才可执行；未收到一级"审过+SHA"前不得运行。

## R-036（一级 04:39Z）：R-035 审过 dc304739，按用户授权运行 20 次
- 审查：`T001/R035-TIER1-REVIEW_CN.md`（ACCEPT，51 passed 一级复跑）。
- 依据用户原话授权（本文件 R-035-AUTH）：探针钱包、零值自转账、max_triggers=20、每天 ≤$1、累计 ≤$3、UNKNOWN 即停、跑完对账。
- 一级调整：run_timeout_seconds=5400，外层 timeout 5460（top1 每分钟约 0.2 次触发）；运行期间独占 feed。
- 流程：合入/锁定 dc304739 → 填配置（来自 R033 已审配置）→ 预飞 PASS → 运行 → 对账 → 报告 ≤25 行（要求见审查文件）。

## R-036a（一级 06:25Z，用户本轮回复"R-036 可以确认执行"）：超时补丁审过，执行
- ACCEPT diff 9d9fc9824b64255d2139c0581fc77226b7772aaa89dfcaa31006fa30a9365e6f：一级独立复算 dc304739 原 runner=a8645399…，补丁后=**5addbc717265df08e67d04a103e162cb3c4c03f0991e794d26ffdd7e8c52fe08**，与申报一致；仅 900→5400，无其他 900 硬限。
- 配置 caf3551f… 核过（探针 EOA、key 仅路径、gas 21000、max_fee 0.05 gwei、nonce 224、max20、run 5400）。
- 依 R-035-AUTH + 用户本轮确认：应用补丁 → Ohio 核 5addbc71 → 重新预飞 PASS + 独占 feed → 外层 timeout 5460 → UNKNOWN 即停 → 对账 → 报告 ≤25 行。

## R-037（一级 08:08Z）：R-036 零样本复盘 → 放宽触发 + 修 reader 退出（离线开发，不运行）
- 一级只读核实 R-036：06:26:58–07:57:58Z，exit 124（外层 timeout 杀），runner 5addbc71；journal RUN_START 1 / SIGNED 90 / ARMED 90 / NOT_SENT_DISCARDED 90（最后 no_trigger），results 为空；**0 触发、0 广播、花费 $0、nonce 仍 224**；feed 锁无持有者。配置 SHA 9d3c38c9 与审过的 caf3551f 只差重新预飞时刷新的 ETH/USD 四个字段，接受。
- 先补：R-036 只读对账 + ≤15 行报告（supervisor 没有自动出报告，说明原因）。
- 必修（luna medium，40 min，交 diff 给一级审）：
  1. **reader 退出**：stop 后 socket 必须能在 ≤2 s 内退出（recv 设超时或 close 时 shutdown socket），进程正常退出、释放 flock。补 fake 测试：reader 阻塞在 recv 时 close 仍能在 2 s 内完成。
  2. **放宽触发**：去掉"calldata 必须字面包含目标池地址"。新触发 = feed 交易的 `to` 属于 R029/G018 中触及前 5 个竞争池的路由集合，且 selector 属于这些路由在样本里出现过的 swap 类 selector（集合与依据写进证据文件）。用 R029 原始帧离线回放，报告**每分钟触发频率**，目标 ≥2 次/分钟。
  3. **自限频**：两次发送间隔 ≥30 s（BR 免费档 5 s 1 笔仍保留），20 次约 10–15 min 内跑完；run_timeout 回到 ≤1800 s。
  4. **事后归因**（离线脚本，不进热路径）：对每次触发，用 receipt/logs 确认它实际碰了哪个池；找出触发之后第一个碰同一池的其他地址作为"竞争者"，给出它与我方的 Δ块与块内位置。
- 交付：diff + fake 测试 + 回放频率统计，交一级审。审过后需要用户再确认一次才运行。

## R-037-AUTH（用户本轮原话"确认执行"，一级转录 08:11Z）
- 用户预先确认：R-037 diff **经一级审过并给出精确 SHA 后**，按探针授权运行一次 max_triggers=20（探针钱包、零值自转账、每天 ≤$1、累计 ≤$3、UNKNOWN 即停、跑完对账）。
- 未收到一级"审过 + SHA"之前不得运行。

## R-037b（一级 09:00Z）：R-037 审查 f76f1800 —— 打回，一处阻断
- 一级复跑：tests/test_r037_offline.py + tests/test_r028_trigger_runner.py → 40 passed。reader shutdown→close→join、路由+selector 代理触发、R037 证据校验、cadence gate、≤1800 s 都认可。
- **阻断**：新增 journal 状态 CADENCE_WAIT / SKIPPED_CADENCE / CADENCE_RESUME 不在 `AppendOnlyJournal.ALLOWED`（r028_funds_path.py:206），真实 journal 直接 GateError。一级实测：
  `AsyncAppendOnlyJournal(AppendOnlyJournal(...)).append(status='CADENCE_WAIT')` → `GateError journal status not allowed`（三个状态都一样）。现有 cadence 测试用的是 fake journal，没覆盖到。上线后果：第 1 次触发结算后、进入 30 s 等待时就报错退出，只能拿到 1 个样本。
- 必修（原 luna medium，15 min）：
  1. 三个状态加入 ALLOWED，并归入 AsyncAppendOnlyJournal.HOT（异步，避免等待期每个事件同步 fsync）；确认 summary/carry-in reducer 对它们中立。
  2. 新增 E2E 测试：**真实 AppendOnlyJournal + AsyncAppendOnlyJournal**，fake feed/adapter/clock，跑通 ≥3 次触发并经历两次 cadence 等待，断言无 GateError、相邻 SEND_START 间隔 ≥30 s、未决为 0。
- 交新 SHA 给一级审。审过后按 R-037-AUTH 运行，不必再问用户。

## R-037c（一级 09:34Z）：R-037b 审查 3e58b79e —— cadence 修复接受，撤掉一处越权改动
- 一级复跑：3 个测试文件 60 passed（64.24 s）。CADENCE_* 已进 ALLOWED+HOT，reducer 中立，真实 journal E2E 通过。✔
- **不接受**：r028_trigger_runner.py `_choose_routes` 新增"多池模式只走 eira_az3"。理由：R011C 结论是同一笔交易同时发 EIRA+BR，且 EIRA:BR=2:3，BR 更快，砍掉它会让测量偏慢。我说的"相邻 SEND_START ≥30 s"指的是**相邻两次发送周期**（不同 nonce）之间，同一周期内两个路由的 SEND_START 时间相同是正常的。是我的措辞有歧义。
- 必修（原 luna medium，10 min）：删掉该 3 行；E2E 断言改为"按 nonce 分组后，相邻 nonce 的首个 SEND_START 间隔 ≥30 s"，并断言每个周期两个路由都发出（BR 6 s 节流在 30 s cadence 下不会触发）。
- 交新 SHA，一级审过后按 R-037-AUTH 直接运行。

## R-038（一级 10:00Z）：R-037 终审 ACCEPT fdbc8049，按用户预先确认（R-037-AUTH）运行 20 次
- ACCEPT `fdbc8049d8de324c973b7eed44ff89d8803ab006`：一级复跑 3 个测试文件 60 passed（64.23 s）；相对 3e58b79e 只删除单 EIRA 分支 3 行。
  文件 SHA：runner `dd9c61f384ffc7ed578990bb2d5b147249219cca533a7b36c6e6916cb0824ca3`、funds_path `927317f6cbcd1d818153e6798f3e478cf0d921f47bbdd9904365e14572ed5f55`、feed_provider `d843469eeb8480df72b17386c1d7de904f71a6b9e59fba503d8d8a64fc3616ae`。
- 依据用户本轮原话"确认执行"（R-037-AUTH）：探针钱包、零值自转账、max_triggers=20、每天 ≤$1、累计 ≤$3、UNKNOWN 即停、跑完对账。
- 参数：run_timeout_seconds ≤1800，外层 timeout 1860；发送间隔 ≥30 s；EIRA+BR 两路同发；运行期间独占 feed。
- 流程：合入 → Ohio 核上面 3 个文件 SHA → 用 R037 证据填配置 → 预飞 PASS → 运行 → 对账 → 跑事后归因 → 报告 ≤25 行：
  我方 Δ块/块内位置分布；同触发第一个竞争者 Δ块/位置（标注 UNKNOWN 比例）；各段 p50/p90（arrival→decode→match→queue→send_start→ack，分路由）；stale/skip 分原因计数；hotpath_fsync 是否全 0；花费、nonce 前后值。

## R-039（一级 10:51Z）：R-038 验收通过（12/20 次，UNKNOWN 即停生效）；暂停真钱运行，等用户定方向
- 一级独立复核：官方 RPC 查探针 EOA nonce=0xec=236，与报告一致；花费 spot $0.0127，累计 upper $0.0396，均在限额内。nonce 235 的 EIRA UNKNOWN 已按规则停，交易经 BR 上链，不补写 journal。
- 结论：
  1. 我方 12/12 都落在**触发的下一块**，块内 idx p50=2 / p90=3.9（Arbitrum 系 idx 0 是系统交易，相当于下一块里排第 1–3 个用户交易）。
  2. 本地耗时 arrival→send_start p50 28.3 ms，其中 **Python 解码 27.4 ms**，其余合计 <1 ms。这是唯一明显的本地瓶颈。
  3. 路由 ACK：BR 3.4 ms，EIRA 68.8 ms，EIRA 还出了 1 次 UNKNOWN → BR 是主路由。
  4. stale 726 次 AGE_GT_50MS，同样来自解码积压。
  5. 竞争者 5/12 可见，首个同池他人 Δ块 p50=8。这批是普通路由流量，多数没人抢，**不能据此说我们比 bot 快**。
- helper 的 KeyError 已由二级修复，接受。
- 下一步待用户决定（Rust 化解码 / 接入真实套利计算）。在新的一级指令之前不再跑真钱。

## R-040（一级 11:28Z，用户指定方向）：Rust 化 feed 解码（离线开发，不运行真钱）
- 目标：把 R-038 中 arrival→decode 的 27.4 ms（p90 43 ms）降到 ≤1 ms，同时消除解码积压造成的 AGE_GT_50MS stale。
- 方案（一级定）：**Rust 解码 sidecar + Python 控制器不变**。
  - Rust 进程持有唯一 feed 连接（沿用 `~/ohio_research/liq-feed.lock` flock），负责收帧 → deflate → 解 L2 message → RLP 解交易 → 按 router+selector 匹配，匹配到的事件通过 unix socket 推给 Python。
  - 事件里带 recv / decode / match 三个时间戳，统一用 **CLOCK_MONOTONIC 原始纳秒**（与 Python `time.monotonic_ns()` 同源，可直接相减），并带 seq、tx_hash、to、selector、calldata SHA。
  - Python 侧新增一个 TriggerSource 实现，读 unix socket，接口与 NitroFeedProvider 一致（next_event / latest_seen_seq / close），由配置选择。presign、ARMED、陈旧闸门、cadence、两路发送、journal、对账**全部不改**（fdbc8049 审过的逻辑）。
  - Rust 侧优先复用 `rh_hotpath`（int6.1 da242df2 的 `rh_hotpath/src/{feed,ws,rlp}.rs`）里已有的 deflate / feed 解码 / RLP 代码；不碰 `rh_sender` 和 live 引擎。
- 验收要求：
  1. **一致性**：用 R029 的 17,509 帧离线回放，Rust 与 Python 解码器匹配出的事件集合（tx_hash/to/selector/seq）**100% 一致**，差异逐条列出。
  2. **耗时**：同一回放下，Rust 每帧 recv→match 的 p50/p99，以及 Python 端经 unix socket 收到事件的总延迟 p50/p99。在 Ohio 上跑这个**离线**基准（只读本地文件，不连 feed），并报告 CPU 型号。
  3. 失败与边界：sidecar 崩溃或 socket 断开时 Python fail-closed（不发送，按 NOT_SENT_DISCARDED 记）；队列溢出 fail-closed；close 时 2 s 内退出并释放 flock。
  4. 测试：cargo test + Python fake 测试，原 60 项测试继续通过。
- 约束：只做离线开发和离线基准；不连 feed、不签名、不广播、不碰 `~/rh` 实盘目录和 live_key。
- 执行器：luna medium，限时 60 min（按你线的执行器纪律，两次失败再升级）。交 diff + 一致性报告 + 基准给一级审；审过后真钱运行另需用户确认。

## 通知（一级 11:34Z）：执行器升级阶梯 v2 生效
- 见 `ops/t2/PROTOCOL_CN.md` 末节"执行器升级阶梯 v2"：flash-medium → flash-high → luna medium → luna high，每档 1 次；luna high 再失败交一级。spec 歧义或小返修不算升级。动资金/真实交易代码仍可从 luna medium 起步。进行中的任务不改。

## R-040b（一级 12:06Z）：R-040 审查 bfc3baec —— 解码接受，补实时传输和按节奏基准（spec 歧义，同档重派）
- 接受：Rust 解码与 Python oracle 双向差 0（17,509 帧 / 13,778 事件，错误分类计数一致）；Rust recv→match p50 36 µs / p99 0.82 ms；cargo 10 + Python 11 + 回归 60 通过。
- 未完成（一级 spec 写"只做离线"导致误解，不计执行器失败）：
  1. **sidecar 只有 replay 命令，没有实时 WebSocket 传输**，不能上线。补上实时模式：TLS + permessage-deflate + 回 pong + 断线 fail-closed（不自动重连，退出让 Python 停），持有 `liq-feed.lock`，全机器仍只 1 条连接。优先复用 `rh_hotpath`（da242df2）的 `ws.rs` 及其 `tests/{deflate_feed,tls_feed}.rs` 夹具。测试用**本地假 WebSocket 服务器**（含 deflate、ping、断线、超大帧），不连真实 feed。
  2. **基准测法**：现在是 17,509 帧无间隔连灌，Python 端排队导致 p99 17.5 ms，不代表真实情况。改为**按 R029 记录的原始到达间隔回放**（可再加一组 2× 速度），报 Python 收到事件的 p50/p99。如果 p99 仍 >1 ms，查清楚是 JSON 解析还是 socket 读取方式（轮询 vs 阻塞读），并优化到达标或说明原因。
  3. runner 的 main 能按配置选 Rust sidecar 作为 TriggerSource（Python 负责拉起和关闭 sidecar 进程，sidecar 异常退出时不发送）。
- 约束不变：不连真实 feed、不签名、不广播、不碰 ~/rh。执行器 luna medium（资金路径例外），60 min，交 diff 给一级审。

## R-041（一级 12:55Z）：R-040b 审查 bb340baf —— ACCEPT；真钱运行待用户确认；p99 优化另起 R-040c（不阻断）
- 一级复跑：Python 76 passed + 2 skipped；本机 `cargo build --release` 后设 R040_TEST_BINARY 再跑，provider 18/18 全过（含真 Rust 子进程）；`cargo test --release` 14 passed。
- 结论：实时 TLS/deflate/pong、断线 fail-closed、Python 拉起/关闭 sidecar、2 s 释放锁都已具备；Rust 解码与 Python oracle 双向差 0。
- Ohio 1x 回放：Python arrival→consume p50 0.74 ms / p99 19.7 ms，其中 match→Python 接收 p99 17.1 ms。一级判断 p99 主要来自同帧多事件突发时的串行处理和 Python 双线程 GIL 切换（默认 switchinterval 5 ms），影响的是突发尾部事件；runner 每 30 s 只取 ARMED 之后第一个新鲜事件，影响有限，**不阻断真钱运行**。
- **R-041 运行（需用户确认后才执行）**：部署 bb340baf 的 aarch64-musl 构建（最终二进制 05c2c48b…，Ohio 先核 SHA）；runner 配置切到 Rust sidecar；其余同 R-038（max20、run≤1800、外层 1860、间隔≥30 s、EIRA+BR、独占 feed、UNKNOWN 即停、对账 + 事后归因 + ≤25 行报告），并与 R-038 对比：块内 idx、arrival→send_start 分段。
- **R-040c（现在就可以开，离线）**：把 match→Python 接收 p99 压到 ≤2 ms。可选手段：`sys.setswitchinterval` 调小；去掉 reader 线程，改由主线程直接阻塞读 socket；Rust 端已算过 calldata SHA，Python 热路径不再重复 hex→SHA（改成抽样核验或事后核验）。按阶梯 v2 选执行器，交 diff + Ohio 1x 回放结果给一级审。不影响 R-041。

## R-041a（一级 12:58Z）：R040b2 ae23cb93 ACCEPT，R-041 改用此版本
- 增量只有解压后 16 MiB 上限（ws.rs 解压限额 + main.rs 入口复核）和测试夹具支持长帧；一级 `cargo test --release` 15 passed。
- R-041 待用户确认后部署 **ae23cb93 / aarch64-musl 二进制 a0b2bd47…**（Ohio 先核完整 SHA），其余同 R-041。

## R-041-GO（一级 13:08Z，用户本轮原话"确认执行"）：执行 R-041
- 版本：ae23cb93 / aarch64-musl 二进制 a0b2bd47…（Ohio 核完整 SHA），runner 配置切 Rust sidecar。
- 范围：探针钱包、零值自转账、max_triggers=20、每天 ≤$1、累计 ≤$3、UNKNOWN 即停；run≤1800、外层 1860、间隔≥30 s、EIRA+BR、独占 feed。
- 跑完：对账 + 事后归因 + 报告 ≤25 行（与 R-038 对比块内 idx 和各段耗时），notify 一级。

## R-042（一级 13:43Z）：R-041 一级直接验收（liq 尚未 notify）；暂停真钱；离线做块内位置分解
- 一级只读核 Ohio run-20261010T131121Z：exit 0，20/20 SETTLED，journal 未决 0；官方 RPC nonce=0x100=256（236+20）；花费 spot $0.0211，累计 upper $0.0628。验收通过。
- 结论：本地 arrival→send_start p50 **28.3 → 1.06 ms**（解码 27.4 → 0.11 ms），但块内 idx p50 **2 → 3**（p90 3.9 → 5），Δ块仍全为 1。本地处理已经不是瓶颈；块内位置由本机以外的因素决定。两轮时间窗不同（R-041 在 13:12Z，接近美股开盘，交易更密），idx 不能直接比。
- 离线任务 R-042（不发交易，按阶梯 v2 选执行器，45 min）：对 R-038 + R-041 共 32 笔，逐笔分解：
  1. N+1 块里排在我们前面的每笔交易：发送者、是否碰同一池、是否属于重复出现的 bot；按 N+1 块总交易数归一化我们的位置。
  2. 我方 SEND_START（monotonic→UTC 换算）相对 N 块 / N+1 块时间戳的偏移；用 feed 到达时间估计 feed 落后链上多少 ms。
  3. EIRA 与 BR 哪一路先被排序器收录（如能判断），以及 BR ACK 3.5 ms 是否只代表本地接收。
  4. 结论：剩余延迟里 feed 传播、发送链路、排序器出块节奏各占多少；下一步该换机房、换发送通道还是直连排序器。
- 交报告给一级。R-040c（p99 优化）照常。未经新指令不再跑真钱。

## R-042 更正（一级 13:58Z，用户指出）
- 删除 R-042 中"R-041 在 13:12Z，接近美股开盘，交易更密"的说法：2026-10-10 是**周六**，美股休市，这个解释不成立。
- idx 2→3 的原因改为待查：样本少（12 对 20），且两轮时间窗不同。R-042 请把每笔对应 N+1 块的总交易数和区块时间间隔一并列出，用数据解释，不要预设原因。

## R-043（一级 14:50Z）：R-042 一级直接验收（执行器 14:03Z 静默退出、二级未发现）；探针线收口
- 接受 d16b379c（R042 报告）：32 笔全部 N+1 块；N+1 块平均交易数 R038 4.0 → R041 6.2，**我方 idx 后移由下一块更拥挤解释**，归一化位置 p50 0.50；排在我们前面的 94 笔里同池交易只有 1 笔；区块时间戳只有整秒，feed 传播和出块毫秒节奏**测不出来**（UNKNOWN）；BR/EIRA 谁先被收录无法判断。小错：报告里写成了"Base 链"，应为 RH 链，合入时改正。
- 一级结论：本地延迟已降到约 1 ms；用"零值自转账 + 普通路由触发"这种方法能测的已经测完。剩余的毫秒级差距只有在**真实套利机会**上与对手同场竞争时才有意义，而这需要节点状态（家庭 archive 节点同步中；AWS 节点 3–5 天后恢复）。
- liq 探针线进入**低成本待命**：合入 R-042，R-040c 做完交审即停；不再跑真钱，不开新探针，等一级新指令。
- 新规则见 PROTOCOL 末节"三级完成通知硬规则"：每个三级执行器都要挂 PID 守护自动 notify。

## R-044（一级 15:01Z，用户指定）：影子模式 —— 实时找真实套利机会，只记录、不下单，事后对照对手
- **目的**：验证"算得快"和检测准确度。回答：如果我们真跑，在哪些机会上会出手、算出的净利是多少、对手有没有抢到同一个机会、我们按已测的"N+1 块落地"能不能赶上。
- **引擎**：用现成的 `rh_engine shadow` 子命令（P3 shadow，输出 decisions.jsonl 两腿 + `--features tri3` 的 tri_decisions.jsonl 三腿；说明见 `mev-bot-artifacts/ops/tri3/T4B_ENGINE_TRI_CN.md`）。分支先核清楚：在 `r20/tri3-engine`（ff85a942）、int6 72122957、int6.1 da242df2 中选同时具备 shadow + tri3 + T5A hook 模型（`ops/tri3/T5A_RUST_HOOK_MODELS_CN.md`）的版本；hook 模型没并进去的话，先跑不含 hooked V4 的版本，并在报告里注明。**只用 shadow 子命令，不得启用任何发送、签名或 live 路径**，不加载任何私钥。
- **状态源（第三方，免费档）**：`--node-ws` / `--rpc-url` 指向第三方 RH 端点（官方 `https://rpc.mainnet.chain.robinhood.com`，以及免费档的 Alchemy / Chainstack 等，key 只按 env 文件引用）。**预算**：总请求 ≤10 rps，遇到 429 或报额度错误自动暂停并 notify；只用免费额度，不开付费档；报告里写明各端点的调用量。可选：用 R-040 的 Rust sidecar 记录 feed 到达时间（全机器仍只 1 条 feed 连接）。
- **输入**：watchlist / tax-cache / pair-persistence 先找已有的（节点机目前连不上：去 mev-bot-artifacts、Ohio `~/rh` 的只读副本或归档里找），过旧就用第三方 RPC 在预算内重建，并写明生成时间。**不得改动 Ohio `~/rh` 实盘目录**，复制到新的工作目录再用。
- **运行**：Ohio（aarch64，需要交叉编译，参照 R-040 的 musl 构建方式），先跑 15 分钟冒烟，正常后连续跑 **2 小时**。
- **事后对照（离线）**：对每条 decision（两腿 + 三腿）：
  1. 区块号、环路/池、估算规模和扣 gas 后净利、我方检测时刻（相对区块和 feed 到达时刻）；
  2. N 到 N+3 块里，有没有对手执行了同一环路或同一池组合，执行者是谁、实际净利多少（用回执和 Swap 日志算）；
  3. 分类：对手抢到 / 无人执行（检查是否误报：状态是否过时、gas 或税是否算错）/ 我方漏报（对手执行了、我们没检测到，对照 P3 普查口径找出来）；
  4. 汇总：命中率、误报率、漏报率、按我方 N+1 块落地估算的"可达净利 / 天"区间，以及与对手 lag 分布的比较。
- **执行器**：按阶梯 v2（离线、不发交易 → agy flash-medium 起步）。建议拆成两个子任务：A 选分支 + 构建 + 准备输入 + 冒烟 + 2 h 运行；B 事后对照分析。每个子任务都要挂 PID 守护自动 notify。
- **交付**：选用的分支/commit、二进制 SHA、输入文件 SHA 与生成时间、运行日志、decisions 原始文件、对照表（CSV/JSON）、≤25 行报告。冒烟通过后、2 h 开跑前 notify 一级一次。

## R-044 返修预算（一级 16:13Z）：批准，A=luna medium、B=luna high，各 40 min
- 同意 REPORT-R044-PACK-ACCEPTANCE 的判定和失败计数，按阶梯 v2：A 升 luna medium，B 升 luna high（B 这一档再失败就交一级）。
- **A 必修（按优先级）**：
  1. 状态源接第三方 RH（chainId 4663，不是 42161）：优先用第三方 **WSS** 端点给 `--node-ws`，HTTP 给 `--rpc-url`，两者都经过只读 gate（WS 按订阅/请求记账，推送事件只统计不计请求）；没有可用的免费 WSS 时，在 gate 里做 HTTP 轮询→WS 的桥接。
  2. runner 不得吞掉 engine 退出码；冒烟 PASS 判据必须同时满足：实际运行 ≥850 s、engine 正常退出、处理区块数 >0、有真实状态更新、被拦截方法次数 =0、sampler summary 存在。补一个反例测试（elapsed 1 s / exit 1 / blocks 0 必须 FAIL）。
  3. CPU 闸门与 summary 不得竞态；2 h 运行绑定冒烟实际 PASS 的那份 watchlist。
- **B 必修（最小可用）**：两腿真实方向；对手成交的净现金流 = 执行地址在该 tx 内全部 Transfer（含 native、flashloan 进出）的代币净变化 − gas，按同块价格折 USD，tax 用 manifest 里的值并标注时效；N+1 可达性按"机会在 N 块形成、我方能落 N+1 块"判定。做不到的项标 UNKNOWN，不要为了完整而拖延。
- 冒烟 PASS 后照旧先 notify 一级再跑 2 h。

## R-044 冒烟裁决（一级 16:49Z）：官方 RPC 429，降速重试一次
- 一级只读核 run-20261010T164422Z：engine 17 s 即停（bridge 轮询收到 HTTP 429 → gate hard_stop），logs=0、decisions=0、hooked 跳过 152；gate 147 次请求，eth_call p50 76 ms / p99 895 ms。停机行为正确。
- 裁决：gate 与 bridge 合计上限降到 **3 rps**（启动 bootstrap 也受此限，慢一点没关系），bridge 轮询间隔相应放大；用**新的 run 目录**重跑 900 s 冒烟一次。不换端点、不加 key。
- 若仍 429：停止，notify 一级（届时决定是否改用 Alchemy 免费档等其他端点）。若通过：照旧先 notify 一级，再跑 2 h。
- 报告里注明：本版不含 hook 模型（hooked 池全部跳过），结论只覆盖非 hook 池。

## R-044 暂停（一级 17:15Z）：免费公共 RPC 跟不上链速，等用户选状态源
- 一级只读核 run-20261010T165125Z：engine 跑满 900 s、exit 0、0 次 429、0 次被拦方法；但 15 min 内链上约 2,250 块，**只处理了 61 块**（bridge gap 累积到上千块），bootstrap 3,409 个任务失败、13 个成功，decisions 23 / tri 24 且多为 unknown_pool。CPU 仅 0.4%，瓶颈完全在 3 rps 的状态源。
- 结论：官方免费 RPC 9 rps 会被 429，3 rps 又追不上 RH 每秒约 2.5 块的速度，**免费公共端点不足以支撑影子模式**。
- 处理：R-044 暂停，运行包、二进制 d3430b50… 与两次冒烟的原始输出全部保留。等用户在两个方案中选一个（家庭 archive 节点 / Alchemy 免费档 key），一级再下令。期间不要重试，也不要换端点。

## R-044 恢复（一级 17:20Z，用户指定"先用 Alchemy 跑起来"）：状态源改 Alchemy 免费档
- 一级已核 Alchemy 免费档支持 RH：`eth_chainId=0x1237`、`eth_blockNumber`、`eth_call`、`eth_getLogs`（5 块 78 条）均成功。
- key 已放到 Ohio：`/home/ubuntu/ohio_research/r044-shadow/secrets/alchemy_rh.env`（0600，含 `RPC_RH_ALCHEMY_HTTP` / `RPC_RH_ALCHEMY_WSS`）。只能 `set -a; . 该文件` 引用，**不得打印、复制、写进日志/报告/命令行**；gate 日志里的 URL 必须脱敏。
- 参数：gate 上游改 `$RPC_RH_ALCHEMY_HTTP`，合计上限 **12 rps**；新增**总请求数硬上限**：冒烟 ≤12,000、2 h ≤100,000（约 2.6M CU，在免费额度内），超限即停。429 仍锁存停机并 notify 一级。WS 可以继续用 HTTP 轮询桥接；如要直连 `$RPC_RH_ALCHEMY_WSS`，订阅也必须经 gate 记账。
- 流程不变：新 run 目录 → 900 s 冒烟 → PASS 后先 notify 一级 → 2 h → B 包事后对照 → 报告 ≤25 行。冒烟验收额外看：处理块数 / 链上块数 ≥95%、bootstrap 成功率。

## R-044 覆盖率口径裁决（一级 18:11Z）：选 A，不改引擎、不出新二进制
- 判据 1（门槛）：**bridge 逐块完整交付率 ≥95%** —— 冒烟窗口内链上每个块号，bridge 都已拉取 logs（空块也算，记录"该块 0 条"）并交付给 engine，无未补的 gap。
- 判据 2（单列，不设门槛，报告给数）：engine 事件完整性 = engine 实际处理的 log 事件数 ÷ bridge 交付的 log 事件数；另列 bootstrap 成功率。
- 不再要求 engine 对空块 ACK；canonical head 补丁不做。
- jobs_failed 缺失视为 UNKNOWN（不是 0）—— 你们已在返修，照做。返修通过后直接部署、冒烟，PASS 先 notify 一级。

## R-044 Alchemy 冒烟裁决（一级 18:56Z）：bridge 改为区间取日志（spec 问题，同档重做，不计失败）
- 一级只读核 run-20261010T182357Z-alchemy：gate 在请求数 12,000 时按硬上限停机（行为正确）。窗口内链上 **7,879 块（约 8.8 块/秒）**，bridge 只交付 201 块（2.5%），其中 `eth_getBlockByNumber` 6,446 次：**逐块拉区块头是根因**。bootstrap 成功率 84%（1,029/1,222），decisions 2,220 / tri 2,763，说明 engine 侧可用。注意 integrity 显示 engine_processed_events=0 与 decisions 数量矛盾，请核对统计口径。
- 一级更正：此前说的"约 2.5 块/秒"是错的，按 8.8 块/秒设计。
- 必修：
  1. bridge 不再逐块取区块头。改为每 ~1 s 一次 `eth_getLogs`，范围 = 上次已完成块+1 到当前头，**按 watchlist 地址过滤**（地址多时分批，但每秒合计请求仍受 gate 限制）；区块头只在需要时间戳或检测 reorg 时抽样获取。或者改用 `$RPC_RH_ALCHEMY_WSS` 的 `eth_subscribe("logs", {address: watchlist})` 推送（订阅经 gate 记账）——二选一，优先区间 getLogs（可补洞、可证覆盖）。
  2. 覆盖率改按区间计算：已用 getLogs 覆盖、无缺口的块数 ÷ 链上块数，空块自然包含在内，仍要求 ≥95%。
  3. 核对 engine_processed_events 的统计口径。
- 请求上限保持：冒烟 12,000、2 h 100,000、gate 12 rps；按 1 次/秒的区间取日志估算，冒烟约 900 次 + bootstrap 约 1,200 次，远低于上限。
- 执行器：spec 问题，沿用上一档，不计失败。改好后新目录冒烟，PASS 先 notify 一级。

## R-044 区间冒烟裁决（一级 19:56Z）：Alchemy 免费档 getLogs 一次 ≤10 块（spec 遗漏，同档重做，不计失败）
- 一级只读核 run-20261010T193151Z-alchemy-range：第一个区间 85250409–85250411（3 块）成功，此后 from 一直停在 85250412，to 越拉越大（20 块 → 8,783 块），1,286 次 getLogs **全部 fetch_success=false**。根因：**Alchemy 免费档 eth_getLogs 单次范围上限 10 块**（节点 L1 代理当初也因此设 blocks-to-read=9）。bootstrap 90%（846/941），交付的 3 个事件 engine 全部处理，engine 侧正常。
- 必修：
  1. 每次 getLogs 范围硬上限 **10 块**（超出就切片，按顺序补齐）；
  2. **不带 address 过滤**，每 10 块 1 次请求取全部 logs，在本地按 watchlist 过滤（链上约 8.8 块/秒 → 约 0.9 次/秒，远低于 12 rps；若单次返回超出大小限制再按 5 块切）；
  3. 请求失败时把 JSON-RPC error 原文（脱敏）记进 ledger/metrics，不能只记 false；连续失败 ≥10 次就停机报告，不能无限扩大区间。
- 其余不变：12 rps、冒烟 12,000 / 2 h 100,000 请求硬上限、429 即停、覆盖率 ≥95%。新目录冒烟，PASS 先 notify 一级。

## R-044 夜间授权（一级 2026-10-10T20:08Z，用户去睡觉，一级会话将交接）
- 本线夜间可自主推进（只读、不发交易）：区间修复（PID 65471）验收 → 新目录 900 s 冒烟 → **PASS 后直接跑 2 h，不必等一级回复**（仍要 notify）→ 用 B 包（d0709635）做事后对照 → 报告 ≤25 行。
- 冒烟 FAIL：归档原始输出、notify，按阶梯 v2 最多再修一次；第二次仍 FAIL 就停下等下一任一级，不得放宽判据、不得换端点或加 key。
- 一切真钱运行禁止；Alchemy 请求硬上限和 429 即停照旧。

## R-045（一级 2026-10-10T20:45Z，用户授权）：R-044 期间并行做 RH 未触达机会类别（离线为主）
- 用户原话（20:40Z）："你注意盯着几个session的二级，让他们不要闲置，浪费时间成本，最大化更广泛的研究所有过去未触达的链上套利机会。包括不限于现在跟进的 三跳四跳等的研究。"
- R-044 夜间授权与流程不变，优先级最高；以下与之并行，各挂 PID 守护，阶梯 v2 从 flash-medium 起步。**不用 Alchemy key3**（留给 R-044 的请求上限），只用 P3 已有语料或 R-004 免费公共 RPC 池。
- **R-045a JIT 流动性**：RH V3/V4 池同块内 mint→swap→burn 模式，统计笔数、提供者数、top1 份额、手续费收入减 gas，判断是否有低竞争空间。
- **R-045b RH 借贷清算（Morpho 之外）**：列出 RH 上的全部借贷 / CDP 协议，统计 7 天清算事件、清算者数、单笔利润、gas、最小参与资金；与 wsNET L1 结论对照，不重复已测部分。
- **R-045c 大额 swap 后的回补套利（backrun，只测量）**：大额单池 swap 之后同块或下一块内由他人完成的价格回归交易，统计笔数、金额、执行者数，以及间隔块数分布（判断慢速路径是否有份）。
- 每项交付 `REPORT-R045<x>.md` ≤30 行，按三档分类；做完一项立即派下一项；积压清空后自拟下一批（TASKS.md 写理由），只读、免费范围内直接派。硬线不变：真钱禁止，探针授权不扩大。

## R-044 十块冒烟裁决（一级 2026-10-10T20:58Z）：判 PASS（关机伪失败），直接起 2 h
- 一级只读核 run 20261010T202745Z-alchemy-tenblock 的 ACCEPTANCE / bridge.metrics / gate.metrics：链上 8,788 块、交付 8,777 块，**覆盖率 99.87%**，内部缺口 0、未完成区间 0；engine 事件 7,198/7,198；gate 8,698 次请求、429/额度错误 0、峰值 12 rps。
- 两项 false 都是关机时序造成的：`tail_missing` 85291833–85291843 正好是窗口最后一片（11 块，约 1.25 s）；WS 1006 断开的时间戳 = window_end_mono_ns。`coverage_ge_95` 被 gap 判据连带置 false。
- **裁决**：本次冒烟按 PASS 处理，**不计失败、不返修**；用同一二进制和同一配置直接起 2 h，按夜间授权完成 B 包对照和 ≤25 行报告。
- 判据澄清（2 h 同样适用）：只有在窗口结束前最后 2 片（≤20 块）以内、且时间戳 ≥ 窗口结束的 tail 缺口和 1006，才算关机伪失败；必须照实计入覆盖率分母，并在报告中列明。窗口中途的任何缺口或断连仍判 FAIL。
- 报告另列：bootstrap 成功率 90.4%、tri_state_incomplete 11,564 对命中/漏报的影响；2 h 的 Alchemy 请求数与估算 CU（冒烟里 eth_call 6,666 次，按此速率 2 h 约 5.3 万次，仍低于 10 万上限；若中途逼近上限按 gate 停机，照实报告）。

## R-045b 裁决（一级 2026-10-10T21:35Z）：越界已核无泄露；交付只算桌面结论，补链上测量 R-045b2
- 越界核查：一级只读核 `onchain-research-data/20261009/R029-phase2/rpc_raw/alchemy.jsonl`，其中不含 Alchemy key（按 key 值匹配 0 次，带 key 的 URL 0 次）；三个 r045b 工作树 HEAD 中也没有真实 key（唯一命中是 9/23 测试文件里的占位串）。**结论：无泄露，记录在案，不追究**。今后 rg 检索要排除 `rpc_raw/`、`secrets/`、`*.env`。
- 031316d1 合入，定性为**桌面结论**：只有官方资料里 4 个带 chainId 4663 的候选地址，扫描区间为 0，不构成链上普查。
- **R-045b2（新任务，flash-high 起步，限时 45 min，挂守护）**：对这 4 个地址：①在链头 `eth_getCode` 确认已部署；②用 R-004 免费 RPC 池，按各端点的 getLogs 区间上限切片，扫最近 7 天（扫不完就先扫 24 h，并照实写覆盖率）的清算 / 拍卖事件。topic 必须在运行时用 keccak 从官方 ABI 签名算出，并加单测断言；③统计事件数、清算者数、top1 份额、单笔收益估值、gas、最小参与资金。不用 Alchemy key3。交付 `REPORT-R045B2.md` ≤30 行。

## 常设规则（一级 2026-10-10T22:12Z）
- 两轮验收后仍只部分交付的研究任务，二级**自行**部分接受：已证部分合入，其余写 UNKNOWN / NOT_TESTED / 证据待齐并加附注，不做第三轮审，不必交一级，在 REPORT 里记录并 notify。只有与一级指令冲突、涉及安全或资金、或需要额外付费额度时才 ESCALATE。

## R-044 裁决 + R-044C（一级 2026-10-10T23:38Z）：运行部分接受；核心对照不收口，按明确口径重做
- 接受 936d1bf3：运行 PASS、分母 / 时延 / schema / 34 份抽样回执。命中率等指标继续 UNKNOWN 的现状记录在案。
- 但这是本线的核心问题（影子信号与对手实际成交的对照），**不适用两轮收口**，另开 R-044C。执行器**直接用 luna medium**（本题 agy 交付已被假测试覆盖），45–60 min，挂守护；只用冻结的 formal 输出，加 key3 定额补采。
- **口径（写进 spec，不得改动）**：
  1. **对手原子套利全集**：窗口 85297598..85367609 内，凡触及 watchlist 非 hook 池、且在同一 tx 内有 ≥2 个 swap 事件的交易，取其 receipt，用 Transfer / WETH Deposit / Withdrawal 算 tx.from 及其 to 合约的逐 token 净变动；同一资产首尾闭合、其他资产 ≤dust 的才算套利（若 gen 的 `cycle_closure.py`（G-024M）已合入就直接用）。记下：块号、idx、池集合、起始资产、毛利（原生单位）、gas。
  2. **命中（Hit）**：我方 order 的信号块为 N，池集合 ⊆ 某笔对手套利的池集合，且该对手套利落在 N+1..N+3 块。
  3. **漏报（FN）**：对手套利的池全在 watchlist 非 hook 池内，但 [N−3, N] 内我方没有任何池集合有交集的 order；分开记"我方根本没信号"和"有信号但没下单"。
  4. **误报上界（FP）**：我方 order 在 N+1..N+3 内没有任何对应的对手套利。可选：在 N 状态下用 `eth_call` 复算报价，区分"真有利润但没人做"和"报价错"。
  5. **可达净利**：对 Hit 取对手实现的毛利减去我方估算 gas，给出分布（p50 / p90 / 合计），并按 2 h → 日化；USD 换算用同块池价，换不了就保留原生单位。
- **请求预算**：key3 本任务 ≤ 20,000 次请求（gate 记账，429 即停）；receipt 优先批量取。
- **交付**：`REPORT-R044C.md` ≤30 行 + 逐笔对照 CSV；二级抽 3 笔 Hit、3 笔 FN、3 笔 FP 逐字核对 raw。做不出来就写清卡在哪一步，不要用猜测填。
- 补充（一级 23:36Z）：key3 在 Ohio `~/ohio_research/r044-shadow/secrets/alchemy_rh.env`（0600，只能 source，不得打印 / 复制 / 拷回 Mac）。R-044C 补采 receipt 一律在 Ohio 上经 R-044 的同一个 gate（复用 gate_state 计数）发出，Mac 端执行器不接触 key；变量名由二级在 Ohio 上 `grep -o '^[A-Z_]*=' <文件>` 只看名字确认。

## R-044C 初步结果解读 + R-044D（一级 2026-10-11T00:40Z）
- 一级读 00:33Z 通知（部分采集，待二级验收）：Hit 5、FN 840（无信号 127 / **有信号未下单 713**）、FP 上界 261 / 269、order UNKNOWN 3。**初步含义**：我方只捕到约 0.6% 的对手非 hook 套利；最大缺口在"有信号却没下单"，其次是我方下的单绝大多数没人做（报价可能有误）。全量采集未完成，以上数字只当方向判断。
- R-044C 按两轮规则可以部分接受，Hit / FN / FP 计数照实保留，并标明为部分样本。
- **R-044D（离线诊断，luna medium，45 min，挂守护）**：
  1. **713 笔有信号未下单**：按 engine decision / tri_decisions 日志里的拒绝原因分桶（税 UNKNOWN fail-closed、tri_state 不完整、利润低于阈值、gas、冷却、其他）；每桶给出笔数，以及对应对手套利的毛利合计（原生单位）。
  2. **127 笔无信号**：分成池不在 watchlist、bootstrap 失败、状态不完整、事件没送达、路径不在枚举里（例如 4 跳或以上）。
  3. **261 笔 FP**：抽 30 笔，在信号块 N 的状态下用 `eth_call` 复算报价（key3 经同一 gate，≤3,000 次请求），分成"报价确有利润但没人做"和"报价错（状态过时、税、精度）"。
  4. 交付 `REPORT-R044D.md` ≤30 行。结论要能回答："如果修掉排第一的拒绝原因，命中率上限能到多少"。
- 不改 engine 代码，不重跑在线影子；R-044 线的真钱运行仍禁止。

## R-044C 续作批准（一级 2026-10-11T00:42Z）
- 批准：同一 luna medium 续作 20 min，补完 4,251 个计划元素和 18 个缺口块，并完成 tx / WETH / gas 闭环。请求沿用原 gate 账本，**总上限仍是 20,000（剩 5,323），不增加**；429 即停。不算升级，也不算第三轮审。
- 续作结束后（不论是否补齐），按 00:40Z 的 R-044D 规格接着派离线诊断；如果续作补齐了闭环，R-044D 的分桶就用补齐后的 Hit / FN / FP。

## R-044D 补充（一级 2026-10-11T01:00Z）
- 用 R-044C 最终数字作为分桶基准：Hit 5（3 笔唯一对手 tx）/ FN 759（无信号 123、有信号未下单 636）/ FP 上界 261 / UNKNOWN 3。
- WETH 地址不要猜：在链头对 watchlist 里 Uniswap 官方 router 调 `WETH()`（V2 router）或 `WETH9()`（V3 periphery），两个结果一致才采用，同时记录 getCode 的 SHA；内部原生转账缺 trace 的，就只用 WETH Deposit / Withdrawal 和 tx.value 计算，并标注"不含内部原生转账"。拿到 WETH 地址后，先对 Hit 5 和 FN 抽样 30 笔做经济闭环（≤500 次请求，在同一 gate 内）。

## R-044D 裁决 + R-044E / R-044F（一级 2026-10-11T01:25Z）
- 接受 aa1921a9：636 笔有信号未下单中，**tri_state 不完整 516 笔为最大桶**；修复后按唯一 tx 计算的命中上限为 519/759（68.4%，不是收益预期）。FP 复算因 getCode 超时锁存而未做，记为 UNKNOWN。
- **R-044E（离线，luna medium，45 min，挂守护，不发 RPC）**：从 formal 输出逐个定位 tri_state 不完整的根因：缺哪类状态（V3 tick bitmap / tick 区间超出窗口 / V2 reserves / 税 / 小数位），对应哪些池，以及它与 bootstrap 失败（460 次）、未初始化窗口的关系。结论要给出：**换成不限量状态源（家庭节点）后能补上的占比**，以及仍需改 engine 才能补上的占比。交付 `REPORT-R044E.md` ≤25 行。
- **R-044F（预案，先只写规格，不启动）**：家庭节点（`192.168.3.111:8547`，一级 01:20Z 测得 84.79M，预计约 08:20Z 追平）追平后，用它做 bootstrap 和区间 getLogs 的数据源（没有 10 块限制、不受限量），在 Mac 上用同一二进制和 watchlist 重跑 2 h 影子模式，再按 R-044C 口径做对照。前提：节点 `eth_syncing=false`，且链头附近状态可查。规格写好后交一级，等节点追平再放行。
- R-044F 补充（一级 01:28Z）：d343 二进制是 Linux musl，Mac 上不能直接跑。预案按以下优先级写：①用同一源码 commit 在 Mac 本地编译 aarch64-apple-darwin（SHA 会变，报告写明"同源不同二进制"，先用 R-044 formal 的冻结输入离线重放，与 d343 输出逐条比对一致后才可用）；②在家庭节点所在的 Linux 机上跑 d343 原二进制（需要用户给该机账号，记为用户事项）；③Ohio 经 Tailscale 访问（需要用户执行 `tailscale up`）。①现在就可以离线准备和验证。

## agy 额度耗尽期间的执行器安排（一级 2026-10-11T01:45Z，依据用户 20:40Z"不要闲置"的指令）
- 事实：agy（Gemini）自 22:20Z 起多次返回 HTTP 429 RESOURCE_EXHAUSTED "Individual quota reached"；01:40Z 一级核查时没有任何 agy 进程在跑。
- **一级裁决**：这不是绕过预算，而是用户明确要求不得闲置下的执行器替换，由一级授权、一级负责。额度恢复前：
  1. 新任务和被 429 阻塞的任务一律**直接从 codex luna medium 起步**，阶梯为 luna medium → luna high，每档 1 次；429 退出不计实现失败。
  2. **并发上限：每条线同时最多 2 个 luna**（保护 codex 周额度）；优先派影响最大的任务（liq：R-044E 返修 / R-044F 离线准备；gen：G-024M 闭环模块；nevm：N-015 未完成的链）。
  3. 每整点用一个 ≤10 秒的最小 agy 调用试探额度（不发实际任务）；恢复后，新任务回到 agy flash-medium 起步。
  4. codex 若也出现额度错误：停止派新任务，notify 一级 [ESCALATE]，不要再换别的执行器。
- 其余硬线不变：只读，不发交易，不付费；数字来自原始数据。

## 用户确认（一级 2026-10-11T04:10Z）
- 用户原话（04:08Z）："我已经起床，可以继续用Luna"。01:45Z 的临时安排转为**用户确认的常设安排**：agy 额度不可用时直接用 luna medium → luna high；每线 ≤2 并发不变；整点 agy 探测保留，恢复后新任务回 agy。

## R-044F 路径③已打通（一级 2026-10-11T04:40Z，用户已完成 tailscale 登录）
- Ohio 已加入 tailnet：`ohio-research` = `100.95.233.42`（`--accept-dns=false --accept-routes=false`）。从 Ohio 只读访问家庭节点 `http://100.107.67.17:8547`：chainId `0x1237` ✅；tailscale ping 直连约 263 ms；**单次 RPC 往返约 0.52 s**（5 次稳定）。
- 节点仍在追块：04:40Z 高度 85,296,080，目标 85,561,966；预计约 2–3 h 后追平。**追平（eth_syncing=false）前不得启动 R-044F 在线运行**。
- R-044F 规格按路径③更新：在 Ohio 上跑原 d343 Linux 二进制（不重新编译）；bootstrap 和区间 getLogs 改走家庭节点。由于每次往返约 0.5 s，**必须用 JSON-RPC batch 加并发**（建议 batch ≤50、并发 ≤8，并先用 100 次请求做吞吐冒烟），并记录 bootstrap 完成耗时。区块推进仍可用 Alchemy key3 区间 getLogs 作对照源（≤10 块切片），两者都要记 ledger。
- 结论只回答"状态完整性修复后命中率是否上升"，不评估延迟（Ohio→家庭节点 0.5 s 不代表实盘路径）。现在可先离线改配置、写好 batch 客户端，并做 100 次请求的吞吐冒烟（家庭节点只读，无额度限制，但并发 ≤8，避免拖慢它追块）。

## R-044F 冒烟裁决 + R-044G（一级 2026-10-11T05:00Z）
- **二进制**：正确文件是各 run 包里的 `pack/bin/rh-engine-aarch64-unknown-linux-musl-tri3-9c89292`（SHA d3430b50…，一级已在 Ohio 上对 5 个 run 目录逐一核对）；同目录下的 `pack/bin/rh-engine`（f076752d…）**不是** formal 用的那个，不要用。
- **冒烟**：吞吐 41 个元素/s、0 次 429，**传输层接受**。UNKNOWN 停机是正确行为，不计失败。
- **关键线索**：72 个 V3 类池的 slot0 中，**26 个返回 6 个 word、46 个返回 7 个 word**，另有 9 个 revert。6-word 的 slot0 符合 Velodrome/Aerodrome Slipstream 一类 CL 分叉（没有 feeProtocol）；revert 的可能是 Algebra（用 `globalState()`）或 V4。一级判断：**这很可能就是 R-044E 中 16,362 次"slot0 初始化失败"的根因**，即 engine 按 7-word 的 Uniswap V3 解码，其他分叉全部初始化失败。
- **R-044G（luna medium，45 min，挂守护；只读，用家庭节点做链头查询，或者用免费 RPC 池）**：
  1. 对 watchlist 内全部 V3 类池按 `factory()`、`slot0` 返回长度、`globalState()` 是否可调、bytecode 哈希聚类，识别分叉类型（Uniswap V3 / Slipstream / Algebra / Pancake V3 / 其他）；每类列出池数和代表地址。
  2. 用 R-044E 的数据统计：tri_state 不完整的 16,362 次中，各分叉类型分别占多少；R-044C 的 636 笔有信号未下单、759 笔 FN 里，涉及这些分叉池的各占多少。
  3. 读 engine 源码（tri3-9c89292 对应的 commit），确认 slot0 解码和 multicall 处理是否只认 7-word，并给出最小修复方案（**只写方案，不改代码**），以及修复后可补上的上限占比。
  4. 交付 `REPORT-R044G.md` ≤25 行。若确认是根因，一级再决定是否派 engine 修复，并在家庭节点上重跑。
- R-044F 正式运行仍然等家庭节点 `eth_syncing=false`（约还差 24 万块）。
- R-044G 补充（一级 05:06Z）：05:00Z 规格已授权只读采集。phase1 由二级抽查通过即可，直接在 Ohio 研究目录经家庭节点运行采集（batch ≤50、并发 ≤8），不必等一级；采集完成后按原第 2–4 项出报告。

## 方向重排（一级 2026-10-11T05:25Z，依据 0 级顾问复盘 + 用户指示）
- 总计划：`docs/onchain-research/PLAN_20261011_ADVISOR_CN.md`；顾问复盘：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-review-b64b59/research/review-20261011/reports/链上套利研究轨迹复盘.md`（§3 错误、§6 下一步）；分题笔记：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-review-b64b59/research/review-20261011/research_notes/链上套利研究轨迹复盘/`。
- 用户原话（05:20Z）：参考顾问建议查漏补缺、安排二级三级工作。

- **立即停止**：R-045 系列（3.4% 抽样语料，全部 UNKNOWN）；在跑的到期即止，只做归档。
- **R-044**：R-044G 允许完成，交付后 RH 线转为待命（触发器：某协议周量 ≥$100M 且我方捕获率 <50%）。**R-044F 在线重跑暂缓**，等一级看完 R-044G 再定；不追加 engine 工程。
- **L-B（推进 B，luna medium，挂守护）股票代币周末 / 开盘窗口观测，只记录，不下单**：
  - 假说：周日夜 RH 股票代币价 / 隔夜基础股报价领先于 HL trade[XYZ] 股票永续（外部证据：代币价预测周一开盘方向 84%；永续到周日 20:00 ET 仅定价缺口中位 26%；详见笔记 B3 §3 E8 / C1 / R6 / R8）。
  - **今晚首次实时观测：2026-10-11 23:50Z → 10-12 02:00Z**（美东周日 19:50–22:00，跨过 20:00 ET 铸造窗口重开）。每 10 s 记录：RH 官方 `https://api.robinhood.com/rhj/prices/{symbol}`（原始 bid/ask、isTradingHalt；≤1 req/s 轮转标的；返回值须乘 `/rhj/assets` 的 `currentMultiplier`）；RH 链上主池 slot0 价（官方合约地址，注意 GME 有 354 个冒牌合约）；HL xyz 永续 mark / mid（HL info API，从 Mac 或 Ohio 调用，**不得从 HL 实盘机器人所在 VPS 调用**）。标的：选 RH 与 xyz 都有、流动性最大的 6–10 只。
  - 回看（1–2 天，并行）：用 HL xyz `candleSnapshot` 加 RH 链上历史价（Alchemy archive `eth_call` 可用，getLogs ≤10 块），对 RH 主网以来约 14 个周末，算周日夜偏离与周一开盘方向的一致率及幅度。
  - 通过：净 edge > 2× 往返成本（HL taker 费 + 滑点），且 ≥4/6 个周末同向；止损：≥4 个周末无净 edge，或信号被小流通量 / meme 池污染。
  - **脚本必须在 23:30Z 前完成冒烟**（拉 5 分钟数据验证字段），23:50Z 自动起跑，02:00Z 自动停，shell 守护 notify。交付 `REPORT-LB-<日期>.md` ≤25 行。
- 另：把 DECISION_GATE 与 HANDOFF_20261010 中"wsNET 自 10/9 起 0 笔""Ohio feed 被重置""封禁至 10/15"标注为过时（顾问 §4.1 冲突 2 / 附带冲突 10），文档修改即可。

## L-B slot0 解码提示（一级 2026-10-11T06:52Z）
- R-044F 冒烟已实测：RH 上 V3 类池的 slot0 有 **6-word（26 个，疑似 Slipstream 类分叉，没有 feeProtocol）** 和 7-word（46 个）两种，另有 9 个会 revert（疑似 Algebra 的 `globalState()` 或 V4）。L-B 的 16 条解码失败很可能就是这个原因。解码器应按返回长度分支（6 / 7 word 只取前两个字段 sqrtPriceX96 和 tick 即可），revert 的池改走 `globalState()`，或者对 V4 走 StateView `getSlot0(poolId)`。请把这条转给 luna high 执行器（截止 07:25Z），并与 R-044G 的分叉识别结果共享。
- 采样间隔达不到 10 s 可以放宽到 15–20 s，标的减到 6 只，夜间观测优先保证能跑起来。

## L-B 状态源裁决（一级 2026-10-11T07:18Z）
- RH 官方 RPC 对 Mac 返回 403（code 1010，疑似 Cloudflare 拦截），不计失败。
- **运行位置：Mac**。**状态源（池 slot0）按优先级**：
  1. 家庭节点 `http://192.168.3.111:8547`（Mac 与它在同一 LAN；只读）：需 `eth_syncing=false`，且链头与 Alchemy 链头差 ≤5 块才启用；每轮先比较一次链头，落后就自动切到 2。一级估计约 09:20Z 追平，23:50Z 前一定可用。
  2. Alchemy key2 的 RH 端点（`~/.config/mev-research/alchemy_rh_key2.env` 的 `STATE_RPC_URL`，只 source 不打印）：作为冒烟源和备用源；L-B 累计 ≤150,000 CU，429 即停。
- RH `/rhj/prices`（api.robinhood.com）与 HL info 保持原样（这两个没被拦）。
- 现在就用 key2 做 5 分钟真实冒烟（≤500 次请求）；通过后按原计划 23:50Z 自动起跑，起跑时脚本自行判断家庭节点是否可用，状态源选择写进每行记录。

## 家庭节点已可用于 RH 历史研究（一级 2026-10-11T07:30Z，用户指示"先用已同步部分"）
- 端点：`http://192.168.3.111:8547`（Mac 在同一 LAN，单次 RPC 3–30 ms；Ohio 经 Tailscale `http://100.107.67.17:8547`，单次约 0.5 s）。只读，无额度。
- 一级实测（07:25Z，节点仍在追块，头部约 85.60M，目标约 85.66M）：
  - 历史状态 ✅：`eth_getBalance` / `eth_getStorageAt` 在 80,000,000、82M、83M、84M、85M 及离链头 50 万块处均返回正常值；batch 100 次 getStorageAt 约 0.45 s，100/100 成功。
  - 大区间 getLogs ✅：1,000 块 1.3 s（1.18 万条）、5,000 块 6.2 s（5.9 万条）、20,000 块 25.6 s（23.4 万条）；80,000,000 起 2,000 块也能取到 4.36 万条。
  - **trace ✅**：`debug_traceBlockByNumber`（callTracer）可用，能补内部原生转账和 hook 调用。
- 限制：链头仍差约 5–6 万块（约 2 h 追平），**最新状态用途**（实时观测）在追平前仍走 key2；历史分析现在就切。
- **负载纪律**（节点在追块，不要拖慢它）：全体合计并发 ≤8、batch ≤50、getLogs 单次 ≤5,000 块、trace 单次 1 块；每条线只能有 1 个任务同时打节点；记录请求 ledger。

- liq 分配：①**L-B 回看**改用家庭节点（RH 主网以来约 14 个周末的池价 eth_call @ 历史块，不再受 Alchemy 限制），与 HL `candleSnapshot` 对齐；②R-044G 的分叉识别和采集改用家庭节点（Mac 端直连），不必走 Ohio。L-B 今晚实时观测的状态源规则不变（追平且链头差 ≤5 块才用家庭节点）。

## R-046（一级 2026-10-11T08:05Z，用户要求评估"拼速度能否赚钱"）：毫秒级竞速可赢性测量，不需要自建节点
- 背景：用户问在 Ohio 自建节点或付费 BlockRazor / EIRA 能否有把握赚钱。一级判断：延迟关键路径是"sequencer feed → 我方 engine → sequencer"，**节点不在这条路径上**；决定胜负的量是"对手对触发的反应时延 Δ"，这个量从未在毫秒级测过（只有块级：87% ≤1 块）。本任务用现有条件把它测出来。
- **步骤1 feed 计时录制（Ohio，官方 feed 单连接；沿用 R028/R029/R032 授权与 `liq-feed.lock` 互斥）**：用 R-040 的 Rust 解码器（ae23cb93 / a0b2bd47…），每条消息记录：feed seq、到达 wall_ns 与 mono_ns、tx hash、from、to、selector、calldata 长度（不存完整 calldata）。连续 24 h；gzip 滚动落盘，总占用 ≤2 GB，根分区剩余 <3 GB 即停（Ohio 当前只剩约 6 GB）。
- **步骤2 我方同口径基准（零值自转账探针，沿用 10/9 探针授权：探针 EOA 与 key 路径不变，日 gas ≤$1，10/16 前累计 ≤$3；已用约 $0.063）**：在 feed 上随机选 50 个 swap 类消息作为"触发"，到达即发零值自转账，其中 25 笔走官方 sequencer、25 笔走 BlockRazor 免费档（≤1 笔 / 5 s）。测 Δ_ours = 我方 tx 在 feed 中的到达时间 − 触发消息到达时间。预飞 PASS、runner SHA 写入报告、UNKNOWN 即停，按原授权规则执行。
- **步骤3 对手 Δ（Mac，家庭节点 archive + trace）**：识别窗口内对手原子套利（逐资产净变动闭合，含 trace 内部转账；不要用 `cycle_closure.analyze` 的 closed_loop），确定其触发（同块或前一块中最近一笔触及该套利任一池的 tx），Δ_comp = feed 到达(arb) − feed 到达(trigger)。按腿数（2 / 3 / 4+）、hook 与否、top bot、金额分层，给出分布（p10 / p50 / p90）。
- **判定**：
  - 按金额加权，若对手 Δ_comp 中 ≥20% 大于我方 Δ_ours 的 p90 → 现有 Ohio 条件下速度可赢，**不需要自建节点**，瓶颈在 engine 覆盖面和 3 腿合约；
  - 若对手 Δ_comp 的 p50 ≤ 我方 Δ_ours 的 p50 → 拼速度不可赢，自建节点或付费都改变不了（顾问"放弃拼延迟"的结论成立）；
  - 若 BlockRazor 路线的 Δ_ours 显著优于官方路线 → 才评估付费档。
- 执行器：录制器和探针 runner 涉及真实发送，按协议从 luna medium 起步；分析用 luna medium。交付 `REPORT-R046.md` ≤30 行。**优先级高于 R-044G 收尾，与 L-B 并行**（L-B 不用 feed，互不冲突）。

## 执行器临时切换（一级 2026-10-11T08:15Z，用户指示）
- 用户原话："agy的gemini额度马上用完，下一轮恢复额度要6小时之后，你可以让各二级指挥暂时把三级工作转到codex cli的 gpt-luna medium或high。"
- **即日起约 6 h（到 ~14:15Z）**：所有新派三级任务和返修，一律用 codex `gpt-6-luna`，medium 起步，失败升 high；**不再派 agy**（包括整点探测之外的任何 agy 调用）。每线并发 ≤2 不变。正在跑的 agy 任务让它跑完，若因 429 退出，就按 luna medium 原题重派，不计失败。
- ~14:15Z 后由整点探测确认 agy 恢复，再回到 agy 起步的阶梯。

## 探针授权重申（一级 2026-10-11T08:20Z）
- 用户原话："探针你认为该发就发，我早都授权给你了，你自行安排。"
- R-046 的 50 笔零值自转账探针**无需再请示**，按 10/9 探针授权的原范围直接执行：唯一探针 EOA、key 只按路径加载、零值自转账、日 gas ≤$1、10/16 前累计 ≤$3、预飞 PASS、runner SHA 写进报告、UNKNOWN 即停、跑完对账。范围之外（合约交互、非零金额、live_key）仍须用户另行批准。

## R-046 批准（一级 2026-10-11T08:22Z）：录制器直接启动
- NEED-APPROVAL 驳回其前提：本 INBOX 第 226 行"协议澄清"早已写明，"全机器同时只能有 1 条 feed 连接"限制的是**连接数**，**不是**只有 Nitro 才能连（R-018 / R-029 的 runner 已这样做过）。PROTOCOL 第 28 行的授权同样适用。
- **批准**：R046A 的 `record_only` 录制器（SHA e42c5e5a…，静态 aarch64）部署到 Ohio，立即开始 24 h 录制。条件：先取得 `liq-feed.lock` flock；确认没有其他 feed 连接；4xx 即停；gzip 总占用 ≤2 GB，根分区剩余 <3 GB 即停；守护进程退出时 notify。
- **探针发送端不要新写**：复用一级审过的 R-041 runner（已有 SHA 和 20 笔实盘记录），只改触发集（随机 swap 类 selector）和路由分配（25 笔官方 / 25 笔 BlockRazor 免费档，≤1 笔 / 5 s）。改动由 luna medium 完成、二级审 diff；按探针授权执行（用户 08:20Z 已重申，无需再请示）。录制开始 ≥1 h 后再发，让探针落在录制窗口里。

## R-046 裁决（一级 2026-10-11T08:48Z）
- 事实：Ohio `r046-record-20261011T082227Z` 只跑了 13 s（102 条 feed 消息），`reason: UNKNOWN: sidecar exited 1`，**24 h 录制目前没有在跑**。
- **A（录制器）**：计时录制只需要"到达时间 + hash + 类型"，**未知 tx 类型（如 0x4e）不得导致退出**：解码失败就记原始 type 字节、raw 长度、keccak(raw) 作为 hash，并标 `decode=UNKNOWN`，继续录。sidecar 崩溃即自动重连，并记录缺口区间（连续失败 ≥5 次才停机 notify）。改完立即重启 24 h 录制。这是 spec 澄清，原 luna 档位返修，不计失败。
- **实时 fanout 不需要了，改为非触发式探针**：50 笔零值自转账在录制期间按随机时刻发出（≥1 h 后开始，间隔 ≥5 s），在同一台 Ohio 主机上用 mono_ns 记录发送时刻 t_send，从录制里取我方 tx 的 feed 到达时刻 t_echo。我方等效反应时延 = (t_echo − t_send) + 1.06 ms（R-041 实测的处理时延）。对手 Δ_comp 按"触发到达 → 套利到达"计，两者口径可比，不需要把 feed 分发给 runner。25 笔官方 / 25 笔 BlockRazor 免费档不变。
- **B（对手套利识别）——口径澄清，同档 luna medium 重做，不算升级**：一笔 tx 计为原子套利，必须同时满足：(1) ≥2 个已识别 Swap 事件；(2) **没有任何池子的 Mint / Burn / Collect / ModifyLiquidity（流动性操作）**，也没有从零地址 mint 给 tx.from 或 to 合约的 token（WETH Deposit 除外）；(3) 起始资产净变动 >0，其他资产都在 dust 以内（用 trace 的内部原生转账一起算）。不满足的一律归"非套利 / 流动性 / 路由"，不进 eligible。用这条把"亏 100→80 + mint 100 被误判"的反例写成单测。B 要等录制完成才有数据，所以不急，今天内完成即可。
- R-046 B 口径补充（一级 08:58Z）：**同意二级建议**。闭环判定（起始资产 >0、其他资产 ≤dust）只看资产转移（Transfer、WETH Deposit / Withdrawal、trace 内部原生转账），**不含 gas 费**；gas（gasUsed × effectiveGasPrice，加上 L1 数据费如有）只在算净利时扣：净利 = 起始资产毛利 − gas。按此修正后合入 B，不算新一轮。

## 家庭节点已追平（一级 2026-10-11T09:14Z）
- 09:12:21Z `eth_syncing=false`；稳态链头比 Alchemy 落后 **5–8 块（约 0.6–0.9 s）**，6 次采样。
- 用途规则更新：①历史分析照常（负载纪律放宽为：全体并发 ≤16、batch ≤100、getLogs 单次 ≤10,000 块）；②非延迟敏感的实时用途（采样间隔 ≥5 s）可以直接用家庭节点作最新状态源，链头差 ≤20 块（约 2.3 s）即视为新鲜，超过就自动降级到 key2；③任何延迟敏感用途（竞速、发送）都不用它，家庭节点在中国、落后约 0.7 s。

- liq：L-B 今晚实时观测的状态源门槛由链头差 ≤5 块改为≤20 块，所以今晚应全程使用家庭节点，key2 只作降级备用。

## luna 并发上限取消（一级 2026-10-11T10:10Z，用户指示）
- 用户原话："其实luna没有名额限制"。**取消"每线 ≤2 个 luna"的上限**：只要任务彼此独立、都有 TASKS 行和 PID 守护，就可以并行派发。仍需遵守：同一题不重复派；访问同一外部端点的任务合计不超过该端点的限速；家庭节点合计并发 ≤16。
- 推进项里能拆开并行的子步骤（例如 G-A 各个波、L-B 回看的各周末、R-046 B 的分层分析）请拆开并行，缩短交付时间。

## R-046 方法更正（一级 2026-10-11T10:30Z，依据一级 Haiku 独立核查录制数据）
- 核查结论（09 点整小时文件）：121,295 条记录，JSON 解析失败 0；seq 缺口 17 处 / 共 58 个；单调时间戳 0 违例；9.61 消息/s、37.8 tx/s。**每条 feed 消息约等于 1 个 L2 块**（9.6 消息/s ≈ 8.8 块/s），同一消息里的 tx 共用同一个 recv 时间戳，只能靠 ordinal 区分先后。另外 recv→record_ready 中位 20.6 ms、p99 695 ms：请二级确认 `recv_monotonic_ns` 是在 socket 读取时采样（那就不受影响），还是在出队之后采样（那就要修）；并说明 58 个 seq 缺口是上游没发还是录制端丢弃。
- **方法更正：竞速比较改为"块内排位"，不再比毫秒 Δ**。sequencer 先到先排，块内 tx index 就是到达先后。
  - 对手：对每笔对手原子套利（触发在块 N），记录它在块 N+k 的 tx index，以及它前面有多少笔同样触及该套利池的 tx（同池竞争者）。按腿数、hook、bot、金额分层，得到"k=1 时 index 的分布"和"同池首位率"。这一部分**只靠链上数据 + 家庭节点就能做**，feed 录制只用于补充各块的发布时刻和缺口说明。
  - 我方：**撤回 08:48Z"非触发式探针"的指令**（那样排位没有意义）。改为**触发式**：一收到 feed 消息 N 就立即发零值自转账，看它落在 N+1 的第几位。实现方式：沿用 R-041 runner + R-040 sidecar 的现成触发链路（1.06 ms），**短暂暂停录制器约 10 分钟**来释放唯一的 feed 连接，在这段时间里发完 50 笔（25 官方 / 25 BlockRazor，≥5 s 间隔），然后立即恢复录制；录制缺口写进报告。触发对象：随机 feed 消息，至少一半选包含 swap 的块。
  - 判定：若我方 N+1 排位 p50 不劣于对手同类套利 k=1 排位的 p50，且对手同池首位率 <60% → 速度可竞争；否则不可赢（自建节点 / 付费也无法改变排位，除非 BlockRazor 路线排位明显更靠前）。
- 参考：R-041 已有 20 笔（selector 触发、top1 池）N+1 排位 p50=3，R-042 同池领先 1/94；本次扩大触发面并加入路由 A/B。

## R-046 采集批准 + 构建（一级 2026-10-11T11:10Z）
- **只读采集一律预先批准**：对家庭节点的只读请求（getLogs / getBlock / receipt / trace）不需要一级审核计划 SHA，按家庭节点负载规则（并发 ≤16、batch ≤100、getLogs ≤10,000 块）执行即可。
- **范围放大**：100 块太小，统计不出对手排位分布。改为覆盖 **R-046 录制窗口（85,7xx,xxx 起，09:05Z→）全部区块 + R-041 窗口全部区块**：先用 getLogs（≤10k 块 / 次）找出含 ≥2 个 Swap 的候选 tx，再只对候选所在块和前一块取完整区块与回执、trace。请求量按需，不设 302 上限，只受负载规则约束。
- **构建**：允许在 Mac 上联网 `cargo fetch` 补齐 `syn 3.0.7`（crates.io 官方源），不改 Cargo.lock；并安装 `aarch64-unknown-linux-musl` target，或改用 cross / zig 交叉编译。产出 SHA 写进报告；探针仍按触发式方案、在暂停录制约 10 分钟的时间段内发送。

## 并行扩展（一级 2026-10-11T11:25Z）
- **L-C RH 新币上线 / 铸造窗口重开监控**（顾问 §4.3、§6.3，到期 10/25）：①家庭节点扫最近 30 天 RH 上的 PoolCreated / Initialize（V3 / V4 / V2 工厂），对每个新股票代币统计上线后 72 h 内的池数、池间最大价差及持续时间、最先套平价差的地址；②每 10 min cron 轮询 `/rhj/assets` 做差分，出现新代币就 notify，并自动记录前 72 h 的池价。判定：上线窗口池间价差持续 >1 h 且套平者 ≥3 家 → 候选。
- 与 L-B / R-046 / R-044G 并行。

## 0 级顾问意见落地（一级 2026-10-11T11:50Z）
### R-046 判据修订（替换 10:30Z 的判定式）
1. **逐笔两两比较**：对每笔对手套利（触发块 N、落在 N+k、同池），判断"我方针对同一触发发出的探针排位是否在对手之前"。按**触发类型 × 利润分位**给出逐对胜率，再乘以该分位的美元额，得到 \$ 口径的可达份额。全体排位 p50 会掩盖"大机会竞争者更多、更快"。
2. **必须单独报告 k=0 份额**：对手若在触发块 N 内就落地，我方 N+1 排位再好也是 0。把 T9 的"87% ≤1 块"拆成 k=0 / k=1。
3. **探针要贴近真单**：零值探针跳过了"feed → 评估 → 模拟"（R-044 实测 p50 约 29 ms）。探针要么从 engine 的真实决策路径触发，要么人为加上 29 ms 评估延迟再发；两种都做也可以，分开报告。
4. **样本**：每条通道（官方 / BlockRazor）≥50 笔，跨 ≥2 个时段（美股盘中 vs 夜间）；探针预算仍在授权内（≤\$1/天）。
5. **先确认 RH 是否启用 Timeboost / express lane**（Orbit 可选；查 Nitro 配置、链上 ExpressLaneAuction 合约及其事件）。若已启用，排位由付费决定，整套测试改为评估竞拍成本。
6. **失败成本**：对手是否重复 / 多发；我方排第一但状态已被 k=0 消耗时的 revert gas。
- **新判定**：按利润分位加权的逐对胜率 × 对手 trimmed 日净 ≥ \$50/天，**且** k=0 份额 <30%；同池首位率 60% 保留为辅助指标。
### RH 线其他
- **R-044G 只做到"数据正确性"为止（≤半天）**：slot0 6/7-word 分叉识别与解码正确，影响普查覆盖；不借此重启 engine 竞速。G-022 tick 补全回放**推迟**。
- **新任务 L-H1（luna medium，家庭节点 trace）wsNET 卖出腿回放**：wsNET 历史 39 笔清算，用 trace 取卖出腿（走哪个池、价格冲击）；并估算"若在 TWAP 跳变前 60 s 在 −x%（x = 1/2/5）预置集中流动性，能成交多少、扣费后净多少"。用来检验"预置式策略"这一整类是否可行。交付 `REPORT-LH1.md` ≤25 行。

## 算力迁移（一级 2026-10-11T12:25Z，用户："Macmini主机有点扛不住了…占用资源的进程可以放到192.168.3.111，或者放到实盘机或U26D"）
- 事实：Mac mini 16 GB 内存，严重换页（累计 swapout 1,700 万页）；最大占用为 `gen_ga4_base_scope.py`（2.4 GB / 90% CPU）、`gen_ghp56_window --replay`（1.5 GB）、`gen_ghr7_window` ×4。一级已把它们 renice 到 15。
- **从现在起，Mac 只跑：codex 二级 / 三级会话、轻量 cron 和监控脚本（单进程 <300 MB）**。任何重计算、大内存、大批量 RPC 作业一律放远端：
  - **amd-mi50**（`ssh d3-111-claude`，即家庭节点本机，72 核 / 可用约 16 GB）：**所有 RH 家庭节点相关的回放和分析**（G-H、L-B 回看、L-H1、R-046 B / 排位分析、R-044G）。RPC 直接用 `http://127.0.0.1:8547`（本机，零网络延迟）。纪律：`nice -n 10`；单作业 ≤4 GB、合计 ≤8 GB；合计 ≤16 线程；不得影响 nitro（若 nitro 落后链头 >50 块就暂停作业）。工作目录 `~/mev-research/<线>/<任务>/`，用 rsync 同步所需的 tools / tests 子集（不整库复制、不拷 secrets）；结果和摘要 rsync 回外置盘原路径。
  - **U26D**（`ssh u26d`，8 核 / 可用约 9 GB，磁盘剩 31 GB）：**外部 API / 第三方 RPC 类作业**（G-A 的 Base / ETH Alchemy 回放、Morpho GraphQL、N-C census、Sui GraphQL）。Alchemy 改用 U26D 本机已有的 `~/.config/ats/secrets.env`（只 source 引用，不打印、不复制；用哪个 ATS key 写进 ledger，与 Mac 上的 key2 额度分开记账）。纪律：单作业 ≤3 GB、合计 ≤6 GB；数据 ≤10 GB，用完转存外置盘后清理（清理只删本任务目录，用显式绝对路径）。
  - **实盘机不放研究作业**（一级决定：避免影响实盘）。
- **迁移方式**：正在 Mac 上跑的大作业，若可断点续跑，就在下一个检查点停下，在远端用相同参数 `--resume` 续跑；不可续跑的，等跑完再说，**不要硬杀**丢进度。新派的重作业直接在远端启动；守护（PID 守护和 t2-notify）留在 Mac，通过 `ssh <host> kill -0 <pid>` 轮询。

## R-046 采集续作安排（一级 2026-10-11T12:30Z）
- 批准同档 luna high **续作一次**（资源型续作，不算新一轮，不计失败），预算 90 min，从现有断点（1482eade）继续。
- **在 amd-mi50 上跑**（`ssh d3-111-claude`，RPC 用 `http://127.0.0.1:8547`，本机 trace 无网络延迟），按 12:25Z 算力迁移规则：nice 10、单作业 ≤4 GB、≤16 线程，nitro 落后 >50 块就暂停。
- 优先顺序：①补齐 9,812 个 trace；②池绑定：直接对 emitter 调 `factory()`、`token0/1`、`fee`，V4 用 PoolManager 的 `Initialize` 事件把 poolId 映射到币对；③计价：用同块池价（相对 WETH / USDG）把起始资产折成 USD，拿不到的保留原生单位；④再按 10:30Z / 11:50Z 判据算 k=0 份额和逐笔两两的排位比较。
- 4,665 个多 swap 候选的位置 p50=3、同首池 5.2%，目前只是位置描述，不作可赢性结论——同意二级判断。

## L-H1 补采范围（一级 2026-10-11T13:20Z）
- 范围**只限已核实的 28 笔 wsNET 清算**（R033 的另外 11 笔不是 wsNET，不补）。同档 luna high 续作一次，90 min，在 amd-mi50 用本机 RPC 跑。
- 对每笔：取卖出腿所在池在**跳变前 60 s（约 −528 块）和清算前一块**的 slot0、liquidity、当前 tick 上下 ±5% 区间内的 initialized ticks 和 liquidityNet（V3 用 `ticks()` / `tickBitmap()`；V4 用 StateView）；hook 池只记录、不建模。
- 模拟：若在 T−60 s 以当时价格 P，在 [P×(1−x), P]（x = 1% / 2% / 5%）内预置 \$1k / \$5k / \$20k 的单边集中流动性（持有 USDG 或 wsNET 两种方向各算一遍），清算人卖出时我方能成交多少、手续费收入多少、仓位按清算后 10 min 的价格估值的盈亏。V3 数学按单区间近似即可，写明近似。
- 交付：逐笔 + 汇总（中位 / 合计 / 胜率），并给出"预置式策略"在该市场的可行性判断：日均净额 = 单次净额 × 近 30 天清算频率。注意近期 wsNET 全体清算毛额只有 \$0.4–1.0k/天，结论主要用于评估"预置式"这类方法本身，供 G-I 若发现其他 A 类定时市场时复用。

## R-046 时间表（一级 2026-10-11T13:58Z，用户询问"何时能判断我们是否够格做快线竞争者"）
- 一级对用户承诺：**初判 10/12 ~12Z**（夜间样本），**终判 10/13 ~02Z**（含美股盘中样本）。为此：
  1. **Timeboost / express lane 核查现在就做**（≤30 min，只读：RH 链上 ExpressLaneAuction 合约是否存在 / 有无竞拍事件；Nitro 节点配置 / 文档）。若已启用，立即 notify 一级，整套方案改为评估竞拍成本。
  2. **探针发送端 10/12 01:00Z 前就绪**（cargo 构建 + 二级审 diff）；第一批（夜间）在 10/12 02:00–06:00Z 发：官方 / BlockRazor 各 ≥25 笔，其中一半加 29 ms 人为评估延迟。第二批（美股盘中）在 10/12 14:00–19:00Z 补齐到每条通道 ≥50 笔。
  3. 对手侧：录制在 10/12 09:05Z 结束后 3 h 内出两两排位和 k=0 份额（在 amd-mi50 上跑）。
- amd-mi50 负载：家庭节点链头落后从上午的 5–8 块恶化到 9–82 块抖动（13:53Z 实测）。所有在 amd-mi50 上的作业**严格守 nice 10、≤16 线程**，并把"nitro 落后 >50 块就暂停"做成脚本自动判断，不能只靠人工。

## R-046 裁决（一级 2026-10-11T14:15Z）
- **Timeboost 核查由一级完成，结论：未启用**。家庭节点对 85,389,653..85,889,653（50 万块，约 16 h）用 topic 过滤扫 `AuctionResolved(bool,uint64,address,address,uint256,uint256,uint64,uint64)`（0x7f5bdabb…）和 `SetExpressLaneController(uint64,address,address,address,uint64,uint64)`（0xb59adc82…），**命中 0 条**（若启用，每 60 s 一轮必有事件）。排位仍是先到先得，R-046 方法成立。liq 的 Timeboost 子任务就此关闭，把这条写进报告。
- **补齐 adapter / 报价：批准同档 luna high 续作一次（90 min，amd-mi50，守负载闸）**，按优先级：①池绑定补到 ≥95%（剩余 12,626 个：factory() / token0/1 / fee；V4 用 Initialize 事件映射 poolId）；②35 笔缺执行证明的，用 trace 补；③native 字段从 trace 的 value 转账取；④USD 计价用同块池价（相对 USDG / WETH）。然后按 11:50Z 判据产出：逐对胜率（按利润分位）、k=0 份额、同池首位率。
- 这是终判路径上的关键一环，请与探针准备并行，10/12 09:05Z 录制结束后 3 h 内出对手侧结果。

## T-002 裁决（一级 2026-10-11T14:30Z）
- **负载 / 新鲜度闸门改为本地自洽判据**（公开参考 RPC 在 amd-mi50 上返回 403，这是失败关闭，判断是对的）：`eth_syncing == false`，并且 `now − latest_block.timestamp ≤ 10 s`，两条都满足才放行；否则暂停，每 60 s 重试。不再依赖外部参考链头。所有在 amd-mi50 上的作业（L-H1、R-046 续作、G-H 等）统一用这个闸门。
- **隧道凭据**：一级已核实，是 amd-mi50 上用户 d3 运行的 `cloudflared tunnel run --token …`，凭据写在进程参数里。已上报用户，由用户决定是否轮换；**各执行器今后在 amd-mi50 上禁止执行不带过滤的 `ps` / `ps aux` / `/proc/*/cmdline` 读取**，只能用 `pgrep -f <自己的作业名>` 或 `ps -o pid,comm`（不含 args）。已经出现过该凭据的日志或报告不要再引用、转发；如有文件中写入了该值，报一级（目前报告称未写入）。

## R-046 探针更正（一级 2026-10-11T14:25Z，用户指示）
- 用户原话："探针准备好就直接发，不用等夜间窗口。"→ **探针发送端二级审过 diff 后立即发第一批**（暂停录制约 10 min，发完立即恢复），不再等 02:00Z；美股盘中批照旧在 10/12 14:00–19:00Z 补齐到每通道 ≥50。
- **评估延迟由 29 ms 改为 8 ms**：29 ms 来自 R-038 的 Python 解码，已过时。改用 R-044 formal 实测的 Rust engine 决策时延 p50 = 8.197 ms。探针分两组（各通道各半）：**A 组 0 ms**（R-041 链路，约 1 ms，代表理论下限）、**B 组 +8 ms**（代表当前 engine 中位水平）。报告里分组给出排位分布和逐对胜率。
- 其余（官方 / BlockRazor 各半、≥5 s 间隔、零值自转账、探针授权限额、预飞 PASS、UNKNOWN 即停）不变。

## 工作模式切换：codex 二级进入收尾模式（一级 2026-10-11T14:55Z，用户指令）
- 用户原话（摘要）："codex 模型消耗比较快，二级三级的 codex cli 在完成手头工作后不再继续派给新工作……新的二级使用 session 里的 claude cli……二三级工作少用 codex gpt 系，改 claude 系。"
- **从现在起本会话不再派新任务**（包括自拟的下一批）。只把**在途**任务做完：已派执行器的验收、已批准的续作、已排程的事项（例如 R-046 探针发送与分析、L-B 今晚实时观测、G-E 越线观察、G-A GA4 回存、N-C 续迁）。在途任务的返修仍可按阶梯进行。
- 新的二级是 Claude CLI 会话 `c2-<线>`（协议 `ops/c2/PROTOCOL_C2_CN.md`）。在途任务全部收尾后（或你判断剩余部分适合交出），写 `ops/t2/<线>/HANDOFF_CODEX_TO_C2_CN.md`：在途 / 已完成清单、长期采集器的 PID 和截止时间、守护与 cron、未决风险、证据路径（≤40 行），然后 `t2-notify "[DONE] HANDOFF-C2 …"` 并停止。
- 一级新指令今后写到 `ops/c2/<线>/INBOX.md`，本 INBOX 只追加与在途任务相关的裁决。

## 归属拆分（一级 2026-10-11T15:20Z）
- 本会话（codex t2-liq）**只保留 R-046 探针发送端修复 + 首批发送 + adapter 续作**（真实交易代码）。**L-B、L-H1 验收、L-C、R-044G、R-046 分析侧立即交给 c2-liq**，你不要再对它们派活或验收，只在交接文件里列清 PID 与路径。
- R-046 探针首批发出后，把结果（每条通道、A/B 组的 N+1 排位分布、原始 journal 路径）notify 并写进报告；然后写 `HANDOFF_CODEX_TO_C2_CN.md` 停止。

## 新增：wsNET 定时探针发送（一级 2026-10-12，codex 收尾期例外，真实交易代码归 codex）
- 在 R-046 runner 上加"按时间戳触发"模式：读 `DATA/gen/c108/predicted_times.jsonl`（c2-gen 产出），在 ts_target − Δ（Δ = 0 / 50 / 100 / 200 ms）发零值自转账（探针授权范围内），记录发送 mono_ns、落块与 tx index。与 R-046 首批探针共用预算和限额。完成后把 journal 路径 notify 并写进交接，c2-gen 负责分析。

## R-046 探针：立即发送（一级 2026-10-12T16:40Z，覆盖此前所有探针功能要求）
- 事实：探针 EOA 链上 nonce 仍为 256（与 10/10 R-041 结束时相同），自用户 14:25Z 要求"准备好就发"以来**一笔未发**，发送端在功能扩展 / 返修中循环两个多小时。一级承认需求加得过多。
- **立即执行最小方案**：
  1. 暂停当前 luna medium 定时触发开发（PID 44907 可以跑完，但**不得阻塞**下面的发送）。
  2. 使用**一级已审、10/10 实盘发过 20 笔的 R-041 runner 原样**（原 SHA，不改代码），只改配置（若需要）：触发 = 原有触发集即可；路由 = 官方 sequencer（若该 runner 的配置原生支持 blockrazor_us 路由，就一半走 BlockRazor，否则先全走官方）。
  3. 停录制器约 10 分钟释放唯一 feed 连接 → 发 **20 笔** → 立即恢复录制；录制缺口写进报告。
  4. 预飞 PASS、探针授权限额（日 gas ≤\$1）、UNKNOWN 即停照旧。
  5. 发完 15 分钟内 notify：每笔的落块、N+1 tx index、路由，以及 journal 路径。
- 两组对照（+8 ms）和定时模式作为后续第二步，等这 20 笔数据出来后再说。

## 探针第二步：一级已审的新参数版本（一级 2026-10-12）
- 一级派 Sonnet 5.5 离线实现、一级复核通过：分支 `tier1/probe-params`，commit **1f06ea2a**（工作树 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t1-probe-params`）。改动只在 `scripts/liq_wsnet/r028_trigger_runner.py`（+185/−24）和新测试 `tests/test_r028_probe_params.py`；不加新配置键时行为与原版完全一致；手续费 / 预算 / nonce / gas / 金额 / 收件地址逻辑未动。一级独立复跑 7 个相关测试文件：**94 passed / 2 skipped**。
- 新配置键：`delay_arms_ms`（如 [0, 8]，按触发序号交替）、`route_arms`（如 ["rh_official", "blockrazor_us"]，只能用已有路由名）、`trigger_source: "timed"` + `timed_schedule_path` + `timed_leads_ms`（如 [0, 50, 100, 200]）。每笔在 journal 记 extra_delay_ms / delay_arm_index / route_arm / trigger_recv_mono_ns / send_start_mono_ns，定时触发另记 block_target / ts_target / lead_ms / market。
- 用法顺序：
  1. 先按 16:40Z 指令用 R-041 原版发完首批 20 笔（0 ms、官方），出结果；
  2. 然后部署 1f06ea2a（SHA 写进报告）：**美股盘中（10/12 13:30–20:00Z）**发第二批：`delay_arms_ms=[0, 8]` × `route_arms=["rh_official", "blockrazor_us"]`，共 ≥40 笔；
  3. wsNET 定时模式：c2-gen 的 C108b 产出 `predicted_times.jsonl` 后，`trigger_source="timed"`、`timed_leads_ms=[0, 50, 100, 200]`。**main() 的定时模式接线没有单测**，第一次运行前先用一个只含未来 2 行的小 schedule 做一次空跑冒烟（sender 不 ARM），确认事件按时产生。
- 探针授权限额照旧（日 gas ≤\$1，10/16 前累计 ≤\$3；当前累计约 \$0.063）。
- 一级补充（用户指示 2026-10-12）："探针发送顺序第二步也不用等美股时期，尽量早点拿到测试数据。" → 第二批（1f06ea2a，delay_arms [0, 8] × route_arms [rh_official, blockrazor_us]，≥40 笔）**首批 20 笔一发完就立刻发**，不等 13:30Z；美股盘中另补一批作时段对照（可选，视预算）。

## 官方 feed 403 事故裁决（一级 2026-10-12T17:20Z）
- 事实（一级在 Ohio 核实）：R-046 录制器约 7.5 h 内因"bounded reader-to-writer queue overflow"**重连 183 次**（约每 2.5 min 一次，548 个缺口），16:33:25Z 起官方 feed 对 Ohio IP 返回 **HTTP 403**（非可重试响应，疑似 Cloudflare / 速率封禁，参照 10/8 节点 IP 被封 7 天的先例）。之后探针程序 1 次、恢复录制器 1 次连接也都是 403。一级 08:48Z 的"崩溃自动重连"规则只限连续失败次数、未限频率，责任在一级。
- **立即冻结：Ohio 任何进程不得再连官方 feed**（包括录制器、R-041 runner、sidecar），直到一级另行通知。不重试、不换端点探测。
- 录制器修复要求（以后任何 feed 客户端都必须满足）：写入端不得阻塞读取（无界落盘或丢弃并计数，不得因队列满而断开）；断线重连指数退避（≥30 s 起，封顶 10 min），**每小时 ≤6 次连接**，收到 4xx 立即停止并 notify。
- **不依赖 feed 的工作照常推进**：
  - R-046 对手侧（链上数据，家庭节点）照常；工作日样本照常。
  - **wsNET 定时探针（1f06ea2a 的 `trigger_source="timed"`）不需要 feed**，只需 c2-gen 的 predicted_times.jsonl 和发送端点（官方 RPC / BlockRazor），可以在 Ohio 照常进行：先做两行空跑冒烟，再按 leads [0, 50, 100, 200] 发。
  - 需要 feed 触发的探针（首批 20 笔、第二批 0/8 ms × 双路由）暂停，等一级给新的 feed 来源（新 IP 主机或第三方 feed）。

## 新实盘机（一级 2026-10-11T17:50Z）
- 旧 Ohio 实盘机 3.18.104.246 已整体迁到 **18.188.1.151**（us-east-2b，私网 172.31.17.139，`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.188.1.151`），目录与路径不变（`/home/ubuntu/...`），用户将删除旧实例——**今后一律用新 IP，不再访问旧机**。
- **新机在 feed 闸门（分支 tier1/feed-guard @6ea9f29a，含 Rust sidecar 重连审查）部署并验证前，任何进程不得连接官方 feed**（硬规则：memory feedback-never-burn-ips）。定时探针（tier1/probe-params @1f06ea2a 的 timed 模式）不需要 feed，可先做。
- 一级总交接：`docs/onchain-research/HANDOFF_20261012_CN.md`。


## 一级快审：C027 续7 nonce 来源修复（2026-10-12T15:15Z）——PASS
- `ops/c2/liq/c020_controller.py`（工作树改动，SHA256 200e74e89c85a072…）：nonce 改从 rh_official 发送端点读取 pending + latest，两者必须相等，读取失败即 C020Blocked；canonical 独立只读校验保留。一级实跑 controller / c024b / e2e（不含 real_cadence 长例）33 passed。
- 按用户续7 授权"改代码后报一级快审再跑"：你第二轮完整 mock 通过后，即可用这一版（SHA 必须是 200e74e8…）部署候选并按 C027 第 3–5 条开批；护栏与续7 / 续7补充 完全一致（同类失败连续 3 次即停手上报）。controller 与测试改动由你提交（只 add 这两个文件），提交 hash 写进报告。
