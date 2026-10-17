# T1L 评估：codex 这一轮产出核查 + 低额度推进计划

> 时间 2026-10-17T04:52Z。一级 = T1L（Opus 5）。上一任 T1K = codex，已因额度耗尽停止。
> ART = `.../worktrees/onchain-arbitrage-research-b5afe3`

---

## 1. codex（T1K）这几小时实际做了什么

- ART 新增 **92 个提交**（`9aa723b02..HEAD`），任务号从 T521 推到 T688。
- 内容绝大部分是流程文书与旁路诊断：固定 stage/import 技术记录、游标性能包、RE2 hex 兼容、custom tracer 诊断、receiver/importer 逐 SHA 复审请求。**这些都不在首单资金路径上。**
- **唯一真实有价值的进展**：v3.1e 影子切换成功（`ops/t2/liq/REPORT-T610-SHADOW-CUTOVER.md`，批准件 `ops/c2/liq/reviews/T1K-SHADOW-CUTOVER-20261016T210351Z.json`）。
- **没有动钱**：生产账本仍 11 行、SHA `b1a090720174fb1b…` 未变；链上 nonce 仍 `0x140`(320)；余额仍 `1797424455911195` wei。0 签名、0 发送、0 实费。

---

## 2. 四项首单前置的真实状态（本轮实测，不采信自报）

| 前置 | 状态 | 证据 |
|---|---|---|
| ① 实时候选通道（v3.1e 完整 calldata） | **达标** | 旧 run `g31e-…/runs/20261016T210926Z`：`nodestate-events.jsonl` 中 31 条带 `calldata_hex`，与 `nodestate-would-send-journal.jsonl` 31 行 1:1；抽 5 条按 hex 解码重算 sha256 与记录内 `calldata_sha256` **全 MATCH**（长度 1540/1220/900/1572/1252 字节） |
| ② 最小 sender 最终版（非作者独审 + 一级完整 A 审 + 实盘 readonly 到签前） | **未完成** | 源已冻结、独审已派（T590 线），一级 A 审未出，实盘 readonly 未跑 |
| ③ POSTHOC 最近 20 条 ≥14/20 | **已达成（原判定失败是误读）** | `LIMITATIONS-T595.md`："14/20原final在原N eth_call返回0x是已完成的历史可执行性数据项，不再说C3完全未做"；T1K 已给 DATA_ONLY ACCEPT。卡住的不是计数，是它不能当税资格依据 |
| ④ 一级"首轮批量逐 SHA 终审 ACCEPT"记录 | **未出** | ART 无该记录；这是用户授权原文第 5 条的唯一绑定源 |

**更正后的结论（见 `ops/c2/liq/reviews/T1L-SENDER-T595-A-REVIEW-20261017T0530Z/REVIEW.md`）：①③ 已过；真正的阻断是 ② 的生产税闸不可满足，一级 A 审裁决 REJECT，因此 ④ 不出具。首单需要用户本人裁决闸门替换方案。**

---

## 3. 新的经济性数据（比旧的 6 小时 132 条更硬）

v3.1e 影子 2026-10-16T21:09Z → 2026-10-17T00:45Z（3 小时 36 分）：

- would-send **31 条，全部净正**（0 条净负）
- 净利合计 **7.659e15 wei ≈ 0.00766 ETH**；中位 **5.38e13 wei**；最大 **4.81e15 wei**；最小 4.04e12 wei
- 费用合计 **4.69e14 wei ≈ 0.00047 ETH**；费用中位 1.50e13 wei
- 外推：全部打中 ≈ 0.051 ETH/日；按 14–33% 同速胜率先验 ≈ **0.007–0.017 ETH/日**

**重要推论**：授权原文的当日 gas 帽是 5e14 wei，而 3.6 小时的机会费用合计已达 4.69e14 wei。也就是说首轮 20 笔的预算大概 **2–4 小时就会跑满**，这一轮是"短窗口、小样本"，不要期待它跑一整天。

---

## 4. 本轮（T1L）已执行的动作

### 4.1 影子为什么停了
实盘机 **tmux server 整个消失**（`no server running on /tmp/tmux-1000/default`）。影子按设计前台跑在 tmux 里，tmux server 一死进程随之死。所以日志在 00:45:18.121Z 突然截断、`.err` 为空、无 STOP 标记、无 PERMANENT_STOP.flag。**不是崩溃、不是熔断、不是资金事件。**

### 4.2 已重启 v3.1e 影子（24h 在线数据收集）
- 启动前只读核：旧 `run.pid` 3520299 已死；`:9642`/`:8548` ESTABLISHED 均 0；无 `PERMANENT_STOP.flag`；`sha256sum -c SHA256SUMS` rc=0；仅 1 个旧 run 目录。
- 启动命令（与 T1K 批准的 argv 完全同形，仅 tmux session 名换新）：
  `tmux new-session -d -s c2liq-g31e-24h-20261017T0450Z env G2_SHADOW_BASE=<BASE> bash <BASE>/bin/start-live-shadow.sh`
- 结果：新 run `runs/20261017T045044Z`，**PID 3898929**，`--mode shadow --fullexec 0`，合成 key，RSS 起 92 MiB，`:9642`/`:8548` 各 1 连接，加载 V3 池 251 / WETH 池 152，跳过 15（ALGEBRA 布局未支持），0 错误。
- 监护：tmux `c2liq-g31e-watch-20261017T0450Z` 跑批准过的 `materials/monitor_first10_r2.py`（20 秒采样，持续到 run 退出），输出 `runs/20261017T045044Z/monitor-first10-r2.jsonl`。
- Base S0（PID 3696337，已连跑 3 天）未触碰。

### 4.3 一级批准记录（影子重启）
本节即批准记录。性质：纯记录型影子，`--mode shadow`、`--fullexec 0`、合成 key、`submit_attempts=0`/`broadcast_count=0`、不读生产 key、不碰生产账本与 STOP。等同于 T1K 批准的同一包同一 argv 的续跑，不构成新的资金动作，无需用户新授权。

---

## 5. 新出现的阻塞点（必须用户裁决）

用户授权原文（`ops/c2/liq/t560-batch-auth-r7-paste-final-20261016T181008Z/USER-AUTH-FINAL.txt`，SHA `7d241507a03179e2…`，已在 t2-liq 贴出）第 5 条规定：**由 t2 自核一级终审记录后启动 sender**。

而 t2 = codex，**现已额度耗尽不可用**。所以即使 ②③④ 全部做完，也没有执行器去发那一笔。

可选路径：
- **(A) 用户本人在 t2-liq 窗口执行那一条 sender 命令**（推荐）。一级出终审记录后，把逐字命令交给用户；每个参数都来自冻结包，一级不代写授权文字、不代执行。符合"真实发送只认用户本人在 t2 窗口动手"。
- **(B) 等 codex 额度恢复**后由 t2 自核执行。原流程不变，但时间不可控。
- **(C) 换执行器**（gemini / Claude 子代理）— **不建议也不采用**：签名/发送代码派 Claude 子代理会被安全审核拦；派 gemini 违反"资金/钱包逻辑留主脑"的硬线。

---

## 6. 低额度下的推进顺序

**派 gemini（无限额度，只读/离线，不碰钱）**：
1. ③ POSTHOC 重做：从新影子 run 的 would-send 记录取固定 20 条样本，在家庭归档节点（192.168.3.111:8547）做 `eth_call` 复算，产出逐条 BOUND + 成功/失败原件与 SHA。护栏：落后 Ohio ≤100 块、查询块 ≤ 家庭 head−10。
2. 影子数据汇总：每小时统计 would-send 条数、净利分布、截断率、RSS 斜率，写成一个文件供一级一次性读取。
3. 证据清单核 SHA、文档整理。

**一级亲做（省下的 Opus 额度全投这里）**：
4. ② sender 最终版完整 A 审（整条钱路径，附录 §C2 的 6 项清单）。
5. ④ 终审记录并提交 ART。

**不做**（首单之前一律后置）：搜索时限放宽、V2 路线、节点去留、POSTHOC 扩到 132 条、codex 那一堆 stage/import/游标性能线（T660–T688 全线挂起）。

---

## 7. 预案

| 症状 | 动作 |
|---|---|
| 影子又停 | 先 `tmux ls`。tmux server 又没了 = 同样原因，用 §4.2 同一条命令重启即可，不需要新授权 |
| 磁盘 | `/` 已用 82%、剩 8.6G；影子约 1.6 GB/天。超 90% 停影子保日志 |
| RSS | binary 自带 `--max-rss-mb 1200` 硬帽；另见监护文件斜率 |
| 链上 nonce 变成 321+ 而账本没动 | 立即停、保全现场、报用户，不重发 |
| 家庭节点 syncing/落后 | POSTHOC 暂停，不要改用 Ohio 节点 |

---

## 8. 对账基线（下一任开工先核）

- 生产账本 11 行、SHA `b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a`
- 链上 nonce `0x140`(320)，余额 `0x662bf7e34871b`(1797424455911195 wei)
- 实盘机进程：影子 PID 3898929（run `20261017T045044Z`）、Base S0 PID 3696337
- 实盘机 tmux：`c2liq-g31e-24h-20261017T0450Z`、`c2liq-g31e-watch-20261017T0450Z`
- Mac：relay PID 89640；tmux c2-gen/c2-liq/c2-nevm/t2-c112/t2-liq 仍在但 codex 已停工
