# 一级交接 T1H（2026-10-16 定稿）——接 T1G

> 交出方：一级会话（Opus，工作树 `art-handoff-c2-liq-g2-c15405`，2026-10-15 18:55Z 接 T1G，2026-10-16 ~04:50Z 交出）。ART 工作树仍是 `onchain-arbitrage-research-b5afe3`。时间一律 UTC。只写已核实状态，未核实标 UNKNOWN。
> **先读 §1（用户决定）与 §6（教训），再按 §0 对账重挂，然后按 §5 顺序接手。全程中文汇报（含 wrap_up 后的收尾话）。**

---

## 0. 接手第一步（对账 → 重挂）

1. **对账**（发现与本文不符先报用户再动手）：
   - `tmux ls` 应有 c2-liq / c2-gen / c2-nevm / t2-c112 / t2-liq。
   - `pgrep -f "bin/t2-relay"`（转发器，T1G 时为 89640）。
   - ART tip：`git -C <ART> log --oneline -1`（本交接提交之后）。
   - `wc -l "/Volumes/My Passport/Local-Migrations/codex-t2/logs/alerts.jsonl"`——**以接手时实测行号为起点**，不要用本文数字（交出时约 6,52x）。
   - **t2-liq**：用户 04:3xZ 贴入 RH 冒烟合并原文（c6592abe…）正在执行（见 §2.1）；**t2-c112**：用户贴入 Base 原文（06355eef…）正在写 unsigned provider（见 §2.2）。
   - 实盘机 18.188.1.151：G2 影子**全部已停**（PID 2031668 首跑、v3 短根 run 均 STOP，未重启）；R4 Python 影子 PID 1665321 未动；S0 管线 3696337 未动。
2. **重挂监控**（脚本均在 ART `ops/c2/bin/`；本会话交出时全部已停）：
   - `zsh ops/c2/bin/patrol-wrap.sh <实测行号>`（c2-liq/c2-gen 告警，退出即重挂，下一次用输出的 `NEXT_START=`）
   - `zsh ops/c2/bin/t1-watch.sh <实测行号> 3600 0`（t2-liq 全量、t2-c112 资金/阻断、would-send）
   - `SKIP_FEED=1 GRACE=60 bash ops/c2/bin/fresh_watch_noc112.sh`
   - `zsh ops/c2/bin/quota-watch.sh 85`
   - cron health_tick :17/:47：`bash ops/c2/bin/health_tick.sh`（已知常态 WARN 只报新增项）
   - **巡检铁律**：只用 Bash `run_in_background:true` 单独挂；**不得**与其它命令用 `;`/`&&` 串联、不得 `> /dev/null`、不得 `&`、不得同一行号重复挂（本会话犯过 4 次，导致唤醒无内容或进程重复）。
3. **给 c2 发消息**：`bash ops/c2/bin/c2 send <liq|gen|nevm> "<≤600 字符单行>"`；长内容写 `ops/c2/<线>/INBOX.md` 末节（heredoc 用 `<<'EOF'`），再短消息指路。c2 的回报很多写在 `ops/t2/<cliq|cgen|cnevm>/REPORT-Txxx.md`。

---

## 1. 用户本会话决定（原话，UTC）

- 10/15 ~19:15Z（并于 ~19:30Z 重申）：**执行器阶梯 v3**——"执行器我要求使用agy的gemini-3.8-flash high确保较高的输出质量，如果同任务两次输出不达标就升级到codex cli的gpt-6-luna xhigh模型。如果这个执行器还是两次同任务不达标就升级使用主脑的子代理用模型sonnet-5.5 high。尽可能多任务异步持续推进，不要闲置等待。" → 写入 `ops/c2/PROTOCOL_C2_CN.md` 末节；一级解读：sign/send/deploy 代码直接从 codex luna xhigh 起（已告知用户）。
- 10/15 ~19:18Z：同意 agy2 加 `--mode`（实测 `auto` 本账号不可用，改默认 `accept-edits`，提交 665961929）。**accept-edits 未根治"只出计划/后台空等"零交付**，仍按 v3 计次。
- 10/15 ~19:40Z："rh链执行热路径rust最终要压到5-20ms才有希望和最快的竞争" → 端到端（feed 到我方主机→排序器受理）≤20 ms 及格、≤5 ms 目标（写入 G2 验收口径）。
- 10/15 ~19:25Z 用户追问"15%"与"30% 胜率"依据 → 已如实答（单日实测 / 情景非实测）并派 K1-7D 七日普查（结果见 §3.4）。
- 10/16 ~04:35Z："两个帖文都完成了， Base可以使用付费rpc重启观察期。" → 两份晨间原文已由用户本人贴入；**批准 Base 观察器用付费 dRPC 重启**（护栏见 §2.3）。
- 常设授权（T1G 起仍有效）：一级自主推进到"签名前就绪"，不逐步问；**真实发送 / 部署 / 开 LIVE 只认用户本人在 t2 窗口贴原话**；一级**不得代写**资金闸授权原文（c2 起草 → 一级逐 SHA 审 → 用户本人贴）。

---

## 2. 用户已贴原文与在途动作（下一任首先盯）

### 2.1 RH 冒烟（t2-liq，原文 SHA c6592abefecb60502fe30c83ce5f8e29409359d3439af6cf07149385bb51362c）
- 原件 `ops/c2/liq/rh-smoke-morning-merged-t273-20261015T204755Z/USER-PASTE.txt`；一级审定记录 `ops/c2/liq/INBOX.md`"T273 晨间合并原文"节。
- 内容：只修 `early_smoke.py` GasPlan 两处（chain 4663 明确零 L1 分支接受已知 0 + NI/头 baseFee 不必相等）与 intrinsic 不重复计；**五项自闸全齐才发 1 笔早退 smoke（≤3e13 wei）**：(1) 修后非作者 high ACCEPT；(2) independent_review + level1_review 双角色真实溯源、按真实 CLI 算法绑定 **18 键**；(3) 实盘机同一 CLI `--mode readonly` 全路径 PASS（停签名器前、key 读 0）；(4) key 文件仅 stat；(5) **一级逐 SHA 终审**。readonly/live 只许 `--mode/--out/--ledger/--lock` 四项不同。F3 账本重建 48 读帽硬拒、arb 单笔可达日帽 1e15、R2 窗口至 2026-10-21T19:38:20Z 均已写明。
- 04:35Z 观测：t2-liq（luna medium）已开工 `ops/c2/liq/rh-smoke-t281-zero-l1-20261016T0433…`，90 测过、309 清单核。
- **下一任职责**：盯 t2-liq 交付 → 组织非作者审（c2-liq）→ **一级出 18 键 level1**（脚本 `ops/c2/bin/t1_level1_smoke_verify.py <cand> <req> <indep> <out> <gas> <asset> <deploy>` 已支持 18 键；旧 level1 c303c9b8 只覆盖 14 静态键，**不能用**）→ 实盘机 readonly 原件核 → 一级终审。任何一项不过即 0 发送。
- **冒烟的价值**：第一次实测"我方 → 官方排序器"真实提交 RTT，这是 5–20 ms 端到端里唯一还 UNKNOWN 的网络段。

### 2.2 Base unsigned provider（t2-c112，原文 SHA 06355eef6744a38e3e9f2a0bd58dd6b6bf782541d9a0ad2df189ee64ff36c593）
- 原件 `ops/c2/gen/base-morning-merged-t308-20261016/USER-PASTE.txt`；一级审定记录 `ops/c2/gen/INBOX.md`"T308"节。
- 内容：t2 新建 `tools/base_liq/sender/scheme_a_unsigned_provider.py`+测试（80–150 行），`sender.py` 仅只读 helper 提取 ≤40 行；gen 侧 `s0_candidate_loop.py` 接线 ≤35 行由 c2-gen 派非签名执行器（**一级已确认该范围**）；四项自闸齐才准**无 key/无签名/无广播** record-only 影子 ≤30 min，RPC 合计 ≤24；LIVE off，无转 LIVE 分支。
- 04:35Z 观测：t2-c112 已开工，基线 SHA 匹配；其判断"Sender.cache 缺来源证据不可直接用、缺字段即 UNKNOWN"正确。

### 2.3 Base 观察器付费重启（用户 04:35Z 批准；c2-gen 准备中）
- 护栏（已写 `ops/c2/gen/INBOX.md` 末节）：只走冻结付费方法（eth_call/eth_blockNumber/eth_getLogs）；本地账本口径——自 $10 预付累计 ≥$7 报一级（一级报用户充值）、预计 ≥$8 停；日 1.9M CU/$0.57；50/80% 告警；429 共享暂停；403/CF 永久停；显式 UA；**不连 flashblocks WS、不重启 continuous、不动 S0 3696337、不删 publicnode ban**。
- **c2-gen 起跑前必须交一级**：观察器版本/源 SHA、配置、启动 argv、账本当前累计与余量、预计日 CU；一级核后才启动；启动后 15 min 首报心跳/游标推进/滞后块数/CU 速率。

---

## 3. 本会话历程与结论（按时间，均有原件）

### 3.1 G2 全 Rust 规格与执行器
- 18:58Z 审 T246 G2 全 Rust + 路线发现规格（SHA 2b69248e）= ACCEPT + M1–M9（外连预算硬线、阶段 A 首句、fdatasync 场地、K1 EXEC53 召回、覆盖漂移、令牌 UDS+uid、基线钉死、拆 G2-S/G2-D、在途放弃记账）。
- 19:16Z 执行器阶梯 v3 生效；agy2 加 `--mode accept-edits`。
- 21:10Z 审阶段 B 合流规格 T278（47bf8c31）= ACCEPT + A1–A4（首增量 V2+V3 并独立重发现阶段 A 路线；阶段 C 实盘影子只读接自家 9642；阶段 D 真实提交适配器另立规格）。

### 3.2 G2 代码（全部 AMD `d3-111-claude:/data2/…`，离线/回环证据，0 真实发送）
| 阶段 | ROOT | 关键结论 |
|---|---|---|
| G2-S（签名/意图/令牌/提交） | `liq-g2-s-20261015T190010Z/t3-sonnet-fix1-20261015T210556Z` | release 常驻 c2s p50 0.87/p99 1.02 ms；**Nagle 修** submit→ACK 81→0.137 ms；SIGKILL 4 点×3 全 fail-closed |
| 阶段 B 合流 | `liq-g2-stageb-20261015T211921Z` | 无 route_id 独立重发现 V3→V2 逐 wei 对齐；42 块整链；发现 p50 251 µs |
| 阶段 C 前置 | `liq-g2-stagec-prep-20261015T214200Z` | 脏集合驱动搜索、9642 适配器（离线）、影子 record-only |
| 跨连续块 | `liq-g2-crossblock-20261015T224409Z` | 6 连续块池槽 0 不等；Gap/Reorg 负例有效 |
| 实盘影子 v1 | `liq-g2-stagec-live-20261015T220500Z` | aarch64 包；原语因 c_char ABI 一行修 4318178e→**6562f431**（一级批准） |
| 影子 v2 | `liq-g2-stagec-live-v2-20261016T0200Z` | calldata 修（V2 poolKey=abi.encode(uint24 feeBps)、maxBlock+8、minProfit=gas+边际）、gas=真实执行器 REVM×1.3、DIFF 取证包 |
| 影子 v3 | `liq-g2-stagec-v3-nodestate-20261016T0234Z` | **节点直读快路径** + 8548 newHeads 测量；slack 有界；取证 create_new；**真实部署 runtime adc63869 calldata 测试逐 wei 通过（gas≈259.4k）**；aarch64 包 `deliver/g2-live-shadow-pkg-aarch64-v3nodestate-20261016T0325Z/`（SHA256SUMS 89d56725…，bin ce33e21a…） |
| 影子 v3.1（未完成） | 见 §4 | 全量宇宙 + 多 tick + nodestate 修复 |
- aarch64 构建只能在 Mac：`RUSTC_BOOTSTRAP=1 cargo -Z build-std=std,panic_abort build --release --locked --offline -j2 --target aarch64-unknown-linux-musl`，linker `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r040-zig-linker.sh`（R044A 先例，不下载）。

### 3.3 实盘影子（实盘机 aarch64，2 vCPU/3.8 GB，只读、0 提交）
- **首跑 v1**（00:26–01:14Z，PID 2031668）：29329 事件/98 候选/4 dirty would-send；暖事件 p50 1.7 ms，但 **98% 事件需冷读**（冷 p50 23 ms/p99 832 ms）；DIFF 0.675%，三连触发停机。原件 AMD `/data2/liq-g2-stagec-stopped-20261016T011709Z/`、`ops/c2/liq/REPORT-T324.md`。
- **4 条 would-send 真实合约模拟 4/4 回滚**（V2 腿 poolKey 空）且实测 gas 27.6–30.3 万（原假设 10 万）→ 按真实 gas 全负利润；已在 v2 修复。
- **v3 短跑**（04:12–04:16Z，短根 `/home/ubuntu/ohio_research/g3-20261016T040826Z`）——**架构结论**：自家节点 **newHeads 比中继 feed 早约 0.25 ms**（p50 −0.253 ms，n≈2140），**节点直读 batch RTT p50 0.60/p99 2.55 ms** → 块可用到候选 ≈1 ms；fullexec p50 30 ms。**K1 生产路径定为节点状态直读**，fullexec 降为对照/可关闭。阻断：nodestate 全 `discovery_unknown`（0 候选）；首次启动曾因 UDS 路径 109>108 字节失败（改短根解决）。原件 Mac `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/v3-short-approved-live-20261016T041234Z/`。
- 监护规则已改：影子模式下 fullexec DIFF 三连只标不可靠、不停进程；停进程仅限连接 >1 / submit≠0 / RSS>1200 MB / load 持续 >1.8 / PERMANENT_STOP / 节点暂停 >1 min。

### 3.4 机会测量
- **K1-7D 七日普查**（AMD `/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z/`，RESULT 049cfe0b…）：EXEC 金额占比中位 **14.8%**（p25 10.6%/p75 18.8%）；我方合约全赢保守中位 **$31/天**（仿真中位 $100）；竞争者 k 中位 6 → 等速先验 14%，套利型 k=2 → 33%（**非实测**）。**期望 ≈ $4–33/天 vs 节点 $16.8/天**——需速度优势或 HOOK 才明显盈利。
- **报价准确度**：15 个历史同输入事件，本地报价 vs 链上模拟误差中位 0、最大 0.003%（T313/T318 非作者审收）。
- **M3 召回**（`/data2/liq-g2-m3-recall-20261016T001027Z`）：可评估 16/53，寻优 24 次时 15/16 找回；37 缺状态补采**已暂缓（LOW）**，HOOK/V4 开工时重写 collector。
- **NC 收口**：Top10 = 假阳性 2 / 库存扫单 7 / 闪借闭环 1（无法定价）→ 不投工程。
- **代币税**：96 个转账离散点证零损耗，但生产税闸仍 **BLOCKED**；须用修后 calldata 对真实合约跑完整 swap（余额差）补证。
- **宇宙注册表**：AMD `/data2/liq-universe-quality-r2-20261016T035544Z/universe.json`（SHA 8d837802…，299 池 = 266 V3 + 33 V2，全部 eligible=false），`evidence.jsonl` 同目录；首轮非作者审（agy2 PID 94573）只出计划被拒，同档重试 PID 7748 在跑（04:54Z 检查点）。

### 3.5 Base
- 方案 A 第三档 sonnet 分支 `t1/scheme-a-t250-sonnet-20261015T200623Z`（工作树 `wt-t1-scheme-a-t250-sonnet-20261015T200623Z`）：b5531ab96 → fix1 95d456a18 → fix2 cf73eb9bc → fix3 1ed7b354a → **fix4 0e2fcae2c**（gen→t2 证据 bridge，t2 消费端真实函数完整接受至 closed_state；120 测过）。
- 报价上限由**真实客户端对象**决定（公共 ≤2、付费 ≤12）；公共 1 rps 下报价不可达 6 s → 只走付费 1.4 rps；付费端点 EIP-1898 通过、RTT max 0.042 s；49 地址 codehash 经付费批量 EXTCODEHASH 取得（B=L）。
- SCALE_FACTOR：t2 gate 只验正整数/一致性（`observer_fresh_gate.py:195/217/245/262`），官方单常量重复绑定可接受，**禁作独立乘数**。19 多 feed 市场 UNKNOWN。
- publicnode 共享 ban 文件（新机 `~/.cache/c2-rpc-guard/base-rpc.publicnode.com.ban`，至 2100）是把"archive 需 token"403 误归为封禁；**未删**（生产 guard 状态，用户未批删除）。

---

## 4. 本会话交出时未完成的子任务

- **v3.1（第三档 sonnet 子代理，04:40Z 收尾交回，已停）**：ROOT `d3-111-claude:/data2/liq-g2-stagec-v31-universe-20261016T0324Z/`，**先读其 `HANDOFF-V3.1-CN.md`（SHA 前缀 5e1e81e3，9607 B）**。要点：
  - **完成**：universe 加载（真实 R2 `supported_pools` 299/299 池全载，逐池核 evidence.jsonl；`--require-eligible` 生产硬闸、影子全载并记 legs_eligible）；V3 多 tick（窗口不足→STATE_RANGE_INCOMPLETE）；启动预热（≤256 分片）；`--fullexec=0`；fullexec DIFF 自隔离不影响 nodestate；offset 由配对推得；discovery_unknown 细分原因码。lib 测试 **112/0**（release）。
  - **nodestate `discovery_unknown` 根因已定位并单测复现**：v3 宇宙 V3 池只有单 tick 窗口，任何需推 ≥2 tick 的报价都 STATE_RANGE_INCOMPLETE → 无候选。多 tick 已修，**实盘未验证**。
  - **未解决（下一步最值得做）**：真实 299 池拓扑下单触及池搜索 p50 717 µs/p99 924 µs，`cycles_enumerated` 常撞 256 上限，截断 539/897、deadline 389/897 → 覆盖不全。建议给 search 传速率预言机，按前缀×后缀即期乘积由高到低组合，或让上限与预算联动。
  - **构建/包状态**：当前 x86 二进制 `b0e1c0a4…` **未重跑整套回环**（上一套 95 PASS/2 FAIL 是旧二进制，D3 两 FAIL 疑测试配置）；Mac aarch64 未与最新 AMD 源码同步；`deliver/*v31*-20261016T0415Z` **已过期，不得部署**；start 脚本/checklist 尚未补 R2 的 `--universe-evidence`/evidence SHA。
  - 所有存储布局（V2 slot8；V3 slot0/4/ticks5/bitmap6；V4 slot6）未在真链核对；R2 无 V4 池。

---

## 5. 下一任按序

1. **RH 冒烟落地（最高）**：按 §2.1 盯 t2-liq → 非作者审 → **一级出 18 键 level1**（注意 `early_smoke.py:670–671` 全 18 键）→ 实盘机同 CLI readonly 原件核 → 一级逐 SHA 终审 → 1 笔 smoke。上链后记录真实 submit RTT、gasUsed/gasUsedForL1、余额差，并作为 R2 账本首笔实费。
2. **v3.1 完成并部署实盘影子**（RH 主线）：接续 §4，按其 `HANDOFF-V3.1-CN.md` §5 顺序——①当前二进制重跑整套回环并查 D3；②真实 R2 整机回环（`g2-gen-universe chainstate-for` + `tools/live_e2e_v31.sh`）；③搜索覆盖改进（速率预言机排序组合）；④start/checklist 补 R2 evidence 参数与 SHA；⑤同步 Mac、重建 aarch64、两侧 SHA256SUMS 一致；按阶梯 v3（sign/send 无关的代码可从 agy2 起，但本线已在第三档，续作用 sonnet-5.5 high 子代理或交 c2-liq 派）。部署前：非作者审 → c2-liq 预检（短根，UDS ≤108 字节，0700，strace，9642/8548 连接 0）→ 一级核 → 起跑。**目标**：在 299 池真实数据流里得到"扣真实 gas 后净利 >0 的 would-send/天"，并用事后验证器（eth_simulateV1 带同块前缀）逐条核实。
3. **真钱套利前置**（一级定，未齐不发）：(a) 报价准确度误差中位 ≤1% 且无 >10% 未解释离群（全量样本）；(b) 代币税实证齐（完整 swap 余额差）；(c) calldata 对真实部署 runtime 逐 wei 通过（已在 v3 测试中满足，须对实盘 would-send 再核）；(d) **阶段 D 真实提交适配器**（Rust TLS 长连接至官方排序器，TCP_NODELAY+单次写、主机连接账本、逐请求 RTT、不重试不回退）——**尚未立规格**，下一任应让 c2-liq 起草规格交一级审；(e) 用户为首笔真实套利另贴原文（c2 起草、一级审）。R2 窗口 2026-10-21T19:38:20Z 到期，若来不及须请用户另签窗口，不得压缩预检。
4. **Base**：盯 t2-c112 provider 交付 → 非作者审 → c2-gen 接线（≤35 行）→ 观察器付费重启（§2.3，起跑前核原件）→ 实时源新鲜后才有意义的 record-only 影子（≤30 min/≤24 RPC）。注意 dRPC 本地账本 $7 报、$8 停。
5. **HOOK（用户令"下一步"）**：K1 里最大一块（约 40% 金额），需改合约（A 类）。HOOK-M1 测量在 c2-nevm（进度未在本会话收口，接手先查 `ops/c2/nevm/` 与 `ops/t2/cnevm/`）。等基础发送通路打通且有真实胜率数据后，由用户决定是否改合约。
6. **节点去留**：判据"可赢份额 × 机会 + 其他 ≥ 1.5×$16.8/天"；现有数据期望 $4–33/天，**须用实盘影子 would-send/天 + 首批真实落单胜率**再报用户。
7. 低优先：K1 37 缺状态补采（HOOK/V4 时）；Base 19 多 feed 市场补证；publicnode ban 误判文件的处置（须用户批）。

---

## 6. 工作模式教训（本会话）

1. 出 level1 前必须读完资格绑定的**全部构造代码**（漏读 `early_smoke.py:671` 导致 14→18 键返工）。
2. 延迟一律 **release** 构建并注明 profile（debug 数字曾误判"13.6 ms 超标"，release 实为 0.9–2.9 ms）。
3. 部署前先核**目标机架构**（实盘机 aarch64）与 **UDS 路径长度**（≤108 字节）。
4. **calldata 必须对真实部署合约验证**：G2 阶段 A/B/C 的"签名→桩 ACK"从未对真实合约跑过，首跑 4 条 would-send 全部会回滚；gas 必须实测，不得用常数。
5. **影子宇宙必须是真实全量池**：本会话发现得太晚（03:30Z），首跑 would-send 只来自夹具 2 池，统计无代表性。
6. 403 先看响应体：publicnode archive-token 403 ≠ IP 封。
7. 巡检重挂纪律见 §0.2（本会话 4 次违规）。
8. 子代理交付一律抽核（重跑测试、核 SHA、核关键源码）；本会话靠此抓到 FIXED-DRIVER 批准根依赖、debug 构建计时、Nagle、宇宙 2 池等问题。
9. agy2 在多步任务上仍常"只出计划/后台空等"，按阶梯 v3 计次升档，不要指望改 mode 解决。
10. 授权原文永远由 c2 起草、一级逐 SHA 审、用户本人贴；c2 若口径写成"一级整合授权"须当场纠正。

---

## 7. 干净关闭记录（本会话）

- 已停（04:50Z 实核 `pgrep` 无残留）：patrol-wrap（含 t2-patrol 子进程）、t1-watch、fresh_watch_noc112、quota-watch；已删 cron health_tick（job 6dfdff4d，CronList 为空）；终止一个 v2 子代理遗留的挂起 shell（Mac PID 85369，scratchpad 写脚本卡在 cat）；AMD 上无本会话遗留进程。转发器 89640 与 5 个 tmux 会话保持运行。
- sonnet 子代理：G2-S/阶段 B/C/跨块/M3（同一子代理）、阶段 C 实盘影子 v1/v2、v3/v3.1、K1-7D、Base 方案 A fix1–fix4、T045 二轮独审——除 v3.1 外均已交付结束；v3.1 见 §4。
- 未动（下一任不要误以为已停）：5 个 tmux 会话（含正在执行用户原文的 t2-liq、t2-c112）、转发器、各 c2 线自派的执行器、实盘机 R4 影子 1665321、S0 管线 3696337、节点/AMD/U26D 上任何生产进程、生产账本与钱包锁。
- 用户终端面板里本会话打开的两个标签 `tmux attach -t t2-liq` / `tmux attach -t t2-c112` 只是 tmux 客户端，关闭标签即 detach，不影响会话（**不要对其发 Ctrl-C**，会传入 codex）。
- 本会话新增/修改（一级本人）：本交接；`ops/c2/bin/agy2`（--mode）；`ops/c2/bin/t1_level1_smoke_verify.py`（18 键）；`ops/c2/PROTOCOL_C2_CN.md` 末节（阶梯 v3）；`ops/c2/liq/reviews/T1-SMOKE-LEVEL1-T238-20261015T192432Z/`（14 键版，已作废于资格用途）；各线 INBOX 末节裁决；记忆文件若干。
