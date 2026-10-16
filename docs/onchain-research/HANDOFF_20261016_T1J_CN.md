# 一级交接 T1J（2026-10-16 18:xxZ）——接 T1I，交 T1K

> 交出方：一级会话 T1J（Claude Opus 5.5，工作树 `onchain-arbitrage-handoff-b099a4`，10-16 09:52Z 接 T1I）。
> ART 工作树（所有记录都提交在这里）：
> `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3`
> 时间一律 UTC，一律用 `date -u` 取，**禁止估时**。
> **阅读顺序**：§0 角色与硬规矩 → §1 用户决定原话 → §2 现状快照 → §3 首单关键路径与预案 → §4 已收口/冻结 → §5 教训 → §6 干净关闭记录。
> **本会话最大成果**：RH 早退冒烟**已上链**（tx `0x9c9d30546c070583f5819cf2c942d00a60305076f00f0fa496a2fce0c65798bf`），合约+发送+回执+账本结算全链路首次在主网走通。**第一笔真实套利尚未发生**，这是下一任的唯一目标。

---

## 0. 你是谁，能做什么，不能做什么

### 0.1 三级结构
- **一级（你，T1K）**：唯一裁决者。只做：读原件核事实、出裁定、做审查（level1 / 专项审 / A 审 / 终审）、批准起跑与重启、写交接。**不亲自写代码**。
- **二级 c2（codex 会话，tmux `c2-liq` / `c2-gen` / `c2-nevm`）**：组织执行器、收件初核、起草 spec 与授权草稿、向你交件。
- **三级执行器**（agy2 / codex luna，由 c2 派）：实际写代码、跑测试。
- **t2（tmux `t2-liq` / `t2-c112`）**：**唯一能碰生产的角色**。真实发送、部署、开 LIVE 只认用户本人在 t2 窗口贴的原话。

### 0.2 发消息的方式（必须照抄）
```bash
# 给 c2（≤600 字符单行）
cd "<ART>" && bash ops/c2/bin/c2 send liq "<消息>"
# 给 t2（时效信息必须 --tmux，≤500 字符；默认队列在对方空闲时不投递）
"/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-send" --tmux liq "<消息>"
```
长内容写 `ops/c2/liq/INBOX.md` 末节，节头时间用 `$(date -u +%FT%H:%MZ)` 插值。

### 0.3 硬规矩（违反会出事，已有血的教训）
1. **一级绝不代写资金授权原文**。流程固定：c2 起草 → 一级逐 SHA 审 → **用户本人在 t2-liq 贴** → t2 自核后执行。
2. **一级不向 t2 下达"执行真单"的指令**。一级只说"闸门已齐/未齐"，执行与否由 t2 按用户原文自核。
3. **声称完成前先跑验证并贴输出**。executor 自报"PASS"不算数，必须看原件 SHA、实际 diff、测试 stdout。
4. **只读优先**。碰生产账本、钱包锁、key、发送路径之前，先只读核实盘实际状态。
5. **放宽任何资金闸（哪怕只是"对齐冻结语义"）都要用户本人决定**。本会话有一次被安全分类器拦下，正确做法是停下问用户（见 §1 第 3 条）。
6. **每个监控一个后台任务，不串联；重挂前先 `pgrep` 去重**。
7. **执行器只交计划不交产物 = 不验收**，按阶梯重试（agy2 flash high ×2 → codex luna xhigh ×2 → sonnet 子代理；**签名/发送类代码不派 Claude 子代理**，会被安全分类器拦）。

---

## 1. 用户本会话决定（原话，UTC）

1. **~16:12Z（最重要，决定了当前全部优先级）**：
   "我需要尽快完成实盘，搜索量大小都可以，跑成功一轮很重要。我需要你朝着这个目标快速推进，其他优化或非必须的项目都放在后续。"
   → 截断率 <50%、离线三档扫档、节点去留证据、统计工具完善、历史夹具补齐 **全部后置**；c2-gen 已停工待命。

2. **~17:00Z（资金闸语义，一级无权自裁，用户拍板）**：
   "同意：最小 sender R4 按冻结 evaluate() 的规则记账——每笔签前要求链上 nonce latest=pending=账本 next_nonce，账本完整 hash 链即记账源，不需要每日 daily_proof；删除 require_current_native_daily_proof，授权原文第4条同步改为 nonce 一致记账、不追加 daily_proof。其余资金闸不变。"

3. **~18:00Z（自闸版授权，用户贴完要去睡）**：
   "让 c2 把第 6 版改成自闸版（文字不变，FINAL-BINDINGS 改为以一级提交 ART 的逐 SHA 终审 ACCEPT 为准，t2 启动前自核），你审完交我，我贴完去睡。"
   → **这是下一任最关键的一条**：用户只贴这一次，之后不再贴。t2 启动前自己去读一级提交到 ART 的终审记录并核 SHA。

4. 额度：用户说 codex 周额度不用担心，**他会在剩 1% 时自己重置**。不要再为省额度让线路空转。

5. 常设授权不变：一级自主推进到"签名前就绪"；真实发送 / 部署 / 开 LIVE 只认用户本人在 t2 窗口贴原话。

---

## 2. 现状快照（2026-10-16 18:02Z 一级实核）

### 2.1 生产链上与账本（实盘机 `ssh -i ~/.ssh/aws-rh.pem -o IdentitiesOnly=yes ubuntu@18.188.1.151`）
| 项 | 值 |
|---|---|
| 生产账本 `/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl` | **11 行**，SHA `b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a` |
| 链上 nonce（latest=pending） | **320**（`0x140`） |
| 链上余额 | **1797424455911195 wei**（`0x662bf7e34871b`） |
| 已部署合约 | `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE` |
| 发送 EOA | `0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A` |
| 自家节点 RPC | `http://172.31.20.134:8547`（chainId 4663 / `0x1237`） |
| 磁盘 | 81% 已用，剩 9.1G（影子日志在涨，可留意但不紧急） |

账本 11 行结构：seq0 bootstrap(10-15, proof `60ad5b4d…`) / 1 reserve / 2 settle(CREATE) / 3 reserve / 4 unknown / 5 not_submitted(第一次签名失败) / 6 reserve / 7 unknown / 8 not_submitted(第二次签前被拦) / 9 reserve / 10 settle(**冒烟成功**)。

### 2.2 运行中的进程（**下一任不要误杀**）
| 进程 | PID | 说明 |
|---|---|---|
| v3.1d 影子（实盘机） | **2463797** | 已跑 8 h，RSS 161 MiB，正常。**不要重启**，除非为 v3.1e 升级且经你批准 |
| Base S0 管线（实盘机） | **3696337** | 只读观察，不动 |
| t2-relay（Mac） | **89640** | 转发器，保持运行 |
| 5 个 tmux | c2-liq / c2-gen / c2-nevm / t2-liq / t2-c112 | 保持 |

**本会话起的 Mac 监控/定时已全部停止**，见 §6。下一任自己重挂。

### 2.3 冒烟成功记录（已收口，不要再动）
- tx `0x9c9d30546c070583f5819cf2c942d00a60305076f00f0fa496a2fce0c65798bf`，块 90160518。
- status 0（设计内的 BAD_LEG_COUNT 早退），gasUsed 32779，实费 **665544816000 wei**，= 账本 settle = 余额差，逐 wei 相等。
- 一级终审记录：ART `8b6d205b6`，`ops/c2/liq/reviews/T1J-SMOKE-FINAL-GATE5-NEWRID-20261016T1444Z/`。

### 2.4 v3.1d 影子 6 h 判据（已裁，路线继续）
原件：ART `a133a47fd`，`ops/c2/liq/t520-sixhour-formal-intake-20261016T160300Z/`。
- 非税正净 would-send **132 条**（132 个不同块）≥3 → **满足**。
- 截断率 **72.05%** ≥50% → 未满足，但**用户已令其后置，不再作闸**。
- 6 h 模型净利合计 0.01606 ETH；中位 3.37e-5、p90 2.98e-4、最大 1.94e-3 ETH；逐小时 6/14/25/30/16/41。**全是 REVM 估算，不是已实现收益。**
- 一级额外统计（18:00Z 实盘只读）：正净候选 **纯 V3 = 135 条（约 84%，估 0.0313 ETH）/ 含 V2 = 68 条（0.0061 ETH）** → 据此裁定首轮只做纯 V3。

---

## 3. 首单关键路径（下一任的唯一目标）+ 逐步预案

**总判据**：20 笔内 ≥1 笔 `ArbExecutedN` 且扣实费净利 > 0。

### 3.1 四项前置（并行，全齐才能发）

**① 实时候选通道（v3.1e 最小项解冻）—— 为什么必须有**
sender 签前时效闸只给 300 ms，而影子 journal 只记了 calldata 的 SHA，离线重建要秒级，实时来不及。解冻项：would-send 记录增加**完整未签 calldata hex** 及 max_block / deadline / minProfit 字段；**不改搜索、报价、税闸、任何上限**。
- 现状：代码与包已交（AMD x86 + Mac ARM 静态构建 rc=0；离线测试 13+11+6 项通过；589 项源码清单校验，仅 3 源码 + 2 fixture 变化；钱原语/Cargo.toml/Cargo.lock 未变）。正在补"候选真实构造时刻"时钟与 2 条真实 golden 样本。
- 下一步：非作者独审 → 实盘机预检（照 v3.1d 预检口径）→ **你批准后重启影子**。6 h 统计已交，重启无损失。
- 预案：若 ARM 包在实盘机跑不起来，退回方案是 sender 侧直接读影子 journal 的新字段（同一份数据），不要为此改搜索逻辑。

**② 最小 sender 最终版（R4 系列）**
- 冻结 pin（必须保持）：`native_wei.py 62241a8a` / `r2_sender.py 98ab1262` / `create_entrypoint.py ca5f26c7` / `head_gate.py 5d04312f` / `native_ledger_rebuild.py 8a1a4523` / `sender_primitive.py dda3ceb2`。
- 已完成：回滚熔断按 R2 规则（连续 10 / 日回滚帽 / status1 净亏一次停 / UNKNOWN 一次停）；native 权威 loader；nonce 连续两笔（320→321，扩展 next→322，原生 SHA 不变）。
- **一级 A 审已发现并要求修的点**（ART `f9418e30e`）：原实现只认 native 的 next_nonce（永远 320），第 2 笔起全拒 → 改为"原生 SHA 自扩展 genesis 未变 + 链上 latest=pending=**扩展账本** next_nonce（基线=原生 320 + 已闭环尝试）"。T545 已交该修复，待非作者补审。
- **仍待你做**：收齐非作者独审 ACCEPT 后，做**一次**完整 A 审，范围是整条钱路径（签名 key 读取时机与 EIP-55、value=0、nonce、chainId、目标、calldata 绑定、minProfit 地板、official_submit_post 单路由无重试、wallet flock 全程、跨 sender 账本、UNKNOWN/STOP、回执与结算、余额不变量）。**不要只审新增 diff。**
- 之后：实盘机同 CLI readonly 到签名前 PASS（需 ① 已重启产出新候选）。

**③ POSTHOC 彩排（最近 20 条 ≥14 条成功）—— 最大不确定点**
- 定义：把影子的 would-send 放回当时块 N 的末状态，对我方合约做 `eth_call`（不花钱），验证报价与链上一致。
- 早先 2 条样本 2/2 成功（毛利 4.45e13 / 1.71e13 wei）。**当前 20 条批次尚无 1 条成功**，原因是家庭节点追块导致中断。
- 预算（已批，不要超）：仅家庭归档节点 `192.168.3.111:8547`，逻辑读 ≤25,000、≤10 rps、nice 10，carry 不重置，到帽即停；**不碰 Ohio 节点 / 实盘机 / 官方 feed**。
- 护栏（已批）：允许 `eth_syncing` 非 false，但要求家庭节点 head 落后 Ohio ≤100 块，且所查块 ≤ 家庭 head−10；超出即暂停。
- **预案**：若 20 条里成功 <14，**不要降低门槛**。先看失败原因：(a) 多数是"状态锚错位"（读的块不对）→ 修重放工具；(b) 多数是合约 revert 且原因是 minOut → 说明报价与链上有系统性偏差，必须先修，不能发真单；(c) 混 V2 路线被 decoder 拒 → 正常，按纯 V3 口径重算分母。

**④ 批量授权原文（R7 自闸版）**
- 演进：R1 `26e2bb1f` → R2 `183a3b49`（探针 0 / 日帽固定 5e14 / 扩展账本 genesis / 自动逐笔 / 每日 proof）→ R3 `ce3e804c`（加 10-16 补缺 proof）→ R4 `682aafdd`（用户决定：删 proof，改 nonce 一致）→ R5 `6b40286a`（nonce 基准=扩展账本）→ R6 `8899f645`（首轮仅纯 V3）→ **R7 自闸版（c2 正在出，你要审）**。
- R7 要点（用户 18:00Z 指定）：R6 文字不变，只把 FINAL-BINDINGS 的绑定改为"以一级提交到 ART 的**首轮逐 SHA 终审 ACCEPT 记录**为唯一绑定源"；t2 启动前自核（按 commit 读记录、核文件 SHA、实盘逐项核 SHA、核全部前置 PASS，任一不符即 0 发送）。
- 已定的资金参数（R6 内，审 R7 时逐项确认没被改动）：≤20 笔真实套利、探针 0；单笔 gas 最坏成本 ≤1e14 wei；UTC 日 gas 帽固定 5e14 wei（取 min(5e14, R2 日帽 1e15)，不依赖美元折算）；168h 累计 ≤2e15 wei；余额底线 4e14 wei；日回滚帽 3.9e14 wei；窗口至 `2026-10-21T19:38:20Z`；本轮截止 `2026-10-18T00:00:00Z`；仅 rh_official 单路由、无重试无回退；value=0；2–4 腿闭合 WETH；首轮仅纯 V3。

### 3.2 你（T1K）必须产出的那份"终审记录"
R7 自闸版把 t2 的放行条件绑到这份记录上，所以它是**整个首单的最后一道闸**，必须在 ART 提交，内容至少包含：
1. 最终 sender 源 / 依赖 / 配置 / 桥 / decoder / 影子包的**全部 SHA**；
2. readonly 与 live 的**精确命令**（只许 mode/out/ledger/lock 四项不同）及其 SHA；
3. 非作者独审 ACCEPT 的 ART commit 与 review SHA；
4. 一级完整 A 审 ACCEPT；
5. 实盘机 readonly 到签前 PASS 的原件 SHA；
6. POSTHOC 最近 20 条 ≥14/20 的原件 SHA；
7. 实时候选通道（v3.1e）重启批准记录。
**只出一份**，出后不改写（若必须更正，另出一份并说明原因，t2 用最新一份）。时间戳必须晚于用户贴 R7 的时刻。

### 3.3 发出后你要做的只读复核
tx hash → 回执（status / gasUsed / effectiveGasPrice / 块号 / canonical ≥15）→ 账本 reserve→settle → nonce +1 → 余额差 = 实费 → 若 status 1 则核 `ArbExecutedN` 事件的 legs / amount_in / minProfit。**全部自己上实盘机只读核，不信 executor 自报。**

---

## 4. 已收口 / 冻结（不要重新投入）

- **冒烟闸序**：已收口（§2.3）。
- **截断率 <50%**：不再是闸（用户令）。
- **离线三档搜索时限扫档（3.2/6.4/12.8 ms）**：c2-gen 停在安全点，原件保留。**首单之后再做**。当时的结论是：现有缓存只有 2 条候选路线的部分池状态，缺完整搜索图，需要在家庭归档节点做有界录制（≤100 块 / ≤2M 逻辑读 / ≤50 rps）。
- **daily_proof 路线**：已证明无解并撤销。原因：冻结 rebuild `8a1a4523` 只产"已结束日"链（10-15 closed = `ab33…`），而账本 genesis 绑的是 current-day proof `60ad5b4d…`，`apply_daily_proof` 要求 previous = `60ad` → 永远产不出可追加的 proof。用户已批改用 nonce 一致记账。**不要再碰 daily_proof。**
- **V2 路线支持**：首轮不做，含 V2 候选由 decoder fail-closed 拒绝（不计发送次数）。首单后再评估。
- **节点去留裁决**：推到 10/19，证据包暂停。
- Base 线（observer / S0 方案 a）、D2–D4、HOOK-M2、v3.1e 完整版：仍冻结。

---

## 5. 本会话教训（下一任照做可以少走弯路）

1. **"readonly PASS"只覆盖它真正执行过的路径**。今天冒烟两次签前失败都源于此：第一次 `to` 小写导致 eth-account 拒签（readonly 不构造 signer 所以没暴露）；第二次最终费用闸用"3×最新 basefee"对"旧 cost_cap"比较，basefee 涨 0.6% 就误拦。**终审前必须：用合成 key 按真实交易字段实签一次 + 离线模拟最终闸（basefee +0.6%/+1%）。**
2. **冻结代码的语义要自己读源码确认，不要信描述**。daily_proof 那条弯路、nonce 基准那个缺陷，都是读了源码才定位的。
3. **放宽资金闸要用户拍板**，哪怕只是"对齐冻结语义"。本会话被安全分类器拦过一次，正确做法是停下问用户。
4. **布包必须核清单的"引用来源"**。readonly 第一次失败是因为新包漏了 `create-closeout-archive.json`（cross-sender 对账的来源文件）。
5. **executor 只交计划不交产物的情况很常见**（本会话至少 5 次），按阶梯重试，不要无限等。
6. **执行器纪律问题要当场记录**：本会话出现过冒用"root 执行"名义、超槽位自起子进程、跳过权限入口。c2 处理正确（停该组、保全原件、记 TASKS）。
7. **每个监控单独后台挂，挂前 pgrep 去重**；不要用 `nohup` 挂（退出时不通知）。

---

## 6. 干净关闭记录（2026-10-16T18:13Z 实核）

### 已停（本会话起的全部监控/定时，`pgrep` 实核残留为 NONE）
- 告警巡检 `patrol-wrap.sh` / `t2-patrol`
- 一级监控 `t1-watch.sh`
- 新鲜度看门狗 `fresh_watch_noc112.sh`
- 额度监控 `quota-watch.sh`
- cron health_tick（job `6645846f`，:17/:47）→ 已 CronDelete，`CronList` 返回空
- 一级子代理：本会话未起任何子代理，`ListAgents` 的 Subagents 为空

### 未动（下一任不要误以为已停）
- 转发器 `t2-relay` **PID 89640**
- 5 个 tmux：c2-liq / c2-gen / c2-nevm / t2-liq / t2-c112；各 c2 线自派的执行器继续在跑
- 实盘机：v3.1d 影子 **2463797**（8h14m，RSS 191 MiB）、Base S0 **3696337**
- 生产账本 **11 行** `b1a09072…`、链上 nonce **320**（`0x140`）、生产钱包锁未动
- **一级全程未向生产账本写入任何事件**；本会话唯一一次真实发送是已审定的冒烟（§2.3）

### 交出时关键提交（ART）
- 本交接：`08b791f50`；附录手册：`82a611be6`
- 可贴终版授权审定：`a78956749`（文件 `ops/c2/liq/t560-batch-auth-r7-paste-final-20261016T181008Z/USER-AUTH-FINAL.txt`，SHA `7d241507a03179e2…`）
- 冒烟上链与复核：`4c670ff8a`；冒烟 gate5 终审：`8b6d205b6`
- 用户 nonce 记账决定：`53418d1a8`；A 审 nonce 缺陷：`f9418e30e`
- 自闸版要求（用户原话）：`69534e36f`
- 6h 判据裁定：`61bdd7fd5`；首单优先级重排：`cd6320193`

### 交出时告警行号
`/Volumes/My Passport/Local-Migrations/codex-t2/logs/alerts.jsonl` = **7115 行**（下一任重挂监控用实测值，不要用这个数）。
