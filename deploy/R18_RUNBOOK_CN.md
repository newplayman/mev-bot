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

### 3.1 前提：哪些参数已经能用，哪些还在等 R18 PR

以 `main@5b25785`（本 PR 的基线）为准，`tools/shadow/runner.py` 现有的 CLI 参数：

| 参数 | 状态 |
|---|---|
| `--block-clock feed` | 已可用（main 已有，默认值就是 `feed`） |
| `--quote-block-ref-mode number` | 已可用（main 已有，默认值就是 `number`） |
| `--quote-mode rpc` | 已可用（main 已有，默认值就是 `rpc`） |
| `--bytecode-dir <dir>` | 已可用（R16-SHADOWBC，Ohio ARM64 无 solc 必须用它） |
| `--ru-budget-per-hour 80000` | **需 R18 PR 合入后可用**（C3，main 上尚不存在这个参数；合入前不要在命令行里加它，加了会因未知参数直接报错退出） |
| `--max-quote-lag-blocks 3` | **需 R18 PR 合入后可用**（C2，同上） |

**在 C2/C3 合入之前启动 Ohio shadow**：先按 T0 第 1.5 步确认 Ohio 当前实际在跑的完整命令行（`t0_shadow_proc_ohio.txt`），只在那份实际命令行基础上叠加已确认可用的参数（`--block-clock`/`--quote-block-ref-mode`/`--quote-mode`/`--bytecode-dir`，如果原来就没有就不用加，它们的默认值已经是 dispatch 要求的值），**不要**加 `--ru-budget-per-hour`/`--max-quote-lag-blocks`，直到主脑确认对应 PR 已合并到这台机器要跑的 commit。C2/C3 合入后，回到这一节把这两个参数按 §3.2 的示例加上。

`tools/shadow/sensitivity.py`（C5，敏感性分析）和 `tools/shadow/daily_report.py`（C5，日报生成器）**在 `main@5b25785` 上均不存在**——同样需 R18 PR 合入后可用。§3.3"每日收尾"里标注了对应占位。

### 3.2 [Ohio] 启动一个交易日会话（13:25–20:05 UTC）

```bash
cd ~/mev-bot
git fetch origin && git log -1 --oneline   # 确认 commit 与 T0/主脑要求的一致

DATE=$(date -u +%Y%m%d)
SESSION_DIR=~/shadow_runs/${DATE}_S1   # S2/S3 按当天第几个会话手工改序号
mkdir -p "$SESSION_DIR"

# <T0_确认>：--registry-file / --liquidity-state-file / --secrets-file 用
# T0 第 1.5 步记录的、Ohio 当前实际使用的路径，不要照抄 U26D 的路径。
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
  --run-id                "${DATE}_S1" \
  > "$SESSION_DIR/nohup.log" 2>&1 &

echo $! > "$SESSION_DIR/runner.pid"
echo "started shadow runner pid=$(cat "$SESSION_DIR/runner.pid"), output dir=$SESSION_DIR"
```

**C2/C3 合入之后**，在上面的参数列表里加上：

```bash
  --ru-budget-per-hour    80000 \
  --max-quote-lag-blocks  3 \
```

`--max-runtime-seconds 24300` = 6 小时 45 分钟（13:25–20:05 UTC），比目标时段略宽松几分钟，实际由下面的 SIGTERM 主动停止来控制真实收盘时间；如果 dispatch 或主脑给出更精确的秒数，以那个为准。

### 3.3 [Ohio] 收盘：优雅停止（SIGTERM，落盘挂起的 watch）

```bash
SESSION_DIR=~/shadow_runs/$(date -u +%Y%m%d)_S1   # 换成实际的会话目录
kill -TERM "$(cat "$SESSION_DIR/runner.pid")"

# 等待进程真正退出（run_forward 的 finally 块会 flush closing watches / 落盘）
while kill -0 "$(cat "$SESSION_DIR/runner.pid")" 2>/dev/null; do
  sleep 2
done
echo "shadow runner stopped cleanly"
tail -20 "$SESSION_DIR/nohup.log"
```

**不要用 `kill -9`**——SIGTERM 才会走优雅停机路径（挂起的 closing watch 落盘、必要的输出文件收尾）；`kill -9` 对 shadow runner 的影响不在本 PR 审计范围内（`tools/shadow/*` 由其他工程师并行改动），但基于同类"硬杀导致数据不完整"的教训（本 PR 修的 BSC 段截断问题就是这一类），一律用 SIGTERM。

### 3.4 [U26D] 拉回数据 + 日报

```bash
# Ohio -> U26D，按 U26D 实际可用的传输方式（scp/rsync，示例用 rsync）；
# <OHIO_HOST> 换成 T0 记录里的实际主机名/IP。
rsync -avz ohio:~/shadow_runs/$(date -u +%Y%m%d)_S1/ \
  ~/mev-bot/shadow_runs_pulled/$(date -u +%Y%m%d)_S1/

cd ~/mev-bot
# tools/shadow/daily_report.py 是 C5 交付物，main@5b25785 上尚不存在：
if [ -f tools/shadow/daily_report.py ]; then
  python3 -m tools.shadow.daily_report \
    --session-dir shadow_runs_pulled/$(date -u +%Y%m%d)_S1 \
    --out reports/r18/$(date -u +%Y%m%d)_S1_daily_report
else
  echo "tools/shadow/daily_report.py 不存在 -- 需 R18 PR (C5) 合入后可用；" \
       "本次先只做数据拉回，日报手工/延后生成" \
       | tee -a ~/r14_artifacts/r18/o2_pending_c5.txt
fi
```

日报摘要（不含原始数据）按 dispatch 要求提交到仓库 `reports/r18/`：

```bash
git add reports/r18/
git status   # 确认没有把原始 shadow_orders.jsonl 之类的大文件/敏感数据带进来
git commit -m "R18-O2: daily report for $(date -u +%Y%m%d) S1"
git push
```

**回滚**：如果误提交了不该进仓库的原始数据，`git reset --soft HEAD~1` 撤销这次 commit（**没有 push 之前**）；已经 push 的话，联系主脑决定是否需要 `git revert`（历史记录里仍会保留过 blob，敏感数据要单独处理，不是简单 revert 能解决的——所以第一步的 `git status` 检查很重要）。

### 3.5 [Ohio] 盘中巡检（每 60 分钟）

```bash
SESSION_DIR=~/shadow_runs/$(date -u +%Y%m%d)_S1
tail -c 4000 "$SESSION_DIR"/ru_meter.jsonl 2>/dev/null || \
  echo "ru_meter.jsonl 不存在 -- 需 R18 PR (C3) 合入后可用，本轮先靠 nohup.log 里的 http 请求计数估算"
grep -o '"quote_fail_reasons":[^}]*}' "$SESSION_DIR/nohup.log" | tail -1
```

触发条件（任一满足，立即降级/暂停并通知主脑，具体动作见 `docs/r18/DISPATCH_R18_CN.md` C3 的降级顺序）：
- 403 占比 > 5%
- RU 超预算 20%（`--ru-budget-per-hour` 合入前，用 nohup.log 里的请求计数手工估算作为替代信号）
- 队列 p99 > 100（`quote_queue_depth_p50/p99` 是 C2 交付物，合入前这一项暂不可判断，改为观察 `nohup.log` 有没有明显的报价延迟/阻塞迹象）

**回滚 / 降级**：手工 `kill -TERM` 停止当前会话（同 §3.3），记录停止原因，等对应 PR 修复/参数调整后再重新按 §3.2 启动。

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
| Ohio shadow 会话 | `kill -TERM` 停止（§3.3），不留后台进程 |
| 误提交的 `reports/r18/` 内容 | 未 push：`git reset --soft HEAD~1`；已 push：联系主脑，按需 `git revert` 并评估敏感数据处理 |

---

## 5. 已知限制 / 不确定项（如实说明，不要在执行时假装它们不存在）

- 本文件由无法登录 U26D/Ohio 的云端编码 agent 撰写：所有涉及"这台机器上到底在跑什么"的判断（真实工作目录、bsc-radar 端口是否真的有人在监听、Ohio 当前的确切命令行）都必须以 T0 盘点的**实际输出**为准，本文件里的示例路径/命令只是脚手架，不是确定值。
- `systemd-analyze --user verify`（带 `--user`）在编写本 PR 的容器环境里不可用（没有可用的 `systemd --user` D-Bus 会话，`Failed to connect to bus`）；改用不带 `--user` 的系统模式 `systemd-analyze verify` 对全部 15 个单元文件做了语法/结构校验，全部通过（rc=0，无警告）。这**不等价于**在真实 `systemd --user` 实例上跑过 `daemon-reload` 或实际启动/`OnFailure=`/定时器触发验证——U26D 上这些都要按 §2.2/§2.8-2.10 重新跑一遍，不能假设本 PR 已经验证过运行时行为。
- C2/C3/C5 的具体参数名/字段名以 `docs/r18/DISPATCH_R18_CN.md` 为准；如果对应 PR 合入时实际参数名与本文件不一致（比如改了个字符），以 PR 实际代码为准，本文件需要跟着更新。
