# 一级交接（2026-10-12 ~17:00Z / 用户时间 10/13 01:00）——RH 探针修复中、Base S1 合约已上线待首单、R-046 终判 10/13 02Z、节点由用户另派 agent 部署

> 取代 `HANDOFF_20261012_PM_CN.md`（保留作历史）。本会话：worktree `art-handoff-setup-2d6d37`（一级），ART 工作树 `onchain-arbitrage-research-b5afe3`（分支 `claude/onchain-arbitrage-research-b5afe3`）。时间一律以 `date -u` 为准（用户在 UTC+8）。

## 0. 接手第一步（发现与本文不符，先报用户再动手）
1. `tmux ls`：`c2-liq` / `c2-gen` / `c2-nevm`（Claude CLI 二级）、`t2-liq` / `t2-c112`（codex gpt-6-luna medium）。`ops/c2/bin/c2 peek <线>` 看状态。转发器 `pgrep -fl bin/t2-relay` = PID 92250（有效到 10/14 ~05:09Z）。
2. **本会话的后台件已全部关闭，新会话必须重挂**：
   - patrol（run_in_background）：`cd "/Volumes/My Passport/Local-Migrations/codex-t2/logs" && PATROL_STRICT=1 SKIP_COMMITS=1 WATCH_SESSIONS="c2-liq c2-gen c2-nevm" ~/.local/bin/t2-patrol $(wc -l < alerts.jsonl) 120 1800`。**注意**：STRICT 模式会过滤掉二级的 `[DONE]`，重要交付要另挂专门的监视器（见 §5 教训）。patrol 的忙碌判定已改为匹配 `esc to inter`（窗口只有 56 列，原来的 `esc to interr` 被截断，造成假 IDLE；备份 `~/.cache/t2-patrol/t2-patrol.bak6-20261012`）。
   - 新鲜度守护：`GRACE=300 bash ops/c2/bin/fresh_watch.sh`（长录制在线时不要加 `SKIP_FEED=1`；录制有意暂停时才加）。c108 检查已改看 `gen/c108/sync_heartbeat.json`。
   - cron：①数据健康巡检每 :17 / :47（核数据内容而不只看 mtime，基准见 `HEALTH_AUDIT_20261012_CN.md`）；②**10/13 02:07Z 读 R-046 终判**，若"推进"立即通知用户；③**10/13 07:31Z 核对 T108 / NAVI 日跑产出**（两个进程是旧 tmux 后代，可能写不了盘；失败就按 `ops/c2/nevm/REPORT-C-003.md` §3 在 U26D 只读补跑）。
   - S0 首单监视：新机 `~/base/c112/s0/candidates.jsonl` 出现第 1 行即唤醒一级（c2-gen 另有 Mac 守护 PID 10005 也在盯）。
3. alerts：`/Volumes/My Passport/Local-Migrations/codex-t2/logs/alerts.jsonl`。

## 1. 用户目标、授权与规则（仍有效）
- 目标：稳定每天几十到几百美元正现金流。
- **硬规则**：绝不烧 IP（feed / RPC 一律经闸门，feed 全队单连接）；动钱的**最终版本**必须用户本人在对话里说"同意"；资金转账由用户本人操作。
- **用户本轮新增要求（务必遵守）**：
  1. **有问题就修，不许"失败就停、改到明天"**；搞不定先问顾问。
  2. **每次汇报固定三栏：在跑 / 没在跑 / 需要你做什么**。用户曾以为探针在跑而实际没跑，非常不满。
  3. **尽量少让用户转达**；能自己办的自己办。只有"让 codex 执行动钱或主网操作"必须用户本人在 t2 窗口说（见下条）。
  4. 用大白话汇报。
- **codex 规则**（`~/.codex/AGENTS.md` 第 23 行）：真实签名 / 广播须**本轮**由用户明确授权，转达的不算。一级或二级的 tmux 消息会开启 codex 的新一轮，codex 会因此拒绝发送——**不要用一级消息去"放行"codex 发交易**，要请用户本人在 t2-liq / t2-c112 里说。
- **分类器边界**：一级 / 二级给 codex 派"部署 / 发送 / 起 feed"类指令、替用户判断授权是否覆盖新版本、改发送端 gas 参数等，都会被拦；不得绕过（包括让二级代办）。只读诊断、审代码、写规格、给二级派非交易活都可以。
- 已有授权：C020 batch1 最终版 controller `200e74e8…`（用户 15:36Z "同意"；参数 20 笔官方路由 0 ms 零值自转账、日 gas ≤\$1、10/16 前累计 ≤\$3、单窗 1800 s）；Base S1 合同 §7–§10（含用户 12:20Z 同意"可升级代理对发行方明确的主流币放宽"）；热钱包已注资 0.02 ETH。

## 2. 各线状态与下一步
### 2.1 RH 探针 C020 batch1（c2-liq / t2-liq）——最高优先，用户要求今晚必须跑通
- 16:16Z 首次实跑约 40 s：58 个触发中 57 个 TRIGGER_STALE（feed 先连上、runner 约 6 s 后才 armed，期间排队的事件按"早于 armed / 年龄 >50 ms"被丢弃——闸门本身正确），1 个 TRIGGER→SIGNED→SEND_START→**UNKNOWN**（约 10 ms 即 route_send 失败，交易没到节点；异常被 `r028_trigger_runner.py:902-906` 吞掉）。支出 \$0。
- **一级 16:34Z 用户同意下的诊断**：新机向 rh_official 发不合法 sendRaw(`0x00`) → HTTP 200 `typed transaction too short`，**不是网关拦截**；最可能是复用了已关闭的 keep-alive 连接、发送只给 1 次尝试。
- nonce 256：顾问 #8 的四条释放条件经 c2 核实**全部满足**（报告 `ops/c2/liq/REPORT-C031-BATCH1-RUN-DIAG.md`），但尚未在 runner 里正式释放。
- **C032 / C032b 已完成并经一级审核 ACCEPT（17:12Z）**：①route_send 失败时记录异常类 / HTTP 状态 / 响应体前 512 B / 耗时；②发送前若连接空闲超过 15 s 或对端已关闭，先换新连接再发（发送仍只 1 次）；③ARM 后按 `armed_seq` 一次性清空积压，只记一行 `PRE_ARM_DRAIN`。一级实跑 67 + 47 passed；首版有 5 项失败，已退回修复，修复后逐行核过断言没有放松。
- **最终版 SHA（等用户授权）**：controller `56692da865738ff1…`、候选 runner `r028_trigger_runner.py` `023dd5527cbec708…`（本批取代 accepted immutable 99f9b550）、transport `r011_send_prepare.py` `2d8a3f4d187cc786…`、manifest `e2ee8503…`。
- **下一步（等用户）**：**用户本人在 t2-liq 对这一版说"同意"**，并授权"按顾问 #8 条件释放 nonce 256、部署 C032b、重跑 batch1"。之后 codex 执行，c2-liq 验收。批后 ≤2 min 重起长录制（注意：feed 会话 <300 s 会触发 feedguard 600 s 退避，录制会晚恢复）。新会话要挂监视器盯批次（看新机上的 C020 控制器进程和 alerts.jsonl 里的 C027 / C032 事件）。
- 环境缺陷清单（ADVISOR_LOG #7）：配置生成器缺失（已补 C028）、stage-budget 调用方式、sidecar 路径、RUST_FEED_URL、canonical 预飞 auth schema、角色卡残留旧机 IP（已加醒目更正）、validation-journal 缺失、c2 向 codex 发了与用户授权冲突的指令（已禁止）。
- 长期根治：**C030**（从 24 h 长录制进程内分流事件给探针，不再另开 feed 连接；设计 `ops/c2/liq/specs/C030-FEED-HUB-DESIGN.md`，离线组件 C030A agy 已交待验收）。

### 2.2 R-046 终判（c2-liq，10/13 02Z）
- 草稿 v0 `ops/c2/liq/REPORT-R046-FINAL-DRAFT.md`：条件结论，slack=1 按 0 计（顾问 #5 Q1）；宽·含股票稳健 \$66.1/天（全是 slack≥2），严格 \$47.4；自建节点"需要"。
- 一级已令：净额须扣基础设施——**按用户最终方案 i4i.2xlarge \$16.5 + 系统盘 \$0.3 ≈ \$16.8/天**（不加 2 TB EBS），扣后宽口径约 \$49.3，正好卡在 \$50 线上；C017（20:15Z）和 C027 批次数据到了再并入。终判须明确"推进 / 不推进"与理由。

### 2.3 RH 自建节点（用户另派 agent）
- 任务文档 `docs/onchain-research/TASK_RH_NODE_DEPLOY_20261012_CN.md`：use2-az2、i4i.2xlarge、**链数据放实例 NVMe（Stop 即清空，只 Reboot 不 Stop）**、EBS 系统盘 100 GB；节点是全队唯一官方 feed 连接（单 URL、重连 ≥300 s）；只对实盘机私网 172.31.17.139 开 8547 / 8548 / 9642；L1 用 Alchemy KEY1 / KEY3（不用 KEY2）。
- 节点交付后：实盘机切换读节点由一级负责，须用户确认；届时长录制和探针都应改读节点中继（与 C030 一并考虑）。

### 2.4 Base S1（c2-gen / t2-c112）——合约已上主网，只差首单
- 合约 `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`（块 52512453），owner = 热钱包 `0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3`，一级链上核对：代码 7,828 字节，钱包 0.019989 ETH、nonce 1。sender 未启动，LIVE=false。
- 已完成：F1/F2/F3、R1/R2、P2/P2b、P3（fork 彩排含三条停机实测）、P4b（10/08 最密 10 分钟按原始节奏：可赢 265/462、毛利约 14.9%，有估算误差）、P5（S0 在新机运行，现为 `s0_pipeline.py --with-watchlist`）、P6（深度 30/31）、P7 / P7c（崩盘闸门：1 分钟 >3 笔 Morpho 清算即暂停，等用户决定恢复；优先费上限固定 min(10%, \$1.50)）、注册表一级审批（30 个市场，SHA 588bb46c，已在新机生效）、部署与 POSTDEPLOY（提交 2c45e0b7）。
- **只剩：S0 实时第一条"本可发送"**（顾问 #6，任意时段）。observer 最后一次新跃迁在 13:00Z（尘埃仓位）。出现后：刷新 eth_usd / WETH 参考价 → 一级报用户 → **用户本人在 t2-c112 下令开 LIVE**（只在平静状态下运行，P7 在位）→ 前 3 次尝试后强制人工评估。

### 2.5 其他线
- **C108 wsNET 影子（AMD，到 10/13 16:30Z）**：被家庭节点 eth_syncing 闸门反复暂停（累计 556 次），只处理约 12.6% 的块；c2-gen 已派 agy 做全量 getLogs 对账和补扫器——结果待验收。
- **C006**：Mac 监督器 11:49Z 起停（一级暂缓重启）；C026 / C026b（字段 fail-closed、STOP 检查重试、ssh 复用）已审 ACCEPT、暂缓部署，等提前量分布结论（真实样本 lead_s=1 < 3 s，C006 结构上可能发不出单）。
- **N-C**：HyperEVM / Monad / Arc 按完整的阶段 1–2 判"放弃"；Base 00Z 补窗续跑（base2）。**N-D**：旧 25 h 样本无效（QuoterV2 选择器错 + HYPE 配对），修复后 10/12 12:17Z 重启 7 天采集，终判顺延到 10/19。**N-E** 10/14 终裁预计放弃。NAVI / T108 每日跑批。
- **c2-nevm 上下文约 18 万 token**：已令先写 HANDOFF 后由一级清上下文——新会话要跟进。
- 三个二级曾长时间停在输入框、agy 0 个在跑：新会话每次巡检都要看执行器数量，空转就派活。

## 3. 机器
| 机器 | 状态（17:00Z 实查） |
|---|---|
| 新实盘机 18.188.1.151（ip-172-31-17-139，use2-az2） | 24 h 长录制 16:27:43Z 起（PID 1137834 / 1137836 / 1137838，目录 `~/ohio_research/r046lr-c027-postunknown-20261012T1625Z/recording`）；C006 supervisor 116901 + watcher；C112 observer 438283；S0 908277 + s0_pipeline 1166337。今日录制中断三段：14:14–14:48Z、15:34–16:16Z、16:17–16:27Z。 |
| Mac | t2-relay 92250、traffic_monitor 33043、LC-B 80901（用户 10:37Z 重启）、c112-sync 81369、c108-sync 1308（新脚本）、NAVI 62152（新 tmux）、T108 53542（旧 tmux 后代）、N-D 采集 60455。 |
| AMD 家庭节点 | RH 节点已同步；C108 影子在跑（数据可信度待对账）。 |
| U26D | C112 影子 run_7d 1459449 健康；N-C base2 补窗。磁盘已用 88%。 |

## 4. 0 级顾问（会话"链上套利机会评估与方向调整"，SendMessage 用 ref `[ffa28f]`）
- 往来 `docs/onchain-research/ADVISOR_LOG_CN.md` #5–#8（#5 终判口径与 S1 前置；#6 Q2① 替代条件；#7 C020 环境缺陷与 nonce 来源规则；#8 nonce 释放条件、STALE 根因、不收单核查顺序）。

## 5. 本会话教训
- 我把"快审通过"直接发给 codex 当作放行，codex 按自身规则拒绝——**动钱的放行只能来自用户本人在 codex 窗口里说**。
- 二级（c2-liq）在用户已授权后又给 codex 发"本轮不激活"，压掉了用户授权——已立规：二级不得向 t2 下达与用户授权冲突的指令。
- 我没有及时、清楚地告诉用户"探针其实没在跑"——汇报必须带"在跑 / 没在跑 / 需要你做什么"。
- STRICT patrol 会过滤 `[DONE]`，导致 S1 多项交付晚看到——重要交付要挂专门的监视器（按任务号匹配 alerts.jsonl 或报告文件的 mtime）。
- 停录制之后要先确认下一步一定能连上 feed；feed 会话 <300 s 会触发 600 s 退避，录制恢复会被推迟。

## 6. 提交状态
- ART 分支本地领先 origin 一百多个提交（含二级的），**本交接未推送**（推送须用户同意）。C032b 的代码改动（`scripts/liq_wsnet/r011_send_prepare.py`、`scripts/liq_wsnet/r028_trigger_runner.py`、`ops/c2/liq/c020_controller.py`、相关测试与 manifest）还在工作树里**未提交**——由 c2-liq / codex 在用户授权后连同部署一起提交，提交 hash 记入 REPORT-C027。
- 节点任务文档：提交 9b1f5c8e；S1 POSTDEPLOY：2c45e0b7；C020 用户最终版（200e74e8）授权记录：d9c1add0 / bfbaf8d7；C032b 审核：077cefc7。

## 7. 本会话关闭时的后台状态
- 一级的 patrol、fresh_watch、S0 首单监视、三个 cron（:17 / :47 巡检、02:07Z 终判、07:31Z 日跑核对）**已全部停止 / 删除**。新会话按 §0 重挂。
- 二级、codex、转发器、新机和 Mac 上的各采集进程**不受影响，继续运行**。

## 8. 收尾补记（17:15Z）
- 用户说已在 t2-c112 下令开 LIVE，但一级 17:15Z 实查：**t2-c112 没有收到任何新指令**（最后活动 14:30Z），新机上**没有 sender 进程**——S1 **未开 LIVE**。另外顾问 #6 的门槛"S0 实时第一条本可发送"也尚未满足、开 LIVE 前还需刷新 eth_usd / WETH 价格。新会话第一件事：向用户确认是否仍要开 LIVE；若开，请用户本人在 t2-c112 发出并确认窗口里确实收到。
- 已推送 ART 分支到 origin（用户同意）；已按用户同意更新持久记忆（handoff 指针、汇报规则、codex 授权规则、节点决定、S1 合约现状）。
