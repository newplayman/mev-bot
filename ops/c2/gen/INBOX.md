# c2-gen INBOX（一级指令，编号 C-xxx）

## C-000（一级 2026-10-11T14:55Z）：接手对账
- 按 ROLE_CN.md 的"接手第一步"执行；不要派活、不要动 codex 在途任务。

## C-001（一级 2026-10-11T15:20Z）：立即接管，持续推进（按 PROTOCOL §6）
1. **GA4 终验**（现在派）→ 然后 **G-A 主线**：①定位截至 10/11 比 10/08 窗口多出的约 \$222k 毛奖励来自哪天、哪个市场、几个清算人（Morpho GraphQL）；若构成新的 Base 波，纳入回放；②对已回放的波给出 δ=1/2/3 块入场的可达份额与净额（扣换汇滑点和 gas），按"≥3 个波赢得占比 ≥15% 且推算月净额 >\$150"判定。
2. **G-I / G-J 验收**（现在派，并行）。
3. **G-H**（RH 在位者全口径对账，RH 线第一优先）：在 amd-mi50 守护准入下继续，单作业预算超 8 GiB 就**改小分片**，不要停；目标是对账 P3 \$108/h、车队 \$442/h、Bitquery \$46k/天三个口径，并按协议分层给出在位者净利和 top1。
4. **G-E**：22:58Z–05:00Z 观察窗口后出报告。**G-K**：每日读数。

## C-002（一级 2026-10-12）：重开 G-A，改测"同块竞争（δ=0）同梯队可行性"——用户指示，放弃规则已修订（见总计划 §6）
- C101 只证伪了"晚 1–3 块进场"。10/08 Base 波有 63 个清算人分 \$383.7k、top1 39%，说明同块竞争可容纳多家，正是用户说的"同梯队竞争"场景。
- **G-A0（agy flash-high 起，难则 Haiku xhigh；U26D 跑；只读）"赢家是怎么赢的"**：对 Base 10/08 15–18Z 波的 1,489 笔清算：
  1. 每笔清算 tx 与**触发它的预言机更新 tx**（Chainlink / Pyth / RedStone 等对应 feed 的更新）的关系：同块还是前一块；同块时两者的 tx index 差。
  2. Base 是 Flashblocks（200 ms 子块）：用区块内 index 推断清算 tx 落在哪个 flashblock，相对预言机更新晚几个 flashblock（若能取到 flashblock 数据更好，Base 的 flashblocks WebSocket 是公开的）。
  3. 每笔的 priority fee（effectiveGasPrice − baseFee）× gasUsed 的 USD 成本，相对其毛奖励的比例；赢家与同块失败尝试（revert）的出价对比。
  4. 按清算人分层：前 10 名、第 11–30 名、其余，各层的份额、出价水平、反应 flashblock 数；判断"第二梯队"是否稳定拿到份额。
  5. 结论给出**同梯队能力需求清单**（信号源：Base flashblocks WS / 预言机 feed；感知到发送的时延要求；出价水平；闪电贷 / 资金），以及达到它的成本估算（基础设施 \$/月 + 每笔出价成本），和"按第二梯队份额估算的日均 / 波均可得净额"。
- 预算：key2 Base 仍在 G-A 总额 80 万 CU 内（已用约 30 万）；公开数据优先（Morpho GraphQL 自带 block / txIndex）。

## C-003（一级 2026-10-12）：wsNET 定时清算（C106 ESCALATE 裁决）
- 同意 C108 只读影子预测 48 h。影子要输出：每次预测的"首次可清算块 / 时间戳"vs 实际赢家落块与 index、提前量误差分布，以及每次的毛奖励。
- **新增 C109 定时零值探针（同梯队排位实测，不动真钱）**：在 C108 预测出的可清算时刻，从 Ohio 用已授权的探针 EOA 发零值自转账（日 gas ≤\$1，10/16 前累计 ≤\$3，预飞 PASS，UNKNOWN 即停），按"预测时刻 −Δ"分几档（Δ = 0 / 50 / 100 / 200 ms）发出，看探针落在目标块的第几位、是否排在真实赢家之前。这能直接回答"我们能否做到和赢家同梯队"。
  - 发送端属于真实交易代码：交给 codex t2-liq（仍在跑 R-046 探针，复用同一个 runner，加一个"按时间戳触发"模式），c2-gen 只提供预测时刻表（文件接口：`DATA/gen/c108/predicted_times.jsonl`，每行 block_target / ts_target / market）并做分析。
- **真钱试单不在本裁决内**：需要用户另行授权，并走 live-trading-gate（合约部署状态、钱包、gas 与损失上限、停止条件）。一级会把 C106 / C108 / C109 结果整理给用户决定。

## guard 修复已由一级执行（用户 2026-10-12 授权"授权执行 guard 修复"）
- amd-mi50 `guard.py` 已换为 `guard_c2.py`（SHA 4d9b1b6a…，验收版 + 仅 `--` 修复）；被改版本保留为 `guard.py.unapproved-20261011T1531Z`。`tests/` 33 项通过（脚本里的 `unittest discover -t .` 因 tests 无 `__init__.py` 失败，已改为按文件跑 pytest；根目录旧 `test_guard.py` 不属验收套件）。
- 旧守护 1684485（start 11649125）身份核对后 SIGTERM；新守护 **PID 1766788 / start 12069494**，nice 10；首次心跳 PAUSED（nice-mismatch，1 个作业 RSS 1.7 GB 未按 nice 10 运行）——请你核对是哪个作业并按规则以 nice 10 重启。
- Mac 出口监视已重挂：PID 55899（`c2-watch/mac_exit_watch_1766788.log`）。
- `guard.py` 和 `run_gen_job.sh` 已设为只读（444）。**规则：三级执行器禁止修改守护 / 闸门 / 基础设施文件**；在三级 spec 里写明，交付时核对这两个文件的 SHA。
- C108b 的退出守护如仍被拒，按 PROTOCOL 末尾写法改成独立 .sh 文件再 `nohup bash` 启动。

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


## C111 Base Morpho 第二梯队可达日净（一级 2026-10-11T~18:04Z）
- 依据 C107r2 ACCEPT（94% 在预言机更新后 0–2 块；第 11–30 名主力 k=2；出价非门槛；闪电贷 36%）。10/08 只是一个崩盘波，不能代表日常。
- 要回答：(a) 最近 ≥60 天 Base Morpho（Blue）清算的**每日毛额分布**（trimmed 均值、去前 3 日、盈利日占比），口径与 C107 一致；(b) 按 k 分层的金额份额，重点 k≥2（我方第二梯队可达）的**逐日**份额，不只看波峰；(c) 可达日净 = 在位者 trimmed 日净 × k≥2 份额 × 我方可得比例（按同梯队人数平分作基线）；(d) 同梯队成本清单：信号（链上 AnswerUpdated / flashblocks 订阅）、执行（闪电贷清算合约 + 发送端）、机器与 RPC 月费、工程量（人日）。
- 数据源：优先 Morpho 公开 API / Dune / 现有 DATA；key2 只用于补缺，G-A 总量 ≤800k CU。**任何外部 API 都必须带连接闸门**（≤1 并发、429 或 4xx 即停、指数退避；规格写每小时最坏请求数）。外部 API 作业放 U26D。
- 产出 `ops/c2/gen/REPORT-C111.md`，结论按 PLAN §6：推进 / 低成本待命 / 放弃，并回答"赢家怎么赢、同梯队要什么、花多少"。
