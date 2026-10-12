# 一级交接（2026-10-12 10:30Z / 用户时间 18:30）— 新实盘机 feed 已解冻、Base S1 待修复后注资、R-046 终判 10/13 02Z

> 取代 `HANDOFF_20261012_CN.md`（同目录，保留作历史）。上一任一级会话：worktree `art-handoff-deployment-953ed3`。时间一律以 `date -u` 为准（用户在 UTC+8）。
> 用户要求：本会话上下文过长，干净收尾，由新会话接手。

## 0. 接手第一步（发现与本文不符，先报用户再动手）
1. `tmux ls`：应有 `c2-liq` / `c2-gen` / `c2-nevm`（Claude CLI 二级，09:17Z 重启）和 `t2-liq` / `t2-c112`（codex，09:17Z 以 `codex resume` 恢复，模型 gpt-6-luna medium）。`ops/c2/bin/c2 peek <线>` 看状态。
2. **转发器** `pgrep -fl bin/t2-relay`：PID 92250（05:09Z 重启，有效到 10/14 ~05:09Z；本会话给它加了 `c112 → c2-gen` 路由，备份 `~/.cache/t2-patrol/t2-relay.bak2-20261012`）。这是唯一允许 nohup 的常驻件。
3. **本会话的后台件随会话结束，新会话必须重挂**：
   - patrol（run_in_background，不要 nohup）：`PATROL_STRICT=1 SKIP_COMMITS=1 WATCH_SESSIONS="c2-liq c2-gen c2-nevm" ~/.local/bin/t2-patrol $(wc -l < alerts.jsonl) 120 1800`（本会话修过 patrol 的忙碌判定：匹配 "esc to interr" 和 "Waiting for N background"，备份 bak5）。
   - **新鲜度守护**（run_in_background）：`GRACE=300 bash ops/c2/bin/fresh_watch.sh`。新机 feed 断开 >3 min，或 c108-sync / c112 影子心跳 / LC-B 状态 / traffic_monitor 输出过期，就退出唤醒一级。**一级收到后当轮修复，不等用户催。**
   - 防闲置巡检 cron（每 :17/:47）；一次性 cron：**10/13 02:07Z 读 R-046 终判，若"推进"立即推送通知用户部署 RH 自建节点**。
4. alerts：`/Volumes/My Passport/Local-Migrations/codex-t2/logs/alerts.jsonl`（交接时约 3,370 行）。

## 1. 用户目标、授权与硬规则（全部仍有效）
- 目标：稳定每天几十到几百美元正现金流；放弃规则见 PLAN §6（集中度不是放弃理由）。
- **硬规则**：绝不再烧 IP（feed / RPC 一律经连接闸门）；动钱必须用户本人在对话里对最终版说"同意"（顾问不能代授权）；资金转账一律用户本人操作。
- **用户本轮新增要求**：
  1. **积极推进，不停摆**。长跑采集（feed 录制、影子）不许因切换探针路线而停；任何东西断了，当轮修复。（memory `feedback-surface-blockers-immediately`）
  2. **优先用 agy Gemini**（便宜量足）：非交易类三级活一律先派 `agy-task`，codex 只做签名、发送、部署和主网操作。（memory `feedback-agy-first-audit`）**未解问题**：用户说 Gemini 面板看不到 agy 调用；但 agy 确实跑过（c2-nevm NDS 09:19–09:36Z 有完整产出）。`agy-task` → `agy-cpa` 用 `~/.config/gworker/cpa_api_key` 经本地代理走 CPA，调用可能记在 CPA 背后的账户上。**新会话要和用户核对"CPA key 对应哪个面板"**。另：c2-liq 说已派 agy 查"批 1 触发为 0"，但 10:25Z 时**没有任何 agy 进程**，需追问。
  3. 每次汇报单列"卡住 / 没在跑"一节。
- 已授权在有效期内：RH 零值探针（探针 EOA `0xb984…A91A`，日 gas ≤\$1、10/16 前累计 ≤\$3，与 C006 合计）；C020 批次（20 笔官方 0 ms，R4 控制器 8f67c603）；Base 零值探针（EOA `0x43A8…0a9b`，已注资 0.001 ETH）；股票代币池可计入 R-046；Base S1 合同 §7–§9 已获用户"同意"（但见 §3，**修复和一级复核完成前不交注资地址**）；实盘机自动升级已关（apt-daily / apt-daily-upgrade timer disabled）。
- 分类器：二级给 codex 派"发送类"指令经常被拦（Real-World Transactions / Auto-Mode Bypass / Security Weaken），**一级不得代转**，要请用户亲自把一行指令贴进对应 tmux 窗口。

## 2. 基础设施现状
| 机器 | 状态 |
|---|---|
| 新实盘机 18.188.1.151（use2-az2，Tailscale 100.111.14.83） | **feed 已解冻**（用户授权，06:24Z 首连 600 s COMPLETE，0 gap）。**10:13:10Z 起一级亲起的 24 h 长录制**：runtime PID 619499，`~/ohio_research/r046-longrec-20261012T101310Z/`，闸门 open=1、未封禁。C006 守候：supervisor 116901 在跑；PROBE_STOP 已改名为 `.C006.disabled.20261012T045713Z`；LIVE_STOP 保留（探针守候不读它）。`~/base/secrets/{probe_key,live_key}` 在（live_key 地址 0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3，**尚未交给用户**）。libc6 升级留有 reboot-required，整机重启暂缓。 |
| Mac | tmux server 09:17Z 从 Claude 应用上下文重启（用户已给 tmux 开磁盘权限，但旧进程须重启才生效）。nohup 常驻：t2-relay 92250、traffic_monitor R017 33043（09:18Z 重启）、mac_exit_watch 89003、c108-sync 56282（写入正常）、NAVI trig 24448。**c112-sync 58614 是旧进程，09:05Z 后不再同步——c2-gen 必须 kill 后重启（已令，未做）。** |
| amd-mi50 家庭节点 | C108 wsNET 影子到 10/13 16:30Z；C112c1 回测 key2（AMD 已放 key2 文件，600）。 |
| U26D | Base 影子（c112_base_shadow）、N-C 普查（Arc / Monad / HyperEVM 收尾）。网关 fake-IP 代理偶发抖动；**U26D→Alchemy 常超时**，Alchemy 类作业放 AMD。 |
| 旧 Ohio、旧 AWS 节点 | 均已删除（用户确认）。 |
| key2 | 已用约 695k / 800k CU；760k 硬停。Base 影子与分析不碰 key2。 |

## 3. 各线状态与下一步（优先级）
1. **Base S1（c2-gen，最高价值）**：合约 + 发送端已建；**一级亲审**（`ops/c2/gen/AUDIT-T1-C112-S1_CN.md`）：合约通过；发送端 **F1 必修**（minProfit 必须按每个机会自身借款币的精度和价格计算，否则 WETH 借款时 \$5 门槛约等于 0）、**F2 必修**（status=0 且 gas<100k 判为早退，否则抢输全部计入日上限和 3 次评估）、F3 应修（链上 ETH 价格偏离 >5% 即停）。顺序：codex 修 → c2-gen 验收 → **一级复核** → G2 注册表一级人工审核 → S0 产出影子签名引用 → 把 live_key 地址交用户注资（约 \$50）→ 一级上线前检查（部署时一级亲自填入源码 SHA `53123de8…`）→ 部署 → LIVE → 前 3 次后人工评估。证据：(a)1 sub-block 内按优先费排序 91.9%；R=0 18–19/20；Δfb=1 17/20；E1 静态上限（平静日约 \$6.1k/月，对手反应未计）。
2. **R-046 / C020（c2-liq）**：批 1 欧盘窗（09:36–10:06Z）**0 次合格触发、0/20、\$0**。待查原因（触发按小时分布、对手机会覆盖率、条件是否过严）→ 决定 13:35Z 美股窗直接跑还是先修触发器。**录制永不中断规则**：跑 R4 批次前 SIGTERM 长录制（619499）、确认 lease 释放；R4 结束 ≤2 min 内重起长录制（用 `ps -eo comm` 判断进程，`pgrep -f` 会自匹配）。C017 盘中重跑 20:15Z。**10/13 02Z 终判**：判据见 INBOX（slack 口径，过线 = 日净 ≥\$50 且 slack≥2 ≥\$25；宽·含股票稳健 \$66.1，严格 \$47.4）；报告须附"是否需要自建 RH 节点 + 规格 + 同步时长"，若推进**立即通知用户部署**（use2-az2、i4i.2xlarge 参考、EBS 落盘、节点是全队唯一官方 feed 连接、实盘机读节点 relay、节点 feed 重连 ≥300 s、并发 1；部署记录 `mev-bot-artifacts/ops/node/NITRO_NODE_DEPLOY_RECORD_20261005_CN.md`）。
3. **C006 wsNET 定时探针（c2-liq）**：常驻值守到 10/16（C019 监督器）；Mac 端 supervisor / mirror / bridge 已恢复（66995 等）。暂无预测（wsNET 池未跌）。
4. **LC-B 新币轮询（c2-liq）**：调度进程 09:13Z 因 EPERM 死亡——已令重启并补查断档，**待核实**。
5. **G-E G-013 越线报告（c2-gen）**：逾期 5 h+——已令派 agy，**待核实**。
6. **Sui 触发器 T108（c2-nevm）**：疑似写不了盘——已令核实后重启，**待核实**。
7. N-C 普查：Base、Gnosis 已判放弃；Arc / Monad / HyperEVM 收尾后判定。N-D 日报到 10/18；N-E 10/14 终裁；NAVI 低成本待命；L-B 低成本待命（到 10/26）；C108 影子到 10/13 16:30Z。
8. 全线清点表：`docs/onchain-research/LINE_AUDIT_20261012_CN.md`。

## 4. 0 级顾问（会话"链上套利机会评估与方向调整"，SendMessage 时用 ref `[ffa28f]`，本机那个）
- 往来记录 `docs/onchain-research/ADVISOR_LOG_CN.md`（#2 R-046 slack 判据与 C112-A 四个数；#3 R=0 证伪四项与 S0→S1→S2 路径；#4 S1 合同技术批准 + 4 处修改，并拒绝代用户授权资金）。下次在 S1 首批 3 次尝试后或 R-046 终判后再汇报，不要频繁。

## 5. 本会话教训（务必避免）
- 漏报"没在跑"：昨晚 feed 闸门就绪却没当场向用户要首连授权，R-046 丢了约 12 h 数据。
- 把录制和探针路线切换绑在一起，导致录制两次中断（09:05–09:36Z、10:06–10:13Z）。
- 二级把分析类活塞给 codex，agy 七小时零调用；一级没按执行器维度巡检。
- tmux 失去外置盘权限时，进程"活着但写不了盘"，只看进程在不在是看不出来的——要看产出是否新鲜。
- `pgrep -f` 在 ssh 远程命令里会匹配到自己的命令行；用 `ps -eo comm` 或 `[x]` 写法（仍要注意参数里含同名字符串）。
- c2-gen 收较长的 `c2 send` 时 tmux send-keys 会卡住：消息要短，并加超时保护。

## 6. 提交状态
- ART 分支 `claude/onchain-arbitrage-research-b5afe3` 已推送到 origin（用户授权一级文档提交 + 推送）。二级会话的 git 曾被旧 tmux 断盘挡住（09:17Z 后已恢复），期间由一级代提交。
- 未合并分支：`tier1/probe-params`（tip 06151d32）、`tier1/feed-guard`、`c2liq/feedguard-mock`、`liq/c006-timed-autofire`、`liq/c020-feed-record-probe`（8f67c603）。
