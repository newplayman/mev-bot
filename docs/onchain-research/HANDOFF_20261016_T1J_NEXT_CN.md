# T1J 交接附录：下一任（T1K）逐步操作手册与预案

> 配合 `HANDOFF_20261016_T1J_CN.md` 使用。本附录是"照着做"的清单，为可能接手的非 Claude 主脑写得更细。
> ART = `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3`

---

## A. 开工前 10 分钟：对账（与交接不符先报用户，不要动手）

```bash
date -u
# 1. ART tip（应在本交接提交之后）
git -C "<ART>" log --oneline -3
# 2. tmux 五会话
tmux ls          # 期望 c2-gen c2-liq c2-nevm t2-c112 t2-liq
# 3. 转发器
pgrep -f "bin/t2-relay"            # 期望 89640（或新 PID，但必须有一个）
# 4. 告警行号（重挂监控的起点，必须实测，不要用文档里的数字）
wc -l "/Volumes/My Passport/Local-Migrations/codex-t2/logs/alerts.jsonl"
```
实盘机只读对账（一条命令）：
```bash
ssh -i ~/.ssh/aws-rh.pem -o IdentitiesOnly=yes ubuntu@18.188.1.151 'bash -s' <<'EOF'
date -u
ps -o pid,etime,rss -p 2463797,3696337 | cat          # 影子 + Base S0，应都在
wc -l /home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl    # 期望 11
sha256sum /home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl # 期望 b1a09072...
curl -s -m3 -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","id":1,"method":"eth_getTransactionCount","params":["0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A","latest"]}' http://172.31.20.134:8547; echo
curl -s -m3 -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","id":1,"method":"eth_getBalance","params":["0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A","latest"]}' http://172.31.20.134:8547; echo
df -h / | tail -1
EOF
```
期望：nonce `0x140`(320)、余额 `0x662bf7e34871b`(1797424455911195)、账本 11 行 `b1a09072…`。
**不符就停下报用户**，尤其是 nonce 变成 321+ 而账本没动（说明有未记录的发送）。

---

## B. 重挂监控（每个一条独立后台命令，挂前 pgrep 去重）

`<N>` = 上一步实测的告警行号。
```bash
pgrep -f "bin/t2-patrol"     || (cd "<ART>" && zsh ops/c2/bin/patrol-wrap.sh <N>)
pgrep -f "t1-watch.sh"       || (cd "<ART>" && zsh ops/c2/bin/t1-watch.sh <N> 3600 0)
pgrep -f "fresh_watch_noc112"|| (cd "<ART>" && SKIP_FEED=1 GRACE=60 bash ops/c2/bin/fresh_watch_noc112.sh)
pgrep -f "quota-watch.sh"    || (cd "<ART>" && zsh ops/c2/bin/quota-watch.sh 99)
```
另挂一个 :17/:47 的 health_tick（只报新增 WARN）：`cd "<ART>" && bash ops/c2/bin/health_tick.sh`。
**已知长期 WARN（不是故障，不用处理）**：`recording feed_procs=0`、`c112-observer` 落后、`c112-shadow-U26D` 心跳旧 —— 均因 Base 线按决定停机。

---

## C. 首单推进：按顺序，每步的"过/不过"判据

### C1. 实时候选通道（v3.1e 最小项）
- 收件后你要核：源码清单逐项 SHA、离线测试 stdout、**确认只改了 would-send 记录字段**（搜索/报价/税闸/上限未动）。
- 非作者独审 ACCEPT 后 → 实盘机预检（照 v3.1d 口径：包 SHA、conf 四输入 SHA、`G2_FULLEXEC=0`、无同类进程、端口连接数、可用内存）→ **你批准重启影子**。
- 重启后 10 分钟盯 RSS 斜率（aarch64 上 mimalloc 的经验值：预热后 0.28–0.67 MiB/min 正常；>1 MiB/min 要设 800 MiB 提前停线）。
- **过**：新 would-send 记录里有完整 calldata hex，且其 sha256 == 同条记录的 calldata_sha256。

### C2. sender 最终版 A 审（你亲自做，一次做完）
核对清单（逐条在实盘/本地只读核，不信自报）：
1. 冻结 pin 未变（§3.1② 的六个 SHA）。
2. 锁内顺序：读账本 → pending/unknown/stopped 检查 → STOP → 快照（含 nonce 三相等）→ minProfit 地板 → 预算帽 → 去重 nonce → 次数帽 → reserve → STOP → 签前时效 300ms → **构造 signer（必须在所有闸之后）** → 签 → signed 事件 → STOP → 再验时效 → submit_started → 单次提交且 hash == keccak(raw) → 回执 ≥15 确认 + 身份逐字段 + fee ≤ 预留 → nonce+1 且余额差 == 实费 → settled。
3. nonce 基准 = **扩展账本** next_nonce（原生 320 + 已闭环尝试），且原生账本 SHA 自扩展 genesis 未变。
4. 熔断：连续回滚 10 / 当日回滚实费 ≥3.9e14 / status1 净亏一次停 / UNKNOWN 一次停。
5. 首轮仅纯 V3；含 V2 由 decoder fail-closed 拒绝且不计发送次数。
6. 自己跑一次：用合成 key 按真实交易字段实签，解码核 chainId/nonce/to/value/gas/maxFee/calldata SHA。
- **过**：以上全对 + 非作者独审 ACCEPT 有 ART 提交。

### C3. POSTHOC 最近 20 条
- **过**：≥14/20 精确 BOUND 且真实合约 eth_call 成功，原件有 SHA。
- **不过的三种情况与应对**（见主文件 §3.1③），核心是**不要降门槛**。

### C4. 实盘 readonly 到签前
- 布包时核 cross-sender 引用的来源文件都在（上次就栽在 `create-closeout-archive.json` 漏布）。
- 运行前一刻核 readonly 账本副本 SHA == 生产账本 SHA。
- **过**：rc=0、status READY_FOR_REVIEW、data_checks 全 True、key_read/sign/send/signer_factory_called 全 false、key 仅 stat。

### C5. 你出"首轮批量逐 SHA 终审 ACCEPT"记录并提交 ART
内容见主文件 §3.2（7 项）。**这是 t2 放行的唯一绑定源，出一份、不改写、时间戳晚于用户贴原文时刻。**

### C6. 通知 t2
用 `t2-send --tmux liq` 告诉它：终审记录的 ART commit + 文件路径 + 文件 SHA，并说明"是否执行由你按用户原文自核"。
**不要写"去发吧"这类指令**。

### C7. 发出后只读复核
见主文件 §3.3。

---

## D. 出事时怎么办（预案）

| 症状 | 判断 | 动作 |
|---|---|---|
| 签前被某个闸拦住，产生新的 reserve+unknown | 账本多两行、未决 UNKNOWN | **不要自行收口**。现有 not_submitted 终态只认写死的两个 rid。需要用户新贴一段最窄授权。参考本会话两次的做法（ART `2b6d431cd` / `82cb9cffd`）|
| 链上 nonce 变了但账本没动 | 有未记录的发送 | 立即停、保全现场、报用户。不要重发 |
| 回滚连续 ≥10 或当日回滚实费 ≥3.9e14 | 熔断触发 | 本轮结束。只读汇总后报用户，不自动开新批 |
| 影子 RSS 持续 >1 MiB/min 且逼近 800 MiB | 可能泄漏 | 停影子（不重启），保全日志，报用户 |
| executor 连续两次只交计划 | 常见 | 按阶梯升级，不要无限等 |
| codex 额度耗尽 | 所有 c2/t2 停 | 报用户（他会在剩 1% 时重置），期间一级只做只读核与写文档 |
| 家庭节点 syncing / 落后 | POSTHOC 采集会断 | 护栏：落后 Ohio ≤100 块且查询块 ≤ 家庭 head−10；超出暂停，不要改用 Ohio 节点 |

---

## E. 首单之后（不要在首单前做）

1. 放宽搜索时限：先做离线三档扫档（3.2/6.4/12.8 ms），需要在家庭归档节点做有界状态录制。截断率目前 72%，预计有可观提升空间。
2. V2 路线支持（当前 68/203 条正净候选因 decoder 拒绝而不可发）。
3. 节点去留裁决（用户推到 10/19），判据 = 影子 would-send/天 + 20 笔真实尝试的落位分布。
4. POSTHOC 扩到全部 132 条。
5. 6 小时统计工具完善、历史测试夹具补齐。
