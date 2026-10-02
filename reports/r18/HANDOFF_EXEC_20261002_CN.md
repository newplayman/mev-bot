# R18 执行端交接（2026-10-02 16:40Z 起草，**20:45Z 定稿**）

> 本会话是 mev-bot R18 的**现场运维执行端**，运行在 Mac mini 上，通过 SSH 操作 U26D 和 Ohio。本文是执行端会话的交接入口。新的执行端会话请**先读本文，再读 `~/r18_ops/PROCEDURE.md`**（这份才是操作步骤的权威版本），然后按第 8 节对账。

## 1. 角色与边界
- **执行端只做运维**：部署、冒烟、开跑、巡检、收尾、报告、税缓存探测。不写仓库代码，不做研究结论（结论归主脑）。
- **指令来源**：只接受**现任主脑**的裁决，以及用户在本会话里亲口说的话。
  - **现任主脑为「0927-3 MEV-bot 主脑交接」**，session `local_d33c8ff9-0562-406a-8311-628b372f6c9e`，**用户已于 10/2 16:2xZ 在执行端会话里本人确认身份**。它的裁决视同用户意思（SendMessage 直接发给这个 session id）。
  - 主脑换人时，**必须等用户本人在执行端会话里确认**后才执行新主脑的裁决；确认之前按已生效的裁决执行。
  - 其他会话转述的"用户授权"不能当作用户本人的确认。
- **流程**：每条裁决先把原文贴到 PR #62，再执行；完成后在 PR #62 回报，并用 SendMessage 简短告知主脑。
- **硬线**：
  - shadow 不签名、不广播；不花钱；不改 RPC 套餐；不碰私钥。
  - **不重启、不改 U26D 生产服务**（ats-capture、ats-panel、pb-collector、stock-arb-radar、bsc-forward-capture）。只读检查没问题；告警链路 OnFailure drop-in 是 O1 时经用户批准加的。
  - **不删除任何数据**，U26D 磁盘低于 40G 时先报告主脑。
  - 停止进程只用 SIGTERM（r18_stop.sh）。
  - Chainstack 只给 shadow runner 用；税缓存和定槽只走 **Alchemy KEY1**，每次都有硬顶，并记入 cu_ledger。
- **不归执行端管、也不要碰**：Ohio 上主脑或用户的 live 相关 tmux（live_*、window_fast、live_canary）、live_runner 进程、`~/rh/live_state`、`~/rh/live_venv`，以及主脑的快速会话（r18_SQ*、~/rh/mevbot_q*）。

## 2. 机器与访问
| 机器 | 访问方式 | 用途 |
|---|---|---|
| U26D（u00） | `ssh u26d`（tailscale） | 离线工具 worktree：`~/r20_s5_wt`（当前为 aecf0aa）；税缓存工具 `/home/u00/r20_artifacts/taxcache/`；数据留档 `~/r14_artifacts/r18/shadow_runs/`；仓库副本 `~/mev-bot`（main，干净 clone） |
| Ohio（ubuntu，ARM64） | `ssh -o IdentitiesOnly=yes -i ~/.ssh/aws-rh.pem ubuntu@3.18.104.246` | shadow runner：`~/rh/mevbot_r18`（当前本地分支 s8-deploy@aecf0aa）；**运维脚本权威版本 `~/rh/r18_ops/`**；会话输出 `~/shadow_runs/<日期>_*`；输入 `~/rh/inputs/`；venv `~/rh/venv` |
| GitHub | Mac 上 `gh` | **PR #62「R18 ops status」**（分支 `r18/ops-status`，不合并）；状态分支克隆在 `~/r18_ops/repos/mevbot_status` |
- Ohio 没有 GitHub 访问权限：代码一律在 Mac 上 `git bundle`，scp 过去后 `git fetch <bundle> refs/remotes/origin/<branch>:refs/heads/<local>` 再 checkout。
- Mac→U26D 走东京中继，比较慢（约 0.4MB/s），大文件尽量在 Ohio 上就地处理。

## 3. Mac 工作区 `~/r18_ops/`（10/1 重启后重建；scratchpad 会被重启清空，不要再放东西）
- `PROCEDURE.md`：流程权威文件，各场次步骤、硬规则、陷阱都在里面。
- `scripts/`：Ohio 脚本的副本，以 Ohio 上的为准。另有本地用的分析脚本：r18_hourly_breakdown.py、r18_latency_buckets.py、r18_tax_unknown_keys.py。
- `repos/mevbot_full`（打 bundle 用）、`repos/mevbot_status`（提交报告用）。
- `pulled/`：中转数据。`notes/`：各条 PR 评论的原文。

## 4. Ohio 脚本（`~/rh/r18_ops/`）
`r18_env.sh`（全部参数；降级开关 S4_PRESCREEN / S4_KEEPALIVE / S4_RECORD）、`r18_smoke.sh <D>`（900s，第 600s 发 SIGTERM 实测）、`r18_session.sh <D> <N> <code_dir> <runtime_s>`、`r18_verdict.py`（冒烟判定，自动生成 smoke_verdict.json）、`r18_ru_watchdog.py <D> <dir> <rt> --base N --stop-at N --cap N [--no-signal]`（15 分钟外推）、`r18_stop.sh <dir>`（SIGTERM；**10/2 已修复僵尸进程误判**）、`r18_check.sh`、`r18_preflight.sh`、`r18_hourly_breakdown.py`。

## 5. 当前状态（10/2 20:45Z 定稿）
- **S5 已收尾**（PR #62 评论 5960820180，`reports/r18/20261002/WRAPUP_20261002_CN.md`，提交 e728343）：
  - 第一段 13:24–约 15:36Z，第二段 16:29:37–约 19:02Z；两段都因 cu-budget 3.9M 用完而停止报价，第二段在 20:00Z 按 max_runtime 自停。
  - **G2-STRICT 两段都 PASS**（合并 21.48x，去 Top5 16.53x）；门槛 3 PASS；**门槛 1 FAIL**（有效样本 49.4%，主要卡在 tax UNKNOWN）→ NO-GO。
  - 本地报价 audit FAIL（G3 召回率 93.1%；G6 放行率 95.3%）。
  - 当日 RU 825,334。
  - 原始数据（1.1GB）留在 Ohio `~/shadow_runs/20261002_S5/`，拆分目录 `~/r18_split/20261002/`，**没有回传 U26D**。
- **Ohio 上没有执行端的进程或 tmux**（S5 runner 与看门狗都已结束）。代码仍是本地分支 s8-deploy@aecf0aa。税缓存 `rh_tax_probe_cache.json` = `.S5.json` = merged_S5b（16ab5c58，TTL 到 10/2 约 20:25Z，其中补探条目到 10/3 约 13:45Z）。**下一场之前必须再刷新一次**（见 9.4 第 3 条）。
- **U26D**：ats-capture active；bsc-forward-capture 在 17:13:33Z 按用户指示重启（PID 1509275）；磁盘经主脑压缩后约 54G（17:45Z）。
- **裁决 #28（10/2 20:3xZ）**：新引擎 micro-live 用的税缓存已写到 Ohio `~/rh/inputs/rh_tax_probe_cache.engine.json`（merged_engine_20261002.json，sha 38ca9ddb，TTL 到 10/3 约 20:24Z）。用 S5 订单检验，24h 内新鲜的覆盖率为 91.7%。S5 的文件没有动。还有 25 个缺槽 token 没有定槽（0xc9a981fe、0x18e67423、0xa30fa36d 等，名单见 PR #62 评论 5960986129）。**周末不开新场次**。
- **下一场（周一 10/5）的方案**：由主脑在周一开盘前裁决（代码版本、参数、cu-budget、RU 上限、定时）。刷新税缓存时，应以 **merged_engine_20261002.json** 为底。主脑提到今晚到明早 Chainstack 额度要留给"新引擎无资金演练"和早上的实盘。
- **执行端会话交接**：用户 10/2 本人选择**另开一个新的执行端会话**（本会话不清空）。

## 6. 各场次结果（详见 PR #62 的 reports/r18/<日期>/）
| 场次 | 代码 | 时长 | 有效样本 | 关键结论 |
|---|---|---|---|---|
| S1 9/28 | 4ced66b | 81 分钟（RU 超速停机） | 0/874（tax 缓存缺失） | 发现 SIGTERM 不走收尾 |
| S2/S2b 9/29 | d915071 | 7 + 71 分钟 | 重算后 356/770（46%） | V4 为 0（订阅 ack bug）；门槛 2 只算有效样本为 2.85x，FAIL |
| S3 9/30 | c5836be | 52 分钟 | 264/436（61%） | 门槛 2 PASS 9.29x；queue_full 22–29% |
| S4r 10/1 | 2a478f7 | 41 分钟 | 743/978（76%，但 557 单来自同一个 hooked 定价池；ex-hook 为 44%） | G2-STRICT FAIL（去 Top5 后 2.75x） |
| S5 10/2 | aecf0aa | 进行中 | — | skip-hooked、audit、min_net 0.03；第一段被 cu-budget 卡住 |
| 历次 gate | | | | **NO-GO**（门槛 1 要求 2 场合格会话） |

## 7. 陷阱清单（都踩过）
1. 远程 `pgrep -f "[t]ools\.shadow…"` 不要和含有 "tools.shadow" 字样的命令写在同一条 ssh 里，会匹配到自己。
2. 往 PR 贴带反引号的文本，一律用 `gh pr comment --body-file`。
3. 改 env 时不要在同一行写注释（10/1 曾因此把 S4_RECORD 注释掉，S4 没录上帧）。
4. RU 看门狗的外推只看未来 15 分钟。重启 runner 后，看门狗的第一分钟会把上一段 ru_meter 的最后一行重复计算一次，属于正常现象。
5. 税缓存的 TTL 按"会话结束时刻"计：要在前一天 20:00Z 之后探测。probe 函数用真实时间判断新鲜度，所以还没过期的条目必须先从缓存中删掉，才能强制刷新（run_probe 的 `--force-expiring-before-utc` 已经这样做）。
6. `--cu-budget` 是按进程计的，单位是 26 CU 一次 eth_call；390 万大约够 15 万次报价，开盘后约 2 小时就能用完（10/2 S5 就是这样）。
7. 判定脚本 r18_verdict.py 中 feed_recording 字段全为 null 时，说明没有录帧（开没开要看 S4_RECORD）。
8. Mac 重启会清空 /private/tmp；会话内的定时可能还在，但引用的路径要用 ~/r18_ops。
9. SendMessage 遇到同名会话时，按来信的 `from=local_…` 发送。

## 8. 新执行端会话的第一步（对账）
1. 读本文和 `~/r18_ops/PROCEDURE.md`；`gh pr view 62 -R newplayman/mev-bot --comments`，从最新的往前看到裁决 #26。
2. Ohio：单独执行 `pgrep -f "[t]ools\.shadow\.runner"`、`tmux ls`、`tail -3 ~/shadow_runs/20261002_S5/ru_watchdog.log`；`git -C ~/rh/mevbot_r18 log -1 --format=%h`，应为 aecf0aa。
3. 如果当前时间已过 20:15Z，而 `reports/r18/20261002/WRAPUP_*` 还没提交，就执行 S5 收尾。
4. 向用户确认现任主脑；之后按主脑的新裁决（S6 等）排定时，排完用 CronList 核对。
5. 与本文不一致时，先报告再动手。

---
## 9. 补充（按主脑 0927-3 的要求，10/2 16:45Z；**S5 收尾完成后会再更新一次**）
**交接时机**：S5 收尾（20:15Z）完成并贴到 PR #62 之后，不早于 20:15Z。**用户 10/2 本人选择：另开一个新的执行端会话（不清空本会话）。**

### 9.1 新会话的定时重建清单（本会话的定时已全部清理；新会话按主脑当天的裁决用 CronCreate 重建）
cron 表达式使用 **Mac 本地时间（CST = UTC+8）**；D = 场次日期（UTC），N = 场次序号，例如 S6 → `<D>_S6`；所有定时引用 `~/r18_ops/PROCEDURE.md` 中对应场次的一节（先由主脑裁决补写）。一次性定时把日期写死；巡检用循环定时，并在提示词里限定日期。

| 作用 | UTC 时间 | CronCreate 示例（以 10/3 场次为例） | recurring |
|---|---|---|---|
| 税缓存刷新（Alchemy ≤300，按当天 20:00Z 强制刷新；以最新 merged 缓存为底；部署 Ohio `rh_tax_probe_cache.json` 后跑 preflight） | **前一天 20:30Z** | `cron: "30 4 3 10 *"`，prompt：`R18 定时：10/2 20:30Z <场次> 税缓存刷新。按 ~/r18_ops/PROCEDURE.md "<场次> → 税缓存"执行……` | false |
| 部署复核（远端分支 = Ohio 版本；没有 runner/tmux；税缓存 sha 与 preflight ≥35%；r18_preflight.sh；U26D 只读健康检查与 df；PR #62 是否有新裁决） | 当天 12:50Z | `cron: "50 20 3 10 *"` | false |
| 冒烟（单独 pgrep 确认后，`tmux new-session -d -s r18_smoke_<D> "bash ~/rh/r18_ops/r18_smoke.sh <D>"`，约 1 分钟后确认在跑） | 13:00Z | `cron: "0 21 3 10 *"` | false |
| 判定并开跑（读 smoke_verdict.json，最多等到 13:32Z；按降级开关启动 `r18_session.sh <D> <N> ~/rh/mevbot_r18 $RT`，RT 到 20:00Z；看门狗 `r18_ru_watchdog.py <D> ~/shadow_runs/<D>_S<N> $RT --base <冒烟+6000> --stop-at <上限> --cap <上限>`；贴 PR 并发给主脑） | 13:23Z | `cron: "23 21 3 10 *"` | false |
| 每小时巡检（单独 pgrep；r18_check.sh；ru_watchdog.log；snapshot_delta；429；**cu_used 接近上限要报主脑**；发现已停就当场收尾） | 14:25–19:25Z 每小时 | `cron: "25 22,23,0,1,2,3 * * *"`，prompt 里限定"只在 UTC 日期为 <D> 且 14:25–19:25Z 之间执行" | true（7 天自动过期；用完要 CronDelete） |
| 收尾（清单见 PROCEDURE；离线工具可以在 Ohio 的 mevbot_r18 上跑；报告只放 json/md，提交到 `reports/r18/<D>/`；贴 PR 并报主脑） | 20:15Z | `cron: "15 4 4 10 *"` | false |
- 建完要 **CronList 核对**，并把清单贴到 PR #62。主脑一般会在约 12:44Z 唤醒执行端兜底。Mac 重启后，会话内的定时可能仍在，也可能丢失，以 CronList 为准。

### 9.2 执行端维护的 tmux 和进程（定稿时：**无**）
- Ohio：`r18_S5_20261002`（runner PID 2150993）在 **20:00Z 按 max_runtime 自停**；`r18_wd5c_20261002`（看门狗 PID 2151044）在 20:00:42Z "runner gone, exit"。tmux 均已不在。
- U26D：没有执行端常驻进程；只有 OnFailure drop-in 和 ats-notify 模板（9/27 O1）。
- 不归执行端管的：live_*、window_fast（16:58Z 熔断）、live_canary（已结束）、r18_SQ*、~/rh/mevbot_q*、~/rh/live_*。

### 9.3 裁决 #1–#26 的执行状态
| 裁决 | 内容 | 状态 |
|---|---|---|
| #1–#2 | T0 后的 O1/O2 安排、liquidity 与 cu-budget | ✅（liquidity 一直用 9/26 的快照） |
| #3–#5 | RU 三档、冒烟 SIGTERM 判定、快照工具、收尾项 | ✅ |
| #6–#7 | S1 改跑 SHORT；S1 提前停机；tax 根因；SIGTERM 修复 | ✅ |
| #8–#10 | S2 部署（d915071）、税缓存、看门狗、丢弃偏差 | ✅ |
| #11–#12 | S2b 重开 / 不开 S2c | ✅ |
| #13–#14 | S3（c5836be）；discover_run_files 修复（38b0af2） | ✅ |
| #15–#18 | S4 提速版（2a478f7）、限速阀门、看门狗 base | ✅（S4 → S4r 重开以录帧，执行端失误，已更正） |
| #19–#21 | SQ5/SQ6 的 RU 计入 base；当日上限 35 万 | ✅ |
| #22 预备 / 正文 | S4r 更正；补税缓存；S5（aecf0aa）参数与定时 | ✅ |
| #23 | 部署 S5pre 缓存 | ✅ |
| #24 | S5 中途补探（S5b） | ✅ |
| #25 | 看门狗上限提到 90 万 | ✅（之后被 #26 替代） |
| #26 | S5 就地重启（第一段被 cu-budget 卡住）；上限 150 万 | ✅（16:29:37Z） |
| #27 | 第二段 cu 再次用完时不重启，20:00Z 自停，20:15Z 收尾 | ✅（第二段约 19:02Z 用完；收尾 e728343） |

### 9.4 还没收尾的事项
1. ~~**S5 收尾**~~ ✅ 已完成（e728343）。原要求：第一段（13:24–15:36Z，订单 1–601 行）和第二段（16:29:37Z 起）分开统计；**裁决 #27：第二段不再重启，有效报价区间记为 16:29:37Z 到 cu 耗尽时刻（预计约 19:10Z），实际耗尽时间要从 stats_snapshots 中 quotes_skipped_cu_budget 开始增长的时刻确定，并写进 PR**；其余要求见第 5 节。
2. **r18_stop.sh 僵尸进程等待**：✅ 已于 16:3xZ 修复（新增 `alive()`：进程存在且状态不是 Z），已部署到 Ohio，**还没在真实停机中验证**，S5 20:00Z 是自停，不会走到这里。
3. **税缓存每日刷新**：之后每场之前都要做。要在前一天 20:00Z 之后、当天冒烟之前，以最新的 merged 缓存为底，按"当天 20:00Z"强制刷新，Alchemy ≤300 次（每次由主脑裁决给出额度），部署到 Ohio 的 `rh_tax_probe_cache.json`，再跑 preflight。S5 新出现的 token 中还有 0xd917b029 没有定槽。
4. **U26D ats-capture 05:19–13:38Z 的缺口**（主脑 0927-3 已接手按块号核对）：服务 13:38:01Z 恢复后从 cursor 77976423 开始补采，目前 active。**执行端还没按区块号核实缺口是否补齐**（10/1 时主脑用的是 CAPTURE_INTEGRITY 报告），交给主脑或下一任核对。
5. **U26D 磁盘**：10/2 16:46Z 跌到约 39.2GiB，已报告主脑。主脑 16:51Z 起在跑 RH raw_capture 无损压缩（tools/compress_raw_capture.py，--min-age-hours 24，与每晚 cron 共用 flock；1226 段约 18.6GB，预计腾出约 15GB；日志 /home/u00/r20_ops/logs/rawcap_adhoc24h_20261002T165133Z.json）。巡检时看到 compress 进程属正常。执行端仍然不删除任何东西。
6. **BSC 采集**：用户 10/2 本人指示重启，执行端于 17:13:33Z `systemctl --user restart bsc-forward-capture`（新 PID 1509275，旧段 seq0271 正常封段）。之后若再频繁 OnFailure，照常报告。
7. **`--cu-budget`**：390 万在开盘后约 2 小时就会用完（S5 第一段就是这样）。之后的全天场次要请主脑裁决是否调大，或改成按时长估算。

### 9.5 新执行端会话怎么接手
- **唤醒**：主脑通过 SendMessage 发给执行端会话（Claude Desktop 本机会话），兜底唤醒通常在冒烟前约 12:44Z。新会话启动后，第一件事是读本文，按第 8 节对账，并用 CronList 核对定时（新会话一开始应当没有定时）。
- **规则**：只执行现任主脑的裁决（主脑换人必须由用户在执行端会话里本人确认）；**每条裁决先把原文贴到 PR #62，再执行**；完成后回报 PR #62，并简短告知主脑；硬线见第 1 节。
