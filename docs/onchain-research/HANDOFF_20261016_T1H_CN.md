# 一级交接 T1H（2026-10-15 23:50Z 起草，持续更新）——接 T1G

> 交出方：一级会话（Opus，工作树 `art-handoff-c2-liq-g2-c15405`，10/15 18:55Z 接 T1G）。ART 仍是 `onchain-arbitrage-research-b5afe3`。时间一律 UTC。只写已核实状态。**全程中文汇报。**

## 0. 接手第一步
1. 对账：`tmux ls`（c2-liq/c2-gen/c2-nevm/t2-c112/t2-liq）；转发器 `pgrep -f bin/t2-relay`；`wc -l` alerts.jsonl（**以实测为准**）。
2. 重挂：`zsh ops/c2/bin/patrol-wrap.sh <行号>`、`zsh ops/c2/bin/t1-watch.sh <行号> 3600 0`、`SKIP_FEED=1 GRACE=60 bash ops/c2/bin/fresh_watch_noc112.sh`、`zsh ops/c2/bin/quota-watch.sh 85`、cron health_tick :17/:47。**巡检必须 run_in_background 且不得把输出丢进 /dev/null 或用 `&`**（本会话犯过 3 次，导致唤醒无内容或无唤醒）。
3. 用户睡前已知：今晚无需配合；晨间只交一份 RH 冒烟合并原文（见 §2.1）。

## 1. 用户本会话决定（原话，UTC）
- ~19:15Z：执行器阶梯 v3——"agy 的 gemini-3.8-flash high … 同任务两次输出不达标就升级到 codex cli 的 gpt-6-luna xhigh … 还是两次同任务不达标就升级使用主脑的子代理 sonnet-5.5 high。"（已写 `ops/c2/PROTOCOL_C2_CN.md` 末节；sign/send/deploy 代码从 codex xhigh 起，一级解读，已告知用户）
- ~19:18Z：同意 agy2 默认加 `--mode`（实测 `auto` 对本账号不可用，改 `accept-edits`，提交 665961929）。**注意：accept-edits 也没根治"只出计划/后台空等"零交付**。
- ~19:30Z："尽可能多任务异步持续推进，不要闲置等待。"
- ~19:40Z："rh链执行热路径rust最终要压到5-20ms才有希望和最快的竞争" → 端到端（feed 到我方主机→排序器受理）≤20 ms 及格、≤5 ms 目标，写入 G2 验收口径。
- 用户追问 15%/30% 依据：已答（15% 来自单日实测，30% 胜率是情景非实测），并派 K1-7D 七日普查钉住。

## 2. 待用户动作
### 2.1 RH 冒烟晨间合并原文（一级审定可交，**一级未代写**）
- 文件：`ops/c2/liq/rh-smoke-morning-merged-t273-20261015T204755Z/USER-PASTE.txt`，SHA `c6592abefecb60502fe30c83ce5f8e29409359d3439af6cf07149385bb51362c`；副本在一级会话目录 `RH_SMOKE_MORNING_PASTE_c6592abe.txt`。
- 内容：最窄 gas 闸修（仅 chain 4663 明确零 L1 分支 + intrinsic 不重复计）+ 修后五项自闸（非作者 high ACCEPT、18 键双角色资格、实盘机同 CLI readonly PASS、key 仅 stat、一级逐 SHA 终审）全齐才 1 笔 smoke ≤3e13；--out 为用户明示第 4 项差异；F3 硬拒、arb 单笔可达 1e15、窗口至 10/21 19:38:20Z 均写明。一级审定记录在 `ops/c2/liq/INBOX.md` "T273 晨间合并原文"节。
- 用户在 **t2-liq** 窗口贴；贴前不得执行任何部分。
### 2.2 Base：技术未齐，无可执行原文
- 阻断清单 `ops/c2/gen/BASE-MORNING-BLOCKERS-T270-CN.md`。s0_continuous 建议保持停（其 6 次连接帽自停 = 护栏生效；断因未记录）。
- **需用户定**：新机共享 ban 文件 `~/.cache/c2-rpc-guard/base-rpc.publicnode.com.ban`（至 2100）是把 publicnode 的"archive 需 token"403 误归为封禁写入的；一级未删（生产 guard 状态）。S0 管线 3696337 仍在跑，未见新增拒绝。

## 3. RH G2 全 Rust（主线）进度——全部离线/回环证据，0 真实发送
- T246 规格 ACCEPT+M1–M9；阶段 B 规格 T278 ACCEPT+A1–A4（`ops/c2/liq/specs/`）。
- **G2-S**（签名/意图 fdatasync/令牌/提交，第三档 sonnet）：release 常驻 c2s p50 0.87 ms/p99 1.02 ms；**Nagle 修**（单次 write_all + TCP_NODELAY）submit→ACK 81 ms→0.137 ms；SIGKILL 4 点×3 全 fail-closed。冻结 ROOT `d3-111-claude:/data2/liq-g2-s-20261015T190010Z/t3-sonnet-fix1-20261015T210556Z`。原语 `g2_stage_a_runtime.rs` SHA 4318178e…。
- **阶段 B 合流** `/data2/liq-g2-stageb-20261015T211921Z`：不给 route_id 独立重发现 V3→V2 路线逐 wei 对齐；42 不同块走通发现→签名→桩 ACK；发现 p50 251 µs；M3 K1 EXEC53 仅 3 有状态（诊断 3/3 找回）。
- **阶段 C 前置** `/data2/liq-g2-stagec-prep-20261015T214200Z`：脏集合（REVM 写存储）驱动搜索、9642 适配器（离线）、影子 record-only；非作者审 ACCEPT。
- **跨连续块** `/data2/liq-g2-crossblock-20261015T224409Z`：6 连续块池槽 O1 21/0、O2 231/0；Gap/Reorg 负例有效；块 47 tx3 即发现机会（竞品 48 tx9 取走）。两"不存在账户"已由一级在家庭节点实核为空。
- **阶段 C 实盘影子** `/data2/liq-g2-stagec-live-20261015T220500Z`：真实 9642 WS 接入（回环测）、按需冷读批量、ArbOS 刷新、连接账本、0 提交；62 单测；热路径不含冷读约 8–10 ms，其中 tx 解码验签 p50 6 ms（下一步优化项）。
- **阻断：实盘机 18.188.1.151 是 aarch64（2 vCPU/3.8 GB/glibc 2.43）**，交付为 x86 → 23:45Z 已令作者按 R044A 先例在 Mac build-std musl + zig 交叉编译（不下载）。aarch64 性能全部 UNKNOWN，须实盘影子实测。实盘机 9642 当前 0 连接，R4 影子 1665321 不占 9642。
- 冒烟：T238 二轮独审 ACCEPT（sonnet）；**level1 须按 18 键重出**（一级 c303c9b8 只覆盖 14 静态键，漏读 `early_smoke.py:671`；脚本 `ops/c2/bin/t1_level1_smoke_verify.py` 已支持 18 键）；gas 闸阻断待用户贴 §2.1。
- NC：收口不投工程（Top10=①2/②7/③1 闪借、无法定价）。
- K1 状态补采（50 笔）由 c2-liq 走 luna xhigh；HOOK-M1 在 c2-nevm。
- **K1-7D 七日普查完成（10/16 00:05Z，一级抽核 ACCEPT）** AMD `/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z/`（RESULT 049cfe0b…）：EXEC 金额占比中位 14.8%（p25 10.6%/p75 18.8%）；我方合约全赢保守中位 $31/天（仿真中位 $100）；竞争者 k 中位 6 → 等速先验 14%，套利型 k 中位 2 → 33%（非实测）。**期望 ≈ $4–33/天 vs 节点 $16.8/天**：现合约单靠 EXEC 需速度优势才覆盖成本；HOOK 是最大增量。须如实报用户。
- **M3 复跑（00:30Z）** `/data2/liq-g2-m3-recall-20261016T001027Z`：可评估 16/53（37 缺状态）；寻优 24 次时诊断 15/16 找回；生产模式 15 UNSUPPORTED（税未证）；本地毛利对赢家有 2.5×–126× 高估（未核，视为模型误差）。一级新增**真钱套利前置**：报价准确度对账误差中位 ≤1% 且无 >10% 未解释离群 + 代币税实证齐，否则不发。已派 (a) 准确度对账 (b) 税证据 (c) 补 37 缺状态 (d) 影子事后 simulateV1 验证器（c2-liq，按 v3 从 agy2 起）。寻优默认 48→24 待下次代码迭代。
- **实盘影子首跑（10/16 00:26–01:14Z，实盘机 PID 2031668，已按"DIFF 三连"停机条件停，0 提交，未重启）**：29329 事件/98 候选/94 Profit 拒/**4 dirty would-send（固定 100k gas，未核，不计收益）**；**暖事件 recv→end p50 1.715 ms**（n=514）、冷事件 p50 22.9 ms/p99 832 ms（占 94%，主瓶颈）；DIFF 190/28135=0.675%，三连在块 89679692–694；节点健康（age≈1 s）；影子 CPU≈25%、RSS 57 MB、load 0.9。原件 AMD `/data2/liq-g2-stagec-stopped-20261016T011709Z/`（INDEX c4e69606…），汇总 `ops/c2/liq/REPORT-T324.md`。已派原作者影子 v2（DIFF 根因修复、冷读占比 <20%、RTT/drop 观测、迭代 24、重建 aarch64）；4 条 would-send 交 c2-liq 用 eth_simulateV1 核。
- **报价准确度（T313/T318 非作者审收）**：15 个历史同输入事件本地报价 vs 链上模拟输出误差中位 0、最大 0.003% → 前置 (a) 在该样本上满足；126× 赢家差的根因仍 UNKNOWN（疑为赢家金额/路线次优）。
- **影子 v2（02:45Z 交付，待非作者审后部署）** AMD `/data2/liq-g2-stagec-live-v2-20261016T0200Z/`，aarch64 包 `deliver/g2-live-shadow-pkg-aarch64-v3-20261016T0245Z/`（SHA256SUMS 1a254cd6…，bin 78a2b46d…；Mac 构建目录 `g2-live-aarch64-build-v2-20261016T0225Z/` 同）：calldata 修（V2 poolKey=abi.encode(uint24 feeBps)、maxBlockNumber=事件块+8、minProfit=gas+边际、minOut 10 bp）、gas=真实执行器 REVM gasUsed×1.3 入利润闸、EIP-7623/gasprice/BlockEnv 修、DIFF 取证包；旧 4 条 would-send 新闸 0/4（毛利 ~3.1e12 vs gas ~7.3e12 wei）。冷读无法靠缓存降到 <20%（每事件新账户/槽），批量化后批次 −80%。字节码测试用的是重编版合约（真实部署 runtime 14231 B 在 c2-liq T335 原件中，待转用）。
- **架构转向候选（一级判断，03:00Z）**：K1 只需"块 N−1 末"池状态 → "节点状态直读快路径"（newHeads(N−1) 后一次 batch 读宇宙池 → 搜索 → 发送），绕开全量执行与冷读；关键未知 = 节点导入时差。已派新 sonnet 做 v3（同程序内 8548 newHeads 测量 + nodestate 路径与 fullexec 并列，影子 only）。
- **影子 v3（03:25Z 交付）** AMD `/data2/liq-g2-stagec-v3-nodestate-20261016T0234Z/`，aarch64 包 `deliver/g2-live-shadow-pkg-aarch64-v3nodestate-20261016T0325Z/`（SHA256SUMS 89d56725…，bin ce33e21a…）：nodestate 快路径 + 8548 newHeads 测量 + slack 有界 + 取证 create_new + **真实部署 runtime adc63869 calldata 测试通过（逐 wei，gas≈259.4k）**；lib 94/0，回环 52/0。c2-liq 审后部署（测节点导入时差/RTT）。
- **重大缺口（03:30Z 发现）**：影子宇宙池只有夹具 2 个（V3 0x52e6…/V2 0x8803…）→ 首跑候选/would-send 全来自一对池，**would-send/天无代表性**。已派：c2-liq 建 `universe.json`（K1-7D/stage1c/R5，自家节点原证）；v3.1 作者做全量宇宙加载 + V3 多 tick + 启动预热 + 规模测试。
- **v3 实盘 212 s（04:12–04:16Z，短根 `/home/ubuntu/ohio_research/g3-20261016T040826Z`，因 fullexec DIFF 三连被外部监护停）——架构结论**：**feed→newHeads p50 −0.254 ms**（节点先于中继，n=2064）、nodestate batch RTT p50 0.59/p99 2.55 ms、head→batch_done 0.68 ms；fullexec p50 30 ms/冷 p99 332 ms。→ **K1 生产路径定为节点状态直读（≈1 ms）**，fullexec 降为对照/可关闭。阻断：nodestate 1152 事件全 discovery_unknown（转 v3.1 修）；监护规则改为影子模式下 DIFF 三连只标 fullexec 不可靠、不停进程。原件 Mac `codex-t2/c2liq/v3-short-approved-live-20261016T041234Z/`。首次启动曾因 UDS 路径 109>108 失败（改短根解决）。
- 阶段 C aarch64 最终包：`deliver/g2-live-shadow-pkg-aarch64-20261016T001000Z/`（SHA256SUMS 6cd005f3…，bin b2916fca…）；原语因 c_char ABI 一行修由 4318178e→6562f431（一级批准，两侧 0 差）；等非作者审后由 c2-liq 部署，起跑前报一级。

## 4. Base 进度
- 方案 A 实现：第三档 sonnet 分支 `t1/scheme-a-t250-sonnet-20261015T200623Z`（工作树 `wt-t1-scheme-a-t250-sonnet-20261015T200623Z`）：b5531ab96→fix1 95d456a18→fix2 cf73eb9bc→fix3 1ed7b354a；一级重跑 112/0/0/0 网络 0。fix2 非作者审 ACCEPT；fix3 待非作者审。
- 关键：报价上限只由**真实客户端对象**决定（公共 ≤2、付费 ≤12），公共 1 rps 下报价不可达 6 s → 实际只走付费路由 1.4 rps；付费端点 EIP-1898 实测通过、RTT max 0.042 s；49 地址 codehash 经付费 EXTCODEHASH 批量取得（B=L）。

## 5. 工作模式教训（本会话）
1. 出 level1 前必须读完资格绑定的**全部构造代码**（漏 :671 导致 14→18 键返工）。
2. 延迟一律 **release** 构建且注明 profile（debug 数字曾误判 13.6 ms 超标）。
3. 部署前先核**目标机架构**（aarch64）——应在派实盘交付前做。
4. 巡检重挂只用 run_in_background；勿与其他命令串联丢输出；勿重复挂同一行号。
5. 403 先看响应体：publicnode archive-token 403 ≠ IP 封。
7. **calldata 必须对真实部署合约验证**：G2 阶段 A/B/C 的"签名→桩 ACK"从未对真实合约跑过 calldata；首跑 4 条 would-send 用真实 ArbExecutorV3 模拟 4/4 回滚（V2 腿 poolKey 空 → `abi.decode(l.poolKey,(uint24))` 下溢），且实测 gas 27.6–30.3 万 vs 假设 10 万，按真实 gas 4 条全负利润（T326，`wt-liq-four-would-real-simulation-20261016T014008Z/evidence-*/`）。已并入影子 v2 必修；此前 would-send 一律作废。
6. 子代理交付一律抽核（重跑测试、核 SHA、核关键源码），本会话靠此发现 FIXED-DRIVER 批准根依赖等问题。
