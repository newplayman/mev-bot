# R18 T0 盘点（只读）· 2026-09-27 11:35Z

执行者：Mac mini 本地 Claude Code 会话。T0 全程只读，未改动任何配置、服务或代码。

## 连通
- U26D：ssh 别名 `u26d`（tailscale，u00），通。
- Ohio：Mac mini 直连（ubuntu，aarch64），通。U26D 上没有 `~/.ssh/config`，无法经 U26D 访问 Ohio；§3.5 的 rsync 需改为经 Mac mini 中转，或给 U26D 配置 Ohio 访问。

## U26D
- 实际运行目录：`~/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1`（`~/mev-bot` 不存在）。分支 `codex/audit-9fc5044-fixes` @ 3c0dad2，落后 origin/main(1c42c1c) 33 个提交，脏文件 91 个（v11 记录 65）。
- ats-capture / ats-panel 的 cwd 在该目录；pb-collector 在 `RH_NONATOMIC_RADAR`；bsc-forward-capture 在 `ATS_R17BSC_wt`（drop-in 20-r17-worktree）。
- 8 个单元全部 active，failed=0。**`ats-radar.service` 不存在**（O1"停用 ats-radar"是空操作）。
- **与 v11 不符**：bsc-forward-capture PID 1384180、NRestarts=1（v11：3913952 / 0）。
- **与 v11 不符**：磁盘余量 59G（v11：74G，约 34 小时内减少 15G；v11 报警线 40G）。
- 24h warning 日志 83 行，全部来自 gnome-keyring / rustdesk，项目单元 0 条。
- 8788 端口由 ats-panel 占用。
- Chainstack 24h RU：执行者读不到（只能在控制台看）。
- 其他执行者痕迹：`~/r14_artifacts/codex_r17_a1`、`codex_rh_integrity_20260927`。

## Ohio
- 仓库 `~/rh/mevbot_v2` @ 3c0dad2（分支 `r16/shadow-live-reconcile`），工作区干净；`~/mev-bot` 不存在。
- runner 进程 0 个。字节码 `~/rh/bytecode` 按 3c0dad2 构建；3c0dad2..1c42c1c 之间没有 .sol 改动，字节码可沿用。
- 密钥文件（只记路径）：`~/rh/rh_shadow_secrets.env`、`~/rh/secrets.env`（权限均为 600）。
- crontab 只剩一行注释：Codex A2 三日排程已于 2026-09-27 07:01Z 停掉（备份在 `~/rh/codex-r17-shadow-a1-20260926/`，该目录另有 `runs/`、`run.lock`）。
- Linger=no。磁盘剩余 24G，可用内存 3.3G。
- `--registry-file` / `--liquidity-state-file` 仍未确定：当前没有 runner 在跑，需要从上次运行的命令行里取。

## 阻塞项：O1/O2 未执行，等用户决定
1. 读取 U26D 已安装单元文件、与 main 做 diff（runbook §2.3）被执行端的权限分类器拦下。
2. runbook §2.4/§2.8 会覆盖 ats-capture / ats-panel / stock-arb-radar 并执行 `enable --now`，与 v11 §1.4 硬线"不重启这些服务"冲突。
3. 新的 `bsc-capture.service` 与正在运行的 `bsc-forward-capture.service`（带 r17 drop-in + 白名单 v2）会双开 BSC 采集；runbook 没写迁移方案。
4. 新的 `bsc-watchdog.timer` 与现有 `bsc-capture-watchdog.timer` 重复。
5. retention sweep 的目标路径还没有和 `ATS_R14BSCINT_wt`（v11：不可删）核对过。
6. runbook 假设两台机器都有 `~/mev-bot`，实际都没有。U26D 生产检出不在 main 上，`git pull` 不能快进。
