# R18 运维手册：T0 盘点 / O1 止血 / O2 Ohio 部署

配合 `docs/r18/DISPATCH_R18_CN.md`（原始派发文件，已同步到仓库）使用。本文件只给**逐条可执行命令**，不重复派发文件里的背景论证；两者冲突时以 `docs/r18/DISPATCH_R18_CN.md` 的判断为准，本文件只负责"怎么做"。

**执行者**：U26D 上的 agy-cpa / Remote Control 会话；Ohio 上同理。**编码 agent（本 PR 的作者）不执行、也无法执行本文件中的任何命令**——两台机器都够不到，所有命令必须由人工/主机上的 agent 逐条跑，跑完把关键输出贴回给主脑审核。

命令块前的 `[U26D]` / `[Ohio]` 标注机器；`~` 在 U26D 上是 `u00` 的家目录。所有仓库路径均假设 `~/mev-bot` 已是本 PR 合并后的 `main`。

---

## 0. 执行前必读

1. **先 diff 再改**：O1 每一类改动都在下面给出"改之前/改之后应该看到什么"，不要跳过对照直接覆盖。
2. **`~/mev-bot` 是否是最新 main、目录是否真实存在**：如果 U26D 的实际运行目录不是 `~/mev-bot`（例如仍在用旧的 `~/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1`），**只做路径对齐，不要迁移/复制数据**——先确认哪个目录是"真身"（有 `.git`、有最新 commit、有正在运行的进程在读它），把单元文件里的路径指向那个真身目录；如果真身确实是旧路径而不是 `~/mev-bot`，本文件里所有 `%h/mev-bot` 都要替换成实际路径，不要生搬硬套。
3. **R13-B 硬边界**：`deploy/systemd/README.md` 顶部的执行禁令继续有效——编码 agent 不能跑 `systemctl enable/start`；本文件是给人工/主机 agent 用的操作清单，不是自动化脚本。
4. 每一步都配一个"回滚"小节；改错了先回滚，再回头看 diff，不要在生产状态上继续叠加修复。

---

## 1. T0：盘点与对齐（只读，U26D + Ohio，不改动任何东西）

### 1.1 [U26D] 单元与定时器清单

```bash
mkdir -p ~/r14_artifacts/r18
systemctl --user list-units --all 'ats*' 'rh*' 'stock*' 'bsc*' 'shadow*' \
  > ~/r14_artifacts/r18/t0_units_u26d.txt
systemctl --user list-timers --all \
  > ~/r14_artifacts/r18/t0_timers_u26d.txt
```

### 1.2 [U26D] 24 小时 warning 日志摘要

```bash
journalctl --user -p warning --since "-24 hours" \
  > ~/r14_artifacts/r18/t0_journal_warnings_u26d.txt
```

### 1.3 [U26D] 磁盘与产物大小

```bash
df -h > ~/r14_artifacts/r18/t0_disk_u26d.txt
du -sh ~/r14_artifacts/* >> ~/r14_artifacts/r18/t0_disk_u26d.txt 2>&1
```

### 1.4 [U26D] RPC 用量

```bash
# Chainstack 近 24h RU：控制台读数手工记录到下面的文件里（没有 API 就手抄）；
# 如果 shadow 有 ws_feed 计数器落盘，一并附上路径。
echo "Chainstack 24h RU (manual reading from console): <FILL IN>" \
  > ~/r14_artifacts/r18/t0_rpc_usage.txt

# Alchemy 近 24h 汇总
tail -n 2000 ~/.local/state/ats/cu_ledger.jsonl \
  >> ~/r14_artifacts/r18/t0_rpc_usage.txt 2>&1 || \
  echo "cu_ledger.jsonl not found at expected path" >> ~/r14_artifacts/r18/t0_rpc_usage.txt
```

### 1.5 [Ohio] 当前 shadow 进程状态（只读）

```bash
mkdir -p ~/r14_artifacts/r18
ps aux | grep -i "shadow" | grep -v grep > ~/r14_artifacts/r18/t0_shadow_proc_ohio.txt
cd ~/mev-bot 2>/dev/null && git log -1 --oneline >> ~/r14_artifacts/r18/t0_shadow_proc_ohio.txt
cat /proc/$(pgrep -f 'tools[./]shadow' | head -1)/cmdline 2>/dev/null | tr '\0' ' ' \
  >> ~/r14_artifacts/r18/t0_shadow_proc_ohio.txt || true
ls -lt ~/shadow_runs/ 2>/dev/null | head -5 >> ~/r14_artifacts/r18/t0_shadow_proc_ohio.txt
```

**这一步的输出（commit、完整命令行参数、启动时间、最近输出目录）是 O2 会话启动命令里所有主机相关路径（`--registry-file`、`--liquidity-state-file`、`--secrets-file` 等）的唯一可信来源——本文件后面 O2 一节里这些路径用 `<T0_确认>` 占位，不要凭空套用其它主机上的路径。**

### 1.6 [U26D] v11 §5 任务清单比对

人工核对，逐条标注"重复 / 冲突 / 本包未覆盖"，写入：

```bash
${EDITOR:-vi} ~/r14_artifacts/r18/t0_v11_crossref.md
```

### 1.7 交付物汇总

```bash
python3 - <<'PY'
import json, socket, datetime
status = {
    "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "host": socket.gethostname(),
    "files": [
        "t0_units_u26d.txt", "t0_timers_u26d.txt", "t0_journal_warnings_u26d.txt",
        "t0_disk_u26d.txt", "t0_rpc_usage.txt", "t0_shadow_proc_ohio.txt",
        "t0_v11_crossref.md",
    ],
}
print(json.dumps(status, indent=2))
PY
```

把上面的 JSON 手工贴进 `~/r14_artifacts/r18/T0_STATUS.json`（按派发文件要求的文件名），连同 `t0_*` 原始文件一起交给主脑审核。**T0 到此为止，不改动任何配置或服务状态。**

---

## 2. O1：仓库更新 + 止血（U26D）

### 2.1 拉取本 PR 合并后的 main

```bash
cd ~/mev-bot
git fetch origin
git status   # 确认工作区干净，没有未提交的本地改动
git pull origin main
git log -1 --oneline   # 记录下这个 commit，T0 第 1.5 步 Ohio 侧也要对齐
```

**回滚**：`git log --oneline -5` 找到 pull 前的 commit，`git checkout <old_commit>`（不要 `git reset --hard` 覆盖任何本地未提交改动；先 `git stash` 保护它们）。

### 2.2 校验单元文件语法

```bash
cd ~/mev-bot
systemd-analyze --user verify deploy/systemd/*.service deploy/systemd/*.timer
echo "exit code: $?"
```

如果 `--user` 模式因为没有可用的 `systemd --user` D-Bus 会话而报 `Failed to connect to bus`（本 PR 的开发容器里就是这样），退化为不带 `--user` 的系统模式校验——这一模式不需要连接任何运行中的 manager，只做语法/结构校验，本 PR 提交前已经用它跑过全部 15 个单元文件（含新增的 `ats-notify@.service`、`bsc-capture.service`、`bsc-watchdog.service/.timer`、`bsc-retention-sweep.service/.timer`），全部 `rc=0` 无警告：

```bash
for f in deploy/systemd/*.service deploy/systemd/*.timer; do
  echo "=== $f ==="; systemd-analyze verify "$f"; echo "rc=$?"
done
```

这只验证语法/结构，不等价于在真实 `systemd --user` 实例里 `daemon-reload` + 实际启动——U26D 上如果 `systemd-analyze --user verify`（带 `--user`）可用，额外跑一遍**以它的结果为准**，尤其是 `%h` 展开、`EnvironmentFile` 路径这些只有在真实用户会话里才能完全验证的部分。

### 2.3 对照 diff 再落地（不要直接覆盖已在跑的单元）

```bash
cd ~/mev-bot
for f in deploy/systemd/*.service deploy/systemd/*.timer; do
  name=$(basename "$f")
  if [ -f ~/.config/systemd/user/"$name" ]; then
    echo "=== diff: $name ==="
    diff -u ~/.config/systemd/user/"$name" "$f" || true
  else
    echo "=== new unit (not currently installed): $name ==="
  fi
done | tee ~/r14_artifacts/r18/o1_units_diff.txt
```

把 `o1_units_diff.txt` 贴给主脑看过，确认没有意外改动（尤其是路径是否真的指向这台机器的 `~/mev-bot`）之后再继续。

### 2.4 安装单元文件

```bash
mkdir -p ~/.config/systemd/user
cp ~/mev-bot/deploy/systemd/ats-capture.service \
   ~/mev-bot/deploy/systemd/ats-panel.service \
   ~/mev-bot/deploy/systemd/ats-panel-refresh.service \
   ~/mev-bot/deploy/systemd/ats-panel-refresh.timer \
   ~/mev-bot/deploy/systemd/rh-radar-hourly.service \
   ~/mev-bot/deploy/systemd/rh-radar-hourly.timer \
   ~/mev-bot/deploy/systemd/stock-arb-radar.service \
   ~/mev-bot/deploy/systemd/stock-arb-radar.timer \
   ~/mev-bot/deploy/systemd/ats-notify@.service \
   ~/mev-bot/deploy/systemd/bsc-capture.service \
   ~/mev-bot/deploy/systemd/bsc-watchdog.service \
   ~/mev-bot/deploy/systemd/bsc-watchdog.timer \
   ~/mev-bot/deploy/systemd/bsc-retention-sweep.service \
   ~/mev-bot/deploy/systemd/bsc-retention-sweep.timer \
   ~/.config/systemd/user/

# 明确不安装已弃用的单元：
rm -f ~/.config/systemd/user/ats-radar.service

systemctl --user daemon-reload
```

**回滚**：`cp` 回 `o1_units_diff.txt` 里 diff 出的旧内容（或从 `~/.config/systemd/user/*.service.bak`，如果改之前手工备份过），`systemctl --user daemon-reload`。**建议在运行上面的 `cp` 之前，先 `cp -r ~/.config/systemd/user ~/r14_artifacts/r18/systemd_user_backup_$(date +%Y%m%d)` 备份一份。**

### 2.5 准备 `runtime.env`

```bash
mkdir -p ~/.config/ats
cat > ~/.config/ats/runtime.env <<'EOF'
# R18-O1: 统一运行期配置，取代散落在各单元文件里的硬编码路径/环境变量。
# SOLC_BIN 只有 U26D 需要（rh-radar-hourly.service 用到）；Ohio 的 ARM64 shadow
# runner 走 --bytecode-dir，不需要 solc，不要在 Ohio 上设置这一项。
SOLC_BIN=/home/u00/.local/bin/solc

# ats-notify@.service 会在设置了这个变量时额外执行它（见
# deploy/systemd/README.md 的 ats-notify@.service 一节）。留空/不设置时，
# ats-notify 仍然会把告警写进 ~/r14_artifacts/alerts.log，只是不会调用外部命令。
# 示例（换成 U26D 实际可用的通知渠道）：
# ATS_NOTIFY_CMD=/home/u00/bin/notify_slack.sh
EOF
chmod 600 ~/.config/ats/runtime.env
```

**回滚**：`rm ~/.config/ats/runtime.env`（各单元的 `EnvironmentFile=-...` 前缀 `-` 保证文件不存在时不会阻止启动，只是拿不到 `SOLC_BIN`/`ATS_NOTIFY_CMD`）。

### 2.6 停用空转的 `ats-radar.service`

```bash
systemctl --user status ats-radar.service --no-pager || true
systemctl --user disable --now ats-radar.service || true
systemctl --user status ats-radar.service --no-pager || true
```

**回滚**：`systemctl --user enable --now ats-radar.service`（不建议——见 `systemd/ats-radar.service` 文件头部注释，它产出空报告，纯浪费资源）。

### 2.7 端口冲突（bsc-radar 8788 → 8789）

`config/bsc-radar.toml` 的 `listen` 字段已从 `127.0.0.1:8788` 改为 `127.0.0.1:8789`（避免与 `ats-panel.service` 的 `tools/serve_panel.py --port 8788` 冲突）。**先确认这个冲突在 U26D 上是不是真实存在的**（本仓库当前代码里没有任何脚本会去读 `bsc-radar.toml` 的 `listen` 字段并据此绑定端口——它目前只是配置文件里的一个字段；如果 U26D 上有一个独立进程/脚本在读这个文件并真的监听 8788，需要重启它才能生效）：

```bash
ss -ltnp 2>/dev/null | grep -E ':8788|:8789' || echo "no listener on 8788/8789 right now"
grep -rn "bsc-radar.toml\|8788" ~/mev-bot --include="*.py" --include="*.toml"
```

- 如果上面的 grep 只找到 `config/bsc-radar.toml` 本身和 `tools/bsc_forward_capture.py`/`tools/bsc_radar_scanner.py` 里"读取地址列表"用途的引用（不是端口绑定），说明这只是把配置改对，暂时没有实际冲突——记录下来即可，不需要重启任何进程。
- 如果 U26D 上确实有一个读这个 `listen` 字段来绑定端口的进程在跑，重启它，然后用 `ss -ltnp | grep 8789` 确认它换到了新端口，`ss -ltnp | grep 8788` 确认只有 `ats-panel.service` 还占着 8788。

**回滚**：`git checkout <old_commit> -- config/bsc-radar.toml` 或手工把 `listen` 改回 `8788`（如果确实有别的部署依赖旧端口，先在这里说明原因再改，不要沉默改回去）。

### 2.8 启用/重启单元

```bash
# 常驻服务
systemctl --user enable --now ats-capture.service
systemctl --user enable --now ats-panel.service
systemctl --user enable --now bsc-capture.service

# 定时器（对应的 .service 不要单独 enable --now，由 timer 触发）
systemctl --user enable --now ats-panel-refresh.timer
systemctl --user enable --now rh-radar-hourly.timer
systemctl --user enable --now stock-arb-radar.timer
systemctl --user enable --now bsc-watchdog.timer
systemctl --user enable --now bsc-retention-sweep.timer

systemctl --user --failed
```

**期望**：最后一条 `systemctl --user --failed` 输出为空（"0 loaded units listed."）。

**回滚**：`systemctl --user disable --now <unit>`，逐个撤销上面启用的服务/定时器。

### 2.9 kill-test：bsc-capture 优雅停机不产生截断段

```bash
# 让它先跑够一段时间，确保 segments/ 下已经产生至少一个 segment
sleep 30
systemctl --user kill --signal=SIGTERM bsc-capture.service
sleep 5
systemctl --user status bsc-capture.service --no-pager   # 期望：Restart=always 已自动重新拉起

# 校验刚才封的段没有被截断（EOFError 表示截断，不应出现）
cd ~/mev-bot
python3 - <<'PY'
import gzip, glob, sys
bad = []
for p in sorted(glob.glob("data/bsc_forward/segments/*.sealed")):
    try:
        with gzip.open(p, "rb") as f:
            while f.read(1 << 20):
                pass
    except Exception as e:
        bad.append((p, str(e)))
if bad:
    print("TRUNCATED SEGMENTS FOUND:")
    for p, e in bad:
        print(f"  {p}: {e}")
    sys.exit(1)
print(f"OK: all .sealed segments under data/bsc_forward/segments/ decompress cleanly")
PY
```

**期望**：`systemctl --user status bsc-capture.service` 显示 1 分钟内自动恢复为 `active (running)`；上面的 Python 校验脚本打印 `OK`，不打印 `TRUNCATED SEGMENTS FOUND`。如果确实出现截断段，把 `data/bsc_forward/manifest.json` 里 `truncated_segments` 那一段和对应文件路径贴给主脑——R18-O1 已经把"截断的段绝不会被叫做 `.sealed`"作为不变式测试过（见 `tools/test_bsc_forward_capture.py::test_r18_hard_kill_never_seals_truncated_stream`），如果这里真的看到一个 `.sealed` 文件本身是截断的，说明这条不变式在真实环境下被打破了，需要立即上报，不要自行掩盖。

**回滚**：无需回滚——这一步本身就是验证性质的（发一次 SIGTERM，等它自愈）；如果它没有在 1 分钟内自愈，`systemctl --user restart bsc-capture.service` 手工拉起，同时上报。

### 2.10 验证 OnFailure 告警链路

**不要**改动任何一个真实单元的 `ExecStart`（比如临时改成 `/bin/false`）来测试——改了忘记改回去，或者改的时候手滑，都会直接影响生产采集/面板服务。改用一个全新的、用完即删的一次性单元来验证整条链路，不碰任何现有单元：

```bash
cat > ~/.config/systemd/user/ats-onfailure-test.service <<'EOF'
[Unit]
Description=R18-O1 OnFailure chain smoke test (throwaway -- safe to delete any time)
OnFailure=ats-notify@%n.service

[Service]
Type=oneshot
ExecStart=/bin/false
EOF

systemctl --user daemon-reload
systemctl --user start ats-onfailure-test.service
# start 本身会因为 /bin/false 退出非 0 而报错返回，这是预期的，不代表告警链路坏了
sleep 2
tail -10 ~/r14_artifacts/alerts.log
```

**期望**：`alerts.log` 里出现一条 `unit=ats-onfailure-test.service` 的记录，内容包含 `systemctl --user status` 的输出尾部（`Active: failed`那一类信息）。这条记录同时证明了：(a) `OnFailure=` 触发链路本身工作正常，(b) `ats-notify@.service` 能正确解析 `%i` 并写日志。

清理（这个测试单元不需要保留）：

```bash
systemctl --user stop ats-onfailure-test.service 2>/dev/null || true
rm -f ~/.config/systemd/user/ats-onfailure-test.service
systemctl --user daemon-reload
```

**回滚**：就是上面的清理步骤——因为全程没有改动任何真实单元，没有别的东西需要回滚。

### 2.11 最终检查

```bash
systemctl --user --failed
df -h
du -sh ~/mev-bot/data/bsc_forward/* 2>/dev/null
```

`systemctl --user --failed` 必须为空，才算 O1 止血完成。

---

## 3. O2：Ohio 部署与会话化运行

### 3.0 合并顺序（先决条件，必读）

- **PR #58**（`r18/ops-units`，本文件所在分支）：运维文档/单元文件对齐，不依赖 #59/#60 的代码，**可以随时合并**。
- **PR #59**（`r18/shadow-core`）：C1（收敛判定修正）+ C2（报价异步化：`--async-quoting`/`--no-async-quoting`、`--quote-queue-maxsize`、`--quote-worker-threads`、`--max-quote-lag-blocks`、`--signals-jsonl`）+ C3（RU 节流与计量：`--ru-budget-per-hour`、`--ru-meter-flush-interval-seconds`、`--log-stall-seconds`）。
- **PR #60**（`r18/shadow-c45`，stacked on #59）：C4（净利口径：`--market-refs-refresh-interval-seconds`）+ C5（`run_summary.json`、`block_arrivals.jsonl`、`tools/shadow/sensitivity.py`、`tools/shadow/daily_report.py`）+ C6（runner 内联 `feed_offset_check.jsonl` 校验）+ Q1 审查修复（有效样本/敏感性表按 `ru_degrade_level_at_detection` 拆分 healthy/degraded，绝不混算作为 GO/NO-GO 依据）。**必须先合并 #59，再合并 #60**（#60 的分支就建在 #59 之上）。
- **只有 #59 与 #60 都合并到 Ohio 实际要跑的 commit 之后，才能启动 §3.3 的正式采样会话。** 若到 9/28 13:00 UTC 仍未合并，走 §3.7"如果来不及"。

### 3.1 #59+#60 合并后可用的完整 flag / 工具清单

| 参数 / 产物 | 默认值 | 来源 | 作用 |
|---|---|---|---|
| `--block-clock feed` | `feed` | main（R17-SHADOW-FEEDCLOCK，已有） | 块时钟用免费 RH sequencer feed，不用计费的 Chainstack newHeads |
| `--quote-block-ref-mode number` | `number` | main（R17-SHADOW-403-FIX，已有） | eth_call 用 `{"blockNumber": hex(n)}`，免费档 Chainstack 对 `blockHash` 会 403 |
| `--quote-mode rpc` | `rpc` | main（R16-LOCALQUOTE，已有） | 本轮不启用 `local`（V3 tick 解析未修，dispatch M2） |
| `--bytecode-dir <dir>` | 无（`None`） | main（R16-SHADOWBC，已有） | Ohio ARM64 无 solc，走预编译字节码，设置 `RH_BYTECODE_DIR` |
| `--ru-budget-per-hour` | `80000` | **PR #59**（C3） | 每小时 RU 令牌桶预算；超预算按顺序降级：① 关闭收尾 tx sender 查询 → ② 报价阈值提到 1.5× hurdle_bps；`logs` 订阅永不关闭。传 `<=0` 关闭预算强制（RU 仍会计量） |
| `--ru-meter-flush-interval-seconds` | `60.0` | **PR #59**（C3） | 每隔这么久向 `<out目录>/ru_meter.jsonl` 追加一行估算+累计值 |
| `--max-quote-lag-blocks` | `3` | **PR #59**（C2） | 出队时 `feed_head - signal.block` 超过此值直接丢弃不报价，计入 `signals_dropped_stale`，仍写入 `--signals-jsonl` |
| `--async-quoting` / `--no-async-quoting` | 开启（`--async-quoting`） | **PR #59**（C2/H2） | 报价走有界队列+线程池，不阻塞 WS 帧处理；**正式会话不要传 `--no-async-quoting`** |
| `--quote-queue-maxsize` | `256` | **PR #59**（C2） | 异步报价队列容量，满了丢弃并计入 `signals_dropped_queue_full` |
| `--quote-worker-threads` | `4` | **PR #59**（C2） | 报价线程池大小（只跑阻塞的 eth_call，状态变更仍在主线程） |
| `--signals-jsonl` | `<out目录>/dropped_signals.jsonl` | **PR #59**（C2） | 被丢弃信号的落盘位置，一般不用手动传 |
| `--log-stall-seconds` | `DEFAULT_LOG_STALL_SECONDS`（见 `pipeline.py`，必须大于 `ws_feed.py` 的 ping 间隔+超时之和） | **PR #59**（C1/H4 follow-up） | 冷池 log 时钟长时间不推进且队列为空、feed 健康时，超时清理回退到 `feed_head` |
| `--market-refs-refresh-interval-seconds` | `60.0` | **PR #60**（C4/M1） | `base_fee_wei`/`eth_price_usd` 每隔这么久刷新一次，不再整轮固定；传 `<=0` 关闭（恢复 C4 前行为） |
| `run_summary.json`（自动写） | `<out目录>/run_summary.json` | **PR #60**（C5） | 会话结束（含 `--max-runtime-seconds` 到期或中断）时落盘完整 stats，供 `daily_report.py` 用 |
| `block_arrivals.jsonl`（自动写） | `<out目录>/block_arrivals.jsonl` | **PR #60**（C5） | 每个块在各口径下的首次到达时间，供 `sensitivity.py` 零 RPC 重放 |
| `feed_offset_check.jsonl`（runner 内联，自动写） | `<out目录>/feed_offset_check.jsonl`，仅当 `--block-clock feed` | **PR #60**（C6） | runner 自己也做 seq_feed↔logs 逐笔 offset 比对，不止 §3.2 的独立冒烟工具 |
| `tools/shadow/sensitivity.py` | `--run-dir <目录>`（必填），`--submit-latency-ms` 可重复传（默认 12/30/60/100/250ms） | **PR #60**（C5，Q1 审查） | 零 RPC 重判 WIN/LOSE/TIE；healthy（`ru_degrade_level_at_detection==0`）与 degraded 分开统计，绝不混入同一 headline |
| `tools/shadow/daily_report.py` | `--run-dir <目录>`（必填） | **PR #60**（C5，Q1 审查） | 汇总有效样本、RU 用量、STILL_OPEN 理由、敏感性表；headline 只读 `valid_ratio_level0` |
| `tools/shadow/feed_offset_smoke.py` | `--minutes 10 --max-log-pushes 6000` | main（已有，PR #57） | 独立冒烟：只测 seq_feed↔logs 对齐率，不产出 shadow 单，见 §3.2 |

### 3.2 会话前 20 分钟冒烟（[Ohio]，13:00–13:20 UTC）

目的：在 13:25 正式会话前，用当天真实网络条件验证 §3.1 里新增参数确实达标，而不是等正式会话跑坏了才发现。分两段，各 10 分钟。

**第一段（13:00–13:10 UTC）：独立 offset 冒烟**

```bash
cd ~/mev-bot
SMOKE_DIR=~/shadow_runs/$(date -u +%Y%m%d)_presmoke_offset
python3 -m tools.shadow.feed_offset_smoke \
  --registry-file        <T0_确认_registry_file_path> \
  --liquidity-state-file <T0_确认_liquidity_state_file_path> \
  --secrets-file         <T0_确认_secrets_file_path> \
  --out                  "$SMOKE_DIR" \
  --minutes 10 --max-log-pushes 6000
echo "exit code: $?"   # 0 = 达标；2 = 未达标
```

**通过标准**（dispatch §C6）：`$SMOKE_DIR/feed_offset_smoke_summary.json` 里 `alignment_ok: true`（即 `alignment_rate_pct >= 99.0` 且 `offset_check.alert == false`）。

**第二段（13:10–13:20 UTC）：正式参数下的短会话冒烟**

```bash
SMOKE_DIR2=~/shadow_runs/$(date -u +%Y%m%d)_presmoke_session
mkdir -p "$SMOKE_DIR2"
python3 -u -m tools.shadow.runner \
  --registry-file        <T0_确认_registry_file_path> \
  --liquidity-state-file <T0_确认_liquidity_state_file_path> \
  --secrets-file         <T0_确认_secrets_file_path> \
  --out                  "$SMOKE_DIR2/shadow_orders.jsonl" \
  --max-runtime-seconds  600 \
  --cu-budget            <T0_确认_或主脑给定的cu预算> \
  --bytecode-dir          <T0_确认_bytecode_dir_path> \
  --block-clock           feed \
  --quote-block-ref-mode  number \
  --quote-mode            rpc \
  --ru-budget-per-hour    80000 \
  --max-quote-lag-blocks  3 \
  --run-id                "$(date -u +%Y%m%d)_presmoke" \
  2>&1 | tee "$SMOKE_DIR2/nohup.log"
```

**通过标准**（对照 dispatch §C3 验收和 §3.6 盘中巡检同一批门槛，按 10 分钟折算）：

- **403 占比 < 2%**：`nohup.log` 结尾一行 `quote_fail_reasons={...}` 里 `403`/`HTTP_403` 类原因占比；
- **RU/小时估算 ≤ 80,000**：取 `$SMOKE_DIR2/ru_meter.jsonl` 最后一行 `cumulative_ru_estimate`，按 10 分钟运行折算成小时（× 6）；
- **报价队列 p99 ≤ 100**：`nohup.log` 结尾一行 `quote_queue_depth_p99=...`；
- **feed offset 对齐率 ≥ 99%**：本段 runner 自身在 `--block-clock feed` 下也会写 `$SMOKE_DIR2/feed_offset_check.jsonl`，`nohup.log` 里 `feed_offset_check summary={...}` 的 `alignment_rate` 应与第一段结果互相印证。

任一项不达标：**不要**按 §3.3 启动正式会话；先按 C3 降级顺序排查（① 关收尾 tx 查询 → ② 阈值 1.5×）或通知主脑，除非改走 §3.7 的 fallback。

### 3.3 [Ohio] 正式会话（13:25–20:05 UTC）

```bash
cd ~/mev-bot
git fetch origin && git log -1 --oneline
# 确认这个 commit 已经同时包含 #59（r18/shadow-core）和 #60（r18/shadow-c45），
# 否则回到 §3.0 判断是否需要走 §3.7 的 fallback。

DATE=$(date -u +%Y%m%d)
SESSION_DIR=~/shadow_runs/${DATE}_S1   # S2/S3 按当天第几个会话手工改序号
mkdir -p "$SESSION_DIR"

# <T0_确认>：--registry-file / --liquidity-state-file / --secrets-file /
# --bytecode-dir / --cu-budget 用 T0 第 1.5 步记录的、Ohio 当前实际使用的
# 路径/预算，不要照抄 U26D 的路径。
# （注：在 local2 模式下，窗口引导与刷新不再受累计 --cu-budget 闸约束，只受每小时引导请求上限约束，运行摘要输出当前小时已用引导请求数与上限）
nohup python3 -u -m tools.shadow.runner \
  --registry-file        <T0_确认_registry_file_path> \
  --liquidity-state-file <T0_确认_liquidity_state_file_path> \
  --secrets-file         <T0_确认_secrets_file_path> \
  --out                  "$SESSION_DIR/shadow_orders.jsonl" \
  --max-runtime-seconds  24300 \
  --cu-budget            <T0_确认_或主脑给定的cu预算> \
  --bytecode-dir          <T0_确认_bytecode_dir_path> \
  --block-clock           feed \
  --quote-block-ref-mode  number \
  --quote-mode            rpc \
  --ru-budget-per-hour    80000 \
  --max-quote-lag-blocks  3 \
  --run-id                "${DATE}_S1" \
  > "$SESSION_DIR/nohup.log" 2>&1 &

echo $! > "$SESSION_DIR/runner.pid"
echo "started shadow runner pid=$(cat "$SESSION_DIR/runner.pid"), output dir=$SESSION_DIR"
```

`--max-runtime-seconds 24300` = 6 小时 45 分钟（13:25–20:05 UTC），比目标时段略宽松几分钟，实际由下面的 SIGTERM 主动停止来控制真实收盘时间；如果 dispatch 或主脑给出更精确的秒数，以那个为准。`--async-quoting`/`--quote-queue-maxsize`/`--quote-worker-threads`/`--signals-jsonl`/`--log-stall-seconds`/`--ru-meter-flush-interval-seconds`/`--market-refs-refresh-interval-seconds` 均保持默认值即可，不需要在命令行里显式传（§3.1 表格列出的默认值就是 dispatch 要求的值）。

### 3.4 [Ohio] 收盘：优雅停止（SIGTERM/SIGINT，落盘挂起的 watch）

**R20 修复（2026-09-28 事故后）**：2026-09-28 的 Ohio S1 会话曾经用 `kill -TERM`
停止，但当时 `runner.py` 完全没装信号处理——进程被直接杀死，`finally` 块从未跑过，
`run_summary.json` 没写出来，406 个挂起的 closing watch 全部丢失；同一会话还因为
tax cache 文件缺失，860 笔订单全部 `tax_status=UNKNOWN` 且事前毫无日志提示。这两个
问题现在都已修复：`runner.py` 现在会安装 SIGTERM/SIGINT/SIGHUP 处理器，收到任意一个
都会走**和 `--max-runtime-seconds` 到点完全相同的优雅停机路径**；tax cache 也会在
启动时打印分辨率/存在性/条目数，缺失或为空会打印醒目的 `TAX_CACHE_MISSING_OR_EMPTY`
ERROR 并把 `tax_cache_missing_or_empty` 写进 `run_summary.json`。

**停止前先跑 preflight（新增步骤）**：

```bash
SESSION_DIR=~/shadow_runs/$(date -u +%Y%m%d)_S1   # 换成实际的会话目录
python3 -m tools.shadow.preflight_tax_cache \
  --tax-cache-file  <T0_确认_或与本次会话相同的_ATS_TAX_PROBE_CACHE_FILE 解析路径> \
  --registry-file   <T0_确认_registry_file_path> \
  --shadow-orders-jsonl "$SESSION_DIR/shadow_orders.jsonl"
```

退出码 2 说明 tax cache 缺失/为空——这本身不阻塞停止流程（收盘该停还是要停），但
说明本次会话/下一次会话的 `tax_status` 覆盖率有问题，需要在日报里特别标注、并上报
主脑，不要当作正常结果处理。

**停止**：

```bash
kill -TERM "$(cat "$SESSION_DIR/runner.pid")"
# SIGINT（kill -INT，等价于 Ctrl-C）同样走优雅停机路径，二选一即可。

# 等待进程真正退出（finally 块会 drain 报价队列、flush closing watches、
# 写 run_summary.json，再落盘；默认 --shutdown-timeout-seconds=60 内应完成）
while kill -0 "$(cat "$SESSION_DIR/runner.pid")" 2>/dev/null; do
  sleep 2
done
echo "shadow runner stopped cleanly"
tail -30 "$SESSION_DIR/nohup.log"
ls -la "$SESSION_DIR"   # 期望看到 run_summary.json / block_arrivals.jsonl / ru_meter.jsonl / feed_offset_check.jsonl 都已生成
python3 -c "import json; d=json.load(open('$SESSION_DIR/run_summary.json')); print('shutdown_reason=', d.get('shutdown_reason'), 'tax_cache_missing_or_empty=', d.get('stats', {}).get('tax_cache_missing_or_empty'))"
```

`shutdown_reason` 应该是 `"signal:SIGTERM"`（或 `"signal:SIGINT"`）；如果是
`"max_runtime"` 说明 SIGTERM 没送到或没生效，需要排查。

**不要用 `kill -9`**——SIGTERM/SIGINT 才会走优雅停机路径（drain 报价队列 → 挂起的
closing watch 落盘 → 写 `run_summary.json` → 关闭输出文件），基于同类"硬杀导致数据
不完整"的教训（本仓库修过的 BSC 段截断问题就是这一类），一律用 SIGTERM/SIGINT，
**只有在等待超过 `--shutdown-timeout-seconds`（默认 60s，进程仍未退出）时才允许
`kill -9`**——这种情况下 `run_summary.json` 要么是 runner 自己的 watchdog 写出的
best-effort 版本（`shutdown_timeout_exceeded: true`），要么完全缺失，两种都要在交接
里如实标注，不要假装是正常收盘。**连续发送两次 SIGTERM/SIGINT 也会让 runner 立即
强制退出**（第二个信号视为"不想再等了"），效果和 `kill -9` 类似，同样只在第一次
SIGTERM 等待太久时才用。

### 3.5 [U26D] 拉回数据 + 敏感性分析 + 日报 + 提交报告摘要

```bash
# Ohio -> U26D，按 U26D 实际可用的传输方式（示例用 rsync）；
# <OHIO_HOST> 换成 T0 记录里的实际主机名/IP（此处用 ssh config 别名 ohio 示意）。
rsync -avz ohio:~/shadow_runs/$(date -u +%Y%m%d)_S1/ \
  ~/mev-bot/shadow_runs_pulled/$(date -u +%Y%m%d)_S1/

cd ~/mev-bot
RUN_DIR=shadow_runs_pulled/$(date -u +%Y%m%d)_S1

python3 -m tools.shadow.sensitivity --run-dir "$RUN_DIR"
python3 -m tools.shadow.daily_report --run-dir "$RUN_DIR"
# 上面两条各自默认写 $RUN_DIR/sensitivity.{json,md} 和 $RUN_DIR/daily_report.{json,md}；
# daily_report.py 会自动复用已存在的 sensitivity.json，不重复计算。
```

**只提交报告摘要（json/md），绝不提交原始 jsonl**，走独立分支 + PR（不要直接 push 到 `main`）：

```bash
cd ~/mev-bot
REPORT_DATE=$(date -u +%Y%m%d)
REPORT_DIR="reports/r18/${REPORT_DATE}"
mkdir -p "$REPORT_DIR"
cp "$RUN_DIR/sensitivity.json"   "$REPORT_DIR/${REPORT_DATE}_S1_sensitivity.json"
cp "$RUN_DIR/sensitivity.md"     "$REPORT_DIR/${REPORT_DATE}_S1_sensitivity.md"
cp "$RUN_DIR/daily_report.json"  "$REPORT_DIR/${REPORT_DATE}_S1_daily_report.json"
cp "$RUN_DIR/daily_report.md"    "$REPORT_DIR/${REPORT_DATE}_S1_daily_report.md"

git checkout -b "report/r18-${REPORT_DATE}-s1"
git add "$REPORT_DIR"
git status   # 逐行确认：只有上面 4 个 json/md 文件，没有 shadow_orders.jsonl / .live_reconcile.jsonl /
             # block_arrivals.jsonl / ru_meter.jsonl / feed_offset_check.jsonl 等任何原始数据
git commit -m "R18-O2: daily report for ${REPORT_DATE} S1"
git push -u origin "report/r18-${REPORT_DATE}-s1"
# 然后开 PR 合入 main（不要在本步骤直接合并）。
```

**回滚**：如果误提交了不该进仓库的原始数据，未 push 之前 `git reset --soft HEAD~1` 撤销；已经 push 到这条报告分支但 PR 未合并，直接改分支重新提交即可；已合并到 main 才发现，联系主脑决定是否需要 `git revert`（历史记录里仍会保留过 blob，敏感数据要单独处理）。

### 3.6 [Ohio] 盘中巡检（每 60 分钟）

```bash
SESSION_DIR=~/shadow_runs/$(date -u +%Y%m%d)_S1
tail -c 4000 "$SESSION_DIR"/ru_meter.jsonl
grep -o '"quote_fail_reasons":[^}]*}' "$SESSION_DIR/nohup.log" | tail -1
grep -o 'quote_queue_depth_p99=[0-9]*' "$SESSION_DIR/nohup.log" | tail -1
grep -o '"ru_degradations":[^}]*}' "$SESSION_DIR/nohup.log" | tail -1
```

触发条件（任一满足，立即降级/暂停并通知主脑，降级动作见 `docs/r18/DISPATCH_R18_CN.md` C3）：
- 403 占比 > 5%（`quote_fail_reasons` 里 403 类原因 / 总失败数）；
- RU 超预算 20%（`ru_meter.jsonl` 最后一行 `cumulative_ru_estimate` 折算成当前小时估算，超过 `80000 × 1.2`）；
- 队列 p99 > 100（`quote_queue_depth_p99`，来自 `--async-quoting` 的统计，会话结束时也会打印一次）。

**回滚 / 降级**：手工 `kill -TERM` 停止当前会话（同 §3.4），记录停止原因；C3 的自动降级（关闭收尾 tx 查询 → 阈值 1.5×）已经在 `--ru-budget-per-hour` 超预算时自动触发并写日志，巡检只是二次确认，不需要人工重复执行降级动作，除非自动降级仍未压住上述任一门槛。

### 3.7 如果来不及：#59/#60 在 9/28 13:00 UTC 前仍未合并

不要空等——按 dispatch §0 的原则（"宁可少一个样本，也不要一个不可复判的样本"）和 §1 时间线（"C1–C4 若未通过验收，S1 仍照跑，以采集原始记录为主"）执行：

1. **用当前 `main`（不含 #59/#60）的 shadow build 原样跑 S1**，不要在命令行里加任何 `main` 上不存在的参数（`--ru-budget-per-hour`、`--max-quote-lag-blocks`、`--log-stall-seconds`、`--async-quoting`、`--quote-queue-maxsize`、`--quote-worker-threads`、`--signals-jsonl`、`--market-refs-refresh-interval-seconds` 一律不传，传了会因未知参数直接报错退出）——只用 §3.1 表格里标注"main（已有）"的那几项（`--block-clock feed`、`--quote-block-ref-mode number`、`--quote-mode rpc`、`--bytecode-dir`），其余沿用 T0 第 1.5 步记录的 Ohio 实际命令行。
2. **明确标注本次 S1 的判定结果已知偏乐观、必须离线重判**：main 版本仍带有 dispatch §5 审计的 H1（延后判定可把 LOSE 判成 WIN）、H2/H4（时间戳与积压导致的 STILL_OPEN 误判）、H3（RU 浪费/403）等系统性偏差，**这次采到的 WIN/LOSE/TIE 和有效样本占比不能直接用于 §6 的 GO/NO-GO 判断**，必须在 #59/#60 合并后，用当次会话保留的原始 jsonl 重新走一遍（`sensitivity.py`/`daily_report.py` 在 main 上不存在，无法当场生成日报，只能事后补跑）。
3. **原始日志必须完整保留，不得覆盖或提前清理**：`shadow_orders.jsonl`（含所有 rotated 分片）、`<out>.live_reconcile.jsonl`、`dropped_signals.jsonl`（如果有）、`nohup.log`，以及 main 版本本身就会写的任何输出，一律原样 rsync 回 U26D 并额外备份一份（例如 `~/r14_artifacts/r18/s1_main_fallback_raw_$(date -u +%Y%m%d)/`），**不要**因为当天生成不了 `daily_report.md` 就删除或用后续会话覆盖这批原始文件。
4. 在提交给主脑的当日纪要里明确写明："本次 S1 使用 main（#59/#60 未合并）跑出，判定结果已知偏乐观，待 #59/#60 合并后离线重判"，避免被误当成正式门槛数据使用。
5. #59/#60 一旦合并，立即按 §3.5 用保留的原始目录补跑 `sensitivity.py` + `daily_report.py`，把重判后的报告摘要提交到 `reports/r18/<date>/`，并在提交信息里注明"离线重判，原始数据采集于 main（#59/#60 未合并前）"。

---

## 4. 回滚总表

| 改动 | 回滚方法 |
|---|---|
| 仓库代码（`git pull`） | `git checkout <old_commit>`（先 `git stash` 保护未提交改动） |
| 单元文件安装 | 用 `o1_units_diff.txt` 或 `systemd_user_backup_<date>/` 里的旧内容覆盖回去，`systemctl --user daemon-reload` |
| `~/.config/ats/runtime.env` | `rm` 该文件（`EnvironmentFile=-...` 的 `-` 前缀保证不阻断启动） |
| `ats-radar.service` 停用 | `systemctl --user enable --now ats-radar.service`（不建议，见文件头部弃用说明） |
| `bsc-radar.toml` 端口改动 | `git checkout <old_commit> -- config/bsc-radar.toml`，或手工改回 `8788`（需说明原因） |
| 新启用的单元/定时器 | 逐个 `systemctl --user disable --now <unit>` |
| Ohio shadow 会话 | `kill -TERM` 停止（§3.4），不留后台进程 |
| 误提交的 `reports/r18/` 内容 | 未 push：`git reset --soft HEAD~1`；已 push 到报告分支但未合并：直接改分支重提；已合并到 main：联系主脑，按需 `git revert` 并评估敏感数据处理 |

---

## 5. 已知限制 / 不确定项（如实说明，不要在执行时假装它们不存在）

- 本文件由无法登录 U26D/Ohio 的云端编码 agent 撰写：所有涉及"这台机器上到底在跑什么"的判断（真实工作目录、bsc-radar 端口是否真的有人在监听、Ohio 当前的确切命令行）都必须以 T0 盘点的**实际输出**为准，本文件里的示例路径/命令只是脚手架，不是确定值。
- `systemd-analyze --user verify`（带 `--user`）在编写本 PR 的容器环境里不可用（没有可用的 `systemd --user` D-Bus 会话，`Failed to connect to bus`）；改用不带 `--user` 的系统模式 `systemd-analyze verify` 对全部 15 个单元文件做了语法/结构校验，全部通过（rc=0，无警告）。这**不等价于**在真实 `systemd --user` 实例上跑过 `daemon-reload` 或实际启动/`OnFailure=`/定时器触发验证——U26D 上这些都要按 §2.2/§2.8-2.10 重新跑一遍，不能假设本 PR 已经验证过运行时行为。
- §3 的 flag 名称/默认值已对照 PR #59（`r18/shadow-core`）与 PR #60（`r18/shadow-c45`，stacked on #59）的实际 `tools/shadow/runner.py`/`sensitivity.py`/`daily_report.py`/`feed_offset_smoke.py` 代码逐条核对（而非转抄 dispatch 文字），但如果这两个 PR 在合并前又被改动（比如参数改名、默认值调整），**以合并到 Ohio 实际要跑的 commit 上的代码为准**，本文件需要跟着更新，不要机械照抄。
- §3.7 的 fallback 路径本身未在真实 Ohio 环境验证过（云端 agent 够不到 Ohio）；`main`（不含 #59/#60）版本能否顺利跑满 6 小时 45 分钟、原始文件是否齐全，需要执行方在现场确认。
