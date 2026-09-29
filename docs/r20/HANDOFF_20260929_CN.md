# mev-bot 主脑交接（2026-09-29 11:30Z，本机 Mac mini 主脑会话 → 新主脑会话）

> 你是 mev-bot（GitHub newplayman/mev-bot）的**主脑**。上一任主脑会话（本机，session 81ba89eb…）在此交接后**不再响应**，由你全权接手。先完整读本文件，再按"§8 开局对账清单"逐项核对，发现不符**先报用户再动手**。

## 0. 用户偏好与授权（必须遵守）
- 中文**大白话**汇报，结论先行；用户不看代码、不懂合并流程。
- 你只做整体思考、派发、验收；代码派 **agy-cpa**（经 `~/.local/bin/agy-task <~/work/wt-*> <spec> <log>`，已放行）或 **Sonnet 子代理**；审查一律 Sonnet 子代理，对抗性，重点：偏乐观、悄悄丢数据、多花 RPC。
  - agy-cpa 9/28 起频繁 "Remote end closed connection" 断连（4 次）：**紧急/有截止时间的任务直接给 Sonnet**；agy 只接不急的活，失败重试 1 次，再失败转 Sonnet。
  - gemini-worker MCP 跑在另一台机（bridge→100.66.71.123），cwd 白名单不含本机 ~/work，**派不了本机仓库任务**。
- 授权（用户亲口）：
  - 9/27：Sonnet 审查通过后主脑可自行合入 PR（**#62 永不合**）。
  - 9/27："无关痛痒、无实盘资金、有利研究的事不用问我，直接决定执行"。
  - 9/28：U26D 压缩删原件、部署压缩支持并压缩（已执行，见 §4）。
  - 9/29："帮我加 U26D ssh 放行规则" → `~/.claude/settings.json` 已加 `Bash(ssh u26d *)`、`Bash(ssh u26d:*)`。**子代理（Agent）对 U26D 的写操作仍会被分类器拦（Remote Shell Writes）**；要写 U26D 就主脑自己用 `ssh u26d ...` 命令执行（命令须以 `ssh u26d` 开头）。
  - GitHub Actions **额度用尽，用户无付费计划**："没有额度就等额度恢复；测试在 U26D 和俄亥俄上的代码库完成"。→ **不要绕 CI 合 main**（`--admin` 会被拦）；部署走专用分支（见 §2）。
- 仍须问用户：花钱、签名/私钥、部署合约、转账、改 RPC 套餐、真实资金上实盘。
- 硬规则：shadow 永不签名/广播；不删采集数据（仅"校验后删原件"的无损压缩已获授权）；U26D 生产服务不随意重启（v11）；不替别的会话做它被权限拦下的动作（权限洗白）。
- 提交信息结尾：`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`；PR 描述结尾 `🤖 Generated with [Claude Code](https://claude.com/claude-code)`。

## 1. 目标
U26D + 俄亥俄两台机、RH(4663)+BSC 两条链的雷达与 shadow，在有限 RPC 预算下持续积累**有效、准确**样本，推进到微实盘门槛（docs/r18/DISPATCH_R18_CN.md §4 有效样本 / §6 门槛）。S1=9/28、S2=9/29、S3=9/30，10/1 给 GO/NO-GO 建议。

## 2. 代码状态
- main = `24c2c21`（含 #57–#61、#63–#78）。
- **未合入但已审查通过的 PR**（等 CI 额度）：#79（c5 测试防抖）、#80（--exclude-hooked-v4）、#81（优雅停机 + 税缓存可见性 + preflight_tax_cache.py）、#82（ERC-7201 探测少 0x 前缀 bug）、#83（离线 sensitivity 剪枝 bug + closing_transaction_index）、#84（按池类型/小时的丢弃计数器，给 S3）。
- **部署分支**：`r20/s2-deploy` @ `d915071` = main + #80 + #81 + #82 + #83（本地与 U26D 各 1442 passed / 63 skipped）。S2 用它。
- `r20/drop-counters` @ `b601aa1` = s2-deploy + #84（审查通过，修了 hook 分类一致性）。**S3 用它**（需再在 U26D 跑一次全量测试后通知现场）。
- 本机 worktree 已清理；干净 clone：`/Users/bendu/work/mev-bot`。

## 3. 现场执行（俄亥俄 shadow）
- 现场执行会话：`local_99a61cce-fa79-45d0-94b7-85aac7401b03`（标题"R18 现场部署：U26D + Ohio（经 Mac mini SSH）"），用 `mcp__ccd_session_mgmt__send_message` 或 SendMessage 送指令；裁决要求它贴到 PR #62 评论。已发裁决 #1–#10。
- Ohio：`ssh -i ~/.ssh/aws-rh.pem ubuntu@3.18.104.246`（AWS us-east-2），代码 `~/rh/mevbot_r18`（bundle 同步，无 GitHub 权限），python `~/rh/venv/bin/python`，脚本 `~/rh/r18_ops/`，运行目录 `~/shadow_runs/<日期>_<S#>/`。
- **S2（今天 9/29）计划（裁决 #8/#9/#10 + 补充）**：
  - 12:25Z 税缓存：U26D worktree `~/r20_s2_wt` 检出 s2-deploy，`/home/u00/r20_artifacts/taxcache/run_probe_c.py` 重探过期/缺失高频条目（硬顶 80 次 eth_call，Alchemy key1，记 cu_ledger），以 `merged_FINAL_20260928T153200Z.json` 为底合并 → Ohio `~/rh/inputs/rh_tax_probe_cache.json`，r18_env.sh export `ATS_TAX_PROBE_CACHE_FILE`；preflight pct_known<35% 不开跑。
  - 12:50Z 同步 `r20/s2-deploy@d915071`；13:00Z 冒烟（900s，600s 时发 SIGTERM 验证优雅停机：run_summary 存在、shutdown_reason=signal:SIGTERM、open_closing_watches_at_exit=0）；13:23Z 判定开跑。
  - runner 追加参数：`--exclude-hooked-v4 --max-quote-lag-blocks 2 --require-tax-cache`。
  - 档位：RU≤8万/h 全天(24000s)；8–16万 2h；>16万 1h（都用 s2-deploy，不用旧版兜底）；再按"27万−冒烟用量"收紧，<15min 则 NO_RUN。全日上限 30 万 RU。Ohio 上有 RU 看门狗 `r18_ru_watchdog.py`（累计 27 万或外推超 30 万 → SIGTERM；若 SIGTERM 实测失败则 --no-signal 只记日志）。
  - 20:15Z 收尾：daily_report / gate_check 加 `--pool-registry <runner registry>`；门槛 2 报"全部订单"和"排除 HOOK_RISK/HOOK_UNKNOWN/SIZE_GRID_SATURATED"两组，判定用后者；日报列 tax KNOWN/UNKNOWN、hooked_v4_removed_count、lag 分布、每小时 RU 分项（WS 推送/eth_call）、stale/queue_full、各池类型选择偏差、U26D df。
- 现场会话 11:17Z 确认定时都在（12:25Z 税缓存、12:50Z 部署并建冒烟/开跑/收尾一次性定时、每小时巡检、9/30 全流程）。

## 4. U26D（运维）
- `ssh u26d`（tailscale，u00）。生产检出 `~/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1`（分支 codex/audit-9fc5044-fixes，大量本地改动，**不 checkout/merge/reset**）。干净 clone `~/mev-bot`。
- **9/29 已做**：
  - PR #78 读取支持（segment_io + 各读取器认 .jsonl.gz）以 patch 方式打入生产检出；备份 `/home/u00/r20_ops/backup/prod_tools_pr78_20260929T014117Z.tar.gz`（+ .sha256）。相关测试打补丁前后失败集合一致（18 个预存失败，无新增）。
  - `ats-capture.service` 重启 1 次（01:45Z），正常；新 integrity 报告含 `duplicate_segment_forms` 字段、gaps 与压缩前一致。
  - 试压 100 段（腾 0.93G）后 integrity 无新 gap、100 个 .gz 读取无错。
  - **全量 RH raw_capture 压缩进行中**（11:14Z 起，nohup）：`python3 tools/compress_raw_capture.py --raw-dir <生产>/data/raw_capture`，输出 `/home/u00/r20_ops/logs/rawcap_full_20260929T111427Z.json`，stderr `rawcap_full.err`。dry-run 预计 2753 段 / 37.6GB、0 校验失败。df：开始前 34G → 11:30Z 46G（进行中）。**你要：等它结束，读 JSON 的 compressed_count / verification_failures_count / bytes_saved，报告用户腾出多少空间；再确认下一次 integrity 报告 gaps 无新增。**
  - BSC data/raw 提前压缩完成（0 FAIL）。每日 cron（用户批准）：`17 3 * * * /home/u00/r20_ops/compress_bsc_raw.sh`（U26D 本地时间 CST）。
- 磁盘增长约 13–15G/天（RH raw_capture ~8G/天为主），报警线 40G。之后可考虑给 RH raw_capture 也加每日压缩（需按 v11/用户授权判断，属于新的常驻任务，先问用户）。

## 5. 关键研究结论（至今）
- **S1（9/28）**：有效样本 0/890（俄亥俄缺税缓存 → 全部 tax UNKNOWN；65% lag=3）。NO-GO（门槛1 FAIL，2/3 INCOMPLETE）。逐单 live：WIN 358/LOSE 71/TIE 24/STILL_OPEN 414；30ms：WIN 354/LOSE 75；12→60ms 方向稳定（有效样本 0，不作依据）。RU 全日 29.4 万（开盘后 18–21.6 万/h，超预算 2.2–2.7x）。验收 Sonnet：报告数字属实 PASS。
- **RU**：WS 推送与 eth_call 单项均 >8万/h；模拟结论：不丢样本的配置手段压不到 8 万（主推荐约 10–12 万/h）；再压需"只看大池"（丢约一半出单币对）或升级 Chainstack 付费（要问用户）。内置 RU 降级阶梯对 WS 推送无感（bug，待修）。
- **税缓存**：两大高频 Robinhood 股票代币（0xd0601c…、0x05a3d1…）为 beacon proxy + OZ v5 ERC-7201 存储；因 #82 那个 bug 以前测不出；已探得全部 recipient 无转账税。S2 估算 KNOWN 约 50%、§4 有效约 157/874（以 S1 分布代理，未验证）。
- **雷达（U26D，~4.5 天）**：原始 1068 次/11,185 USDG → 去重 836/8,060 → 去 hook 池 667/3,189（中位 ~1 USDG）；HOOK_RISK 263/5,573；网格顶格 24/2,570（报价只在 6 档网格选尺寸，薄池顶格易虚高）；hook 字节码探查不支持"hook 门控伪机会"假设（~60–65%），HOOK_RISK 仅作保守隔离。雷达利润是报价时刻估算，非可执行。
- **BSC**：4 天 70.1h，闭环 36,000 笔，STRICT 毛利 $4,120（未扣 gas，incumbent 已实现，非我方机会）；按 R15 延迟 class_iii 最多抓 ~30%，东京/SG 同机房在历史样本里无增量。BSC 离微实盘很远；门槛提案 docs/r20/BSC_GATE_PROPOSAL_CN.md。
- **推文核查（支线）**：竞争在排序器→服务器链路延迟；我方 S1 机会多为分钱级（est_net 中位 $0.0175），被收走时 99% 在 2+ 块后；推主点名地址零命中。**注意**：该分析里"真 WIN 125 单、0% 靠速度"基于离线剪枝 bug，已撤回；需用 d915071 以后的代码重算"WIN 中靠速度的占比"（closing_transaction_index 从 S2 起有值）。

## 6. 待办（按优先级）
1. 12:25Z 起盯 S2；13:30Z 读 PR #62 冒烟判定与档位（偏离则发"主脑裁决 #11…"并送达现场会话）；盯 RU 看门狗。
2. RH raw_capture 全量压缩结果 → 告诉用户腾出空间（用户明确要求）。
3. 20:45Z（北京 04:45）S2 盘后验收：派 Sonnet 对照 §4/§6 核查 reports/r18/20260929/；大白话汇报（有效样本数/占比、30ms WIN/LOSE、RU、问题、下一步）。
4. S3 部署：`r20/drop-counters@b601aa1`（在 U26D 跑全量测试后）→ 发裁决给现场会话 9/30 12:50Z 同步。
5. 10/1 04:45（北京）：S3 验收 + S1–S3 汇总 GO/NO-GO 建议，更新 DECISION_GATE 说明（走 PR+审查；CI 恢复后再合）。
6. 修内置 RU 降级阶梯对 WS 推送无感（ws_feed 的 ws_log_push 不 consume ru_budget）；评估 RU 架构方案。
7. CI 额度恢复后：按序合 #79–#84（均已审过；合前再确认 CI 绿）。
8. 重算"WIN 中靠速度的占比"（S2 起有 closing_transaction_index）。

## 7. 定时
- 上一任会话的 CronCreate 定时**已全部删除**。你需要自己建（session-only，建前 CronList 去重）：13:30Z 冒烟/档位检查（本地时间 = UTC+8，即 21:33）、20:45Z 盘后验收（本地次日 04:47）× 9/29、9/30；10/1 04:47 本地 GO/NO-GO；按需每小时巡检 PR。

## 8. 开局对账清单
- `git -C /Users/bendu/work/mev-bot fetch && git log --oneline -1 origin/main`（应 24c2c21，若 CI 恢复可能更新）；`origin/r20/s2-deploy`=d915071。
- `gh pr list --repo newplayman/mev-bot --state open`（#62、#79–#84）。
- `ssh u26d 'df -h /; pgrep -af compress_raw_capture; ls -t /home/u00/r20_ops/logs | head'`。
- `gh pr view 62 --repo newplayman/mev-bot --comments`（最新现场报告）。
- 与现场会话打招呼：告诉它主脑已换到新会话（给出你的会话标题），之后裁决由你发。

## 9. 关键文件
- docs/r18/DISPATCH_R18_CN.md（§4/§6）、deploy/R18_RUNBOOK_CN.md、docs/r20/R20_STATUS_CN.md、docs/r20/BSC_GATE_PROPOSAL_CN.md
- U26D：/home/u00/r20_artifacts/taxcache/（S2_PROCEDURE_CN.md、run_probe_c.py、mini_evm.py、merged_FINAL_*.json）、/home/u00/r20_ops/
- 本机：/Users/bendu/work/mev-bot-artifacts/（bsc_analysis、radar_rollup、taxcache、competitors）
- 记忆：~/.claude/projects/-Users-bendu-work/memory/mev-bot-orchestrator-authority.md
