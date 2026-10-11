# 一级交接（2026-10-11 ~17:45Z / 用户时间 10/12 凌晨）— 新实盘机 / 0 级顾问 / Claude 二级 / 研究全景

> 取代 `HANDOFF_20261010_V4_CN.md`（在工作树 handoff-reconciliation-restart-11defc，未提交）。上一任一级会话：worktree `handoff-reconciliation-audit-2d7138`。
> 总计划：`docs/onchain-research/PLAN_20261011_ADVISOR_CN.md`（含 §6 放弃规则修订）。时间一律以 `date -u` 为准（用户在 UTC+8）。

## 0. 接手第一步（对账，发现与本文不符先报用户再动手）
1. `tmux ls`：应有 `c2-liq` / `c2-gen` / `c2-nevm`（Claude CLI 二级）和 `t2-liq`（codex，收尾中）。`ops/c2/bin/c2 peek <线>` 看状态。
2. 后台：`pgrep -fl "bin/t2-relay"`（PID 29532，有效到 10/13 ~17:40Z，按 c2 路由）；`pgrep -f "^/bin/zsh /Users/bendu/.local/bin/t2-patrol"`（**会话级，新会话要自己挂**：`PATROL_STRICT=1 SKIP_COMMITS=1 WATCH_SESSIONS="t2-liq c2-liq c2-gen c2-nevm" t2-patrol <alerts行数> 180 3000`，用 run_in_background，**不要 nohup**，否则退出不会唤醒你）。
3. **本会话的 cron 都是会话级，会随会话消失**，新会话需要重建：防闲置巡检（每 :17/:47，内容见 §2）；若时间未过：10/11 22:52Z 核 G-E 越线观察、23:33Z 核 L-B 夜间观测（00:05Z 向用户简报首批数据）。
4. alerts：`/Volumes/My Passport/Local-Migrations/codex-t2/logs/alerts.jsonl`（交接时约 3,15x 行）。
5. 新实盘机 `18.188.1.151` 已搬迁（§3），**尚未连接任何 feed**；确认用户是否已删除旧机 `3.18.104.246`。

### 0.1 上一任已停止的本会话进程（2026-10-11 ~18:00Z，用户要求干净交接）——新会话需重新拉起
- 已删除全部会话 cron；已停 patrol、探针 nonce 守候、子代理；已从 ssh-agent 移除 aws-rh 密钥。
- **已停转发器 t2-relay（原 PID 29532）**：c2 依赖它接收三级执行器退出通知，新会话开头立即重启：
  `nohup ~/.local/bin/t2-relay $(wc -l < "/Volumes/My Passport/Local-Migrations/codex-t2/logs/alerts.jsonl") $(( $(date +%s) + 48*3600 )) ~/.cache/t2-patrol/relay.log > ~/.cache/t2-patrol/relay.nohup.log 2>&1 &`（这是唯一允许 nohup 的常驻件；同时只留一个，`pgrep -fl bin/t2-relay` 查重）。
- **已停 Mac 端 AMD guard 出口监视（原 PID 55899）**：重启 `cd "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gh_node_load_guard/c2-watch" && T2_NAME=cgen nohup bash mac_exit_watch.sh d3-111-claude 1766788 12069494 1000 "$PWD/state_1766788" > mac_exit_watch_1766788.log 2>&1 &`（先 `ssh d3-111-claude cat ~/mev-research/gen/node-load-guard/guardian.json` 核对守护 PID/start 是否仍为 1766788/12069494）。
- **仍在运行、属于研究系统（非本会话监护，未停）**：tmux `c2-liq` / `c2-gen` / `c2-nevm` / `t2-liq`；各线采集与守护进程（N-D、G-E、N-E、Sui 触发器、L-B 夜间控制器、LC-B、R046WD、C108b 同步、amd-mi50 guard 1766788 等，PID 见各线 TASKS / 状态板）；新实盘机 `tailscale up` 登录等待（30 min 超时）。
- 新实盘机已装 Tailscale 1.104.1，hostname `rh-live-use2az2`（`--accept-dns=false --accept-routes=false`），等用户在登录链接中批准。

## 1. 用户目标、授权与硬规则（全部仍有效）
- 目标：稳定每天几十到几百美元正现金流。判别式：可达日净 = 在位者 trimmed 日净 × 同梯队可得份额，下限 \$50/天；10/25 决策会（PLAN §3）。
- **放弃规则（用户 10/12 修订，PLAN §6）**：集中度 / 一家独大**不是**放弃理由。放弃只能因为 (1) 按同梯队份额算池子仍太小，或 (2) 同梯队能力不可达 / 成本高于收益；放弃前必须回答"赢家怎么赢、同梯队要什么、花多少"。
- **硬规则：绝不再烧 IP**（memory `feedback-never-burn-ips`）：上一任一级两次让用户 VPS IP 被官方 feed 封（10/8 并发 >2；10/11 录制器 7.5 h 重连 183 次 → Ohio 16:33Z 起 403）。任何程序连官方 feed / RPC / BlockRazor 等有限流惩罚的接口前，必须过代码级主机连接闸门（≤1 并发、≤6 次/小时、指数退避 30 s→10 min、任何 4xx/Cloudflare 永久停并人工解除），并在规格里写出"每小时最坏连接数"。可疑封禁不得反复探测。**新实盘机和即将重建的节点机同样适用。**
- 探针授权：Ohio（现为新实盘机）唯一探针 EOA `0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A`，key 只按路径 `~/rh/secrets/probe_key` 加载，零值自转账，日 gas ≤\$1、10/16 前累计 ≤\$3（已用约 \$0.063；nonce 256）。用户 10/12："探针你认为该发就发，我早都授权给你了"——范围内不必再请示。范围外（合约交互、非零金额、live_key）须用户另行授权。
- 真钱：只在用户本轮明确授权后，走 live-trading-gate。
- 执行器（用户 10/11）：codex 少用；新二级 = Claude CLI（`c2-liq` Opus high / `c2-gen` Opus medium / `c2-nevm` Sonnet high）；三级 = agy Gemini-3.8-flash medium→high，不行或无额度时由二级派 Haiku 5.5 high→xhigh 子代理；codex `gpt-6-luna` 仅在 Claude 分类器拦截真实交易代码时用。一级可直接派 Haiku（≤100k 上下文，任务说明写"不得用后台 shell"，10 分钟内续用否则新开）和 Sonnet 5.5（10/12 已证明能写零值探针代码，未被拦）。luna 不限并发。
- **0 级顾问**：Claude 会话 `local_ddbab4dc-466d-425b-9f2f-4f8502c1c495`（"链上套利机会评估与方向调整"，Fable 5.1 xhigh，单价高）。只在关键节点 / 无法抉择 / 交接时用 SendMessage 发精简报告。已有一次往来（#1，10/11 11:30Z），意见已落地（R-046 逐对判据、k=0 份额、G-H 优先、Sui 闸门）。
- 用户不需要提醒的事：amd-mi50 的 cloudflared token 问题（用户说不用管）。
- 用户待办（可选）：系统设置 → Spotlight → 隐私，排除外置盘 My Passport（降低 Mac 负载）。

## 2. 组织与管道
- 二级协议：`ops/c2/PROTOCOL_C2_CN.md`（§6 常设自主推进：永不空等、自行派活验收；向一级提问必须以 `[ESCALATE]` 开头；防权限弹窗写法）。各线 `ops/c2/<线>/{ROLE_CN,INBOX,TASKS}.md`，状态板 `ops/STATUS_BOARD_C2_<LINE>_CN.md`。发消息：`ops/c2/bin/c2 send <线> "<一行>"`。
- codex `t2-liq` 只剩 R-046 探针发送职责（feed 被封后暂停）；完成后写 `ops/t2/liq/HANDOFF_CODEX_TO_C2_CN.md` 并可 kill。t2-gen / t2-nevm 已 kill。
- 转发器 `~/.local/bin/t2-relay`（备份 `~/.cache/t2-patrol/t2-relay.bak-20261011`）：cliq/cgen/cnevm 及已交接的旧线名执行器退出通知 → 对应 c2；patrol（`~/.local/bin/t2-patrol`，备份 bak4）严格模式只在 ESCALATE / NEED-APPROVAL / ROTATE / 请一级 / 等…INBOX/授权 / 权限弹窗 / Login expired / R044 开头 时唤醒。
- 防闲置巡检 cron 文本（重建用）：每 :17/:47 只读核 c2-* 与 t2-liq，按 PLAN 推进项判断是否有推进项既没在跑也没阻塞说明，有则 `c2 send` 提醒；c2 卡在交互提示就通知用户；patrol 没挂就重挂。
- 算力分工（memory `compute-placement`）：Mac 只跑会话和轻量监控；RH 家庭节点类重作业 → amd-mi50（`ssh d3-111-claude`，RPC 127.0.0.1:8547，nice 10，≤8 GB，≤16 线程，guard 闸门：`eth_syncing==false` 且最新块距今 ≤10 s；`~/mev-research/gen/node-load-guard/guard.py` 只读 444，守护 PID 1766788，Mac watcher 55899）；外部 API 类 → U26D（`ssh u26d`）；**实盘机不放研究作业**。amd-mi50 上禁止不带过滤的 `ps aux` / 读 cmdline。

## 3. 基础设施
| 机器 | 状态 |
|---|---|
| **新实盘机** 18.188.1.151（us-east-2b / use2-az2，私网 172.31.17.139，t4g.medium，Ubuntu 26.04，Python 3.14，key `~/.ssh/aws-rh.pem`） | 10/11 17:23–17:26Z 从旧机经 VPC 内网 rsync 19.7 GB / 70,969 文件（rc 0，127 MB/s，无公网流量），保留权限；排除 .cache / __pycache__ / venv。`probe_venv`（28/28）与 r033 venv（22/22）已用 python3.14 重建。`~/rh/secrets/*` 已同步（逐文件 SHA 比对见 §8）；`LIVE_STOP` / `PROBE_STOP` 开关原样保留（实盘与探针默认停）。**未连任何 feed、未发任何交易**；未加入 Tailscale（需用户 `tailscale up`）。BlockRazor / EIRA 凭据是否绑 IP 未知——首次使用前只发 1 次 `/health` 核实。 |
| 旧实盘机 3.18.104.246（us-east-2c） | 官方 feed 自 10/11 16:33:25Z 返回 403；已冻结所有 feed 连接；数据已迁出，等用户删除实例。 |
| 家庭节点 amd-mi50（LAN 192.168.3.111:8547，Tailscale 100.107.67.17） | 10/11 09:12Z 追平；archive 历史状态 ≥80M、getLogs 2 万块、debug_trace 可用；链头比 Alchemy 落后 5–80 块抖动（中位 ~15）。用户将重建节点机（注意同样的 feed 硬规则）。 |
| AWS 旧节点 18.191.158.48 | 10/8 被封；用户说另建，不再依赖。 |
| Alchemy | key2（Mac `~/.config/mev-research/alchemy_rh_key2.env`，RH/Base/ETH 通用，archive）G-A 已用约 30.6 万 / 80 万 CU；key3（旧 Ohio，已随迁移到新机 `~/ohio_research/r044-shadow/secrets/alchemy_rh.env`）R-044 已用约 7.1 万请求。 |
| feed 闸门代码 | **分支 `tier1/feed-guard` @6ea9f29a**（工作树 `wt-t1-feed-guard`，Sonnet 实现，未经一级逐行审）：`scripts/liq_wsnet/feed_conn_guard.py` + `feed_spill_queue.py`，接入 feed_recorder / r046_runtime / r040_sidecar / r028_feed_provider / seq_feed 等；214 passed / 4 skipped / 1 预存失败。**缺口：Rust sidecar `r040-rust-feed` 内部是否自行重连未审**——上新机前必须确认或在 Rust 侧加同样预算。 |
| 探针参数代码 | **分支 `tier1/probe-params` @1f06ea2a**（一级已审，94 passed）：`delay_arms_ms`、`route_arms`、`trigger_source="timed"`（定时触发，**不需要 feed**）。 |

## 4. 研究现状（截至 17:40Z）
| 项 | 线 | 状态 / 关键数字 | 下一步 |
|---|---|---|---|
| **wsNET 定时清算（RH Morpho）** | c2-gen C106/C108b/C109 | 预言机 = N−1 状态 + ts(N) 的确定函数（逐位复现）；赢家块内首笔、74% 零优先费 = FCFS 定时竞速；7 天毛 \$2,543（≈\$363/天），top1 50%（曾 85.6%）。G-K 触发已命中（24h 16 笔）。C108b 影子已跟上链头（延迟约 1 s），当前最低 HF 1.06，预测只在砸盘后出现（最多提前约 30 min）。 | **最高优先**：新实盘机上用 1f06ea2a 定时模式发零值探针（leads 0/50/100/200 ms，先两行空跑冒烟），测我方能否排在赢家前；c2-gen 产 `DATA/gen/c108/predicted_times.jsonl`。结果出来后写实盘提案交用户（真钱需授权；L1 合约此前 fork C1 通过）。 |
| **Base Morpho 同块（δ=0）** | c2-gen C107 | 10/08 波 15–18Z 1,369 笔 / 60 清算人 / 毛 \$343k；**出价不是门槛**（优先费+L1 费中位 \$0.06–0.08/笔）；**第 11–30 名拿 31% 毛额**，闪电贷 36%，45% 新面孔。k 分布（同块 vs 多块）未测 → r2 在跑。早先"迟 1–3 块入场份额 0"只证伪了晚进场。 | 等 C107 r2 的 k 分布；若开放 → 估同梯队能力需求（Chainlink 更新感知 + Flashblocks 反应）与成本，交用户/顾问。 |
| **RH 快线 R-046** | c2-liq / codex t2-liq | 对手侧：周末窗 941 笔、trimmed \$35.7/天、k=0 金额份额 46.4%；**工作日盘中候选是周末的 7–11 倍**（R046WD 每日 4×20 min 抽样，PID 59940）。Timeboost 一级查实未启用（50 万块 0 事件）。**我方探针 0 笔**（feed 403）。 | 新实盘机部署 feed 闸门并通过后，单连接、限频地重新录制 / 触发；首批 20 笔（0 ms 官方）→ 0/8 ms × 官方/BlockRazor（1f06ea2a）。工作日结果出来后按 11:50Z 逐对判据终判。R-044G 修复（Algebra 池用 `globalState()`）挂起待用。 |
| G-H RH 在位者全口径对账 | c2-gen C104 | 在 amd-mi50 跑，分片 | 对账 P3 \$108/h、车队 \$442/h、Bitquery \$46k/天 |
| NAVI（Sui）崩盘日 | c2-nevm C-002 | 91 天 5 个盈利日；5% 份额均值 \$67/天、去前 3 日 \$19/天；同梯队：Pyth 同 PTB、<1 s，峰值日出价 ≥800×RGP（\$10–120/笔），DeepBook 闪电贷 0 费；需新写 Sui 交易代码。二级建议低成本待命 + 日 >\$5k 触发。 | **用户可决定是否推进**（10% 份额 \$134/天，但被 3 个峰值日撑起）。 |
| L-B 股票代币周末窗口 | c2-liq | 夜间控制器 PID 51833（Mac，`codex-t2/lb/LB-night-home20-…`），10/11 23:50Z–10/12 02:00Z，家庭节点优先、落后 >20 块降级 key2 | 02:00Z 后验收、首个周末报告；回看 14 周末 |
| G-E G-013 越线 | c2-gen | observer 85109/85110，ynETHx/msETH 越线点 10/12 01:58:35Z ±3h | 05Z 后报告 |
| N-C 修复版 census（Gnosis/Base/Arc） | c2-nevm | 迁移控制器 15:11Z rc0 结束，待验收 | 验收 → 次级队列（Monad/HyperEVM/PulseChain/Polygon/Avalanche） |
| N-D HyperEVM↔Core 被动 | c2-nevm | 采集到 10/18 | 每日摘要，10/18 终判 |
| N-E HIP-4 | c2-nevm | 代理周量约 \$40k ≪ \$3M | 10/14 终裁（大概率放弃） |
| N-J 新协议探针（Midnight / JustLend SBM V2） | c2-nevm | agy 在跑 | 参与者 ≥3 且无白名单 → 候选 |
| L-C 新币上线窗口 | c2-liq | LC-B 轮询到 10/25 | 有新币即记录 72 h |
| 已收口 | — | Suilend（池小）放弃+触发器；L-H1 预置 LP（\$0.8–0.95/天）不推进；G-I 有界通过；G-J 公共端点被挡；HyperLend DATA_BLOCKED；G-024 / G-023 / R-045 / nevm 长尾停止（`cycle_closure.analyze` 代码上不可能返回 closed_loop=True）。 | — |

## 5. 等用户决定
1. ~~删除旧实盘机实例~~ 用户 10/12 确认已删除。
2. 新实盘机是否加入 Tailscale（访问家庭节点用；需用户 `tailscale up` 认证）。
3. NAVI 崩盘日是否推进（§4）。
4. wsNET 定时清算：探针结果出来后的实盘提案（需用户授权真钱）。

## 6. 下一步（优先级）
1. 对账 §0；重挂 patrol 和防闲置 cron。
2. 新实盘机：审 `tier1/feed-guard`（重点：Rust sidecar 内部重连）→ 在新机部署闸门 + 1f06ea2a → **先做 wsNET 定时探针**（不需要 feed）→ 闸门验证后再单连接接 feed（人工观察 10 min 稳定后才开录制）→ R-046 触发式探针。
3. 等 C107 r2（Base k 分布）、C104（G-H）、R046WD（工作日对手侧）→ 关键节点时向 0 级顾问发一次精简汇报。
4. 10/18 检查点、10/25 决策会。

## 7. 本会话的教训（务必避免）
- 两次烧 IP（§1 硬规则）。"自动重连"必须同时限频率。
- 需求不要层层叠加（R-046 探针从"立刻发"变成大工程，两个多小时 0 笔）；先用已验证版本拿第一批数据。
- 下发 C-000 后必须立刻接 C-001；二级提问必须带 `[ESCALATE]`。
- 用单个周末窗口下结论是错的（R-046 对手侧）；判断"能不能做到同梯队"之前不得放弃。
- 不要转手执行别的会话被权限拒绝的操作；必须由用户授权（guard 修复即按用户授权执行）。
- 后台守候 / patrol 用 run_in_background，不要 nohup（不会唤醒）。

## 8. 提交状态
- ART 分支 tip 交接时 `ee8db220`。**一级写的文件未提交**（用户未授权提交）：`docs/onchain-research/PLAN_20261011_ADVISOR_CN.md`、本文件、`ops/c2/PROTOCOL_C2_CN.md`、`ops/c2/bin/c2`、`ops/c2/*/ROLE_CN.md`、`ops/c2/*/INBOX.md` 的一级追加、`ops/c2/liq/guards/`。c2 各线自行提交自己的 REPORT / TASKS / 状态板。
- 未合并分支：`tier1/probe-params` @1f06ea2a、`tier1/feed-guard` @6ea9f29a。
- 迁移校验（一级 17:45Z 完成）：旧机 → 新机 `rsync -aHAXn --checksum` 差异 **0 行**；`~/rh/secrets/` 11 个文件逐文件 SHA **完全一致**（未打印内容）；新机权限：secrets 目录 700、密钥文件 600、`alchemy_rh.env` 600。已告知用户可以删除旧实例。
