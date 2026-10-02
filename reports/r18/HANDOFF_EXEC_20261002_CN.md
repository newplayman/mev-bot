# R18 执行端交接（2026-10-02 16:40Z）

> 本会话是 mev-bot R18 的**现场运维执行端**，运行在 Mac mini 上，通过 SSH 操作 U26D 和 Ohio。本文是执行端会话的交接入口。新的执行端会话请**先读本文，再读 `~/r18_ops/PROCEDURE.md`**（这份才是操作步骤的权威版本），然后按第 8 节对账。

## 1. 角色与边界
- **执行端只做运维**：部署、冒烟、开跑、巡检、收尾、报告、税缓存探测。不写仓库代码，不做研究结论（结论归主脑）。
- **指令来源**：只接受**现任主脑**的裁决，以及用户在本会话里亲口说的话。
  - **现任主脑为「0927-3 MEV-bot 主脑交接」**，session `local_d33c8ff9-0562-406a-8311-628b372f6c9e`，用户于 10/2 16:2xZ 本人确认。它的裁决视同用户意思。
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

## 5. 当前状态（10/2 16:40Z）
- **S5 第二段在跑**：tmux `r18_S5_20261002`，**PID 2150993**，16:29:37Z 开跑，**20:00Z 按 max-runtime 自停**；目录 `~/shadow_runs/20261002_S5/`（订单继续追加在同一个 shadow_orders.jsonl；第一段占 1–601 行）。
  - 看门狗：tmux `r18_wd5c_20261002`，`--base 445653 --stop-at 1500000 --cap 1500000`（裁决 #26）。16:32Z 时 day_total 为 449,910。
  - 第一段（13:24:14–15:36Z）：因为执行端设的 `--cu-budget 3900000` 被用完而停止报价，16:22Z 用 SIGTERM 收尾。文件已改名为 `*.part1.*`（run_summary、nohup、runner.pid、ru_meter、ru_watchdog）。cu_used 3,900,234，RU 423,837。
  - 第二段启动时加载的税缓存是 **merged_S5b（sha 16ab5c58）**，第一段用的是 merged_S5（c5f9cd02）。
- **本会话里还在的定时**：`ac518375`（S5 每小时巡检，只在 10/2 14:25–19:25Z 执行；发现停机就当场收尾）和 `38ebcabc`（10/2 20:15Z 兜底收尾）。**定时只在本会话里有效**：如果在 20:15Z 之前关掉本会话，新会话需要自己做 S5 收尾。
- **S5 收尾要求**（PROCEDURE "S5" 节 + 裁决 #22 第 7 条 + #26）：
  - **第一段、第二段分开统计**，重启时间点写明 16:29:37Z；
  - G2-STRICT 要出现"阈值 $0.03 为事先登记"；
  - 有效样本率（全部 / ex-hook）；
  - analyze_local_audit（`--hooked-policy drop --unsupported-v3-config config/unsupported_v3_variants.toml --run-summary … local_audit.jsonl`）的 G2–G7 和正样本数；
  - 10 分钟分桶的延迟拆解（与 S3、S4r ex-hook 对比）；
  - quotes_attempted_by_type、rate_limit_wait_ms 分布、RU 合计；
  - 用 merged_S5b 对 S5 全部订单跑 preflight。
  - 离线工具可以直接在 Ohio 的 mevbot_r18@aecf0aa 上跑（daily_report 和 gate_check 现在会自动跳过 stats_snapshots、arbplan_verify 这类非订单文件）。
- **税缓存**（U26D taxcache 目录）：
  - 最新是 `merged_S5b_20261002.json`（slots 159，tax_results 738，16ab5c58），已部署为 Ohio 的 `rh_tax_probe_cache.json` 和 `.S5.json`。
  - TTL 到 10/2 约 20:25Z 为止（其中 #24 新补的条目到 10/3 约 13:45Z）。
  - 槽位补充文件：`s5_slots_supplement_v3.json`（44 个）。
  - 还没定槽的：0xd917b029。
  - 探测脚本：`run_probe_s5.py`（`--force-expiring-before-utc`、`--extra-keys`、`--cap`、`--dry-run`）、`slotprobe_s5.py`（mini_evm 离线定槽，支持 beacon / EIP-1967 / 最小代理；Solady 布局要按 seed 0x87a211a2 另行处理）。
- **U26D**：
  - 磁盘剩余约 41G，接近 40G 告警线；
  - ats-capture 在 10/2 05:19Z 因公共 RPC 超时以 exit 0 退出，13:38Z 由主脑重新拉起（用户批准）；
  - bsc-forward-capture 几乎每天都会触发 OnFailure 后自动拉起。
- **待用户决定**：BSC 采集问题（主脑之前说"等用户决定"）。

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
**交接时机**：S5 收尾（20:15Z）完成并贴到 PR #62 之后，不早于 20:15Z。

### 9.1 本会话里的定时任务（CronCreate，只在本会话进程存活时触发；cron 表达式用 Mac 本地 CST=UTC+8）
| ID | 表达式 | 作用 | 下次触发 |
|---|---|---|---|
| `ac518375` | `25 22,23,0,1,2,3 * * *`（循环） | S5 每小时巡检：只在 10/2 14:25–19:25Z 执行；发现停机就当场收尾 | 10/2 17:25Z、18:25Z、19:25Z；**10/3 之后没用，应当删除** |
| `38ebcabc` | `15 4 3 10 *`（一次性） | 10/2 20:15Z S5 收尾（如果 WRAPUP 已提交就只核对），**收尾后更新本交接文档，并把路径发给主脑** | 10/2 20:15Z |

没有 loop 或 Monitor 类任务。新会话不会继承这些定时，需要的话要自己用 CronCreate 重建。

### 9.2 执行端维护的 tmux 和进程
| 机器 | tmux | 进程 | 说明 | 何时结束 |
|---|---|---|---|---|
| Ohio | `r18_S5_20261002` | shadow runner **PID 2150993** | S5 第二段，16:29:37Z 开跑 | **20:00Z** 按 `--max-runtime-seconds 12623` 自停（走 SIGTERM 收尾路径） |
| Ohio | `r18_wd5c_20261002` | RU 看门狗 **PID 2151044** | `--base 445653 --stop-at 1500000 --cap 1500000` | runner 退出后，看门狗在下一分钟自行退出 |
| U26D | （无） | （无） | 执行端在 U26D 上没有常驻进程；只有 OnFailure drop-in 和 ats-notify 模板（9/27 O1） | — |
- 不归执行端管的（不要碰）：Ohio 上主脑或用户的 live_*、window_fast、live_canary（主脑 16:58Z 通报：window_fast 已因连败 3 次熔断自停，3 笔共亏 $0.115，对账一致，live_canary 可视为已结束）；r18_SQ* 和 ~/rh/mevbot_q*。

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
| #26 | S5 就地重启（第一段被 cu-budget 卡住）；上限 150 万 | ✅（16:29:37Z）；**S5 收尾待 20:15Z** |

### 9.4 还没收尾的事项
1. **S5 收尾**（20:15Z）：第一段（13:24–15:36Z，订单 1–601 行）和第二段（16:29:37Z 起）分开统计；其余要求见第 5 节。
2. **r18_stop.sh 僵尸进程等待**：✅ 已于 16:3xZ 修复（新增 `alive()`：进程存在且状态不是 Z），已部署到 Ohio，**还没在真实停机中验证**，S5 20:00Z 是自停，不会走到这里。
3. **税缓存每日刷新**：之后每场之前都要做。要在前一天 20:00Z 之后、当天冒烟之前，以最新的 merged 缓存为底，按"当天 20:00Z"强制刷新，Alchemy ≤300 次（每次由主脑裁决给出额度），部署到 Ohio 的 `rh_tax_probe_cache.json`，再跑 preflight。S5 新出现的 token 中还有 0xd917b029 没有定槽。
4. **U26D ats-capture 05:19–13:38Z 的缺口**：服务 13:38:01Z 恢复后从 cursor 77976423 开始补采，目前 active。**执行端还没按区块号核实缺口是否补齐**（10/1 时主脑用的是 CAPTURE_INTEGRITY 报告），交给主脑或下一任核对。
5. **U26D 磁盘**：约 41G，接近 40G 告警线，低于 40G 先报告主脑，不要删除任何东西。
6. **BSC 采集**：bsc-forward-capture 频繁触发 OnFailure 后自动拉起；是否要处理由用户决定，执行端只报告。
7. **`--cu-budget`**：390 万在开盘后约 2 小时就会用完（S5 第一段就是这样）。之后的全天场次要请主脑裁决是否调大，或改成按时长估算。

### 9.5 新执行端会话怎么接手
- **唤醒**：主脑通过 SendMessage 发给执行端会话（Claude Desktop 本机会话），兜底唤醒通常在冒烟前约 12:44Z。新会话启动后，第一件事是读本文，按第 8 节对账，并用 CronList 核对定时（新会话一开始应当没有定时）。
- **规则**：只执行现任主脑的裁决（主脑换人必须由用户在执行端会话里本人确认）；**每条裁决先把原文贴到 PR #62，再执行**；完成后回报 PR #62，并简短告知主脑；硬线见第 1 节。
