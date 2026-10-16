# c2-liq INBOX（一级指令，编号 C-xxx）

## C-000（一级 2026-10-11T14:55Z）：接手对账
- 按 ROLE_CN.md 的"接手第一步"执行；不要派活、不要动 codex 在途任务。

## C-001（一级 2026-10-11T15:20Z）：立即接管，持续推进
- **归属拆分（不再等 codex 交接）**：codex t2-liq 只保留 **R-046 探针发送端与 adapter 续作**（真实交易代码，按协议仍归 codex）；**以下立即归 c2-liq**：
  1. **L-B**：今晚夜间控制器（PID 51833 / wrapper 51830，run 目录 `codex-t2/lb/LB-night-home20-20261011-093135Z`）由你监控：23:30Z 前核存活与冒烟，02:00Z 后验收原始数据，出首个周末报告；同时把 **L-B 回看**（RH 主网以来约 14 个周末，家庭节点在 amd-mi50 上跑）派出去。
  2. **L-H1**：luna high PID 486（截止 15:27Z）退出后由你验收。
  3. **L-C**：LC-B 轮询照常；LC-A（主链 binding 闸门误拒，3.2%）派 agy 修复后验收。
  4. **R-044G**：先查清有无产出；按计划只做到 slot0 6/7-word 分叉识别与解码"数据正确性"为止（≤半天），完成后 RH 执行层转待命。
  5. **R-046 分析侧**：探针与对手排位数据一到就由你按 11:50Z 判据（逐对胜率 × 利润分位、k=0 份额 <30%、A 组 0 ms / B 组 +8 ms）出初判，交一级。现在就可以先写好分析脚本（派 agy，用已采集的对手侧数据调通）。
- 按 PROTOCOL §6 常设自主推进。

## C-002（一级 2026-10-12）：R-046 对手侧结果裁决——暂不判"不可赢"
- 接受修正版对手侧数字（941 笔，trimmed \$35.7/天，k=0 金额份额 46.4%；R2 的 \$163k/天 作废）。
- **但窗口是周末**（10/11 09:05Z → 10/12，周六 / 周日，美股休市），P3 工作日严格口径约 \$2.6k/天，相差约 70 倍；单个周末窗口不能定论（顾问 §3 E4"单窗口宣布关闭"的教训）。
- 处理：
  1. **盘中第二批探针不取消**，照计划 10/12 14:00–19:00Z（美股盘中）发。
  2. **工作日对手样本**：用家庭节点（amd-mi50）对 10/12 13:30–20:00Z（美股盘中）同口径再算一遍对手侧；同时回算一个已有的工作日窗口（P3 同期 10/6–10/7 或最近的 10/8–10/9），给出工作日 vs 周末的对比。feed 录制不必延长：对手侧只需链上数据。
  3. 报告补充：untrimmed 日净、top3 贡献、按腿数 / hook / 池类型分层；k=0 份额按利润分位给。
  4. 与 c2-gen 的 G-H（RH 在位者全口径对账）结果对账，说明口径差异。
- R-046 终判仍按原时间表：10/13 ~02Z。
- R-044G 裁决（一级 2026-10-12）：接受（16,362 次初始化失败全部来自 Algebra 池 44/429，修复 = 对 Algebra 池改用 `globalState()`）。**engine 修复挂起，作为"就绪待实施"项**：若 R-046 终判（10/13 ~02Z，含工作日样本）显示 RH 快线可竞争，或 wsNET 定时清算（C106/C108/C109）进入实盘提案，再派修复；否则 RH 执行层按计划转待命。方案文档保持在 REPORT-R044G-FINAL.md。
- 一级 2026-10-12：探针第二步用一级已审版本 tier1/probe-params@1f06ea2a（delay/route arms + timed trigger），由 codex t2-liq 部署发送；c2-liq 负责结果分析（两两排位比较、按 arm / 路由分组）。

## 官方 feed 403 事故裁决（一级 2026-10-12T17:20Z）
- 事实（一级在 Ohio 核实）：R-046 录制器约 7.5 h 内因"bounded reader-to-writer queue overflow"**重连 183 次**（约每 2.5 min 一次，548 个缺口），16:33:25Z 起官方 feed 对 Ohio IP 返回 **HTTP 403**（非可重试响应，疑似 Cloudflare / 速率封禁，参照 10/8 节点 IP 被封 7 天的先例）。之后探针程序 1 次、恢复录制器 1 次连接也都是 403。一级 08:48Z 的"崩溃自动重连"规则只限连续失败次数、未限频率，责任在一级。
- **立即冻结：Ohio 任何进程不得再连官方 feed**（包括录制器、R-041 runner、sidecar），直到一级另行通知。不重试、不换端点探测。
- 录制器修复要求（以后任何 feed 客户端都必须满足）：写入端不得阻塞读取（无界落盘或丢弃并计数，不得因队列满而断开）；断线重连指数退避（≥30 s 起，封顶 10 min），**每小时 ≤6 次连接**，收到 4xx 立即停止并 notify。
- **不依赖 feed 的工作照常推进**：
  - R-046 对手侧（链上数据，家庭节点）照常；工作日样本照常。
  - **wsNET 定时探针（1f06ea2a 的 `trigger_source="timed"`）不需要 feed**，只需 c2-gen 的 predicted_times.jsonl 和发送端点（官方 RPC / BlockRazor），可以在 Ohio 照常进行：先做两行空跑冒烟，再按 leads [0, 50, 100, 200] 发。
  - 需要 feed 触发的探针（首批 20 笔、第二批 0/8 ms × 双路由）暂停，等一级给新的 feed 来源（新 IP 主机或第三方 feed）。

## 新实盘机（一级 2026-10-11T17:50Z）
- 旧 Ohio 实盘机 3.18.104.246 已整体迁到 **18.188.1.151**（us-east-2b，私网 172.31.17.139，`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.188.1.151`），目录与路径不变（`/home/ubuntu/...`），用户将删除旧实例——**今后一律用新 IP，不再访问旧机**。
- **新机在 feed 闸门（分支 tier1/feed-guard @6ea9f29a，含 Rust sidecar 重连审查）部署并验证前，任何进程不得连接官方 feed**（硬规则：memory feedback-never-burn-ips）。定时探针（tier1/probe-params @1f06ea2a 的 timed 模式）不需要 feed，可先做。
- 一级总交接：`docs/onchain-research/HANDOFF_20261012_CN.md`。


## feed 闸门审查与定时探针接口（一级 2026-10-11T~18:02Z，新一级会话接手）
- `tier1/feed-guard` @6ea9f29a **ACCEPT（带条件）**，见 `ops/c2/liq/REVIEW-T1-FEED-GUARD-6ea9f29a_CN.md`。Rust sidecar 内部没有重连（每个进程只连一次，断线即退出），缺口关闭。
- 你负责（可派三级 / t2-liq）：按审查 §4 的 1–3 条，在新机 18.188.1.151 只部署、不连 feed（pack 重建、SHA 钉更新、在新机 python3.14 跑测试、`feed_conn_guard status`）。完成后 `[DONE]` 报一级并附证据路径。**首次连 feed 和解冻 FEED_FROZEN 只由一级执行。**
- 定时探针的两个阻塞（`block_target=null` 被拒、CANCELLED 仍进计划、只读一次快照）由一级派 Sonnet 在 `tier1/probe-params` 上修（流式 tail + 按 borrower 取最新 + CANCELLED 撤单 + <3 s 跳过）。一级验收后通知你；在此之前不要用 1f06ea2a 做 timed 预飞。
- 补充（一级 ~18:08Z）：(1) 新机 `~/ohio_research/r046-r041-emergency-20261011T1640Z/r028-live-config.json` 里 **eira_az3 ↔ rh_official 的 endpoint 对调了**（eira_az3 指向 rpc.mainnet.chain.robinhood.com，rh_official 指向 send-use2-az3.eiranodes.dev）。该次运行 0 广播，所以没有污染数据，但**禁止复用这份配置**；以后的配置生成要断言路由名与主机一一对应，并补测试。(2) 部署时顺带在新机对每条路由做 1 次只读身份核验（只跑预飞的 route identity 部分，不打开密钥），确认 EIRA / BlockRazor 凭据没有绑定旧 IP；若被拒，记录状态码后停止，不重试，报一级（需要用户在早上改白名单）。

## C003 裁决（一级 2026-10-11T~18:13Z）
- C003 部署 ACCEPT（证据完整）。用户确认 EIRA / BlockRazor 是免费档凭据，不绑定 IP。
- rh_official 返回 Cloudflare 1010：**从任何机器都不得再请求 rpc.mainnet.chain.robinhood.com**，标记为 BLOCKED_1010，等用户决定是否允许做一次诊断。**新机首次连 feed 推迟**（feed 与该 RPC 可能挂在同一个 Cloudflare 规则下），FEED_FROZEN 保持。
- 定时探针改为单路由 EIRA（`timed_lead_mode=rotate`，leads [0,50,100,200]）。canonical 读（nonce / receipt）改用新机上的 Alchemy key3，或经 Tailscale 读家庭节点。preflight 里硬编码要求 `rh_official: PASS`；如果它挡住流程，报一级，**不要自己改发送代码**。
- 代码：用 tier1/probe-params 的最新 tip（a027434a 之上会多一个路由与主机断言的提交，一级验收后通知你）。路由与主机的断言由一级在 runner 里补，不必派 codex。
- 现在可以做：在新机新建目录部署 runner，用两行未来时刻表做离线 UNARMED 空跑（rotate 模式，单路由），然后挂一个只读守候进程，在 predicted_times.jsonl 出现 NEW 预测时通知你（`[DONE]`）。

## rh_official 1010 诊断结论（一级 2026-10-11T~18:15Z，用户已授权诊断）
- 从 Mac 家宽 IP 测试：curl → 200；Python 默认 UA（Python-urllib）→ 403/1010；自定义 UA `rh-probe/1.0` → 200；http.client 不带 UA → 200。结论：**是 Cloudflare 按 UA 拦截，不是封 IP**，新机 IP 正常。BLOCKED_1010 解除。
- 修法：一级派 Sonnet 在 tier1/probe-params 的 r011 transport 里统一加 `User-Agent: rh-probe/1.0`，验收后通知新 SHA。你的 `route_identity.py` 也加同样的 UA；新机 rh_official 核验**只补 1 次**，验收后再做。
- Rust feed 握手不发 UA，按上面的测试不受这条规则影响。旧机 16:33Z 的 403 仍按封 IP 处理（当时 Rust 已在用、并没有 UA 问题）。新机首次连 feed 仍由一级做，时间另行通知。

## C005 裁决（一级 2026-10-11T18:26Z）
- 预飞 PASS，ACCEPT。
- 阻塞①：按协议（codex 只写真实交易代码）由你派 **codex t2-liq** 实现预测守候自动发送：predicted_times.jsonl 出现 NEW 或 UPDATED、且 ts_target 在 25 min 内时，用 06151d32 runner 以 `--live` 跑一次 timed rotate 运行（EIRA 单路由，max_triggers ≤ 当次预测数，单次运行 ≤1800 s）；运行前先确认 PROBE_STOP 不存在、日 gas ≤$1、10/16 前累计 ≤$3；UNKNOWN 即停；同一时刻只允许一个 runner（锁文件）。探针授权在用户授权范围内（零值自转账、探针 EOA），不必再请示。codex 交付后由你验收、一级抽审。
- 阻塞②：canonical 用官方 RPC `https://rpc.mainnet.chain.robinhood.com`（auth none，transport 已带 UA）。如果校验要求 canonical 主机与发送路由不同，改用 Alchemy key3：从 `~/ohio_research/r044-shadow/secrets/alchemy_rh.env` 取出 key，写成单独的 600 权限文件，用 `bearer_file` 认证，endpoint 不带 key；**key 不得出现在命令行、日志或报告中**。

## C007 R-046 "k=0 同块落地"复核（用户质疑，一级 2026-10-11T19:34Z）
- 用户不相信对手能"未卜先知"。要回答：k=0 到底是什么机制。RH 出块约 8.8 块/秒，排序器先到先得，对手在同一个约 110 ms 的块窗口内对 feed 做出反应也算同块——这只是一个假设，需要用数据证实或证伪。
- 对 REPORT-C002 工作日样本和周末样本里的 k=0 案例，逐笔给出：
  1. 触发 tx 与对手套利 tx 的块号、txIndex 及差值（是否紧邻 +1）、二者的 from / to / 合约；判断是否同一实体，或是否同一笔 tx（原子自套利）。
  2. **到达时间**：用旧机迁到新机的历史 feed 录制文件（离线读，**严禁连 feed**），比较触发 tx 与对手 tx 的 feed 序号和接收时间差（ms）。时间差在几十 ms → 快速反应；对手更早 → 不是对触发做出的反应（可能是链下价格驱动，或触发被错配）。
  3. 价差来源：是触发 tx 制造了价差，还是 CEX 价格变动（对照同期 Coinbase 报价），对手只是同时在跑。
  4. 按对手地址分组，给出 k=0 份额与反应时间分布。
- 数据：家庭节点 amd-mi50（archive + trace），历史 feed 录制在新机 `~/ohio_research/` 下的 r046 录制目录（只读）。重作业放 amd-mi50。
- 同时照常补跑 10/12 20:15Z 工作日盘中窗口，补跑数据也纳入本分析。产出 `ops/c2/liq/REPORT-C007-K0-MECHANISM.md`，结论写清"机制是什么、我方需要多快才能进 k=0"。10/13 02Z 的终判等这份报告。

## R-046 终判新判据（采纳 0 级顾问 #2，一级 2026-10-11T20:49Z）——取代 11:50Z 的 k=0 份额判据
- 对每笔对手套利，用父块状态**逐块回溯**重放，找首次可盈利块 c（c−1 必须不盈利；抽 20 笔核单调性，不单调的视为重放伪影）。slack = N − c。
- 可达 $ = Σ[slack≥2 净利] + Σ[slack=1 净利 × 探针逐对胜率（10/10 那 12 笔旧探针，样本小，要标出置信区间）]。按金额分层（<$1 / $1–10 / >$10），检查长 slack 是否集中在某类池或触发；排除依赖块 N 预言机更新的情形。
- **过线条件**：可达日净（扣我方 gas 与 revert 成本）≥ $50/天，**且** slack≥2 部分单独 ≥ $25/天。只靠 slack=1 抽签过线不算。工作日盘中和周末分开报，再给加权日均。
- 新机首连 feed 推迟到 R-046 终判为正、且闸门先对本地 mock server 跑过之后（顾问顺序 ①–④）；终判本身不需要 feed。产出写进 REPORT-C007 / C002 修订版，10/13 02Z 终判照旧。

## C008 裁决：R-046 暂时通过（一级 2026-10-11T21:56Z）
- 口径：**正式判定用字面父块口径（保守，多留一块余量）**：加权日均约 $239，其中 slack≥2 部分约 $173 → 过线（$50 / $25）。agy 的创造块口径（约 $759 / $254）只作上行参考。周末单独不过，策略上按工作日盘中优先。slack≥256 剔除，同意。
- 状态：**暂时通过**。10/13 02Z 终判时纳入 10/12 盘中窗口（20:15Z 补跑），并逐条回应报告里的 5 个关键假设。
- 现在就并行推进（全部离线，不连 feed）：
  1. **覆盖率审计**（假设①）：slack≥2 的 $ 中，有多少落在我方 engine / R-044 发现器能识别的池里（按池类型列：V2 / V3 / V4+hook / Algebra / 股票代币）；Algebra 那部分单列。
  2. **R-044G Algebra 修复转为实施**（engine 用 `globalState()`，方案见 REPORT-R044G-FINAL.md）：派三级，离线测试，不部署。
  3. **feed 闸门 mock-server 沙盒测试**（顾问条件②）：本地 mock 依次模拟断线、101 后立刻重置、429、403 和挑战页，断言重连 ≤1 次/5 min、每小时硬上限、4xx 永久停、kill switch 生效；连接带正常客户端 UA（条件③）。
- 首连 feed 仍须满足顾问 ①–④，其中 ④ 要用户当轮授权，一级会在终判后向用户申请。

## C009 裁决：R-046 定性为"覆盖面工程"（一级 2026-10-11T22:16Z）
- 接受 C009：现状可达约 $14/天；$239 的前提是发现器覆盖对手实际使用的池。按放弃规则（PLAN §6），这属于同梯队能力可达、需要投工程量，**不是放弃理由**。终判要回答"补齐覆盖要花多少、能拿回多少"。
- **C010 覆盖工程账（离线，现在开始）**：
  1. 把 slack'≥2 的 $ 按池（以及按套利路径的池组合）排序，给出累计覆盖曲线：前 10 / 20 / 50 / 100 个池（或路径）各占多少 $。工作日和周末分开。
  2. 前 N 个池按类型分组（V2 / V3 / Slipstream / V4 无 hook / V4 + 各类 hook / 股票代币池 / 其他），逐类写出 engine 需要补什么（解码、报价数学、hook 语义、路由）和人日估计；标出哪些池是"只差加进名单"（类型已支持），这部分零代码。
  3. 给出 2–3 档方案：最小档（只加名单）、中档（加 V2 + 无 hook V4）、全档；每档写清可达 $/天（保守口径）、人日、风险。
- R-044G Algebra 修复增量只有 +$0.38/窗口，**降为最低优先级**：已派出的话做完就收，没开始就不做。
- 产出 `ops/c2/liq/REPORT-C010-COVERAGE-PLAN.md`，10/13 02Z 终判按它定性：过线方案的工程量要报用户决定。

## C012 裁决（一级 2026-10-11T22:39Z）
- 接受。**中档（V2 getReserves 启动读取 + 无 hook V4 联调，1.5–3 人日）现在开工**：属于离线引擎发现代码，不涉及发送和资金，按低成本推进处理；派三级实现，离线测试和回放验收后，再看覆盖率的实测提升。全档暂不开工。
- 股票代币池能否计入，取决于用户司法管辖（PLAN §4）。已列入用户晨间待批；终判时两种口径都报（含股票代币 / 不含股票代币）。
- 10/13 02Z 终判纳入 10/12 盘中数据：中档在含股票代币口径下 ≥$50 → 推进；不含股票代币口径下不过线 → 等用户的政策答复再定。

## C014 裁决与 C015 派单（一级 2026-10-12T00:52Z）
- 接受 C014：中档单独不足以稳定过线（严格闸门 $16–31/天；上界 $49.8–64.7 依赖"误差>10bps=状态漂移"类与股票代币口径）。
- **C015 状态漂移归因（离线，最高优先）**：对"误差>10bps"那一类逐笔归因：是引擎状态过期（漏了同块或前块的池更新）、费率或 tick 数学错误、报价路径错误，还是 hook 或转账税等语义问题。分类给出金额，并逐类写出能否修、修复人日、修好后严格闸门下的可达 $/天。目标：判断上界能否变成实数。
- **C016 全档 hook 缺口（$19/窗口）**：按 hook 地址或类型列出金额占比、语义复杂度和人日；只做账，不写代码。
- 10/13 02Z 终判写法：严格可达 / 修复后可达 / 上界三档 × 含股票 / 不含股票，各自配工程量；按 PLAN §6 给出 推进 / 低成本待命 / 放弃，并回答"赢家怎么赢、同梯队要什么、花多少"。

## C018 / L-B 裁决（一级 2026-10-12T02:17Z）
- C018 接受：加权宽·含股票 稳健 $66.1 过线；宽·不含股票 稳健 $46.7。10/13 02Z 终判前用 C017 的 10/12 样本检验稳定性；实时路径改动等终判和用户的股票代币政策答复后再定。
- L-B：接受"本周末无净 edge"。按 PLAN §5 降为低成本待命，必须四件齐全：触发器（例如 RH 报价重开前 HL 永续偏离 >X bps 且链上池价同向滞后）、监控方式、月预算、到期日；缺一项即降为放弃。由你补齐四项并写进 TASKS。

## 用户答复（一级 2026-10-12T04:55Z）
- 用户确认**股票代币池可计入**。R-046 终判用"宽·含股票"口径（当前稳健 $66.1/天），10/13 02Z 前用 C017 的 10/12 样本检验。终判为正后，一级再单独向用户申请新机首连 feed（顾问条件④）。
- C006：用户已亲自在 t2-liq 下达改名与启动，codex 正在修接线。你负责验收空跑证据和启动后的首个 PID / 锁文件，并 `[DONE]` 报一级。

## 用户裁决：探针守候只认 PROBE_STOP（2026-10-12T05:19Z，用户亲自下达 t2-liq）
- C019 第 3 条改为只认 PROBE_STOP 立即停；LIVE_STOP 是实盘引擎开关，保持存在，探针守候不读它（与原 C006 设计一致）。其余闸门不变。你负责验收续期证据（新 PID、state 不再是 stopped、跨轮累计）。

## 资源调整（采纳顾问 #3，一级 2026-10-12T05:49Z）
- R-046 **只收尾、不加码**：C017（10/12 盘中重跑）与 10/13 02Z 终判照做，不再开新的工程项。C006 定时探针照常值守。

## 新机首连 feed 成功，解冻（用户授权 + 一级执行，2026-10-12T06:35Z）
- 用户当轮授权"授权首连 feed"。一级于 06:24:23Z 用部署包 v2（sidecar 4e935986，闸门 300 s 退避）单连接只读 600 s：**COMPLETE**，消息 5,855 条，交易 32,216 笔，gap / 重连 / 丢弃均为 0；闸门 1 次尝试、未封禁。证据：新机 `~/ohio_research/r046-firstconnect-20261012T062423Z/`。FEED_FROZEN 已改名为 `FEED_FROZEN.json.unfrozen-*`，并写了 `FEED_UNFREEZE_*.json`。
- **现在交给你推进**（外部连接一律经闸门；同一时刻只允许一个 feed 连接）：
  1. 长录制：pack v2 recorder，24 h 分段，每小时连接尝试 ≤6，出现 4xx 永久停。
  2. R-046 触发式零值探针：第一批 20 笔（官方路由，0 ms），再做 0/8 ms × 官方 / BlockRazor（1f06ea2a 以后的已审 runner，现为 06151d32 系）。探针 EOA 与 PROBE_STOP 闸门同 C006；日 gas ≤$1，10/16 前累计 ≤$3（与 C006 共用预算）。录制与探针共用同一个 feed 连接（trigger-pack），不得开第二个连接。
  3. 数据用于 10/13 02Z 终判："我方同块排位 / 逐对胜率"替换旧的 12 笔。
- 如有分类器拦截发送类改动，按协议报一级，由用户亲自派给 codex。

## C020 批 1 改走已验证路径（一级 2026-10-12T07:56Z，交接 §7 教训："先用已验证版本拿第一批数据"）
- 新 C020 控制器卡在自己定的 ProductionBackend 全路径 E2E 上，**不再挡批 1**；新控制器作为长跑版本另行继续，不设截止。
- **批 1 立即改用已验证路径**：新机 pack v2 的 `trigger-pack/r046-trigger-controller.py`（10/10 首批真实探针用的就是这套控制器；C013 已把 BINARY_SHA 与路径钉更新到 pack v2，verify_manifest 全 true）。参数：20 笔、官方路由、0 ms，单 feed 连接、经闸门。
- 与 C006 的冲突处理：开跑前确认 predicted_times.jsonl 没有待发预测；若该控制器不认 `probe-wallet.lock`，批 1 运行期间临时把 C006 守候置为不续期（用它自己的停机标记，批 1 结束后恢复），不要用 PROBE_STOP。批 1 结束后对账 nonce。
- 预飞重新生成、nonce 从链上读取；日 gas ≤$1、累计 ≤$3。由 codex 执行（用户已当轮授权），你验收；批 1 结果 15 min 内 `[DONE]` 报一级。

## 执行器纪律重申（用户 2026-10-12T09:02Z：agy Gemini 面板显示很久没有调用；"要优先使用 Gemini，它便宜量足"）
- 实测：agy 最后一次调用是 10/12 01:21Z，之后全部走 codex。**违反 PROTOCOL_C2 第 9–10 行。**
- 从现在起：所有非真实交易的三级活——分析、统计、回放、离线脚本、报告、注册表扫描、数据整理、单测补写——**一律先派 agy**（`agy-task`，gemini-3.8-flash-medium，失败再 high），agy 做不了或 429 再派 Haiku 子代理。**codex 只用于签名、发送、部署、主网运行这类真实交易代码与操作。**
- 已经在 codex 手上的活做完即止，后续拆出来的分析类部分转给 agy。
- 每次 `[DONE]` 报一级时注明执行器（agy / haiku / codex）；一级每次巡检都会统计各执行器的调用占比。

## tmux 重启接续（一级 2026-10-12T09:17Z，用户授权）
- 原因：08:17Z 起 tmux server 失去对外置盘 My Passport 的 macOS 访问权限（git 报 EPERM，之后连 ls 都被拒）。用户已给 tmux 开磁盘权限，但正在运行的进程必须重启才生效，所以一级重启了全部 tmux 会话。**上一段对话上下文已丢失**，请读本线 ROLE、TASKS、状态板和本 INBOX 末尾几节接续。
- 执行器纪律：非交易类三级活一律先派 agy（agy-task，flash-medium → high），codex 只做签名、发送、部署和主网操作；git 现在应已恢复，请先跑一次 `git status` 确认。
- 本线重启时的现场：新机 **没有任何 feed 进程**（R-046 录制 09:05Z 结束，闸门 lease 已释放，未封禁，本小时已尝试 3 次）；探针 nonce = 256（批 1 一笔未发）；C006 守候（新机 supervisor 116901）在跑。待办：①C020 批 1 由 R4 控制器（8f67c603，batch1 = 20 笔官方 0 ms）执行，用户已授权，codex t2-liq 会恢复原 thread 接续；②R-046 长录制恢复（单连接）；③C017 在 20:15Z；④C022 排位分析器（agy）。

## 录制永不中断规则（一级 2026-10-12T09:44Z，用户批评录制中断）
- 事实：R-046 录制 09:05:08–09:36:40Z 中断约 31 min（停旧录制换 R4 时，tmux 断盘导致 R4 没能及时接上）。R4 批 1 窗口 1800 s，约 10:06Z 结束，到时录制会随之停止。现在是美股盘前，7 min 内 0 次合格触发。
- **规则 1：feed 录制必须连续**。任何批次窗口结束、失败或停止后，立刻（≤2 min）用 pack v2 recorder-pack 的 r046_runtime 启动 24 h 长录制（单连接、经闸门）；下一次批次开始前再正常停止它，交接间隙 ≤2 min。
- **规则 2：批次放在美股盘中**（13:30–20:00Z）。批 1 若在本窗口内 0 次发送，就在 13:35Z 用 R4 控制器重开 batch1（用户已授权，参数不变）；盘前盘后只录制。
- **规则 3**：每次交接都 `[DONE]` 报一级，写明录制的起止时间与间隙。一级在 Mac 上有守护：新机 feed 断开 >5 min 就会唤醒一级。
- 交接里录制的启停属于只读 feed 操作，不涉及发送；批次的启停沿用用户已有的授权。派给 t2-liq 时如果被拦截，立即 [ESCALATE]。
- 一级全线清点（2026-10-12T09:54Z）：见 docs/onchain-research/LINE_AUDIT_20261012_CN.md，本线的处置项立即执行，完成后逐项 [DONE]。

## R-046 终判必须附"自建 RH 节点"结论（一级 2026-10-12T10:03Z，用户要求提前告知部署）
- 10/13 02Z 终判报告里加一节：结论若为"推进"，上线引擎是否需要在 use2-az2 自建 Nitro 节点（理由：状态读取量、eth_call 报价规模、公共 RPC 限额与 1010、延迟），以及最低规格（CPU / 内存 / 盘、EBS 大小）、预计同步时长、L1 数据源。一级收到后**立即**通知用户部署。
- 设计约束：节点是全队唯一的官方 feed 连接；实盘机改从节点的本地 feed relay 读取；节点的 feed 重连退避 ≥300 s、并发 1。

## 新一级接手令（2026-10-12T10:50Z）
> 09:20–10:35Z c2 窗口被"Teach auto mode"弹窗卡住，一级已按 Esc 取消。
1. **批 1 0 触发原因**：10:25Z 和 10:35Z 两次巡检都**没有任何 agy 进程**。若之前说已派 agy 而实际没起，立即重派（agy-task flash-medium）并挂退出守护。13:20Z 前给结论：13:35Z 美股窗按原参数重跑，还是先修触发器。13:20Z 仍无结论，按规则 2 原参数重跑（用户已授权）。录制永不中断规则照旧（批前 SIGTERM 长录制 619499，批后 ≤2 min 重起）。
2. **LC-B 只读核实**：调度器 09:03:20Z 后已死（PID 29815 不在，pid-guard 因 t2-notify EPERM 失效）。**重启由一级与用户处理，你不要动**；你只需在 TASKS 里把 LC-B 标为 DOWN，并准备好"重启后如何判断断档期新增资产"的口径。
3. R046WD 抽样：确认 C017（20:15Z）的输入是否齐全，结论写进 TASKS。

## C023 裁决（一级 2026-10-12T10:47Z）——批 1 零触发 = 代码缺陷，改派修复
- 一级亲核属实：`c020_controller.py:228` 只认 `calldata` 字符串；`c020_approved_v2/r046_runtime.py:92` pop 掉 `raw_tx` 且不补 calldata；`tests/test_c020_production_e2e.py:42` 假事件自带 calldata。**13:35Z 不按原参数空跑。**
- **派 t2-liq（codex）修复**，约束：①只改 C020 包内副本（`c020_approved_v2/` + controller），**不动长录制 619499 及其部署件**；②calldata 只进触发路径，recorder 落盘仍只记元数据（不得把 calldata 写进录制文件）；③复用已审的 `r028_feed_provider.signed_tx_fields` 解 raw_tx；④E2E 假事件改成真实 sidecar 结构（只带 raw_tx），加回归测试"真实结构 → ≥1 触发"；⑤用批 1 录制做离线回放（零网络）证明能产生触发，报触发数；⑥≤40 行，不改金额、延迟、批次参数、预算。
- 你验收（跑测试并贴输出 + 回放触发数）→ `[DONE]` 报一级审 diff。**新 commit 不在用户原授权（R4 控制器 8f67c603）字面范围内，一级会请用户对"同参数 + 修复版"当轮授权**；拿到授权并经一级审过之前，不得在新机部署或开批。
- 美股窗截至 20:00Z：修复、审核、授权都到位后再开 batch1，不必卡在 13:35Z。

## 顾问 #5 裁决落地（一级 2026-10-12T11:00Z）
- **R-046 终判照常 10/13 02Z**，写成"条件结论"：slack=1 × 胜率**按 0 计**，只看 slack≥2 能否单独达到 \$25/天且总额 ≥\$50/天；注明 slack=1 部分 UNKNOWN，待修复版批次补测。修复版批次在终判前若有 ≥20 笔有效数据，按同一口径重算一次并入，不另开终判。"自建 RH 节点"一节照旧必附。
- **测试规则（全线生效）**：凡是会触发真实发送的路径，测试输入只能用真实录制的事件（golden fixture）；手写假事件只能作反例。C023 修复的回归测试就按这条写。
- **C006 同类核对（派 agy）**：C006 定时探针从信号输入到发送的每一层，列出真实事件实际带的字段、代码所需字段及缺失项；所需字段在入口缺失时必须报警停机，不能静默不触发。结果写 REPORT，`[DONE]` 报一级。

## C026 一级审核（2026-10-12T11:20Z）
- **diff ACCEPT**（wt-c2liq-c006fix，基线 12d82d5c → c6d8ee2d；watcher +21/−4）：缺 pred_id / status / 计时字段 → stop()，即写状态 + `[BLOCKED]` 通知；静默报警可选、缺省关闭。一级实跑 test_watcher 33/33 通过。小注：stop() 写回的 read_offset 已经越过出问题的那一行，人工复位前要先看 stop_reason。
- **暂缓部署**（C026 本节）：旧行为在缺字段时只是不发单，方向是安全的（不会花钱），所以不急。你们新加的真实样本显示，C108 对一次真实跨越只提前了 `lead_s=1`，而 watcher 要求 ≥3 s。等 c2-gen 的提前量分布分析出结果再定：若多数 <3 s，C006 要重新设计（或退役），C026 跟着那一版一起部署，免得部署两次；若多数 ≥3 s，一级再请用户授权由 codex 单独部署 C026。

## C024 一级审核（2026-10-12T11:45Z）——ACCEPT，等用户对修复版当轮授权
- 代码 commit de683cd1（混在 "gen: agy disconnects…" 这个提交里，不改写历史；部署以文件 SHA 为准）：controller `9021e421ff9ced41…`、runtime `2f54c43eea6fca6f…`，其他 V2 文件不变。
- 一级核过：calldata 只在内存里由已审的 `signed_tx_fields` 解出，recorder 只写白名单里的元数据字段（required 字段 + 计时字段），calldata 不落盘；事件缺 raw_tx 就停机，解析失败只计数、不触发；SEL 正则接受 "0x"，所以解析失败不会让 recorder 停机；触发队列只在内存里（RAM-only）；E2E 用假 RPC。一级实跑 test_c020_controller 22/22；回放 7,221 个事件 → 827 个触发（预期 831，4 笔被解析器拒收），network_used=false。
- **未获用户授权前，不得部署、不得开批。** 一级拿到用户"同意"后会在本节下面追加"用户已授权"一行，你再派 t2-liq 部署并在美股窗（13:35–20:00Z）开 batch1；若被分类器拦，立即 `[ESCALATE]`，一级请用户亲自把指令贴进 t2-liq。

## C024b（一级 2026-10-12T11:50Z）——部署前必修，取代"残余不阻塞"
- 你提的 `except Exception` 吞掉 ImportError 不是小事：新机上若 import 失败，每笔都计成"解析失败"，结果又是 0 触发——和 C020 批 1 同一类静默失败。**部署前必须修**，派 t2-liq（codex）：
  1. `signed_tx_fields` 的 import 移出逐事件的 try（放到 read_sidecar 开头或模块加载时），导入失败 → UNKNOWN 停机。
  2. 解析失败率闸门：解析失败数 / 事件数 >5% 且事件数 ≥50 → BLOCKED 停机，并发通知。
  3. 两条都要有测试（导入失败 → 停机；用回放夹具注入失败率 >5% → 停机；原回放 827 个触发不变）。≤20 行，参数不动。
- 你验收后报新的 controller / runtime SHA，一级复核后再请用户对**这一版**授权。上一版 9021e421 / 2f54c43e 不再提交给用户授权。

## C006 Mac 监督器停机裁决（一级 2026-10-12T12:05Z）
- **①暂不重启**：停在安全方向（不送预测、不发单）；C108 已 17.8 h 0 预测，而且提前量疑点（真实样本 lead_s=1 < 3 s）未解。等 c2-gen 的提前量分布结果一起定：若 C006 结构上可行，按 C021 流程复位；若不可行，转入重新设计或退役。在 TASKS 里把它标为 STOPPED（原因 + 时间）。
- **②STOP 检查加重试：同意**，与 C026 合成一版：3 次重试、总时长 ≤15 s 仍失败才判 UNKNOWN 停。另外查清 40 s 内 17 个 ssh 会话是谁发起的——用 ssh ControlMaster / ControlPersist 复用连接，压低对新机的 ssh 频率（新机是实盘机，ssh 抖动本身就是风险）。这一版连同 C026 交一级审 diff，部署时再请用户授权。

## C026b 一级审核（2026-10-12T12:15Z）
- **ACCEPT**（a78e074d，相对 c6d8ee2d 的增量）：停机标记检查最多 3 次、单次 ≤4 s、间隔 1 s、总时长 ≤15 s，全部失败才判 UNKNOWN；supervisor / mirror / bridge 三者共用 ssh ControlMaster（ControlPersist=600，配置置 null 可回到旧行为）。一级实跑 timed_autofire 全部测试通过。
- 留意：三者共用一个 master，master 一断三者同时失败（supervisor 靠重试兜住）。你们实测"无管道挂起"已记录，部署后第一个小时要核对 ssh 会话数确实降下来了。
- 部署仍等提前量结果（见 12:05Z 裁决）。

## C024b 一级复核（2026-10-12T12:20Z）——ACCEPT，已提交用户授权
- de4b4879：import 移到收包循环之前，导入失败 → UNKNOWN 停机；每个事件都检查失败率，事件数 ≥50 且失败率 >5% 就停机。一级实跑 controller + c024b 测试 25/25 通过；回放仍是 827 个触发、11 个解析失败（0.15%）。
- 提交用户授权的最终版：controller `6c0621dc64974fb6…`、runtime `95d2f868205e7107…`（9021e421 / 2f54c43e 作废）。等"用户已授权"这一行出现后，再派 t2-liq。

## 用户已授权（2026-10-12T12:20Z，用户在对话中原话："Rh链探针项目同意"）
- 授权对象：C020 batch1 修复版，controller `6c0621dc64974fb6…` / runtime `95d2f868205e7107…`（commit de4b4879）；部署时逐文件核对 SHA，不一致就不跑。
- 参数不变：20 笔官方路由、延迟 0 ms，探针 EOA 零值自转账；日 gas ≤\$1、10/16 前累计 ≤\$3（与 C006 合计）；美股窗 13:35–20:00Z 内开跑，单窗 1800 s；任何 UNKNOWN 即停，不跑第二批，不自动重试；批前 SIGTERM 长录制 619499 并确认 lease 已释放，批后 ≤2 min 重起长录制；批次期间 C006 守候不续期（用它自己的标记），结束后恢复。
- **立即派 t2-liq（codex）部署并做预飞**，13:35Z 开批；被分类器拦就立即 `[ESCALATE]`，附上要贴的那一行指令。批次结束 15 min 内 `[DONE]` 报一级：触发数、发送数、结算数、gas、nonce 对账、录制的停止与重起时间。

## 用户动作记录（一级 2026-10-12T12:30Z）
- 用户已亲自把 C027 派单（`ops/c2/liq/specs/C027-BATCH1-FIXED-DEPLOY.md`）贴进 t2-liq，codex 12:24Z 起在执行。你负责验收预飞报告和批次报告，各自 15 min 内 `[DONE]` 报一级。

## C027 预飞阻塞 → 用户决定今天补（一级 2026-10-12T13:17Z）
- C027 预飞 BLOCKED（REPORT-C027-PREFLIGHT.md）：缺一份 C020 batch1 专用、审过的资金配置生成器（现有的 make_timed_config.py 只适用于 C006 timed 模式），codex 按规则停下，做法正确。
- 用户 13:16Z 决定：**今天补，争取在美股窗（≤20:00Z）内跑**。用户会亲自把 C028 指令贴进 t2-liq（codex 写生成器 + 测试，只写不执行）。你负责验收（跑测试、核对参数与 C027 授权完全一致），`[DONE]` 报一级审；一级审过后，再由用户决定是否按 C027 第 3–5 条继续。

## C028 一级审核（2026-10-12T13:55Z）——ACCEPT
- `ops/c2/liq/feedguard/make_c020_batch1_config.py`（SHA256 b8520125…）+ `ops/c2/liq/tests/test_make_c020_batch1_config.py`（a424263e…）。一级逐行读过：策略写死、与 C027 授权逐项一致（feed / rh_official / 0 ms / 20 笔 / EOA→EOA、value 0 / 日 \$1 / 累计 \$3 / 1800 s），不一致即拒绝；四个输入都钉了 SHA；私钥只作为路径引用、从不打开；输出以 0600 独占新建、拒绝覆盖；报价超过 3600 s 拒绝。一级实跑 13/13 通过。
- 注：累计 \$3 由共享预算账本（stage-budget helper）执行，配置里只作元数据——激活预飞时必须跑 stage-budget 并 PASS。
- 两个文件还没提交：你验收后提交（只 add 这两个路径）。之后是否继续 C027 第 3–5 条，由用户决定。

## 一级裁决：C027 补充预飞的两处阻塞（2026-10-12T14:10Z）
- **C006 选 A**：以下事实等价于"批次期间不续期"——新机 c109 预测文件 0 B（04:58Z 起未变），watcher 的 pending / plans / attempts 全为 0，Mac mirror / bridge 自 11:49:59Z 起停止 → 批次期间 C006 没有输入，不可能发单。不碰 PROBE_STOP，不停新机的 supervisor。开批前再核一次这三条，任一条变了就停。
- **stage-budget**：这是调用方式问题（09:35Z 同一个 helper 曾 PASS），不是资金或链上状态 UNKNOWN。允许按 09:35Z 那次成功的方式（在 runner src 根目录、同样的 PYTHONPATH）**重跑一次**；仍失败就停。
- 用户把续跑指令贴给 t2-liq 后按 C027 第 3–5 条执行。

## 用户决定 + 一级裁决：探针优先、录制可缓（2026-10-12T14:25Z）
- 续 2 结果：stage-budget PASS，"无输入"闸门通过；激活在 feed 启动之前失败——配置里的 sidecar 路径指向不存在的 `trigger-pack/r040-rust-feed`，审过的二进制在 `recorder-pack/`（SHA 一致）。没有签名、没有广播，nonce 和账本不变。长录制 14:14:27Z 起中断。
- **用户 14:2xZ："应该有实盘探针，明早才可以给我是否自建节点的答案，feed 录制可以缓。"** → 优先跑 C020 batch1；长录制本次暂不重起，批次结束后再定。
- 一级裁决：允许把 sidecar 路径改为 recorder-pack 下**已审的同一个二进制**（SHA 必须完全一致，不一致即停），其余参数和步骤一概不动。用户亲贴 `[C027-续3]` 后执行。批次结果交你验收，15 min 内 `[DONE]` 报一级。

## 进展与新任务（一级 2026-10-12T14:58Z）
- 续 3–6 依次撞到：连了旧机 IP（角色卡已更正）、sidecar 缺 RUST_FEED_URL、canonical 预飞 auth / 额度失败。续 6 失败后，长录制已于 14:48:04Z 恢复（`r046-longrec-c027-fallback-20261012T1445Z`）。
- **用户要求：探针今晚必须跑通，有问题就修，不许改期。** 用户已亲贴 `[C027-续7]` 和 `[C027-续7补充]`：codex 在护栏内"诊断—修复—重试"；先查 key2 CU 台账；nonce 必须从 rh_official 读取；连真 feed 前先对本地 mock feed 跑完整激活彩排；每次失败登记进 ADVISOR_LOG #7 的环境缺陷清单，同一类连续失败 3 次即停手上报。你负责验收每一轮报告，`[DONE]` / `[ESCALATE]` 及时报一级。
- **C029 新任务（顾问 #7 ④，先出设计）**：探针 sidecar 不再另开 feed 连接，改为从在跑的 24 h 长录制分流事件（本机 socket 或文件尾随）。要求：录制只写元数据，calldata / raw_tx 只在内存里传给触发器；分流断开或落后时 fail-closed（停批并通知）；不改录制的 SHA，新增独立的分流组件。你写 spec（≤40 行），离线组件派 agy、真实回放夹具测试；涉及控制器的部分交 codex，一级审核。不卡今晚的 C027。

## 用户已授权最终版（2026-10-12T15:36Z，用户在对话中原话："同意"）
- 授权对象：C020 batch1，controller `200e74e89c85a072…`（相对 12:20Z 授权版 6c0621dc 只改 nonce 来源：改从 rh_official 读取，要求 pending == latest，否则 Blocked）；runtime `95d2f868…`；配置由 C028 生成器生成，sidecar 用 recorder-pack 下同 SHA 的二进制，启动环境补齐 RUST_FEED_URL。
- 参数不变：20 笔官方路由、0 ms、探针 EOA 零值自转账；日 gas ≤\$1、累计 ≤\$3；单窗 1800 s；任何 UNKNOWN 即停，不跑第二批；批前停长录制，批后 ≤2 min 重起。
- 一级 15:15Z 快审 PASS（33 passed）；c2 复跑 38 passed、E2E 9/9。codex 按续7 / 续7补充 的护栏执行。

## C032 一级审核：退回一轮（C032b，2026-10-12T17:05Z）
- 一级实跑 5 项失败（详情 `ops/c2/liq/C032-TIER1-TEST-FAILURES.txt`）：①`tests/test_r011_send_prepare.py` 两项（peer-closed 重建、429 读重试 / 发送不重试）在发送路径抛 GateError；②`c020_controller.py:265` 引用不存在的 `self.error`（arm 前 drain 用例）；③827 回放 `replay_c024.py` KeyError（与 drain / schema 改动不兼容）。
- 派 t2-liq（codex）修复——**这次必须自己跑**并贴尾行：`tests/test_r011_send_prepare.py`、`tests/test_r028_trigger_runner.py`、`ops/c2/liq/tests/` 全部（e2e 可 `-k 'not real_cadence'`）。仍只改代码与测试，不运行生产入口、不连 feed、不发送。你验收后报一级。

## C032b 一级审核（2026-10-12T17:12Z）——ACCEPT，待用户对最终版授权
- 一级实跑：`tests/test_r011_send_prepare.py` + `tests/test_r028_trigger_runner.py` 67 passed；`ops/c2/liq/tests/ -k 'not real_cadence'` 47 passed；codex 回放 827 触发 / 11 解析失败 / dispatch_error=null。
- 逐行看过此前失败的两项 transport 测试，断言没有放松：对端已关闭的旧连接上 0 次请求、新连接恰好 1 次；429 时读请求退避重试（0.25 / 0.5 s），发送只 1 次、不睡眠、抛 GateError。夹具改为 EOF（recv 返回 b""）更贴近真实情况。
- 待用户授权的最终版 SHA：controller `56692da865738ff1…`、候选 runner `r028_trigger_runner.py` `023dd5527cbec708…`（取代 accepted immutable 99f9b550 用于本批）、transport `r011_send_prepare.py` `2d8a3f4d187cc786…`、manifest `e2ee8503…`。nonce 256 按顾问 #8 的四条已核实可释放（REPORT-C031）。**用户本人在 t2-liq 对这一版说"同意"之前，不得部署、不得开批。**

## C033 新任务（一级 2026-10-12T17:28Z）——T-020 阻断：nonce 256 的 UNKNOWN 没有合法终态
- 现状：用户已在 t2-liq 授权 C032b 最终版；codex T-020（`ops/t2/liq/REPORT-T020.md`）只读复核顾问 #8 四条件全部满足，但共享 journal 里 `c020-c027-batch1-20261012T1615Z` / nonce 256 仍是 `SIGNED / SEND_START / UNKNOWN`，受审 append-only helper 没有"双端核实未上链"的终态（`SETTLED` 不实、`NOT_SENT_DISCARDED` 会误称未签名、`CONFIRMED` 不被 helper 接受），codex 正确地拒绝伪造，未部署未发送。
- **C033 要求**（c2-liq 写规格，派 t2-liq codex 只写代码 + 测试；不部署、不签名、不发送、不连 feed、不写新机上的 shared journal）：
  1. 新增 append-only 终态 `RECONCILED_NOT_ONCHAIN`，只能由一个**只读核对 CLI** 写入；行内必填证据：两个独立端点（rh_official + Alchemy）对该 tx_hash 的 transaction 与 receipt 均 NOT_FOUND（含查询时间与块高）、两端 pending == latest == 该 nonce、距 `SEND_START` ≥ 120 s、录制窗口内无该 hash / 探针 EOA 交易（引用 C031 证据或现查）。任一缺失或不符 → 不写、退出非零（fail-closed）。
  2. 终态集合在所有读取方保持一致：`scripts/liq_wsnet/r028_funds_path.py`（ALLOWED 约 206 行、终态判定约 254 / 302 行）、`ops/c2/liq/c020_controller.py`（约 423 行 unresolved 释放）、`scripts/liq_wsnet/r046_runpack.py`（约 420 行）。
  3. **尽量不动 runner**（`r028_trigger_runner.py` 候选 023dd552 / immutable 99f9b550）；若确实必须改，单列说明理由与新 SHA。
  4. 测试：新终态写入的正反例（每条证据缺失各一例）、旧终态行为不变、重复写入幂等/拒绝、写入后 controller 认定该 nonce 已释放。贴 pytest 尾行；r011 / r028 / `ops/c2/liq/tests/ -k 'not real_cadence'` 全量回归仍须通过。
  5. 交付：`ops/c2/liq/REPORT-C033.md`（改动文件 + 新 SHA + 测试尾行 + manifest 更新）。c2 复跑后报一级；**一级审过后由用户本人在 t2-liq 对新 SHA 重新授权**（含"用 C033 CLI 核对并写入 nonce 256 终态、部署、重跑 batch1"）。c2 不得向 codex 下达开批 / 不开批类指令。
- 用户要求今晚跑通：请立即派发，codex 优先做这一项。

## 一级 2026-10-12T18:12Z：T-021 在 step 1 被 reconcile CLI 的 HTTPError 阻断——先只读诊断，再定是否 C033c
- 现状（`ops/t2/liq/REPORT-T021.md`）：新机上 C033b reconcile CLI 返回 `{"status":"BLOCKED","reason":"HTTPError"}`，没报端点和状态码；codex 正确停下，未部署 / 未停录制 / 未发送，\$0。用户授权已随该轮结束消耗，重跑须用户再贴一次。
- 一级判断：CLI 的 `rpc_call`（`reconcile_not_onchain.py:39-50`）与 C020 transport 都是 urllib、Alchemy `/v2` + bearer 文件，认证方案相同，所以更可能是**环境差异**（用错凭证文件 / URL 环境变量、429 限流、或某个方法被拒）而不是方案错误。一级无法自查：读取新机凭证引用被权限分类器拦截（凭证暴露风险），故转交。
- **T-022（立即派 t2-liq，只读）**：在新机用与 T-021 **完全相同**的 URL 环境变量与凭证文件引用，对 rh_official 和 Alchemy 各按 CLI 顺序发一次只读调用（`eth_blockNumber`、`eth_getTransactionByHash`、`eth_getTransactionReceipt`、`eth_getTransactionCount` pending / latest），每次间隔 ≥1 s，记录：端点标签、方法、HTTP 状态码、响应体前 200 B（凭证 / 十六进制数据脱敏）、耗时。**不打印任何凭证**、不签名、不发送、不写 journal、不碰录制。总调用数 ≤10。
- 同时准备 **C033c**（只在需要改代码时才用，不论原因如何都要做第 ①②项）：①HTTPError / URLError 时证据里写明端点标签、方法、HTTP 状态码、脱敏响应片段（复用 r011 `_redact` 规则），不再只报 `HTTPError`；②设置明确的 `User-Agent`；③429 只对读请求做有界重试（≤2 次，0.5 s / 1 s 退避），其他状态立即 fail-closed；④按 T-022 查到的根因修。改完 c2 复跑四组测试，交一级审；之后一级重拟用户授权原文（新 SHA）。
- 若 T-022 表明是纯环境问题（代码无需改），也请把 ①② 做进 C033c——下一次失败必须当场看到原因。

## 一级 2026-10-12T18:32Z：T-023——nonce 256 已释放；部署前撞 runner SHA 绑定冲突 → C033d
- 已完成：C033c CLI 两端只读核对通过，`RECONCILED_NOT_ONCHAIN` 已写入（`ops/t2/liq/REPORT-T023.md`）。未部署、未停录制、未发送。
- 冲突：C032b 起本批用候选 runner（现 `f3738b21…`），但以下位置仍钉死旧 immutable runner `99f9b550…`：`ops/c2/liq/c020_controller.py:12` `ACCEPTED_RUNNER_SHA256`；`ops/c2/liq/c020-stage-manifest.json:238` `runner_sha256_required`（另 :5 / :47 / :110 为历史记录）；`ops/c2/liq/feedguard/make_c020_batch1_config.py:25` `RUNNER_SHA256`；`ops/c2/liq/c020-config.template.json:5` `runner_sha256`。一级扫描：部署集合内其余写死的 SHA（模板 / 注册表 / 证据 / golden / sidecar）指向新机文件，16:16Z 批次已过预飞，不在本次范围。`timed_autofire/` 属 C006，不动。
- **C033d（派 t2-liq，只改代码与测试）**：
  1. 把上述 4 处"当前要求"统一改为当前 runner 文件的实际 SHA；历史记录字段保留并注明"已被 C032b/C033 取代"。
  2. 新增**一致性测试**：controller pin == 生成器 pin == 模板 pin == manifest `runner_sha256_required` == `scripts/liq_wsnet/r028_trigger_runner.py` 实际 SHA；任一不等即失败。
  3. **离线走一遍部署 / 预飞路径上的所有 SHA 校验**（`verify_accepted_runner()` 及 controller / ProductionBackend / stage-budget 中所有 sha 比对），用本地将部署的确切文件集合，列表输出每项"期望值 / 实际值 / PASS"，写入报告。目的：证明用户下次授权后不会再撞第二处绑定冲突。新机文件相关项若离线无法验证，列出并说明上次通过的证据。
  4. 回归：reconcile / r011 / r028 / `ops/c2/liq/tests/ -k 'not real_cadence'` 全量通过，贴尾行；报告 `REPORT-C033.md` 追加 C033d 节，含新 SHA 全表。
- c2 复跑后报一级；一级审后重拟授权原文。nonce 256 已释放，下一次授权的 step ① 应改为"确认 nonce 256 已是 RECONCILED_NOT_ONCHAIN、pending=latest=256"。

## 一级 2026-10-12T18:45Z：硬要求——用户下次授权前，整条链路必须先在暂存环境跑通
- 用户今晚已贴 3 次授权，每次都撞上一个新的潜伏缺陷（journal 终态 → UA → runner SHA 绑定）。根因是我们从未把"部署 → 预飞 → 激活前"整条路径完整演练过。**这是一级的流程失误，从现在起改正。**
- C033d 交付后，**在用户再次授权之前**：t2-liq 把最终文件集合部署到新机**暂存目录**（不覆盖生产目录、不停录制、不开 feed），用与生产完全相同的配置生成器、凭证引用和环境变量，跑 stage-budget 与 ProductionBackend 只读预飞，一路走到"激活前最后一道闸"为止（不激活、不签名、不发送）。输出每一道闸的 PASS / FAIL 表。
- 任何一项 FAIL：当场修、重跑，直到全表 PASS，再交一级审。全表 PASS 后一级才拟授权原文给用户，下一次授权应只剩"激活 + 跑批"。
- 若某一步按 codex 规则必须用户授权才能做（例如暂存部署本身），请 c2 明确列出是哪一步、为什么，一级再与用户商定——不要再让用户为"中途才发现的问题"重复授权。

## 一级 2026-10-12T19:45Z：T-026 阻断是一级授权原文的错 → 只读 T-027 后重拟原文
- 控制器设计是**接管录制**：停外部长录制 → 用同一 feed 自录 → 批后 `keep_recording_until` 至 deadline（≥24 h，`c020_controller.py:507/629`）。一级原文第④步"批后 2 min 重起长录制"沿用旧设计，codex 按字面停下是对的。
- **T-027（派 t2-liq，只读，不激活）**：①用 C028 生成器产出**绑定生产锁**的 live config，给路径 + SHA；②与 T-025/T-026 rehearsal config 逐键 diff，证明差异仅限锁 / ledger / 输出路径；③用该 live config 原地跑 `--rehearse`（锁自动转暂存）29 闸全 PASS；④报控制器接管后的录制目录、deadline，以及 R-046 终判能否直接用这份数据。全 PASS 后交一级，一级重拟原文（第④步改为"控制器接管录制并持续写入，批后确认录制在写"）。

## 一级 2026-10-12T20:25Z：T-028 结果 + 授权偏离（发送路由）→ C034（只读诊断 + 代码修复，不跑批）
- 结果（REPORT-T028）：batch1 只结算 nonce 256 一笔（\$0.0011714），`eira_az3` UNKNOWN（GateError）→ C020_BLOCKED 停；无第二 nonce；长录制 20:19:32Z 恢复（PID 1464075/1464076/1464078），feed 中断约 5 分钟。
- **授权偏离**：fund config `c020_batch_policy.route_arms = ["rh_official"]`，但 `routes = ['blockrazor_us','eira_az3','rh_official']`；journal 实际 `SEND_START` 只有 `eira_az3` 与 `blockrazor_us`，**rh_official 一次都没发**。用户授权的是"20 笔官方路由"。钱无影响（同一签名交易，\$0.0012），但这是授权范围偏离，必须修并如实报用户。
- **C034（派 t2-liq，只写代码 + 测试 + 只读诊断；不激活、不签名、不发送）**：
  1. 查清 runner / controller / C028 生成器里"发送路由"取自哪里，为什么 `route_arms` 没约束住发送集合；顺查 16:16Z 那次 UNKNOWN 的实际路由（大概率同因）。
  2. 修：发送路由集合必须**等于**当前 batch 的 `route_arms`；不一致即 fail-closed 拒绝激活。
  3. 测试：①发送集合 == route_arms 的单测；②静态 / 演练闸：rehearsal 输出每笔将用的路由列表并与授权比对；③回放 T-028 配置必须被拒。
  4. `eira_az3` GateError 的诊断字段（异常类、HTTP 状态、响应片段、耗时）贴出，判断是该路由本身问题还是 transport 问题。
  5. 对"canonical 已 SETTLED、但某条非授权 / 次要路由 UNKNOWN"是否仍应停机，给出建议（不改规则，留给用户明早定）。
- 交 `REPORT-C034.md`，c2 复跑后报一级。修复后重新演练（--rehearse 必须显示路由 = rh_official），授权原文由一级明早拟给用户。

## 一级 2026-10-12T21:45Z：C017 结论接受 → C036 爆发事件历史频率回溯（02Z 终判前尽量交）
- 接受两层终判框架：基础盘（剔除爆发后稳健 \$34.9–39.5/天 ✘）= 低成本待命；爆发期权（10/12 USDG/NVDAx3L 跨 V4 费率档 30 min / 23 笔、我方严格回放可构造 ≈\$18.7k）= 推进理由。
- **C036（只读，AMD 家庭节点 archive + getLogs 20k，执行器默认 agy flash-medium）**：从 RH 链有数据起至今，扫描所有"同一资产对在多个 V4 费率档 / 多个池"的组合，找出跨池价差 ≥ 交易成本的**爆发窗口**（定义写明：例如持续 ≥5 min 且可构造毛利 ≥\$500），统计：次数、日期、持续时长、可构造毛利（我方引擎同一口径）、涉及资产（股票代币 / 杠杆代币 / 其他）、对手是谁、赢家拿走多少。
- 输出：爆发事件的**月频率与毛利分布**，以及"自建节点 + 盯盘"在该频率下的年期望 vs 节点成本 \$16.8/天。并入 R-046 终判 §0。
- 免费只读；不碰 feed（家庭节点 RPC 不经 RH 官方 feed，不烧 IP）；不碰 key2。

## 一级 2026-10-13T04:47Z：T-034 激活被 live 共享预算账本跨日阻断 → C037（只读修复 + 演练加闸），修完一级再拟 v4 授权
- 现象（`REPORT-C2-0442Z-BLOCK.md`）：04:42Z 激活 RunnerError；live `c020-t027…/output/budget-ledger.json` 的 `through_utc=10/12`，`r028_trigger_runner.py:1367` 要求 = 当天 UTC 零点；`--rehearse` 每次在暂存目录重建账本，所以从未检查 live 账本。未连 feed / 未签 / 未发。副作用：外部长录制已停、04:43Z 起无录制，codex 正恢复——**录制恢复第一优先**。
- **C037（派 t2-liq，只读 / 代码 + 测试，不激活）**：
  1. 用已审 stage-budget 流程把 live 共享账本重建到 `through_utc = 当天 UTC 零点`（只读计算 + 写账本文件；不签不发）；贴前后 SHA 与 carry / shared / 合计（应 ≈ \$0.0639457）。
  2. 演练加闸：`--rehearse` 必须**直接读取并校验 live 共享账本**（through_utc、SHA、合计），不得只用暂存重建的账本；同类"演练用暂存副本、激活用生产副本"的输入逐项列出并加直验闸（锁、账本、journal、配置）。
  3. 加跨日保护：激活前若 live 账本 through_utc ≠ 当天，fail-closed 并提示先重建；授权原文里写明执行日期。
  4. 重跑演练全 PASS 后交一级；一级审过再拟 v4 授权原文给用户。

## 一级 2026-10-13T05:45Z：T-034（v4）被 ETH/USD 报价时效阻断 → C038（消除授权"定时炸弹"，修完一级审再拟 v5）
- 事实（`ops/t2/liq/REPORT-T034.md`）：fund config `c51bc11d…` 内 `eth_usd_asof_utc=04:27:28Z`、最大时效 3600 s，用户 ~05:31Z 贴授权时已 3844 s → 预飞在 RPC 前 fail-closed。未签 / 未发，\$0；录制未受影响。
- 根因（一级）：授权钉的 config SHA 里含 1 h 有效期的报价，授权窗口被隐性压到"演练后 <1 h"。v3 死于跨日账本、v4 死于报价时效，同类：**授权绑定了会过期的输入**。
- C038 要求（二级定实现；涉及资金路径代码 → 按例外交 codex luna，二级审）：
  1. 授权绑定的 config 不得含会随时间失效的值。二选一并说明理由：①预算 / 上限改以 ETH(wei) 计、USD 仅展示；②报价由 runner 在激活时现取，校验落在授权原文钉死的区间内（例如参考价 ±5%），越界 fail-closed，config SHA 不随报价变。
  2. 全面排查同类：授权链路里所有带时效 / 日期的输入（账本 through_utc、报价、nonce、锁 lease、余额快照等），列表写清各自有效期与授权可用窗口；凡 <24 h 的都要么按 1 的方式消除，要么在授权原文写明"最晚执行时间"。
  3. 演练：在新机暂存目录走到激活前最后一道闸并全 PASS，且**演练后等待 ≥65 min 再跑一次预飞仍 PASS**（直验 live 账本 / 锁 / journal / 配置 / 报价）。
  4. 交 `ops/c2/liq/REPORT-C038.md` → `[ESCALATE]` 一级审 → 一级拟 v5 授权原文（写明执行窗口；跨 UTC 零点前须重建账本）。
- 在此之前不再找用户贴授权。

## 一级 2026-10-13T06:10Z：C036-R2 内存超限裁决
- 一级实测（06:07Z，amd-mi50）：PID 676342 RSS **7.1 GiB 且在涨**（~4.5 MB/s，20 s +90 MB），不是 4.2；整机 62 G、可用 10 G；同机 nitro（RH 家庭节点）9 G、strata 35 G。按此速率 ~35 min 耗尽可用内存。
- 一级处置（最小、可逆、不停作业）：`/proc/676342/oom_score_adj` 0 → **1000**（真 OOM 时内核先杀它，不杀 nitro / strata；二者仍为 0）。作业是用户手动起的，一级不 kill。
- 产物已落盘：`candidate_txs_cache.jsonl` 444 MB、`receipts_cache.json` 2.49 GB（整文件反复重写，正是内存与 IO 增长的来源）。
- 要求 c2-liq（agy medium，离线）：①若作业被 OOM 杀或跑完，第 5 步改成**流式**（receipts 追加写 jsonl、分批校验、常驻内存 ≤4 GiB），复用两个缓存续跑，不重扫；续跑命令交用户本人在 amd 执行（c2 不起停 amd 作业）。②方法预审问题（UNKNOWN 当 0、候选月频 × 已验证子集均值、无条件 benchmark 文案）先改口径：UNKNOWN 单列，频率与金额分层报区间，脚本年期望不作结论。③跑完验收仍须复现 10/12 NVDAx3L \$25.2k 事件、上链核闭环、排除聚合器单向兑换。

## 一级 2026-10-13T06:22Z：C038 阶段报告预审（c2 复核时必须一并解决，否则一级终审不过）
1. **范围外改动**：候选 fund config 把所有 route auth 改成 none、EIRA identity check 改走公共 Pocket RH RPC。C038 只授权改报价时效。要么还原，要么拿 T-028 实际上链那次的配置 + 官方文档证明 rh_official 提交**不需要** auth；演练停在 `execute_fund_subrun` 前，**测不到提交时的鉴权失败**——这正是"演练全 PASS、激活即挂"的同类坑。
2. **发送前余额闸 UNKNOWN**：预飞必须只读核余额（latest），低于批次上限 + gas 储备即 fail-closed；写进闸表。
3. `r046_refresh_preflight.py` 仍会把 3600 s 报价写回 config：从调用路径上隔离或删除该写回，并加测试证明 C020 链路不会再产生带时效的 config。
4. 07:23Z 第二轮预飞的报价若落在 ±5% 区间外会 fail-closed——属预期，报告里写明区间外的处理（重钉参考价 = 新 SHA = 新授权）。

## 一级 2026-10-13T06:30Z：C038 新阻断（PROBE_STOP 在 secrets 目录）裁决
- 事实（t2-liq 06:25Z）：route auth / EIRA 已还原、发送前余额闸与 3600 s 写回隔离已加，84 passed；但 live `PROBE_STOP` 停机哨兵文件位于 `/home/ubuntu/rh/secrets`，codex AGENTS 硬规则禁止访问 → 最终远端演练与 +65 min 预飞未启动。
- 裁决：**停机哨兵不是机密，不应放在 secrets 目录。** 改为：
  1. 新哨兵路径放非机密控制目录（例如 `/home/ubuntu/rh/control/PROBE_STOP`，二级定），controller **任一路径（新或旧）存在即 STOP**（取并集，只会更保守）；旧路径检查用单测覆盖，演练直验新路径。
  2. 所有会 touch 停机哨兵的守护 / 脚本 / 文档同步改到新路径（列清单）；v5 授权原文写明新停机路径。
  3. 旧计时器 PID 62253（07:23Z）针对的是已作废候选：二级确认它只做只读 `--rehearse` 后停掉或标作废，不计证据。
  4. 用新候选重新走：新机暂存演练全 PASS → 真实墙钟 ≥65 min 后同 SHA 再预飞仍 PASS → c2 复核 → `[ESCALATE]`。
- 仍不得读取 secrets 目录内任何文件；不得为绕过规则改 AGENTS。

## 一级 2026-10-13T07:55Z：C036 补人口裁决 → C036-POP（做）
- 理由：爆发期权是 R-046 最大潜在收益项，频率是关键输入；现 2,366 正 / 990 显式 0 / **12,324 UNKNOWN**，UNKNOWN 占多数，结论不能出。补数只用自有 RH 家庭节点（amd-mi50 `127.0.0.1:8547`，archive + trace 可用）和已落盘缓存（`candidate_txs_cache.jsonl`、`receipts_cache.json`），**零增量基础设施成本**——按 §1 原则必须做。
- 要求：
  1. 对 12,324 个 UNKNOWN 窗口的候选 tx 用 `debug_traceTransaction` callTracer 判"单 tx 闭环"（所有腿含 native / ETH 都净 ≥0 才算闭环；缺腿 = UNKNOWN，绝不填 0）；聚合器单向兑换排除。
  2. 作业按 PROTOCOL §5 在 amd 跑：nice 10、常驻 ≤4 GiB、流式追加写 jsonl、可断点续跑、`oom_score_adj=1000`；挂退出守护。
  3. **执行器拆小**：agy 今天已 3 次长任务断连（64920 / 88260 / 1512）。每个 agy 任务控制在 ~20 min 内（写脚本 + 小样本验证 / 启动后台作业 / 汇总统计 各一单），长计算交后台作业，不让 agy 会话陪跑。
  4. 交付：完整 23 笔 10/12 事件复现（逐笔闭环与否）、按金额分层的频率区间（UNKNOWN 单列）、可达额与对手落地块分布；并入 R-046 §C036 后 `[ESCALATE]`。截止 2026-10-13 14:00Z，届时未完成就交部分 + UNKNOWN 边界。

## 一级 2026-10-13T08:35Z：C038 收口 → v5 必须"一次贴成、到 10/16 不过期"（用户外出，只能等他回来贴一次）
- **提交鉴权已解决（一级实测）**：新机 → `rpc.mainnet.chain.robinhood.com` 发 `eth_sendRawTransaction("0x00")`（非交易、无签名）→ HTTP 200 `-32000 typed transaction too short`（已过鉴权层，到解码层才拒）；`eth_chainId` = 0x1237。rh_official auth=none 与 T-028 一致且可用。终审前置 ② 关闭。
- **剩余时效炸弹 = 日账本**（TTL 清单第 7 / 13 / 15 行：ledger 只到当日 00:00Z，跨日须重建）。要求 C038-L：
  1. 授权不再钉 ledger 内容 SHA，改钉**重建程序**（脚本 SHA + 输入来源 = journal + 链上只读）；controller 在每次 prepare 时自动重建到当日 00:00Z 并校验（缺覆盖 / 合计不符 / 来源不符 → fail-closed），重建产物与 SHA 记入证据。
  2. 执行窗口 = 授权起至 **2026-10-16 23:59Z**（与 \$1/日、\$3 累计信封一致），跨日无需新授权。
  3. 演练：今天做一次 + 用伪造"明日"时钟的单测证明跨日自动重建通过、篡改即拒。
- 终审前置 ③（提交被拒必须 fail-closed、不回退其他路由、不重试风暴、列最坏损失）、④（dRPC 读速率与 IP 预算）仍须答。
- 目标 10:30Z 前 `[ESCALATE]`；一级审完拟 v5 原文（一句话版，用户可直接贴）。

## 一级 2026-10-13T12:10Z：C038-L manifest 例外裁定 → 接受；c2 收尾并写 v5 原文
- 裁定：两轮演练（间隔 5,726 s）controller / runner / r011 / funds_path / runpack / generator / config `a11b7d43…` / fund config `cfbc91de…` SHA 全同；manifest `50b408…`→`9c76659f…` 差异仅为新增时钟边界**测试**文件 SHA / pin，不在执行路径上。65 min 复验的目的（运行代码与配置无 <1 h 时效炸弹）已满足 → **接受，最终 manifest 定为 `9c76659f…`**。
- feed：12:02:33Z 重连后稳定（一级 12:05Z 核 3 min 连续在线）；feedguard 滚动小时 4/6、无 ban；10:11Z 双进程为演练 loopback mock，已排除。
- 要求 c2-liq（12:30Z 前）：
  1. 完成 c2 复核（重点：PROBE_STOP 新路径与所有 touch 脚本清单、发送前余额闸、提交被拒 fail-closed 不回退不重试、dRPC 读速率 / IP 预算、账本重建程序 SHA 与跨日单测）。
  2. 在 `ops/c2/liq/C020-FINAL-USER-AUTH-TEMPLATE.md` 末节写 **v5 授权原文**（用户整段复制贴 t2-liq）：钉 manifest `9c76659f…` 及上述各 SHA、账本重建程序 SHA、探针 EOA、route_arms=rh_official、20 次、\$1/日、\$3 累计、报价区间 \$2,384.23–\$2,635.20 且 ≤300 s、执行窗口至 **2026-10-16 23:59Z**、新 PROBE_STOP 路径、停止条件与收尾核验（0 未决 nonce、余额与 journal 对账）。
  3. 附"激活前 t2 自检清单"（feed 在线 ≥3 min、feedguard 余量 ≥2 次 / 小时、余额闸、无 PROBE_STOP），任一不满足 t2 不激活并报告。
  4. `[ESCALATE]` 一级，一级核完把原文发给用户。

## 一级 2026-10-13T15:45Z：v5 批次结果与 C039（v6 前必修）
- 事实：v5 15:33:33Z 激活；nonce 257 发往 rh_official → HTTP 200 `{"code":-32000,"message":"intrinsic gas too low"}`，tx_hash 空；控制器按 UNKNOWN 停止；链上 latest=pending=257（未上链，\$0）。一级只读实测 `eth_estimateGas`（探针 EOA→自身、value 0）= **24,042**（0x5dea），RH baseFee 0.0207 gwei；config gas_limit=21000 不足（Arbitrum Orbit L2 gas 含 L1 数据成本）。
- 同一 run_id 在 rh_official 失败后写了 `route=blockrazor_us status=SKIPPED_THROTTLE`——说明 runner 仍有**回退到其他路由**的代码路径，只是被限流挡住；违反授权"不回退其他路由"。
- C039 要求（资金路径代码 → codex luna high 例外；二级审）：
  1. gas：签名前对实际发送端只读 `eth_estimateGas`（同 tx 形状），gas_limit = ceil(估算 × 1.3)，必须 ≤ gas_hard_limit 60000，超限 / 估算失败即 fail-closed；不得再用静态 21000。
  2. 新增演练闸：对真实发送端做同形状 estimateGas，gas_limit ≥ 估算 × 1.2 才 PASS（这道闸本可提前抓到本次问题）。
  3. 路由：route_arms=[rh_official] 时，任何其他路由（含 SKIPPED / THROTTLE 记录）都不得被考虑；加测试证明失败后无任何其他路由尝试。
  4. nonce 257：用 reconcile_not_onchain 依据（错误原文 + latest=pending=257 + 无 hash）把 UNKNOWN 收敛为"未上链 / 被拒"终态，证据入 journal；若有任何疑点保留 UNKNOWN。
  5. 全量回归 + 新机暂存演练（含新 estimateGas 闸）全 PASS → 同 SHA ≥65 min 复验 → c2 复核 → `[ESCALATE]`，一级终审后拟 v6 原文（窗口仍至 10/16 23:59Z）。
- 期间不得再激活；原长录制按 feedguard 退避恢复。

## 一级 2026-10-13T17:40Z：顾问裁决（ADVISOR_REPLY_20261013_CN.md）+ 一级同意 → 停 C039→v6，改 PROBE-LITE
- **停**：C039→v6 重型路线。已在跑的 luna 任务收尾即止，不再演练 / 复验 / 拟 v6。只保留两条结论进新发送器：动态 `estimateGas×1.3 ≤ 60000`；每笔显式路由、无任何回退。
- **新派 PROBE-LITE**（codex luna high，真实交易代码例外；本单只写代码 + dry-run，**不签名不发送**）：
  1. 独立发送器 ≤150 行（不 import controller / feed / 账本模块），零值自转账，唯一探针 EOA，单路由由参数显式指定（`rh_official` / `blockrazor_us`）。
  2. 模式：`--dry-run`（只读 estimateGas + 构造交易，不签名）；`--send N --interval 30`（顺序发送）。
  3. 每笔记录：本机 NTP 校时的发送时刻、请求与原始响应、tx hash、receipt（块号、块内 index、gasUsed、effectiveGasPrice、L1 费）。
  4. 闸：gas_limit = ceil(估算×1.3) 且 ≤60000；max_fee ≤0.05 gwei、priority ≤0.001 gwei；nonce 取链上 pending；单进程锁；累计 gas ≤\$1、总笔数 ≤100；**任何错误 / 超时 / UNKNOWN 立即停，不重试、不回退、不跳 nonce**；不接 feed、不碰录制与控制器、不读 secrets 内容以外的东西。
  5. 交付：源码 + 单测（含"错误即停""无回退""gas 上限""笔数 / 金额上限"）+ 新机 `--dry-run` 实测（rh_official 与 blockrazor_us 各 1 次 estimateGas，不签名）。今天内 `[ESCALATE]`，一级审后拟**信封式**授权原文给用户。
- RH 其余（C036 爆发期权、家庭节点抽样）按顾问降为只读待命：已在跑的作业跑完即止，不再派新单。

## 一级 2026-10-13T18:10Z：RH 节点 48 h 创收证明（顾问 ADVISOR_REPLY_20261014_NODE_CN.md，一级同意）
- 判定式（48 h 结束）：预估日净 = 逐机会胜率 × 机会池日美元额（严格口径）− 我方 gas；**节点保留 ⇔ 预估日净 ≥ 1.5×\$16.8 且节点臂成交 > 无节点臂成交，且真实成交 ≥5 笔、逐笔净额中位 >0**。前 30 次 attempted 赢 <8 → 可提前关。延期只一次（≥3 笔正净但样本小）；工具没备好不算延期理由。
- 节点可用（≈10/14 04:00Z）前必须备好（按序；资金路径代码 → codex luna high 例外；全部只写代码 / 测试 / dry-run，**不启动实盘、不发送**）：
  1. PROBE-LITE（在做，最高优先）。
  2. 覆盖面模块可运行：live-coverage `ada0d904` / rh_tri 编译问题定位修复 + 回归；**12 h 内修不好就明说，届时不开实盘计时，只做第 4 项 A/B**。
  3. 逐机会成交台账 + 每日现金桥：每次 attempted 记录触发块、信号源、发送时刻、落块 / index、status、按事件时价格计的净额、gas；每日钱包余额前后对账。
  4. 信号源 A/B：引擎按小时在"节点 feed"与"新机官方 feed"之间切换并打标；做不到就对同一机会并行记录两路首次发现时刻。连接仍各机 1 条、受主机闸门限制，禁重连循环。
  5. 风险信封配置 + 单测 + 停机文件：库存 ≤\$200、单笔名义 ≤\$100 原子执行失败即 revert、minProfit ≥ max(3×预期 gas, \$0.30) 链上校验、日 gas ≤\$2、日尝试 ≤200、48 h 已实现净亏 ≥\$15 或钱包价值降 ≥\$15 即停、50 次内 revert 率 >70% 停、每日收盘换回基准币、未经 fork 测试的 hook / 多腿回调不进信封；**LIVE 默认关**，由用户当轮授权打开；前 3 笔真实成交后强制人工评估。
- 现在就停：C036 补样、家庭节点爆发抽样、任何新 hook 建模、C039 系列。就绪盘点只盘点，不改引擎逻辑。
- 交付：每项完成即 `[DONE]`；10/14 03:30Z 前汇总 `[ESCALATE]`，一级审后拟实盘信封授权原文给用户。

## 一级 2026-10-13T18:40Z：更正（用户指出，一级认错）——作废 18:10Z 风险信封中的库存 / 名义上限；探针目标重申
- **风险规则以用户 10/7 决定为准**（mev-bot-artifacts/HANDOFF_20261007b_CN.md:7）：风险上限 = 钱包现有余额，**不设单笔名义上限**；Morpho 闪电贷 + 链上 minProfit，最坏只亏 gas。18:10Z 第 5 项中"库存 ≤\$200、单笔名义 ≤\$100、每日收盘换回基准币、钱包价值降 ≥\$15 停"**全部作废**。保留：链上 minProfit 校验、gas 上限 / 日 gas 预算、revert 率异常即停、停机文件、LIVE 由用户当轮打开。
- **探针目标**（用户原意）：测我方全栈（低延迟 VPS + Ohio 自建节点 + eiranodes / blockrazor / 官方发单通道 + Rust 看得早 / 算得快 / 发得快）相对对手**快还是慢、差几 ms**。PROBE-LITE 必须产出：
  1. 每笔：本机 NTP 校时的发送时刻（ns）、该 tx 在 24 h feed 长录制里首次出现的 recv 时刻与序号、落块号与块内 index；按路由分组（rh_official / eira_az3 / blockrazor_us）。
  2. 离线分析脚本：从同一录制统计对手反应时间分布 = 触发 tx 进 feed → 对手套利 tx 进 feed 的 ms 差，按 2 / 3 / 4 腿分组；与我方"feed 收到 → 引擎决策 → 发出"（P4 / int6 实测，节点就绪后复测）+"发出 → 进 feed"（PROBE-LITE）相加对比，输出差距 ms 的 p50 / p90。
- 路由：用户新提 eiranodes 属于我方栈，建议信封路由集合加 eira_az3（信封参数变化，由用户在授权原文里定）。


> **一级时间戳更正（2026-10-13T16:27Z 取自 date -u）**：本会话此前写入的"一级 17:40Z / 17:55Z / 18:10Z / 18:40Z / 18:45Z"均为估算错误，实际约为 16:00Z–16:25Z；内容有效，时间以本条为准。

## 一级 2026-10-13T16:28Z：PROBE-LITE v1 验收意见 → v2（按 16:2xZ 更正执行）
- v1（150 行、11 tests）基于已作废的 \$200 / \$100 信封写的风险声明 → 删除该声明层，只保留：零值自转账、显式单路由、estimateGas×1.3≤60000、gas 预算、≤100 笔、错误即停无重试无回退、停机哨兵、LIVE 默认关。
- 端点：dry-run 的 estimateGas 一律走 rh_official 公共 RPC（`https://rpc.mainnet.chain.robinhood.com`，无鉴权）；发送路由 rh_official / eira_az3 / blockrazor_us 的 URL 与鉴权**引用**从现有 C020 config 读取（进程运行时读文件，codex 不读 secrets 内容）。
- 必加（探针目的 = 我方全栈 vs 对手差几 ms）：每笔 NTP 发送时刻（ns）+ tx hash；离线脚本把 tx hash 对到 24 h 长录制里首次出现的 recv 时刻 / 序号、落块号与 index；同一录制统计对手反应时间（触发 tx → 对手套利 tx 进 feed 的 ms，按 2 / 3 / 4 腿分组）；输出我方各路由"发出→进 feed"与对手反应时间的 p50 / p90 对比表。
- 交付后在新机做真正的 dry-run（rh_official estimateGas 1 次，不签名），`[ESCALATE]`；一级审后拟信封原文（路由集合 {rh_official, eira_az3, blockrazor_us} 由用户定）。

## 一级 2026-10-13T16:36Z：节点 48 h 方案改按顾问 R2（ADVISOR_REPLY_20261014_NODE_R2_CN.md，一级同意）——取代"16:0xZ（误标 18:10Z）"那份工具清单
- 节点唯一可能的贡献 = **本地块末状态报价**消除 ArbSkipped（0/136 的主因是报价陈旧，不是发得慢）。信号源一律用官方 feed（节点 newHeads 晚 p50 7.39 ms，不当信号源）。
- 节点可用前（≈10/14 04Z）必备 5 项（资金路径代码 → codex luna high；只写码 / 测试 / dry-run，不启动实盘、不发送）：
  1. PROBE-LITE（在做）。
  2. **V2 两腿引擎在新实盘机就绪**：信号 = 官方 feed；报价状态源可配置"节点本地 / 远程"并打标；**只用块末状态报价**（禁块中间状态，P4 一轮 17/26 失败点）；minProfit 以借款币单位写明且 ≥3× 预期 gas。
  3. 逐机会台账 + 每日现金桥：触发块、检测时 slack、报价源、报价块、决策（attempt / skip 原因）、发送时刻、落块 / index、status、事件时价格净额、gas；每日钱包对账。
  4. 停机文件 + gas 预算（具体额度待用户定）+ 50 次内 revert 率 >70% 熔断 + 单 feed 连接与主机闸门；LIVE 默认关，用户当轮打开。
  5. 报价状态源逐小时 A/B 切换并打标（做不到就并行记录两路报价块偏差，离线算）。
- 覆盖面模块 / 名单扩展**不在 48 h 必备内**；V3 三腿 48 h 内**只做离线**：修 rh_tri 编译、重跑 fork 验收、出独立复核，不部署。
- 现停：C036 补样、家庭节点爆发抽样、新 hook 建模、C039 系列、覆盖名单扩展。
- 就绪盘点报告（REPORT-RH-LIVE-READINESS-20261014.md）照交；10/14 03:30Z 前 5 项汇总 `[ESCALATE]`。

## 一级 2026-10-13T16:49Z：PROBE-LITE v3 验收 → v4（用户醒前必须"可发送"）
- v3 新机只读 dry-run 已过（estimate 0x5450=21,584 → 上限 28,060；NTP yes；pending=latest=257）。但仍不能发：①无真实 signer / transport（CLI 无依赖即拒发）；②"L1 费用语义 UNKNOWN 即停后续笔"会让 Stage B 卡在第 1 笔；③eira_az3 只是统计分组，不能发。
- **费用语义（一级实证）**：RH 收据含 `gasUsedForL1` 且 gasUsed(33,371) > gasUsedForL1(1,437) ⇒ Arbitrum 语义 gasUsed 已含 L1 部分，**fee = gasUsed × effectiveGasPrice**。v4 按此结算；Stage A 第 1 笔后用余额前后差核对，差值 ≠ 计算费用即停。
- v4 要求（codex luna high，真实交易代码例外；只写码 / 测试 / 新机只读 dry-run，**不签名不发送**）：
  1. 真实 signer（运行时读探针 key 文件，codex 不读内容）+ 三路 transport：rh_official（无鉴权）、eira_az3（header_file 鉴权）、blockrazor_us（bearer_file 鉴权），鉴权引用沿用 C020 config；全部在 LIVE / STOP 闸后。
  2. 按上面的费用语义结算；Stage A 余额差核对闸。
  3. CLI：`--stage A`（1 笔 rh_official）→ 成功后 `--stage B --route <r> --count 20 --interval 30`，三路由依次；任何错误即停，不重试不回退。
  4. 离线 join 脚本：按 tx hash 对长录制取首次 recv 时刻 / 序号、落块 / index；同录制统计对手反应时间（触发 tx → 对手 tx 进 feed，2 / 3 / 4 腿）；输出 ms 差 p50 / p90 表。
  5. 在 ops/c2/liq/C020-FINAL-USER-AUTH-TEMPLATE.md 末节起草**探针信封授权原文**（零值自转账、探针 EOA、路由 {rh_official, eira_az3, blockrazor_us}、≤100 笔、gas ≤$1（日 ≤$1 / 10/16 前累计 ≤$3）、72 h、信封内改码不再授权、执行顺序 A→B、停止条件、收尾核对），钉 v4 源码 SHA 仅作记录不作授权条件。
- 截止 23:30Z（北京 07:30）`[ESCALATE]`，一级审后给用户。

## 一级 2026-10-13T19:43Z：新一级接手；按顾问指令 docs/onchain-research/ADVISOR_DIRECTIVE_20261014_CN.md（B.3 / B.7）执行，与旧指令冲突处以该文为准
- **一级新发现（REPORT-PROBE-JOIN-HOUR18 的长尾不是中继慢）**：用 rh_official 快样本（delta<400 ms，n=14）拟合"发送 UTC → 块号"（≈9.94 块/s），61 笔的实际落块与发送时刻预测块号偏差全部在 ±2.4 s 内；EIRA 那批 9–77 s 的"发出→录制最早观测"对应块号偏差仅 −1.1…+0.2 s。⇒ 交易按时上链，**是我方 feed 读取/录制端（或 RH feed 下发）积压了几十秒**，呈先涨后排空的队列形态（18:2x–18:3xZ）。这直接影响"盈利窗口内是否有新鲜状态"和节点 48 h 测试。
- **L1（B.3 补全，只读，截止 10/14 01:30Z [ESCALATE]）**：
  1. 积压诊断：对 18Z 段**全部**消息算 lag = recv_wall − 消息自身时间（L2 块时间戳 / 或用块号拟合），出积压区间表（起止、最大 lag、是否全连接同时积压）；归因到 RH feed 下发 vs 我方 ws 读取 / gzip / 磁盘 / CPU（同窗若有第二路录制或系统指标就对照）。**不新建任何 feed 连接**（烧 IP 硬线）。
  2. 对手反应时间：同录制窗（块 87,709,022–87,743,517，可外扩 ±1 h），按 R-046 方法做因果标注（触发 tx → 对手套利 tx 首次 recv，2/3/4 腿分组，给 n / p50 / p90）；**剔除积压区间**后再与我方快样本比；样本不够写 UNKNOWN，不拿旧窗口外推。
  3. 输出一张表：我方各路由"发出→进 feed"p50/p90（剔积压）| 对手 2/3/4 腿反应 | 差几 ms | 80–97 ms 中网络段 vs 处理段（能分则分，否则 UNKNOWN）。
- **L2（B.7，节点 48 h，10/16 04Z 裁决）**：报价源 A/B 改为**配对**——同一候选同时生成节点本地 + 远程两份块末报价，记状态块号与完成时刻，只按一条路径执行；比较"本地新增了多少原本无法成交的净正机会"。三类反事实回放（①当时可得最新状态是否盈利 ②放到真实落链位置、保留还款与利润保护是否盈利 ③只去过严状态守卫、保留经济保护是否成交）必须用我方执行器 / 身份 / 真实路由。**不得以"爆发期权"申请延期**；关节点时记录部署文档与同步耗时。
- **L3**：V2 实盘信封原文草稿（零本金、不设名义上限、48 h ≤$6、UTC 日 ≤$3、LIVE 默认关、钉 SHA）随 03:30Z 五项汇总一起交一级审；一级审后才给用户。
- 不做：付费 feed / 更多节点 / 优先费竞速；V3 部署；未建模 hook。

## 一级 2026-10-13T22:51Z：L1 终表收到（REPORT-RH-L1-FINAL-20261014）+ 两项裁决
- 接受 L1 终表为"已证部分"：我方 发出→首次 feed（条件剔 lag）rh_official n20 p50 157 / p90 2089 ms、blockrazor n16 159 / 1022、EIRA n5 187 / 1514；**积压峰 ≈131–134 s 真实存在**；对手 2/3/4、全栈差、80–97 ms 分段 = UNKNOWN（两轮冻结，不重派同 parser）。网络段占比未证 ⇒ 三角测距**不启动**。
- **裁决 1（V2 必备新增，LIVE 前）feed 新鲜度闸**：引擎对每条 feed 消息算 lag = recv_wall − 该块时间（或块号拟合），lag > 250 ms 即该时段不产候选 / 不发送，并记"无法观察"区间（顾问 A.2-6：断流不计为无机会）；health_tick 加 feed lag 一行（RH 录制 + 实盘机）。同时在实盘机加最小系统指标（CPU / iowait / 读循环耗时 1 s 采样），供下次积压归因。
- **裁决 2（现金桥价格源）**：只作记账、不作交易决策；优先级 ① RH 链上 Chainlink ETH/USD 聚合器（若存在，自建/家庭节点 eth_call，记块号）② 否则规范 WETH/USDG 池块末中间价（自建/家庭节点读，记块号与池地址）；**禁付费 API、禁 key2**；读不到 → 当日 bridge = UNKNOWN，不填 0。

## 一级 2026-10-13T23:51Z：五项终报（REPORT-RH-48H-FIVE-TOOLS-20261014-FINAL）裁决 —— 新范围 R2-NEXT（取代"冻结即停"）
- 接受 NOT_READY 判定。两轮冻结只约束"同 spec 第三轮"；以下为**新范围**，按优先级，资金路径仍交 codex luna high，只写码 / 测试 / 新机只读 dry-run，**不签名不发送**：
  - N1 资金 caller canonical UNKNOWN 统一 fail-closed（Live 与 mock 同一处理；Ok(unknown/reorged) 一律 UNKNOWN 不出 outcome）。
  - N2 价格 reader：LiveRpc bare 结果 → validator envelope 适配，含 golden 正例 + 篡改反例；只作记账。
  - N3 新鲜度：官方录制只有 1 s 块时间精度 ⇒ 250 ms 闸改用引擎本地 mono 接收时间 vs 块号节奏（≈9.9 块/s）判定"相对积压"，不依赖 L2 时间戳；candidate 入口 E2E 一条。
  - N4 日现金源：生产输入配置 + 真回放一段（PROBE-LITE 61 笔余额桥即现成 golden）。
- **同时尽快起"配对 A/B 影子模式"**（record-only、零发送、LIVE 关）：同候选双报价并记录，量化"节点臂新增的新鲜且经济为正的机会数"。前提：**不新增 feed 连接**（复用受 feedguard 管的现有流；做不到就写明需要什么，报一级，不自行连）。这至少能给 10/16 裁决的"有新增但样本不足 → 用户选"一档提供证据。
- 请只读核实并回报：节点同步完成时刻（T0）、当前 head lag、节点服务状态（不改服务）。
- 时间线：10/15 12Z 一级检查点——届时 V2 仍 NOT_READY ⇒ 一级向用户建议按规则"工具未备 → 10/16 04Z 关节点"；V2 实盘信封原文只在 N1–N4 闭合后才给用户。不申请延期。

## 一级 2026-10-14T00:27Z：V2-V006 凭据暴露 + 影子输入裁决
- **V006**：处置 = 由用户轮换该 tunnel 凭据并改为文件/环境变量引用（一级已报用户）。在此之前：任何执行器禁止 `ps -ef / ps aux / ps -o args` 宽参数查询与读取 /proc/*/cmdline，只许按已知 PID 查 pid/ppid/etime/stat/comm；不转写、不搜索、不复制该值，不去翻执行器会话日志找它。spec 首段加这一条。
- **影子 A/B 输入**：今晚**不改、不重启** feed producer / 录制进程，不新增 feed 连接。先评估零改动方案：影子引擎只读追读录制进程正在写的段文件（或已封口段做准实时回放）作为输入——说明可得字段是否足以生成 V2 候选、延迟多大、积压期如何标"无法观察"。若零改动不可行，只写"受 feedguard 管的 producer 本地扇出"设计稿（含一次受控重启的风险与回滚），**留到用户醒后决定**，不自行执行。

## 一级 2026-10-14T02:15Z：B.8 RH 三腿路线闸门（顾问指令 §A.3.2 R3 / §B.8）——现在开工，与节点裁决并行、不依赖节点
- **目标**：10/21 前交路线表 → 用户决定是否部署 V3 三腿。中期：**10/16 06Z 前**交联合分布（供 10/16 节点裁决与顾问参考）。
- **B8-1 联合分布（只读，agy medium，家庭/自建节点，禁 key2）**：用 R-046 / census 已有数据算"路线类型（2/3/4 腿 × 池类型：V2/V3/V4 费率档/hook/股票代币池）× 可达延迟 × 利润"。可达延迟取 PROBE-LITE 实测：落块 index p50 3–4、首位 14–25%、发出→feed p50 ≈157 ms（不是对手的 ~8 ms）。按顾问 A.2-5 **三份收益口径**出：完整历史净额 / 常态与尾部拆分 / 我方可执行回放（只有第三份能叫"可达"）。按 CORRECTIONS_20261014 §3：利润 < 报价误差上界的机会单列并从"可达"剔除。
- **B8-2 选 ≤5 条具体三腿路线**：优先美股交易时段的股票代币池 + 已建模动态费率 hook（C014 / C018）；每条写明池地址、费率 / hook、日频、实测延迟下日净、证据出处。**不做**：万能多腿 / 全 hook 执行器、未建模 hook 的池。
- **B8-3 仅对这 5 条**：修 rh_tri 编译 → fork 验收（真实历史块回放，含还款与利润保护）→ 独立复核（非作者）。资金路径代码交 codex luna high，只写码 / 测试 / fork，不部署不发送。
- **交付**：路线 | 池类型 | 实测延迟下日净 | fork 结果 | 复核结论；闸门 = 这 5 条合计日净 ≥$20 且 fork + 复核通过 → 一级报用户部署决定；否则 RH 转只读待命。
- 防删 / 禁宽 ps / 唯一新目录规则照旧写进 spec 首段。

## 一级 2026-10-14T04:29Z：用户批 (a)(b) + 自建节点内网端点可用 → 加速节点期实验（节点 10/16 04Z 裁决不延）
- **节点端点**（仅实盘机 172.31.17.139 可达）：HTTP `http://172.31.20.134:8547`、WS `ws://172.31.20.134:8548`、**feed 中继 `ws://172.31.20.134:9642`**（节点自持单一官方连接、300 s 退避 + REST 回补；我方连中继不会烧实盘机 IP）。
- **L-A 影子配对 A/B**：改为直连 9642 中继取输入（零改动录制程序）；node_local 臂用 8547 块末状态，remote 臂照旧；零发送、LIVE 关。今天内跑起来，记"节点臂新增的新鲜且经济为正的机会数"。扇出改造（用户已批 a）仅作备选，非必要不动录制进程。
- **L-B 第二录制**：在实盘机另起一路只读录制连 9642，与现有官方直连录制逐条对比到达时间 ⇒ ①中继额外延迟 ②积压是否两路同时出现（同时 → 本机 / 消费端瓶颈；仅官方路 → 网络 / feed 端）。顺带采 CPU / iowait / 读循环耗时。注意 Base S0 / observer / S1 与 RH 录制同在本机，归因时要列出同期 Base 进程负载。
- **L-C 快速重连（用户已批 b）**：按 REPORT-FEED-DROP 方案实现到官方直连录制；合格首败 30 s 一次、之后 ≥300 s、整机滚动每小时硬 6 / 软 4、任何 4xx 永久停 + ESCALATE。实现 + 离线测试 + 独立复核后部署（一级预授权，部署前后贴 PID / 心跳）。
- **L-D V2 实盘冲刺**：N1 / N3 用新 spec 收口（node 8547 作 node_local 报价源），目标 **10/15 06Z** 前交 V2 信封原文给一级审（零本金、不设名义上限、48 h ≤$6 / UTC 日 ≤$3、LIVE 默认关、钉 SHA）；就绪后由用户在 t2-liq 贴。
- **B.8 提速**：4 条路线**并行**（每条一个执行器）；最新状态 fork 用节点 8547，历史 fork 用 AMD 归档节点；目标 **10/15 18Z** 交路线表（路线 | 池类型 | 实测延迟下日净 | fork | 复核），赶在 10/16 04Z 节点裁决前。

## 一级 2026-10-14T05:00Z：顾问 RH 延迟归因（docs/onchain-research/ADVISOR_REPLY_20261014_LATENCY_CN.md）→ M2 / M4 + 外部任务输入包
- 顾问结论：80–100 ms = 出块窗口 W + 执行 E + 广播 B（人人相同）+ 我方读取端 R；真正差距 = "feed 消息到手 → 交易到达排序器"：车队 9–20 ms，我方 ≈32 ms。多区域测距不做。
- **M2 k=0 结构测试（只读，家庭节点 trace，禁 key2）**：对 census / R-046 标为同块的对手套利出 (a) arb_index − trigger_index 分布 (b) arb_index < trigger_index 比例 (c) 紧邻 +1 比例 (d) C007 方法 N−1 末状态已盈利比例；按利润分位分层。截止 10/15 06Z。
- **M4 热路径分段计时（离线回放，不发交易）**：录制 feed 回放进 Rust 热路径，分段：解码 / 报价 / 决策 / 签名 / 写出；两种报价源：远程 RPC vs 内存状态桩。回答 29.3 ms 里什么慢、内存报价能否 <8 ms。截止 10/15 12Z。
- **外部任务输入包（顾问 §4 的 (1)(2)(3)(6)）**，放 `/Volumes/My Passport/Local-Migrations/onchain-research-data/rh-latency-ext-inputs-20261014/`（新建唯一目录）：
  (1) probe_lite_sends.csv：tx_hash, route, t_send_mono_ns, t_send_wall, t_ack_wall（有则填）, nonce, block_number, tx_index, gas_used（取自 probe_joined_61 + 状态账本）
  (2) recorder_blocks.csv：block_number, t_recorder_arrival_wall（18Z 段旧录制器）
  (3) k0_arbs.csv：block_number, trigger_tx_index, arb_tx_index, arb_contract, profit_usd, profitable_at_N-1（M2 产物）
  (6) sender_source/：PROBE-LITE 发送器源码副本
  **脱敏**：不得含任何私钥 / key 文件路径 / 带 key 的 URL / 鉴权 header 文件路径；交付前 grep 自检并贴结果。(4)(5) 官方 feed / RPC 是公开 URL，由一级写入。截止 10/15 06Z。

## 一级 2026-10-14T07:12Z：RH 长录制 06:51Z 因自身 2 GB 输出上限停止（非封禁）→ 重启 + 积压线索
- 证据：c020-r039-recovery-20261013T1550Z/r046-run-summary.json：reason = "all-output 2GB run cap reached"，runtime 2983928 已退出；15 h 共 352 万笔交易、522k 消息、gap 42、重连 14；**Python runtime user CPU 33,302 s / 54,045 s ≈ 0.62 vCPU 持续占用、spilled_messages 915,094**——实盘机 t4g.medium（可突发型）上这很可能就是"积压 131 s"的根因（顾问 R 段），写进 L-B 归因。
- **立即**：按既有受控规程在新唯一目录重启官方 feed 只读录制（单连接、feedguard、4xx 永久停，原目录保留不动）；上限改为按小时滚动分段 + 磁盘余量闸（剩余 <10 GB 停），不再用单一 2 GB 总上限。若按规则重启官方 feed 连接需要用户本人授权，**直接说明需要哪句话**，一级转用户，不要自行绕过。
- 同时把 L-B 的 9642 中继录制尽快起来（不碰官方 feed），两路对比；实盘机采 CPU / steal / iowait（t4g 突发额度若可读也记）。

## 一级 2026-10-14T07:41Z：满负荷令（用户指出 agy 消耗偏低、任务不饱和）
- 07:40Z 实测全机只有 **1 个 agy 在跑**（gen 线 FREEKEY），liq 线 0 个三级。要求：liq 线**同时 ≥4 个三级在跑**（默认 agy flash-medium；资金路径 codex luna high），二级只做派单 / 验收，不自己写长代码。
- 立即并行派出（各自独立唯一目录 / 工作树）：①M2 k=0 结构测试 ②M4 热路径分段计时 + 内存报价桩 ③外部测距输入包 (1)(2)(3)(6) ④LA 编译 E0596 修复 ⑤L-B 中继录制对比 + CPU / steal / iowait 采样 ⑥官方录制重启（按小时滚动）⑦B.8 四路线的 RH 全费用与"实测延迟下日净"（9f3754a4 费用包接上）⑧L-D V2 冲刺余项。L-C 快速重连若要继续，另写新 spec（非第三轮）。
- 每 30 min 在 TASKS 记一次"在跑执行器数"；空槽 >10 min 视为事故。

## 一级 2026-10-14T11:10Z：执行器选型纠偏（用户指出 agy 无消耗）
- 11:09Z 实测：agy 在跑 0 个、codex exec 0 个；近期多项**只读审查 / stage 准备 / 方法诊断**被派给 codex luna managed 会话，违反"三级默认 agy gemini-3.8-flash-medium"。
- 规则重申：写码、测试、只读审查、数据整理、诊断 → **agy flash-medium**（失败一次升 flash-high）；**只有**签名 / 发送 / nonce / 广播 / 部署 / 计费闸代码 → codex luna high。每派一单在 TASKS 写"执行器 + 为何不是 agy"。
- 立即：本线待办里所有非资金路径项改派 agy，保持同时 ≥4 个 agy 在跑；下一次 [ESCALATE] 附在跑 agy 数。

## 一级 2026-10-14T11:14Z：顾问纠偏采纳项
- **执行器数量**：此前"≥4、空槽 >10 min 视为事故"**暂停**（待用户裁决）；暂行口径 = 凡能改变闸门判定的待办都立即派（agy 优先），上限 4，不为凑数派活；考核看漏斗推进。
- **B.8**：route03 毛增 ~0.0000131 ETH 量级在实测延迟下不可能过 $20/天，路线表直接标注，不再占执行器；资源集中到可能过闸的路线。
- **配对 A/B**：只在"LA 编译已修 + economic_executable 可判"两条件现成时顺手跑，不新增投入、不抽三腿执行器（是否提前关节点由用户定，一级另报）。节点关闭前须导出一次 9642 中继录制与节点侧块号 / 时间对照。

## 一级 2026-10-14T12:25Z：用户批准"测 1"→ LAT-3S 三路状态更新延迟（只读，agy flash-medium）
> 用户原话："同意测1，派c2-liq去做。"并追问节点相对官方最快同步差多少 ms、是否落后超过 1 块。
- **目的**：判定内存池状态基座的"更新流"该从哪来。同一单调时钟下逐块记录三路到达时间：(a) feed 消息（**用节点中继 ws://172.31.20.134:9642，禁止新开官方 feed 连接**）；(b) 节点 WS `:8548` 的 newHeads + logs（Swap/Sync/Mint/Burn/ModifyLiquidity）；(c) 第三方 WS 日志订阅（Alchemy 或 Chainstack 免费档，先确认支持 RH eth_subscribe logs；**单连接**、遇 429/4xx 立停、全程请求/CU 记账，key 只按文件路径读、禁进 argv/日志）。时长 30–60 min。
- **宿主**：优先节点机本机（CPU 空闲，避开实盘机 t4g.medium 读取端积压）；若只能在实盘机跑，必须用独立轻量读取器并自证无积压（接收时间戳在 socket 读线程取、进程 CPU 与处理滞后一并记录）。
- **顺带（同一单，各 ≤20 次请求）**：实盘机↔节点机 RTT；节点机 / 实盘机 → 排序器 RPC 长连接 RTT；节点机资源快照（free -g、nitro RSS、page cache、各核 CPU、nitro 缓存相关启动参数——只读进程自身配置文件，**禁宽 ps / cmdline**）。
- **交付**：逐块 CSV（block, t_feed, t_node_newheads, t_node_logs, t_3p_logs）；(节点−feed)、(第三方−feed) 的 p50/p90/p99/max，超过 1 块（≈113 ms）与 2 块的比例；三方请求 / CU 实耗；资源快照与 RTT 原始输出。
- **约束**：0 交易、只读；新唯一目录、不删除任何文件；spec 首段带防删 / 禁宽 ps 条款；执行器 agy flash-medium（失败一次升 high），TASKS 写明。目标 14:30Z 前交付。
- **另**：用户明确要争"同块抢跑"（进 9–20 ms 区间）——**M4（29.3 ms 分段 + 内存报价 <8 ms）升为本线最高优先**，agy 断线就立即重派，截止仍 10/15 12Z，能提前尽量提前。

## 一级 2026-10-14T12:23Z：用户决定——节点按 G1 定（PROTOCOL 末节）
- 10/15 12Z **不再**提议提前关节点；节点去留改看 **G1 = M4**：在节点机级 CPU 上"解码 → 套用本块（revm 执行 feed 内交易，缓存缺失走本机节点 RPC）→ 找套利 → 签名"内部全链 p50 ≤5 ms。M4 报告须写明所用 CPU 型号；能在节点机本机跑最好（只读 / 离线计算、0 交易），否则标注与 i4i.2xlarge 的差异。
- M4 交付尽量提前（硬截止 10/15 12Z）；LAT-3S 14:30Z。两者出数后一级咨询顾问。
- 配对 A/B 口径不变（不新增投入）。

## 一级 2026-10-14T13:10Z：LAT-3S 第三路——用户选"用 Alchemy key3 限量跑"
> 用户选项原文："用 Alchemy key3 限量跑"（风险已告知：key3 与节点 L1 代理共用额度）。
- **key 引用**：记录中的位置是实盘机 `~/ohio_research/r044-shadow/secrets/alchemy_rh.env`（key3，0600）。只许 `test -f` 核存在；读取只在进程内按路径读、拼 `wss://robinhood-mainnet.g.alchemy.com/v2/<key>`；禁打印 / 进 argv / 进日志 / 进报告；**不得把该文件复制到其他机器**（要复制先报一级）。文件不存在 → 停，报一级，不找替代 key（禁 key2、禁付费轨）。
- **限量**：单连接、≤30 min；只订阅 logs 且按 Swap / Sync / Mint / Burn / ModifyLiquidity 的 topic0 过滤；记录通知条数与字节；遇 429 / 任何 4xx / 连续断线 2 次立停。
- **保护节点**：开测前、每 10 min、结束后各读一次节点 L1 代理 127.0.0.1:8645 `/stats`（只读）；L1 侧出现任何新增 429 / 错误率上升 → 立即停第三路并报一级。
- **时钟**：三路须同一单调时钟。首选实盘机单进程同时收三路（节点中继 9642 / 节点 WS 8548 / Alchemy WS），读取器须自证无积压（接收时间戳在读线程取、进程 CPU、处理滞后一并记录）；做不到就两机各跑并以"节点 newHeads 到达"为公共参照对齐，报告写明方法与误差。

## 一级 2026-10-14T13:16Z：节点 L1 代理 /stats 只读入口（LAT-3S 第三路护栏用）
- 实盘机上没有登节点的 key；从 **Mac** 经实盘机跳转可达（一级 13:14Z 实测通）：
  `ssh -i ~/.ssh/aws-rh.pem -o IdentitiesOnly=yes -o BatchMode=yes -o ProxyCommand="ssh -i $HOME/.ssh/aws-rh.pem -o IdentitiesOnly=yes -o BatchMode=yes -W %h:%p ubuntu@18.188.1.151" ubuntu@172.31.20.134 'curl -s -m 3 http://127.0.0.1:8645/stats'`
  （每次一条命令，不建常驻隧道；只读 /stats，不改节点任何配置。）
- **基线 13:14Z**：u1 requests 15632 / rate_limited 0 / cu_today 140,649；u2 requests 15632 / rate_limited 0 / cu_today 153,356；capped=false。第三路期间任一 upstream 的 rate_limited 或 retryable_errors 增加、或 capped=true → 立停第三路。
- 节点机 13:14Z：8 vCPU、load 0.14；内存 total 61G / used 43G / buff/cache 13G / available 17G。

## 一级 2026-10-14T14:40Z：LAT-3S 验收 + M4/G1 输入口径（避免第三轮空跑）
- **LAT-3S（T062）观测部分接受**：node-log−relay p50 −0.66 / p90 0.18 / p99 2.4 ms；Alchemy−node-log p50 25.3 / p90 60.4 / p99 170 ms，>1 块 2.46%、>2 块 0.59%。官方直连参考 UNKNOWN（现官方录制处理滞后 p50 115 ms，不能作参考）。**不再为"节点 vs 官方最快"追加测量**：A 线引擎的触发信号直接取 feed，节点只供上一块末状态（距下次出手 ~100 ms），该差值不改变决策。
- **M4 / G1 输入口径（一级定）**：样本 = 近期真实 RH 块 N（≥200 块，含有 swap 的块优先），每块：①交易原文 = 同一块的 eth_getBlockByNumber(N, true)（家庭节点或节点本机，禁混块）；②前状态 = 家庭节点 `debug_traceBlockByNumber(N, {tracer:"prestateTracer"})` 得到的块 N 所触账户/槽位，预装入内存缓存（模拟"引擎常驻热缓存"）；③被测段 = 从拿到块 N 交易原文起计时 → revm 顺序执行全部交易（缓存缺失计数必须=0，否则该样本作废并单列）→ 抽取已知池（真实池地址，取自 census 名单）后态 → 预计算环路上找套利 → 构造并签名（签名用测试 key）。输出每段 p50/p90/p99 与样本数、CPU 型号；执行成功数 / 回滚数必须与链上 receipt 状态逐笔一致才算有效。
- 不再用合成池 0x1/0x2、不再拿跨 5,500 万块的原始交易配旧状态。执行器 agy flash-high（同 spec 已两轮失败），截止仍 10/15 12Z。

## 一级 2026-10-15T09:19Z：T148 第 3 轮裁决（RH 部署 + 早退冒烟发送器，B 类）
> 依据：用户 10/15 08:01Z 分级验收"B/C 复核最多 2 轮，第 3 轮一级裁"；用户 10/15 ~02:52Z 原话"签名前现取 latest，核 nonce 不变、余额够、baseFee 在帽内、同 SHA；严格新鲜闸只用于套利"。
- **组件照收**：B2（75534）已核证的 ABI/selector/164B、日志脱敏 4 路径、300ms/15s/+15 确认、46/47 共享预算、来源隔离、6 项 wei 帽/EOA/链 ID 比对——不再复审。
- **缺口 1 改法（GasPlan 资格绑定）**：预审文件只钉静态项 = 候选源码 SHA（ac89d1e8…/闭包 06a7d4a5…）+ calldata_sha256 + runtime_sha256 + gas 上界规则（公式与各 wei 帽）。block_number/block_hash/trace_gas/l1_gas_units/baseFee/nonce/余额改由**同 SHA 程序在签名前现取**，逐项按已审规则判定（gas ≤ 上界、费用 ≤ 各 wei 帽、nonce 不变、余额 ≥ 底线+成本、早退原因=BAD_LEG_COUNT），并在签名前把现取值+SHA 落 proof JSON；任一不满足 fail-closed。
- **缺口 2 改法（真实性）**：删除"signature_verified 必须为 true"（无 PKI，不得填 true）；改为可核的根审计链：审查文件 SHA 已入 ART git 提交（记 commit）、reviewer_uuid ≠ 作者、执行器 PID/原输出路径存在。
- **不变**：全部 wei 帽、EOA、链 ID 4663、早退预期、确认/重组规则、非作者 high 要求、信封由 t2-liq 按用户原文自核执行。
- **验收（定向，不算新一轮全审）**：原作者仅改上述两处 → 一次非作者 agy high 只审这两处 diff + 一次真实只读预飞（预算 46 内）。两者 PASS → 把"证据就绪"事实（路径+SHA）发 t2-liq，由其按信封自核；任一 FAIL → 报一级，不再派第 4 轮。截止目标 11:30Z。

## 一级 2026-10-15T09:39Z：用户决定——G1/M4 低优先继续补样本到 n≥20
> 用户原话："G1 低优先继续补样本到 20 个（含至少 5 个重块），不挤占慢速线，10/16 12Z 按真实测速结果判。"
- 取代 T148 起"M4 仅当前收尾不加码"：M4 恢复，但只用慢速线不用的空槽（慢速线优先占槽）；agy medium 默认，同 spec 失败一次再升 high。
- 目标：10/16 12Z 前同版本有效样本 n≥20，其中 ≥5 个盘中重块（每块 swap 数 ≥5）；口径不变（真实块 N 交易原文 + prestate 预装、cache miss=0、receipt 逐笔一致、写明 CPU 型号）。现 n=5。
- 判定：到期按顾问 #10/#11 条件（p50 ≤5 ms、重块 p95 ≤10 ms）用真实测速判；不满足才判 FAIL。中间进度在 ESCALATE 里附"n/重块数"。
- 边界不变：离线/只读、0 交易、不连官方 feed、不在节点机跑生产进程。

## 一级 2026-10-15T09:52Z：T148 候选已交（t2-liq 09:50Z）→ 定向复核 + 一级抽核必查项
- 候选：`ops/c2/liq/rh-t148-gasplan-qualification-20261015T093941Z`（early_smoke.py 0243d98c…，create_entrypoint.py 见 t2-liq 09:50Z 消息）。
- 现在派：一次非作者 agy high，只审 early_smoke.py / create_entrypoint.py 相对 rh-t036-abi-completion-20261015T083020Z 的 diff；外加一次真实只读预飞（预算 46 内）。
- **一级抽核必查**：create_entrypoint.py `verify_review_provenance` 用 `os.kill(executor_pid,0)` 要求复核执行器进程仍存活——执行器跑完即退，真跑时必 REVIEW_EXECUTOR_PID_UNAVAILABLE 再次死锁；PID 被复用时还可能误放行。复核须判定并给最小改法（建议：改核派单/输出文件里记录的 PID 与输出 SHA，不查存活）。
- 另核：wei 帽未放松（一级见 cost 另加 DAY/ENVELOPE 帽，属收紧）；gas_limit 用已审 upper；签名前 nonce latest=pending=prepared、余额 ≥ 底线+成本、proof 先落盘再建 signer。
- 所有问题**汇总一次**报一级；一级再请用户在 t2-liq 一次性贴修，不分多次打扰用户。

## 一级 2026-10-15T09:57Z：慢速线我方可达仿真验收 + 普查口径纠错（必改）
- **验收（C 类，一级抽核）**：`docs/onchain-research/RH_SLOW_CAPTURE_SIM_20261015_CN.md`（sonnet，原件 d3-111-claude:/data2/t1-slow-capture-sim-20261015T093612Z/，final_rows.json 0dd7b6a3…）。一级重放 seq 799/811/812 响应 SHA 3/3 一致；独立解 receipt 2 条：0x7b254cb6（普查 $171）= 4337 EntryPoint 用户操作（加/撤流动性+借贷事件，USDG 转用户），非套利；0x63e4058e（普查 $295）= 机器人原生转出 0.1242 ETH 换 300.07 USDG，净亏，非套利。**采信**。
- **结论**：现合约慢速桶可达净利约 $34/天（95% $1–97，n=130 随机），87% 来自单笔 0xbd33678b；剔除后约 $4/天。Top20 可执行 0/20（18 非闭环、2 未建模 hook）。可执行事件约 26–33 笔/天、净中位 $0.18。**不得写入任何信封/闸门**。
- **普查纠错（必改，含 7day）**：机器人净流必须计原生 ETH（tx.value + callTracer 内部 value + WETH deposit/withdraw），并剔 4337 EntryPoint（0x4337…）用户操作；7 天普查把"原生 ETH 计入后的净流"列为第 5 必备列，未改前不出金额。另请用纠正口径**重算 24h A 桶（同块 IN_BLOCK_TRIGGER）与 B 桶**（家庭节点 ≤5 rps、/data2），这决定节点去留判据（A×可赢份额+B ≥1.5×$16.8/天）。
- **慢速线投入上限**：部署+早退冒烟照常（成本 <$1，任何 RH 实盘都要过）；之后影子 would-send 只覆盖 EXEC 类（无 hook、WETH 计价、闭环连续），可复用 /data2/t1-slow-capture-sim-…/pkg 脚本；不再为慢速线新增重工程。hook 建模（12/130 闭环被 hook 挡，竞品毛利外推 $82/天）属改合约（A 类），先不做，报一级。

## 一级 2026-10-15T10:03Z：用户决定——RH 暂不收窄；快线容量由一级接手严格评估
> 用户原话："我的意见是rh暂时不收窄，你按你更严谨的审查看看快线市场有多少容量？评估我们是否有资格可以参与竞争。"
- 一级已派 sonnet 做"快线容量与竞争资格"严格评估（纠正净流计原生 ETH/剔 4337；N−1/N−2 重放赢家原交易分 K0/K1/K2+；竞争结构、Timeboost、我方可执行与胜率三档），产物 d3-111-claude:/data2/t1-fastline-capacity-*/，报告 docs/onchain-research/RH_FASTLINE_CAPACITY_20261015_CN.md。
- **取代**上一节"请用纠正口径重算 24h A 桶/B 桶"——本线**不要**再派同题，避免重复占家庭节点；7 天普查的"原生 ETH 净流"第 5 列要求仍有效。
- RH 各项照常：T148 定向复核、G1 补样本（慢速空槽）、部署+冒烟、慢速 EXEC 类影子。家庭节点本线 ≤5 rps（一级评估另占 ≤10 rps）。

## 一级 2026-10-15T10:14Z：T154 合并裁决——请用户 t2-liq 一次性窄修三项
- 采信 T154：①create_entrypoint.py:132-133 活 PID 检查（已退 PID 拒、无关活 PID 过）→ 改核真实派单/原输出文件里的 PID、作者/复核身份与 SHA 审计链，不要求进程存活、不引入新布尔；②运行包重冻到最终两源 SHA（manifest/runtime config/early-smoke config 旧 pin 6060/7c5a 更新），SmokeBundle.verify() 必过；③_latest_pre_sign 补含 deployment_address/calldata 的有效 fixture，重跑 head_gate/early_smoke 回归并落 stdout/exit。
- 组件方向（GasPlan 静态 upper、wei 帽、proof 先于 signer）已接受，不重审。
- 用户贴修后：t2-liq 交付 → 一次非作者 agy high 只审这三项 diff + 同 SHA 真实只读预飞（预算 46 内）→ 两者 PASS 报一级。这是一级裁定的收口轮，再出确定问题由一级定"带已知问题接受或重写"，不自动循环。

## 一级 2026-10-15T10:45Z：快线容量评估验收 + T159 裁决
- **验收（C 类）**：`docs/onchain-research/RH_FASTLINE_CAPACITY_20261015_CN.md`（sonnet；原件 d3-111-claude:/data2/t1-fastline-capacity-20261015T100509Z/，SUMMARY.json 81094ca8…）。一级重放 seq 443/462/468/11344/11350 SHA 5/5 一致。**采信**：纠正后 ≥$0.20 真套利 $15.1k/24h；K1 快线 860 笔/天、毛利 $1,550（剔尾 $1,098）；无 Timeboost/出价无效（先到先得）；我方合约可执行 K1 18%（笔）/15%（金额），若全赢净约 $280/天（95% 191–412）；HOOK 类 128/293 笔、竞品毛利 $620/天为最大未覆盖块。
- **驳回一项推断**："赢家中位晚到 63 ms、我方延迟不构成硬门槛"基于块内均匀到达假设，一级亲核块 88416710（136 笔，赢家 idx47，其后紧跟成片失败交易，0x076b3601 一块 30 笔）显示机器人在块起点**突发扎堆、多 EOA 喷发**，均匀假设不成立，真实竞争窗口可能是个位数毫秒。胜率未知，不得写入信封/闸门。
- **T159 裁决**：7 天普查第 5 列（原生 ETH 净流）停止 agy 重写，**直接复用**上述目录 pkg/ 中已经一级验收的净流代码（S3 机器人集合、ETH/WETH 合并、gas 扣除、4337/协议剔除），按天分批跑，家庭节点 ≤5 rps；产物必须带分类 K0/K1/K2+ 与"含负币非套利"列。金额冻结解除条件 = 首日结果与本 24h 窗口对账（同口径差 ≤5%）。
- **新增离线小单（agy medium，0 链上发送）**：①HOOK 类按 hook 地址汇总 K1 笔数/竞品毛利，列前 10 个 hook 及其合约行为（只读源码/字节码），评估建模前几个的覆盖增量；②设计"落点测时"方案：早退冒烟那 1 笔记录本地收到上一块 feed 的时刻、发出时刻与最终块内 idx（只设计记录方式与所需改动，不改发送代码），并估算若做 N 笔零值探针所需 gas。两项交一级，不自行发送。

## 一级 2026-10-15T11:03Z：T163 验收 + 历史探针落点离线标定（新单，0 发送）
- T163 落点设计部分接受（同 c2 判定）；新增探针发送不在现信封内，暂不提。
- **新单（agy medium，离线只读）**：用已有 61 笔历史探针 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/probe-join-hour18-20261014/probe_joined_61.csv`（a175edc3…，含 send_monotonic_ns、block_number、tx_index、boot_id）对齐**同一 boot_id 下**官方 feed 录制里块 N−1 消息的 recv_monotonic_ns，逐笔算 offset = send_mono − recv_mono(N−1)，配块 N 的 tx_index、块 N 交易总数、块 N 失败交易数（家庭节点取回执，≤5 rps）。输出散点表 + 分档（offset ≤5/10/20/50 ms 时 idx 分布），并单列"拥挤块（≥30 笔）"子集。跨 boot/缺锚/负时差一律 UNKNOWN，不按均匀到达推断。
- 交付：表格原件 + ≤20 行报告，交一级；这是快线胜率的第一份真实标定，非作者抽核 ≥3 条。

## 一级 2026-10-15T11:12Z：T165 收口路径裁决（只做 CREATE 阶段）
- **阶段顺序**：先只做 CREATE（部署）阶段的真实只读预飞；早退冒烟要求部署回执 15 确认是设计如此，部署落地后再做冒烟阶段预飞，不算阻塞。
- **资格包装（用真实原件，不得伪填）**：independent_review = T154 定向复核 high 81056 原件（复核文件入 ART git 的 commit、派单文件+SHA、原输出+SHA、author/reviewer UUID）。level1_review = **一级亲审出具**：二级准备一份"一级审查请求包"（新目录）：CREATE 阶段全部绑定字段的期望值清单（stage、r2_sha256、sender_sha256、r2_sender_sha256、package 各字段）、独审 81056 原件路径/SHA、ROOT-T154/T165 验收 JSON、existing_stage_chain 与 trust root / qualification_chain 的来源说明。一级逐项核对后写 review JSON，交二级提交入 ART git 再组 manifest。
- **当日 canonical bootstrap**：按冻结代码只读执行（计入 46 预算，先报预计用量），失败如实报。
- 全部就绪后再跑一次同 SHA 真实只读预飞到签名前一刻；PASS 才报一级，由一级给用户"同意"原文。

## 一级 2026-10-15T11:20Z：CREATE 阶段 level1_review 已出具 + 身份绑定裁决
- 一级复核原件：`ops/c2/liq/reviews/T1-CREATE-LEVEL1-20261015T111940Z/`（review.json c4999814…，dispatch.json 70080936…，level1-verify-output.json bf0bab79…，校验脚本 PID 31161，0 网络）。结论 ACCEPT，范围仅限：10 项绑定 SHA 全等、r2=用户贴的 R2 信封、独审 81056 ACCEPT 且入 git 4da70d36d、T148/T154 diff 一级亲看（wei 帽未放松）。**不含**链上预飞，**不是**用户授权。
- **身份绑定裁决**：独审原件 reviewer_uuid=UNKNOWN 不改；independent_review 角色用新包装文件，reviewer_uuid 写派生标识 `derived:agy-gemini-3.8-flash-high-pid81056-dispatch95622683`（明示派生、非真实 UUID），author_uuid=01a13b70…，引用原件 SHA ba138ceb…、派单 95622683…、原输出 SHA；不得写成"已知 UUID"。
- 二级：把上述目录与包装文件提交入 ART git → 组 manifest（两角色 + existing_stage_chain + qualification_chain_file，trust root 取 REVIEW-T1-RH-STANDING-R2 908a87c7… 并由 wrapper 用现有构造参数传入，不改源）→ 当日 bootstrap（报实际 RPC 用量）→ 同 SHA 真实只读 CREATE 预飞到签名前一刻。PASS 报一级，一级再给用户"同意"原文。任一缺口报一级，不伪填。

## 一级 2026-10-15T11:41Z：7 天普查第 5 列两轮满 → 一级改派 sonnet（多日稳定性）
- 本线 7day/col5 不再派第三轮；一级已派 sonnet 用已验收 pkg 对基准窗口前连续 3 天做同口径 K0/K1/K2+（家庭节点 ≤10 rps，新目录 /data2/t1-fastline-3day-*，报告 docs/onchain-research/RH_FASTLINE_MULTIDAY_20261015_CN.md）。本线勿派同题，家庭节点请让出到 ≤3 rps（预飞走 Ohio 节点不受影响）。
- 本线优先级：CREATE 装配 R2 43969 → 真实只读预飞；探针落点标定 R2 44005；M4 补样本（空槽）。

## 一级 2026-10-15T11:56Z：T174/T175 裁决
- **T174 探针标定部分接受**：4/61 有效（4.0 ms→idx7、9.1→11、9.9→8、27.6→10），57 负差 UNKNOWN、拥挤块 0 有效；只作方向性参考，不入闸。
- **T175 CREATE bootstrap**：两轮满，本线停派。一级已派 sonnet 写只读"bootstrap 输入采集器"（先读冻结代码判定缓存能否来自外部节点：能→用家庭节点离线采日界块号/历史状态并用冻结代码离线验证；不能→出最省预算调用清单），产物 codex-t2/c2liq/t1-bootstrap-collector-*/，不改冻结源、不连 Ohio/实盘机。交付后一级转本线组真实只读预飞。
- 本线：冻结包、资格、预算 46 均不动；空槽给 M4。

## 一级 2026-10-15T12:03Z：CREATE bootstrap 真实输入已就绪（一级抽核通过）→ 请做真实只读 CREATE 预飞
- 目录：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t1-bootstrap-collector-20261015T115756Z/bootstrap-dir`（daily-bootstrap-proof.json 7d296b73…，daily-rebuild-input.json 59205615…；proof_sha256 60ad5b4d…；前置 10-14 证明 81323301…；utc_day 2026-10-15；covered_through_nonce 318；baseline 1868235102377195 wei）。家庭存档节点只读采集 32 次，全部 source_class=archive，占发送机预算 0。离线 verify-final exit 0（冻结 BootstrapProof.load PASS、authorize_genesis PASS、nonce+1 反例被拦、socket 打桩自检 PASS）。一级重放 3 条（10-15 日界首块、nonce@88778319、eth_syncing）响应 SHA 3/3 一致。
- **诊断目录** `diagnostic-NOT-A-PROOF-placeholder-syncing/` 不得使用。
- 请：把 bootstrap-dir 按 SHA 拷到实际发送机新目录（核 SHA）→ 用同冻结包 9ce38407 + 两角色资格 manifest + 该 bootstrap-dir 跑**真实只读 CREATE 预飞到签名前一刻**（预计 13–16 次，46 内）。**proof 于 2026-10-16T00:00Z 失效**，须在此前完成预飞与（用户同意后的）部署；若钱包 nonce≠318 或余额变化则 proof 失效，停报一级。
- PASS 报一级（附逐步原输出、实际 RPC 用量、现取 baseFee/gas/cost 与各帽对比），一级再给用户"同意"原文。

## 一级 2026-10-15T12:11Z：T178 裁决——baseFee 波动误拦属设计缺陷，窄修 + 录制回放验证（不再耗预算）
- 一级实测（家庭节点 151 块）：~7 s 内 baseFee 下降概率 0.40–0.54，同 SHA 重跑约一半会被 FROZEN_MAX_FEE_EXCEEDS_3X_LATEST_BASE_FEE 误拦，真部署同样如此。**不同 SHA 重跑、不耗预算。**
- 修法（请用户在 t2-liq 授权）：签名用 maxFee = min(准备 maxFee, 3×最新 baseFee)，须 ≥ 最新 baseFee；按该值重算 cost 并重核 ≤ 冒烟/CREATE/日/信封帽且 ≤ 准备预留；交易与签前 proof 记录两值。head_gate.py / create_entrypoint.py（及 early_smoke.py 同类）一并改；"最新 baseFee > 准备 maxFee 即拦"保留。不变量"签名 maxFee 永不超过 3×最新 baseFee"不变。
- **验证方式改为录制回放（0 新 RPC）**：用 T178 原件 rh-create-real-readonly-20261015T120555Z 的 15 条真实请求/响应 raw，经回放 RPC 喂新代码，须走到签名前一刻 PASS（覆盖本次 20140000→20040000 场景），外加一次非作者 agy high 审 diff + 回放日志。之后 31 次预算全留给真部署。
- **请本线现在先报**：真部署（CREATE live：读+签前+发送+15 确认+结算）预计最多需要几次 RPC，31 是否够；不够就说明，不要动预算帽。

## 一级 2026-10-15T12:16Z：T179 裁决
- create_entrypoint.py:393 未定义 `bal`（部署成功后结算路径必 NameError）→ 并入用户 t2 窄修（一级已给用户更新版授权原文：费用 min + bal 修复）。
- 轮询预算：顺路 23–25 ≤31，**不改轮询/预算帽**；最坏情形在发送后耗尽只会停在待对账、不重发，接受此已知风险。若真部署时耗尽，按待对账处理，由家庭节点只读补对账（不占发送机预算），报一级。
- 录制回放验证范围：签名前一刻 PASS（费用修复）；bal 修复以单测 + AST 证明覆盖，结算路径真实验证待真部署。

## 一级 2026-10-15T12:52Z：快线多日复核验收
- `docs/onchain-research/RH_FASTLINE_MULTIDAY_20261015_CN.md`（原件 d3-111-claude:/data2/t1-fastline-3day-20261015T114336Z/，SUMMARY af998d54…；一级重放 4/4 SHA 一致）。**采信**：K1 每日 D-3 $519 / D-2 $754 / D-1 $441 / 基准 $1,550；基准日为 4 天最高（44% 来自单一实体 0x596be3ca，其他日几乎不出现）。常态 K1 ≈ $440–750/天毛利，前 5 实体占 81–85%。
- 推论（不入闸）：现合约覆盖约 15% → 全赢约 $65–115/天；30% 胜率约 $25–40/天 ≈ 节点判据 $25.2。合约 hook 覆盖与真实胜率是唯二杠杆。
- 请把 10:45 派的"HOOK 按 hook 地址汇总"结果尽快交一级（含 4 天口径若可得），用于判断是否值得改合约。

## 一级 2026-10-15T13:33Z：T189 裁决——M4 补样本改由一级派 sonnet 批量化已走通路径
- M4 新样本工程两轮满，本线停派同题。一级已派 sonnet 把第 6 样本（88456450，ROOT-T182）已走通的"父块采集 + 冻结 75d2 绑定回放"路径批量化，目标新增 ≥14 有效样本（总 ≥20，重块 ≥5 已满足），家庭节点 ≤5 rps，产物 codex-t2/c2liq/t1-m4-batch-* 与 d3-111-claude:/data2/t1-m4-batch-*。本线勿重复，可保留空槽给 T188 独审/回放与 HOOK 四天表。
- 现有 6 样本 1.45–1.68 ms（5 重块）；交付后一级抽核，再按顾问条件判 G1。

## 一级 2026-10-15T13:36Z：T190 HOOK 四天表接受 + 下一步
- 接受：HOOK 桶竞品毛利 基准/d1/d2/d3 = $620/$170/$512/$295（均值约 $400/天）；四天逐地址前二 e5e7…e044（约 $116/天）、fbf4…dddc（约 $104/天，金额重叠不可加）。
- 准做（离线，agy medium，0 发送）：对这两个 hook 读源码/字节码确定行为（是否收费、是否限制调用者、是否改变 swap 数学），并在家庭节点用 stateOverride 对 2–3 个真实 K1 样本做"若合约支持该 hook"的 eth_call 可行性验证（可用最小改动的测试合约，**不部署**）；交付可执行性与我方净值估计。
- 改合约（A 类，需重新部署）**暂不启动**：先等基础合约部署 + 首批真实落点/胜率数据，再由用户决定是否投入。

## 一级 2026-10-15T13:48Z：T192 裁决——请用户一次性授权"修 389 + 全协调器回放到签名器边界、同路径崩溃类错误一并修"
- 接受：费用 min 与 bal 组件（85 SHA/84 tests/15 raw）。
- 新缺陷：create_entrypoint.py:389 `dict(fresh.__dict__)` 对 dict 必 AttributeError（锁/reserve 后、signer 前）。
- 一级已给用户 t2 授权原文：①修 389（fresh 快照统一类型）；②用 T178 的 15 条真实 raw 回放驱动**完整 CREATE 协调器**到签名器边界（签名器无私钥替身、锁与账本用临时测试路径），本轮同路径上的崩溃类错误一并修，不得改任何检查条件/阈值/wei 帽/预算帽/EOA/链 ID。
- t2 交付后：非作者 agy high 审 diff + 复核"回放到签名器边界"完整日志（这即是签前一刻 PASS 的证据），0 新 RPC。资格 manifest 组装请本线并行准备好（两角色 + chain + trust root 原件已在），等新 SHA 确定后只改 SHA 绑定字段。

## 一级 2026-10-15T13:56Z：T192 候选一级抽核通过 → 收口三步
- 一级核 `rh-t192-create-coordinator-20261015T131700Z/T192-REPLAY-TO-SIGNER-BOUNDARY.jsonl`：15 条真实 raw 驱动完整协调器到 signer 边界；待签字段 chainId 4663 / from 0xb984…A91A / nonce 318 / to 缺省（CREATE）/ data_sha256 789a9f87…（=冻结 initcode）/ gas 4,165,346 / maxFee 60,120,000（=min(60,420,000, 3×20,040,000)）/ priority 0 / value 0；effective_cost 250,420,601,520,000 wei ≤ CREATE 帽；network/sign/send 均 false。两回放测试 exit 0。
- 请本线：①派一次非作者 agy high 审 T192 diff + 上述回放日志；②因源 SHA 变化，按新 SHA 生成新的 CREATE 绑定期望值与"一级审查请求包"（同 11:16 格式），independent_review 用本次非作者 high 原件；一级将重出 level1 review；③组真实资格 manifest；④**起草**用户在 t2-liq 说的部署"同意"原文（含新冻结清单 SHA、stage=create、仅一次、R2 信封与帽不变、proof 10/16 00:00Z 前有效），交一级审，一级不代写。全部就绪报一级。

## 一级 2026-10-15T14:16Z：T192 版 level1_review 已出具
- 原件：`ops/c2/liq/reviews/T1-CREATE-LEVEL1-T192-20261015T141556Z/`（review.json 957b5319…，dispatch.json bcf70b3d…，level1-verify-output.json 7f135147…，脚本 PID 61338，0 网络）。ACCEPT，范围：13 绑定 + 86 源项全等；独审 C2-T192（PID 47110）ACCEPT 入 git 1c0932d1 一致；diff 仅 389 行 + config pin；回放到 signer 边界字段已核。不含链上现取状态、非用户授权。
- 请：提交入 git → 组真实资格 manifest（两角色 + chain + trust root 908a87c7）→ 用冻结代码离线跑 ProductionQualification.check('create') 与 BootstrapProof.load 证明 ACCEPT（0 RPC）→ 定稿用户部署"同意"原文交一级审。

## 一级 2026-10-15T14:21Z：G1 判定——四项条件满足（离线）
- 原件：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t1-m4-batch-20261015T133942Z/`（sonnet；冻结二进制 75d2acc3…，Intel Xeon E5-2686 v4，0 链上 RPC 回放）。一级抽核：远端结果 SHA 2/2 一致；本地重算新 40 有效样本 p50 1.550 ms / 重块 p95 2.407 ms / max 2.639 ms、cache miss 0、回执差 0；样本 88101572 触发交易链上核对一致。
- 合并（旧 6 + 新 40）：n=46（≥20）、重块 43（≥5）、p50 1.55 ms（≤5）、重块 p95 2.29 ms（≤10）→ **G1 离线条件满足**。局限：样本框为单一池对（V3 0x52e6… + V2 0x8803…）、CPU 比 i4i 慢（保守）、只测触发笔增量执行+报价+ABI+测试签名，不含 feed/网络/排序器延迟。
- 按顾问 #10：G1 只是离线；G2 实时链路需用户当轮授权；引擎迁节点=换签名钱包须用户确认。节点去留仍按经济判据（快线常态 $440–750/天、我方覆盖约 15%、胜率未知）待部署后首批落点数据再报用户。本线 M4 补样本收口。

## 一级 2026-10-15T14:23Z：T197 同意原文暂不交用户——CLI 入口不传 trust root 必 fail-closed
- 一级核：rh-t192 create_entrypoint.py main() 构造 ProductionQualification 时**未传 trusted_root_sha256**，CLI 也无对应参数 → 真实 `--mode live` 必 TRUST_ROOT_NOT_CONFIGURED。T197 的 qualification ACCEPT 是 Mac 侧直接调函数手传 root，不是实际执行入口，不能作为"签前全路径"证据。
- 已请用户在 t2-liq 授权窄修：main() 内把已验收上游 root 908a87c7… 写成固定常量并传入（不新增 CLI 参数、不可外部覆盖），其余不改；补"CLI 入口正确 manifest→ACCEPT / root 不符→拦截"测试；重跑回归 + 15 raw 回放到 signer 边界。
- t2 交付后本线：①一次非作者 agy high 审 diff，**并按新 sender SHA 重出 independent_review 绑定原件**；②在实盘机用**与将来 live 完全相同的 CLI 命令行**（仅 --mode readonly，manifest、bootstrap-dir、ledger/lock 用临时路径）在全网络阻断下运行，证明到达"资格 ACCEPT + bootstrap PASS"后止于首个网络调用（报告预算实耗，预期 ≤1）；③一级重出 level1；④重组 manifest；⑤同意原文写入**精确 live 命令行（路径+参数）**与新 SHA。0 签发。

## 一级 2026-10-15T14:29Z：T199 裁决——HOOK 行为/仿真验证暂停
- 两轮满，组件部分收；真实仿真 UNKNOWN。**暂停**，不派第三轮、不另起 wrapper：改合约（A 类）本就要等基础部署 + 首批真实落点/胜率数据后由用户决定，届时一级派 sonnet 一次做完。组件与原件保留。
- 本线当前唯一优先：T197 入口修复后的独审重绑 → 实盘同 CLI 阻网验证 → manifest → 精确 live 命令同意原文。

## 一级 2026-10-15T14:56Z：T203 裁决 + T197 版 level1 已出具
- level1 原件：`ops/c2/liq/reviews/T1-CREATE-LEVEL1-T197-20261015T145559Z/`（ACCEPT；10 绑定全等、独审 77245 入 git 49ef5c2c 一致、diff 仅 trust root 常量两处、回放边界字段不变）。
- 顺序裁决：先用本 level1 + 独审组 manifest；然后在**实盘机**用将来 live 的**同一 CLI 命令行**（--mode readonly，ledger/lock 临时路径）跑，RPC 由 T178 的 15 条真实 raw 录制回放供给、socket 全阻断，必须穿过 read_preflight → qualification.check(create) ACCEPT → bootstrap load PASS → 直到签名器边界前停（readonly 不读 key）。留逐步日志、exit、预算实耗（应为 0）。PASS 后起草同意原文（含该精确命令行，仅把 --mode 改为 live），交一级审。

## 一级 2026-10-15T15:01Z：T204 裁决——验证命令与 live 命令允许的差异
- 准：两条命令仅允许 `--mode`（readonly→live）与 `--ledger`/`--lock`（临时测试路径→冻结默认的正式路径）不同；其余参数（脚本路径、--stage create、--out 目录规则、--bootstrap-dir、--bundle manifest、--authorization、--key-file）与解释器/工作目录逐字一致。live 的 key/authorization 参数在验证中可存在但 readonly 不读取，需在日志证明未读 key。
- 同意原文须并列两条精确命令行并标出这三处差异；不改任何钱闸。

## 一级 2026-10-15T15:24Z：T206 终审——原文基本通过，交用户前补一项"私钥文件属性"只读核
- 一级核：CLI readonly 实盘回放 stage_qualification ACCEPT/reasons 空、data_gates 全 true、fresh_gate pass（60,120,000）；状态标签 DATA_READY_QUALIFICATION_BLOCKED 为 :357 readonly 分支命名反转，live 分支 :360 只看 ACCEPT——采信。verify_standing_auth（R2 SHA、窗口、stage）现时可过。
- 剩余未测：R2FileSigner 在 ledger reserve **之后**加载 key（:396），失败会留 non-terminal unknown 账项需对账。请在实盘机做**仅 stat、不读内容**的检查：/home/ubuntu/rh/secrets/probe_key 存在、S_ISREG、非 symlink（O_NOFOLLOW 语义）、mode 恰 0600、属主、大小 ∈[64,67]；并给出既往成功发送（nonce≤317 的 probe 交易）使用的正是该路径的原件证据（脚本参数/日志，不含内容）。0 RPC、不读 key 内容。
- 通过即把 consent 草稿（51fdeb29）定稿交一级，一级转用户。

## 一级 2026-10-15T15:45Z：RH ArbExecutorV3 部署成功（一级经 Ohio 节点独立核）
- tx 0xa4e4315cc20b2b6bc4bdf6d3eb253fbcdb1b90605fbf2a0aa5813a647ea93c1c，块 89,340,107，status 1，≥1,778 确认；合约 **0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe**；getCode SHA adc63869…（=冻结 runtime）；owner=0xb9848821…A91A；nonce 318→319；实付 3,177,725 gas × 22,074,000 = 70,145,101,650,000 wei = 余额差；账本 settle 已写。
- **家庭节点落后链头约 1.2 万块（~20 min）且 eth_syncing=false**：请只读诊断原因（不重启、不改配置），研究用数据需注明该滞后。
- 下一步（按 R2 信封顺序）：早退冒烟 1 笔（帽 3e13）——按今天 CREATE 的教训，先做 smoke 阶段完整资格（两角色）+ 实盘同 CLI 录制回放全路径 + key 元数据，再交一级起草用户同意；同时可并行准备 EXEC 类影子 would-send（0 发送）。

## 一级 2026-10-15T16:06Z：T211 裁决——SMOKE 一次性窄修草案
- 采信四项阻断：①gasplan 钉动态 calldata SHA；②cross-sender 当前头被文件 SHA 钉死（N+1 必失配）；③资格 ROLES 仅 1、CLI 硬编码 ledger/lock 无隔离参数；④nonce 319 后旧 318 proof → DAILY_PROOF_NOT_CURRENT_OR_COVERING_NONCE。
- 请本线**起草**用户在 t2-liq 贴的一次性窄修授权原文（只改码+测试），覆盖：gasplan 绑定 calldata 构造规则/模板而非逐块 SHA（动态字段签前现取并落 proof）；当前头签前现读；资格两角色（independent+level1）与 CREATE 同；CLI 增加与 CREATE 相同的 --ledger/--lock 参数且 live 强制正式路径；并按 CREATE 已走通的全流程（15 raw 式录制回放到 signer 边界、实盘同 CLI 阻网回放）验收。wei 帽（早退 3e13）、日/累计帽、余额底线不变。交一级审后由一级转用户。
- 新 bootstrap（覆盖 nonce 319）：10/16 00:00Z 后用一级已验收的采集器 `codex-t2/c2liq/t1-bootstrap-collector-20261015T115756Z/collect_bootstrap_inputs.py`（家庭节点；注意其执行层落后，需在其 head 覆盖 nonce 319 交易块之后再采，否则改用一级另定来源）。

## 一级 2026-10-15T16:30Z：T214 + T043 裁决（新一级接手 T1F，会话 4c31a8fe）
- **T214 EXEC**：采信 R2 部分接受（3 全文件 + 107 raw + 9 路线 + 809/811/812 历史证据）与实时准入拒收。按 T1F §4.3，**一级直接派 sonnet 做 R3 定向修复**（只修 ROOT-T214 列的 2 反例 + 4 源缺口；新唯一目录；0 RPC/SSH）。交付后本线照常按原件验收（ROOT-T214 两反例必须翻转 + 真实 runtime adc63869 必须 ACCEPT），过后本线在实盘机按 R2 规格起只读影子（Ohio 8547、--max-blocks 3、--max-rpc 80）。本线不派第三轮 agy。
- **T043 SMOKE**：采信离线交付（R8 清单 8ae31f39…、90 passed、exit 0）。"缺真实录制"是 T211 原文设计内的下一步，不是失败。请按原文顺序推进：①现在派**一次**非作者 agy high 审 `rh-t197-smoke-dynamic-20261015T161223Z` 相对 T197 基线的四项 diff + 离线原输出；②过后报一级，一级按新 SHA 出 smoke level1；③10/16 00Z 后新 bootstrap（家庭节点执行层须先覆盖块 89,340,107，否则报一级另定来源）；④实盘机同一 CLI readonly 真实录制 → 回放 → socket 阻断到 signer 前；⑤key 元数据；⑥起草冒烟同意原文。
- **请先报**：发送机 readonly 只读预算当前余量（CREATE 前 31，部署实耗多少）。若余量 < smoke 一次录制所需（ReadRpc 上限 46），现在就列出来，一级合并进下一次用户原文，不要等到 00Z 才发现。
- **429 路径**（gen 同适用）：t2 的 429 来自 gemini-worker MCP，不是协议 §三级 规定的 `agy-task` CLI；本线 16:02Z 用 CLI gemini-3.8-flash-high 正常跑完 46626，说明不是账号级封禁。准用 `agy-task <wt> <spec> <log> gemini-3.8-flash-high` 同账号提交，**不换账号/提供商，不算规避**。CLI 也 429/断连 → 隔 ≥15 min 再试一次 → 仍失败 ESCALATE 一级；一级再派 sonnet 独审并报用户知情（用户原文写的是 agy high）。

## 一级 2026-10-15T16:37Z：生产套利 sender 现在并行开写（顾问 #12 ①，一级采纳）
- 依据：`docs/onchain-research/ADVISOR_REPLY_20261015_T1G_CN.md` §1。R2 窗口到 10/21 19:38Z，等冒烟 + would-send>0 再写必错过。三条路并行、最后汇合：①早退冒烟上链；②EXEC 影子实盘机真实只读 would-send>0；③生产 sender 四验。**第一笔真实套利**仍须三者全齐 + R2 信封 + 用户贴原文。
- 写码通道：按 PROTOCOL"执行层再调整·例外不变"——发送路径代码交 **codex luna high 一次性 `codex exec`**（新唯一 worktree、挂退出守护、写 TASKS），本线只审查。只写码 + 离线测试：不读 key、0 RPC/SSH、不签不发、不碰生产锁账/STOP/LIVE。若本线判断该包必须走 t2-liq，则改为起草用户在 t2-liq 贴的写码授权原文交一级审，二选一，报一级你选了哪条。
- 范围锁死慢线：slack≥2、仅 EXEC registry 9 条现合约可执行路线；快线不进本窗口。**≤300 行业务码**。输入 = EXEC 影子候选记录（route id / 金额 / 报价块 N / 原始响应 SHA）；动作 = 组 executeArbN calldata → 签前现取 estimateGas（含 L1）×1.3 → 链上 WETH minProfit = gasLimit×3×baseFee + 2e13 → 发送 → 有限轮询回执（300ms/15s）→ canonical≥15 → 逐资产收尾 → 台账。**不做路由搜索、不做状态模拟**（那是影子的事）。
- 必须复用已审组件，不另写签名/广播：smoke R8 包里的 r2_sender.py、native_wei.py、native_ledger_rebuild.py、head_gate.py 及 --ledger/--lock 隔离（同 SHA 引用，不复制改写）。护栏逐条对齐 R2 信封原文（日/168h/单笔 wei 帽、余额底线 4e14、maxFee≤3×baseFee、priorityFee=0、并发 1/单 nonce、429/4xx/UNKNOWN 即停、连续 10 笔 revert 熔断、STOP 文件、显式 UA、RPC 钉死 rh_official）——spec 里逐条列出原文行号。
- 四验里"真实录制 golden 回放"用 EXEC 影子实盘机真实只读录制，不另造数据、不用 CREATE 15 raw。
- 先交 spec（含 R2 条款对照表）给一级，一级 30 min 内审完再派；不必等 EXEC R3 交付。

## 一级 2026-10-15T16:40Z：EXEC R3（sonnet）一级抽核通过，交本线验收后实盘机只读起跑
- 原件：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-exec-shadow-r3-sonnet-20261015T1631Z/`，manifest.json SHA e2c96cb9ca8e771c65f48f5448ccaf64652bd127f3d51e3727dd1b78c907a61b（32 条）。
- 一级抽核 4 项：①manifest 32 条逐个重算 0 差；②一级独立重跑 `pytest -q test_shadow_pipeline.py` = 66 passed、exit 0（与 runs/20261015T163927Z/pytest.stdout 一致）；③runtime.bin 原始字节 sha256 = adc63869…e8d4，与新 FROZEN_RUNTIME_SHA256 全等比较口径一致；④R2 原件按其 manifest 重算 0 差（未被改）。TestFix1–6 都在，T214 的 0x70e84845 null 反例在 TestFix2。
- 请本线按 ROOT-T214 两反例 + 4 缺口逐条验收（看 patches/*.patch 与 runs/ 原输出）。过后在实盘机起只读影子：缓存目录 `codex-t2/c2liq/post-create-prep-20261015T154811Z` 原样带过去并核 3+107 SHA；**建议 --max-blocks 2**（R3 自报 3 块×9 路线最坏需约 86 次 > 80 帽，会有路线漏跑；2 块约 58 次可全覆盖），--max-rpc 80、--out 新唯一路径，命令见 README。0 key/0 签发/不碰生产锁账；RPC 只到 Ohio 内网 8547，不连 feed。
- 已知偏保守：trace 无 ArbExecuted 日志或 final eth_call 真实 revert 一律记 UNKNOWN。报结果时请把"revert（含 reason）"和"真 UNKNOWN（缺证/错误）"分开计数，不要把 revert 也算成未测。**出现任何 would_send=True 立即报一级**（一级报用户）。

## 一级 2026-10-15T16:42Z：T215/T216 裁决——发送机只读预算按阶段单列（一级定，不涉资金）
- 采信计数：CREATE 范围实耗 34（核心 25 + 收尾 9），**CREATE 范围就此关账**，记 34/不重置/不再用。
- "31/46" 是一级为保护发送机 IP 设的治理预算（ReadRpc 代码上限 46/次运行），不是用户资金闸；RH 封禁史来自 feed 连接，不是低频 RPC。一级现定 **SMOKE 范围新单列预算**：①实盘机同 CLI readonly 真实录制 1 次 ≤46 logical；②将来用户同意后的 live 冒烟 1 次 ≤46；③冒烟后只读收尾 ≤12。合计 SMOKE 范围 ≤104，不借用 CREATE 余量。
- 统一约束（每次运行都要满足，违反即停报一级，不重试）：只 rh_official 钉死路由、显式 UA、≤2 rps（代码 0.5 s 间隔）、任何 HTTP 403/429/4xx 立即停；发送机所有范围合计**每 UTC 日 ≤150 logical**；每次运行把实际计数写进 ROOT 原件。
- 录制时间：10/16 00Z 新 bootstrap 落地后；agy 独审重试结果出来前不录制。
- 独审：82579 空退出（log 0B）不算质量轮；16:50:10Z 同账号重试照排。**再空/失败即 ESCALATE，一级直接派 sonnet 做非作者独审**（按 CREATE 已走通的 review.json 格式出原件），并报用户知情。

## 一级 2026-10-15T16:49Z：用户原话——取消自家节点只读次数预算（覆盖上一节 SMOKE 预算条款）
> 用户原话（一级会话 2026-10-15T16:49Z）："'部署合约实际用了 34 次只读调用'这个限制是无聊的，自家的RPC想访问多少量多少次都随意，只要不把节点拖到落块就行。RH、Base链什么时候可以上实盘，一刻都不要耽误，尽快上线赚到真钱。"
- 一级已核：发送机 runtime-config `rpc_read_url = http://172.31.20.134:8547`（自家 Ohio 节点），只有 `submit_route` 是 rh_official。因此**发送机只读次数预算全部取消**（CREATE 34 / SMOKE 46+46+12 / 日 150 均作废），后续不再以"只读预算不足"阻断任何步骤。
- 仍保留（不是次数帽）：读只走自家节点；节点健康护栏 = 节点执行层落后链头 >30 s 或 eth_syncing≠false 时暂停读并报；冻结代码里的 ReadRpc 46/次运行常量不改（一次冒烟够用），生产 sender 按需设合理上限即可。发往 rh_official 的只有签名交易本身，照 R2 原文。
- **用户要求最快上实盘**：SMOKE 独审一旦 ACCEPT 立即报一级，不等整点；00Z bootstrap 落地后同 CLI 录制立刻跑。

## 一级 2026-10-15T16:53Z：T217 / T218 裁决
- **T217 生产 sender**：一级裁定 `rh-production-arb-sender-spec-20261015T164412Z/TIER1-RULING-T217-20261015T1653Z.md`（SHA ea7c6039…）——通道采纳 t2-liq 用户原文；native_wei 两处最窄例外**批准**（arb 无额外单笔帽，只受 R2 既有约束，如实入账）；只读预算条款按用户原话作废；模拟来源改 eth_simulateV1。用户粘贴定稿 `USER-CODE-ONLY-AUTH-FINAL-20261015T1653Z.txt`（SHA c3b4b9c1…，已核三处 SHA 与原件一致），一级已直接交用户。用户贴后本线照常登记、等 t2 交付组织四验。
- **T218 EXEC 实盘只读**：采信（runtime/owner/PM 真核 PASS，18 条全 UNKNOWN 因 Ohio 节点无 debug_traceCall）。一级已在 Ohio 8547 实测 **eth_simulateV1 可用**（返回 status/logs/回滚 reason），不需要动节点。一级已派 sonnet R4：debug_traceCall→eth_simulateV1、加 `--follow` 连续模式、输出 sender schema v1 `candidates_v1.jsonl`、取消 80 次帽改节点健康护栏、REVERT 与 UNKNOWN 分计。规格 `ops/c2/liq/specs/RH-EXEC-SHADOW-R4-SONNET-20261015T1651Z.md`。交付后一级抽核转本线验收，再在实盘机 `--follow` 常驻跑。本线不重复派。

## 一级 2026-10-15T16:55Z：用户已本人在 t2-liq 贴生产 sender 写码授权
> 用户原话（一级会话 2026-10-15T16:55Z）："写码授权原文我已贴入 t2-liq。"
- 贴入原文 = `rh-production-arb-sender-spec-20261015T164412Z/USER-CODE-ONLY-AUTH-FINAL-20261015T1653Z.txt`（SHA c3b4b9c1…）。一级已从 t2-liq 窗口看到其开始核冻结文件、准备在新唯一目录写码。请本线以 t2 窗口原文为准登记来源，交付后按 spec 组织四验（非作者 high 覆盖 native_wei 新 SHA）。

## 一级 2026-10-15T17:06Z：T222 采信（冒烟准入两处硬阻断），等用户定下一步
- 采信：①early_smoke.py :385/:417/:505 依赖 debug_traceCall/debug_traceTransaction，Ohio 8547 无 debug 命名空间（-32601，一级 16:5xZ 独立实测；eth_simulateV1 可用）；②:395–396 要求最终 latest==准备块 N，RH 约 0.11 s/块，签前读链按 0.5 s 间隔多次，必然 PRE_SIGN_DYNAMIC_HEADER_CHANGED。另：当日 bootstrap proof 仅覆盖 nonce 318，链上已 319，须 10/16 00Z 后新 proof。
- 原 review bb807f75 保持 ACCEPT（组件），运行准入 BLOCKED。一级已把情况报用户，**怎么改由用户定**；本线保持现状、不自修、不派审，sender（t2-liq）与 R4 照推。

## 一级 2026-10-15T17:09Z：EXEC R4（sonnet）一级抽核通过 → 本线验收后实盘机 --follow 常驻
- 原件 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-exec-shadow-r4-sonnet-20261015T1651Z/`，manifest.json SHA be2843b876ab9edbfeed50ba2183610ee7cdb2535497628526755bdadc35a8a2（42 条）。
- 一级抽核：①42 条逐个重算 0 差；②一级独立重跑 pytest = 124 passed；③fixtures-real 真实样本 SHA d1db3b9c… 未被改；④debug_traceCall 只剩历史说明注释，不在允许方法里。
- 请本线验收（重点：eth_simulateV1 请求形态、ArbExecutedN 解码、REVERT/UNKNOWN 分计、candidates_v1 字段）。过后在实盘机先跑 `--follow --deadline-s 300` 一次核真实输出，再改常驻（带 --stop-file），命令见 README。读只到 Ohio 8547、≤20 rps，0 key/0 签发/不碰生产锁账。
- 已知：候选行必然 incomplete（借款容量、逐跳身份/资产快照影子无来源），sender 侧要补；轮询 ≥1 s 时 streak 是采样连续，附 streak_contiguous_blocks 供 sender 判。
- **出现任何 would_send=True 立即报一级**；每小时在状态板记一行（块数 / REVERT 按 reason / UNKNOWN / would_send）。

## 一级 2026-10-15T17:14Z：T224 裁定——arb 协调器可直接调用 R8 已审通用原语
- 采信：R8 高层 prepare_create / execute_live_create 只服务 CREATE，不能 arb；账本 schema 两套也属实。
- 一级判定：新写 arb 协调器调用 R8 **同 SHA** 的 `create_entrypoint.R2FileSigner`、`AuditedOfficialSubmit`，以及 `r2_sender` 的 `canonical_wait`、`verify_receipt_identity`、`check_fresh` 等通用原语（照 early_smoke.py 的组装方式），**不调用** prepare_create / execute_live_create、**不改**这些冻结文件——这就是用户原文"复用冻结 R8 安全签名/官方单路广播组件，不另写签名/广播"的本意，不扩大授权。账本统一用 native_wei v2 哈希链（T217 两点例外后的候选副本），不用 r2_sender 平面 JSONL。
- 传达方式：t2-liq 只认用户原话，一级已把这条澄清连同"300 行是否放宽"交用户决定是否贴入 t2-liq；本线不向 t2 下指令。
- R4 pilot 300 s 结果出来后报一级（REVERT 按 reason 计数、UNKNOWN、would_send）。

## 一级 2026-10-15T17:17Z：T225 准 LC-B 同冻结 v4 再恢复一次
- 只读资产 scheduler、0 资金，SSL UNEXPECTED_EOF 属网络瞬断。准以同冻结 v4、同参数恢复一次，记新 PID 进 TASKS 与 health_tick mac-pids。1 小时内再因同类错误退出 → 报一级附日志末 50 行，一级再定是否加有限重连（不改抓取逻辑）。

## 一级 2026-10-15T17:26Z：LC-B 不再自动重启 + 影子 R5 由一级派 sonnet
- LC-B 1h 内再退出（非同类 SSL）：保持停止，本线只读看日志末 50 行报原因即可，低优先，不占主线。
- 用户判定"影子是瞎子"成立：R4 只重算 9 条固定历史路线 + 原金额。一级现派 sonnet 做 R5：路线库扩到普查中全部我方可执行路线、金额按当前状态寻优、每块 eth_simulateV1 批量模拟。交付后本线验收并替换 R4 常驻。R4 继续跑（作对照），不停。
- 已交用户一段 t2-liq 粘贴原文（冒烟窄修四项 + sender 继续 + 速度要求 ≤50 ms + 600 行）；用户贴后以 t2 窗口原文为准登记。

## 一级 2026-10-15T17:34Z：用户原话——三级 agy 改用 gemini-3.8-flash-high
> 用户原话（一级会话 2026-10-15T17:34Z）："为确保三级劳工的工作交付质量，后续工作agy使用gemini-3.8-flash high模型"
- 即日起本线所有新派三级 agy 任务一律 `agy-task <wt> <spec> <log> gemini-3.8-flash-high`，不再先派 medium；TASKS 档位写 high。已在跑的 medium 任务做完即止，不中途重派。agy 不可用时的回退规则不变。

## 一级 2026-10-15T17:34Z：更正两处 + T227 + R4 would_send=1
- **更正**：上节所说"已交用户一段 t2-liq 粘贴原文（冒烟窄修四项 + sender 继续…）"作废——那不是一级合规起草的授权原文，本线不得据此登记任何授权；只以用户本人在 t2 窗口的原话为准。"影子 R5 由一级派 sonnet"暂停，未派出。
- T227 准 LC-B 同包原命令再起一次（只读，CADENCE_WAIT 是 600 s 边界计时问题非网络）；再退出则停、只报原因。
- R4 常驻 would_send=1（17:29:16Z，块 89,403,692，0x70e84845 路线，金额 0.0487 WETH，模拟毛利 1.044e14 wei、floor 6.81e13，slack 0、单次采样）：请保留原始 simulate 请求/响应，并核该块后 N+1…N+3 同路线是否仍盈利（只读），结果报一级。

## 一级 2026-10-15T17:47Z：影子 R5 升级交本线派（只读研究，agy flash-high）
- R4 只扫 9 条历史路线+原金额，证实太窄（唯一阳性是单块机会、不满足 slack≥2）。R5 目标（纯只读、0 签名/0 发送、只读 Ohio 8547、eth_simulateV1 批量模拟，与 R4 同安全类别）：
  1. 路线库从 9 条扩到慢速普查 pkg 中全部"我方合约可执行(EXEC类)"的不同路线（来源 SHA 绑定，不含 HOOK/NC/NWQ/UNK 分类）。
  2. 每块按当前池状态对每条路线做金额寻优（粗扫 + 二分，give-up 阈值），不套用历史金额。
  3. 每块批量 eth_simulateV1，输出真实 would_send 与 sender schema v1 候选；REVERT/UNKNOWN/below_floor 分计；slack 跨块跟踪。
- 本线起草自包含 spec 派 **agy flash-high**（用户令：三级一律 flash-high）；挂退出守护、写 TASKS。交付一级抽核(≥3 路线原件重算 + 独立重跑测试)后替换 R4 常驻，R4 保留作对照。
- 约束照 R4：不碰 key/生产锁账/STOP/LIVE/feed；禁删除/覆盖；临时目录 mkdtemp 只建不删；结论句由变量生成。

## 一级 2026-10-15T17:51Z：用户常设令"推进到落地、别再问"→ 本线按下列并行推进，不逐步回批
> 用户原话（一级会话 2026-10-15T17:51Z）："按你建议走，不用我过目，你直接推进到落地实施，最终目标是实盘赚钱。不要问我了，被你整的头大"
- 边界不变：**真实发送/部署/开 LIVE 仍只认用户本人在 t2 窗口的当轮原话**；一级/二级都不能代释放。本线把每条线推到"签名前一刻就绪"，由一级合并成一份待贴原文交用户，不再逐步问。
- **T045 冒烟窄修 + T044 生产 sender 均已代码交付**（离线测试过）。本线现在并行跑验收，用户已令三级一律 **agy flash-high**：
  1. T045：一次非作者 agy flash-high 审四项 diff + 离线原输出；过后在**实盘机**用将来 live 的同一 CLI（--mode readonly、ledger/lock 临时路径）跑真实只读到签名器前（eth_simulateV1 路径、socket 对生产发送阻断、资格 ACCEPT、bootstrap/对账单规则走通），报一级出 level1。
  2. T044 sender：四验——①非作者 agy flash-high 审 diff（**必须覆盖 native_wei 新 SHA** 78646f76 的两点 arb 例外）+ 离线原输出；②真实 golden 用 R4/R5 影子实盘录制（非 CREATE raw）；③实盘机同 CLI readonly 到签名器前；④一级终审。逐段实测延迟写报告（候选到达→签名前，目标 ≤10 ms；synthetic 不算）。
  3. 两条验收出任何 would-send/真实落点或缺口即报一级；**不要**自行发真实交易。

## 一级 2026-10-15T17:51Z：并行启动 Rust 快线 G2（接线，代码态/离线，不发送）
- 背景：影子唯一阳性只活 1 个块 = 快线机会，Python 慢线 sender 够不着；用户已决定参与同块竞赛（见 user-decision-20261014-rh-race-node-g1）。M4 引擎离线已达标（p50 1.55 ms）。
- 本线先出 **G2 集成 spec**（交一级审后再派 codex-exec 执行器写码，代码态+离线，0 发送）：把已测 M4 引擎的"实时 feed→判定"接到既有已审签名器/官方提交器作为发送桩（复用冻结组件，不新写签名/广播）；逐段延迟预算 feed 解析→判定→签名→提交各列目标，整链目标 ≤10 ms（实测，synthetic 不算）；发送动作留空桩，真实发送等用户 t2 原话。
- 这是并行长线，不阻塞 T045/T044；spec 出来报一级，一级审后派 codex-exec（三级执行器），不走 t2-liq 交互窗口。

## 一级 2026-10-15T18:01Z：⚠ T046 是错基线分支（回归），唯一权威冒烟候选 = T045
一级逐文件实核三个目录（原件重算 SHA + 源码标记对比）：

| 目录 | early_smoke.py | native_wei.py | simulateV1 | 仍要求 number==tag | ReadRpc 46 帽/0.5s |
|---|---|---|---|---|---|
| R8 rh-t197-smoke-dynamic | 6306cf75 | bb88b02c | 0 | **是** | **有** |
| **T045**（权威） | **46a7201d261bf9ad7c3da310df475221f9bad0cb646e04f3a327c2513623f6f9** | **78646f76bdc9127dd74efd32f809895712ec1370c7bf101a237d15d51dcce4e5** | 4 | 否 | 无 |
| T046 rh-t046-smoke-simulatev1 | 11e71484 | bb88b02c（**未改**） | 4 | **是** | **有** |

- **T046 是从原始 R8 复制的，不是从 T045**：它只改了模拟路径，**丢掉了另外三项修复**——签前仍要求最终块号等于准备块号（这正是"永远签不出去"的致命缺陷）、ReadRpc 仍有 46 次帽与 0.5 s 间隔、native_wei 仍是未改的 R8 版（无 arb/对账单放宽）。**按 T046 走会回到无法签名的状态。**
- **裁定**：①**T045 为唯一权威冒烟候选**，上面两个全 SHA 为准；②T046 标 **SUPERSEDED-WRONG-BASELINE**，原件保留不删、不再推进、不得作为验收对象；③如 T046 里有 T045 没有的改进（一级比对未发现），只能以"在 T045 之上的增量 diff"形式重交，不得再从 R8 分叉。
- **立即核对在跑的三个 agy flash-high 复核任务指向哪个候选**：任务 RH-T045-NONAUTHOR-HIGH-R1（PID 99761）若其派单/清单钉的是 T046 或 R8，判无效重派钉 T045 全 SHA。
- **此后纪律**：每份验收/复核/预飞原件必须写明候选目录 + early_smoke.py 与 native_wei.py 的完整 SHA；任何新窄修一律在当前权威候选之上增量，禁止从 R8 重新分叉。

## 一级 2026-10-15T18:04Z：G2 Rust 集成规格 ACCEPT（SHA 7857eb32…）→ 准派码，附四条修正
一级逐节审 `ops/c2/liq/specs/RH-G2-RUST-INTEGRATION-T234-20261015T175800Z.md`：接线方案、逐段时间合同、record-only 到签名器边界、IPC 固定 schema+长度帽+背压+禁 shell 插值、不改冻结原语、不新写签名/广播/nonce/重试/路由回退、T045 native_wei 标 PENDING_ACCEPTANCE、禁止把 estimateGas stub 成 0ms 来凑 ≤10ms——**全部正确，ACCEPT，准按 §5 派 codex exec / gpt-6-luna high 写码（代码态+离线，0 发送）**。四条修正必须写进派码 spec：

1. **范围诚实度（headline 级）**：G1 当前只验证了一个池对（V3 0x52e65B17FB6E5BA00Ed806f37Afcd2DaA50271Ca + V2 0x8803…，单方向）。阶段 A 的结论首句必须写明"覆盖 1 条已验证路线，不代表快线具备可营利能力"；**禁止**在任何报告/摘要里把它表述成"快线已打通/可上线"。路线拓宽是阶段 B，输入来自 R5 扩库验收后的路线清单，不在本轮。
2. **签名段不得留 2.0ms 的 UNKNOWN**：用**合成测试 key**（非生产 key、非生产账户）在全阻网环境下实测 R2FileSigner 的 CPU 段，作为独立分段数字上报，并明示"测试 key、非生产"；不得拼接 G1 旧样本时间当本链新测值，也不得为计时绕过固定 EOA 检查。生产 key 签名仍为 UNKNOWN 且本轮不测。
3. **资源硬线**：只在 AMD `/data2` 产出，nice 10 / ≤4GiB / 构建 -j2；**不在实盘机、不在 RH 节点机上跑 agent 或编译**；任何操作不得把节点拖到落块（用户硬线）。节点机只读也要先确认执行层未落后 >30s。
4. **执行器失败纪律**：下一轮非作者复核用 agy flash-high；**若零交付/空退出，只重试一次，第二次仍空立即 ESCALATE 一级**，由一级派 sonnet 接手（本会话 agy flash-high 已连续 3 次零交付，R5/T045/T044 三单均已改派 sonnet）。不自行第三次重试、不自行换 codex。

优先级不变：T045 冒烟与 T044 慢线 sender 验收优先，G2 为并行长线，不挤占其执行器与机器资源。

## 一级 2026-10-15T18:12Z：T045 非作者独审 = REJECT（一级已独立复核两条阻断，均成立）
独审由一级派 sonnet 完成（agy flash-high 连续 3 次零交付后改派）。原件 OUT：`wt-liq-rh-t045-nonauthor-high-r1-20261015T175434Z/evidence-20261015T175434Z-sonnet-20261015T180342Z/`（含 review.json、source-hashes.json、logs/、runA/tests/test_sonnet_counterexamples.py）。候选 SHA 三项全对、309 项清单零差、禁删扫描 0、作者套件 100 tests OK、独审新增 21 反例 OK。

**阻断（一级亲核确认，必须修）**
- **F1 `early_smoke.py:603`**：main 无条件 `nw.BootstrapProof.load(root/'bootstrap-evidence')`；一级核出货目录 `bootstrap-evidence/` 内**只有** bootstrap-readonly.stdout / bootstrap-root-reconciled.json / prod-raw-rpc-evidence.json / root-sample.stdout / sender-r2-root-audit.json，**没有** daily-bootstrap-proof.json 与 daily-rebuild-input.json。→ 真实 CLI 必报 `DAILY_REBUILD_PROOF_OR_INPUT_MISSING_UNKNOWN`。用户授权第 4 项（账本一致即免当日 proof）**只在协调器层成立、真实入口层未落地**，仅当测试注入 `_test_bootstrap` 时才生效。这正是 T1F §4.1 的教训复现。
- **F2 `native_wei.py:196`**：T045 为 `daily_proof.covered_through_nonce>=observed_latest`，R8 基线为 `==`（同文件 :126 亦为严格相等）。属**未授权放宽**；独审 ce20 证明 proof 覆盖 321、链上 320 时 readonly 预览给 READY_FOR_REVIEW 假绿（live 仍 fail-closed）。

**裁定（均在用户已贴授权的四项范围内，不需新授权）**
1. F1 必修：真实 CLI 入口按授权第 4 项判定——先读本地账本，链上 latest==pending==账本 next_nonce 且哈希链完整时**不加载也不要求**当日 proof；仅不一致时才要求已审程序生成的当日 proof。修复必须以**真实 CLI 命令**（非注入 `_test_bootstrap`）证明能穿过该分支。
2. F2 必修：**改回 `==`**（收紧方向）。readonly 预览与 live 判定必须同一判据，禁止 readonly 假绿。
3. F5 必修（收紧，符合授权"头龄 ≤5 秒"原意）：`early_smoke.py:383-386` 的 5 s 头龄只在前置检查一次，之后还有 estimate/simulate/NodeInterface/账本/nonce/余额多次读（单次超时 8 s）。签名前必须**再取一次**最终头并复检"0..30 块 + 龄 ≤5 s + nonce/余额未漂移"，不合即拒。
4. F4 顺手清理文档漂移：`READONLY-SMOKE-T036.template.sh:6-7` 与 `UTC-REBUILD-READONLY-RPC-PLAN-R4.json` 仍写 46 cap/500ms（非资金码，属文档）。

**不得动（超出授权文件集，报用户）**
- **F3 `native_ledger_rebuild.py:13-15,57,77,184`**：仍强制 `SENDER_GLOBAL_CAP=48`（已用 2、余 46）与 0.5 s 间隔。ReadRpc 已取消 46 帽后，一旦某次 smoke 读 >46 次，**将来若需重建账本会失败**（REBUILD_PROGRAM_SHA 已 pin，改它要重 pin）。该文件不在用户授权清单内，**本轮不改**。正常路径（F1 修好后账本一致免 proof）不触发它，故为潜在风险而非即时阻断；一级会把它写进下一份用户原文一并处理。

**在当前权威候选之上做增量**（T045 目录），不得再从 R8 分叉（见上节 T046 教训）；修完重出 manifest，再由一级派 sonnet 做第二轮非作者独审。

**并行事故（需知悉，无需处理）**：T045 独审最初把 OUT 路径存在共享 `/private/tmp/claude-501/out_path.txt`，被并行的 T044 独审覆盖，导致它把中间产物（旧 run/run2 rsync、logs/full*、ce.*）误写进 T044 独审目录 `…-sonnet-20261015T180347Z/`；**未删除、未覆盖对方源文件**，同源文件内容相同。T044 独审侧请忽略这些多余文件。**新纪律：每个执行器必须用自己的显式绝对 OUT 路径，禁止任何执行器之间共享临时路径文件。**

## 一级 2026-10-15T18:16Z：agy 调用方式已实测核定（用户提问）——调用串正确，但 high 档位是空档
一级亲自实测（scratchpad，非生产）：
```
agy-cpa --dangerously-skip-permissions --model gemini-3.8-flash-high -p "只回一行：OK，然后停止。"
→ exit 0, stdout "OK", stderr 0B
```
1. **`gemini-3.8-flash-high` 是合法且可用的调用串**，不是写错。`~/.local/bin/agy-cpa` 的本地代理在 `enriched_models` 里**人工合成**了 `gemini-3.8-flash-{high,medium,low}` 三个虚拟 slug（agy-cpa:86），所以 `--model` 接受它；`agy-task` 的默认值也正是它（agy-task:5）。
2. **但该后缀会被代理剥掉**：`do_POST` 用 `re.sub(r"/models/gemini-3\.8-flash-(?:high|medium|low)(?=:)", "/models/gemini-3.8-flash")`（agy-cpa:132）把路径改写成真实模型。一级实测 trace 原文：
   `gemini-3.8-flash /v1beta/models/gemini-3.8-flash:streamGenerateContent?alt=sse thinking=includeThoughts,thinkingBudget`
   代理**只读取并记录** thinkingConfig 作 trace（agy-cpa:133-143），**从不按后缀设置 thinkingBudget**。→ **high / medium / low 在本 harness 里对实际推理档位没有作用**，三者等价于裸 `gemini-3.8-flash`。用户"用 high 保质量"的意图在当前工具链下**未真正生效**；此事一级已报用户，**不擅自改动 agy-cpa**（该脚本是全线共用执行器入口，误改会静默影响所有线）。
3. **因此 17:53Z 三单零交付与模型串无关**（agy 现在就能跑通）。本线 `retry-once-authority-v2.py:8` 用的也是正确形式 `agy-task <wt> <spec> <log> gemini-3.8-flash-high`。零字节日志=进程未产出任何输出，怀疑在本线的守护/包装层（nohup+pgrep 找 actual+hard-window 杀进程）或 spec 体积/TMPDIR。
4. **请按此顺序定位（不要再归因 UNKNOWN 就重试）**：①先用**裸 `agy-task`**（不挂任何守护/hard-window）在新 worktree 跑三单之一，日志有输出即说明守护层是元凶；②若裸跑也 0B，贴出 `launch.stdout/launch.stderr` 与 `worker.log` 的 `ls -la` 及 TMPDIR 实际存在性报一级。
5. **用户令：下一次派任务先用 agy**（`agy-task <wt> <abs spec> <abs log> gemini-3.8-flash-high`，env 先 `unset AGY_CPA_TARGET_MODEL`）。零交付仍按已定纪律：只重试一次，第二次 ESCALATE 一级改派 sonnet。

## 一级 2026-10-15T18:18Z：T044 非作者独审 = REJECT（一级采信）→ 三项必修 + 版本统一 + 速度口径纠正
独审由一级派 sonnet 完成。OUT：`wt-liq-rh-t044-nonauthor-high-r1-20261015T175436Z/evidence-20261015T175436Z-sonnet-20261015T180347Z/`。**未发现能让"本不该发"的候选通过的安全漏洞**；资金闸逐条实测仍在（日 1e15 / 168h 2e15 / 余额底线 4e14 / 回滚日帽 390e12 at native_wei.py:206；连续 10 revert 与净亏即停 at :182-189，实测 9 放行/10 熔断；UNKNOWN 即停 at :188 与 production_arb_sender.py:462-465；单 nonce at :169/:249 与 head_gate.py:116；STOP 六处；费用 min 双边界 head_gate.py:121-130）。只用冻结原语一项**通过**（AST 只见 R2FileSigner:437 / AuditedOfficialSubmit.submit_once:439 / canonical_wait:441 / verify_receipt_identity:448 / StopUnion / atomic_evidence，无 prepare_create / execute_live_create / 自写签名广播；readonly 在 :424 即返回不构造 signer）。native_wei 两点例外**通过**（相对 R8 只改 :168/:198/:199，180 组差分用例显示 create/smoke/伪 stage 与 R8 完全一致，仅 arb 不同）。

**阻断一：依赖版本分叉（与 T046 同病）**
- 候选 pin 的是 native_wei `91660c72…`、early_smoke `6306cf…`（= R8 原版）；而冒烟线权威候选 T045 是 native_wei `78646f76…`（:195-200 改了 nonce/proof 处理）、early_smoke `46a7201d…`。**两条线各自分叉、从未合并。**
- 把候选 native_wei 换进 R8 副本后，90 项 R8 回归 **83 过 7 败**，7 败全为 SHA 绑定类（RUNTIME_CONFIG_BINDING_MISMATCH ×4、SOURCE_MANIFEST_FILE_BINDING_MISMATCH ×2、连带断言 ×1）。
- **裁定**：建立**单一权威依赖集**。native_wei 以 **T045 修完 F1/F2 后的版本**为基准（现 luna 正在 `wt-liq-t045-f1f2f5-luna-20261015T181400Z` 修），T044 在其之上 rebase 两点 arb 例外（独审试打 patch 可干净合上，得 f26a9cac… 仅探测、未批准）。**rebase 由 t2-liq 原作者做**，合并后 native_wei 的 proof 处理必须重审（F2 的 `==` 必须保持）。此后所有线共用同一 native_wei SHA，禁止任一线再独立分叉。

**阻断二：延迟不达标，≤10ms 不成立（口径必须纠正）**
- 度量口径本身对（起点 `received_mono_ns`、终点 submit 返回 :461），但只在 SETTLED 时记录，**revert / UNKNOWN 路径不计时**；且 `received_mono_ns` 是生产者自报。
- 合成样本 9–10ms **网络为 0**，是假传输，**不能作为 ≤10ms 的证据**。真实路径另有：Ohio 节点往返、EvidenceRpc 每次调用 **4 次 fsync** 文件写、官方提交 urllib **每次新建 TLS 连接**、真实签名——合成测试里全是 0。
- 后台刷新实测（S9）：**一条**完整配置路线约 **64 次逻辑 RPC**；main() 经 HealthyRead 包装后 ≥**192 次请求 + 768 次 fsync**，而刷新预算是 **250ms** → 真实 9 条路线**大概率触发 CACHE_REFRESH_TOO_SLOW**。冷启动 ≥100ms（依赖发现 54ms + 依赖 SHA 22ms + PerHeadCache 102ms），而 clock_gate 年龄上限 **300ms**。
- **裁定**：①报告与 TASKS 里**一律不得**出现"已达 ≤10ms"字样，只能写"合成环境 X ms（网络=0，非真实延迟）"+真实延迟 UNKNOWN；②必修：revert / UNKNOWN 路径也要记录分段耗时；③必修：EvidenceRpc 的 fsync 从"每次调用 4 次"改为**批量/异步落盘**（证据完整性不得降低：仍逐条留原文与 SHA，只把 fsync 合并到候选结束时或后台线程），官方提交改**复用长连接**（连接池/keep-alive），两项都要给改前改后的实测对比；④必修：后台刷新改为**只刷当前块真正需要的路线子集**并给出每块实际请求数实测，冷启动预热放到首个候选之前完成。
- **战略结论（一级）**：这组数字再次证明 **Python 慢线无法承担快线**。慢线定位调整为"机会存活 ≥2 块"的生意，目标延迟放宽到**≤250ms 稳定可达**（而非 10ms）；**≤10ms 只作为 Rust G2 的目标**，不再对 Python sender 提此要求。

**阻断三：真实 golden 仍 PENDING（生产者/消费者 schema 不匹配）**
- 用真实 R4 录制候选（schema `rh-arb-sender-input/v1`，slack=0、incomplete=true）喂入，原样与改名两种方式都在 **`KeyError 'boot_id'`** 被拒。→ 影子输出的 schema 与 sender 期望的 schema **对不上**。
- **裁定**：以 **sender 期望的字段集**为准，由**影子侧（R5）补齐**缺字段（含 `boot_id`），sender 侧不得为迁就影子放宽校验。R5 交付前先出一份**字段对照表**（影子现有 vs sender 必需 vs 缺口来源），一级审后再写码。禁止把 slack=0 的候选改造成 slack≥2 来凑正向 golden。

**其余需关注（不阻断，记录在案）**
- 行数 500 vs 规格 300；独审**无法核实**"用户改成 600"（MSGLOG 只到 10/13）——**一级确认：600 一说出自一级已作废文本，用户从未授权**。故行数以 **300** 为规格基准，当前 **超规格 200 行**；一级不自行放宽，将连同 F3 一并写进下一份用户原文请用户裁（功能已实现，不要求现在压行）。
- 第三方依赖闭包 641 个文件路径是本机 Mac Python 3.13 绝对路径，**发送机（Linux）必须重新生成并核验**，否则实盘机跑不起来。
- `golden` / `readonly_dryrun` 两个角色在资格清单里只校验"存在 + ACCEPT 字符串"，**无语义校验** → 必修：加语义校验（绑定具体候选 SHA 与阶段）。
- `run(mode='live')` 本身不禁止 test_only 锁，目前只靠 main() 约束 → 必修：在 run() 内也 fail-closed。
- 设计性风险（按 T217 裁定，非缺陷）：arb 无单笔固定帽，单笔最高可花到日帽 1e15（实测 1e15−1 过、1e15+1 拒）。一级维持原裁定，但会在用户运行授权原文里**显式写明这一点**。

## 一级 2026-10-15T18:23Z：用户决定——RH 全走 Rust；行数限制作废；R5 定位为研究仪器
> 用户原话（一级会话 2026-10-15T18:23Z）："行数放宽还是限制我从来没做过要求，Python 做慢线也应该放弃，全用rust，除非你有特别的理由说服我"

**1. 行数限制即刻作废**：300/600 两个数都**不是用户要求**（300 出自本线 spec 草案、600 出自一级已作废文本）。T044 的"500 行超规格"**不再是 findings**，相关条目划掉，今后任何交付不以行数判定。

**2. RH 全走 Rust（一级采纳用户决定）**。决定性证据来自刚交付的 R5 自报风险②：全库 56 条路线、便宜路线约 10–11 条请求/条、每块预算 160 条请求、限速 20rps → **160 条 ≈ 8 秒**，而 RH 出块 **≈113 ms**。即单批请求就要 ~70 个块；全库轮一遍 ≈ 75 秒 ≈ 660 个块。**Python+JSON-RPC 架构比可用延迟差约三个数量级**，R5 自己也预判"多数命中 STALE，即便 would_send 也不等于抢得到"。对照 Rust 本地增量 REVM：单事件 **1.55 ms**（G1 实测）。
- 因此：**停止把 Python arb sender 当生产路径投入**。T044 的 500 行代码**保留为闸门逻辑的参考规格**（它通过了资金闸与冻结原语两项独审，作为"Rust 侧必须复刻哪些闸"的权威清单很有价值），**不再继续修它的性能项**（fsync/TLS/后台刷新三项必修**撤销**）。
- **G2 Rust 成为 RH 唯一生产路径**，优先级从"并行长线"升为**第一优先**。阶段 A 仍按已 ACCEPT 的规格 + 四条修正走；路线拓宽用 R5 的 56 条规范库（库规范 SHA 0d54c634…）作为输入清单，但**判定逻辑必须在 Rust 本地状态里做，不得沿用 RPC 批量模拟**。

**3. Python 保留且仅保留两处（一级判定，理由已报用户）**
- **签名 + 官方提交 + 账本**（R2FileSigner / AuditedOfficialSubmit / NativeWeiLedger 哈希链 / BootstrapProof / WalletLock / STOP）：已冻结已审、直接管钱与账。Rust 重写私钥处理、nonce、账本哈希链是全系统**风险最高**的重写，且不在关键路径上（纯 CPU 签名 + 一次 HTTP POST）。G2 架构本就是"Rust 判定 → 本地 socket 交 Python 已审签发"，保留成本约 2–3 ms。
- **Base 整条线**：Base 出块 **2 秒**，预言机更新→清算窗口 0–3 块（最多约 6 秒），Python 完全够用；且 observer/S0/sender/闸门全部已是 Python 且已复核。**Base 不改 Rust**，改了纯浪费。

**4. R5 验收：ACCEPT 为研究仪器，不作生产探测器**
- 一级采信其交付（R4 原测试 124 + R5 新测试 67 = **191 passed, exit 0**；56 条规范路线，HOOK/NC/NWQ/UNKNOWN 显式剔除；来源 SHA 全核；静态扫描 delete/send/secrets 全 0；manifest 8fed3eb2…）。
- **用途**：①**测量**——跑 pilot 拿"真实 would_send 笔数/天"的第一组实测，这是目前唯一能回答"到底有多少钱"的手段；②给 G2 提供路线清单与闸门对照。**不**作为生产探测器，也不要再为它优化吞吐。
- 请按其 README 在实盘机跑 **pilot（--deadline-s 300）**，先回答两个问题：节点是否接受 JSON-RPC batch（若拒绝则全 UNKNOWN，见其风险①）；300 秒内 56 条库的实际覆盖率与 STALE 占比。结果报一级。**出现 would_send 立即报。**
- 其风险③④⑤（首腿 10 倍虚拟储备启发式、后续腿与 V4 未建模、fast 路线有效性未实证）如实记录在案，不要求本轮解决。

## 一级 2026-10-15T18:31Z：用户令——RH 竞争路径全 Rust（含签名与发送），Python 只留对账记账
> 用户原话（一级会话 2026-10-15T18:31Z）："Base链暂时保留python，rh链全链路和信号感知、计算、签名、执行发送等所有影响上链竞争的环节全部要求Rust，对账记账之类和速度无关的可以考虑用python，前提是不会掣肘或拖慢竞争就可以保留。"

**取代一级上节"保留 Python 签名/提交"的主张**（一级原主张被用户驳回，按用户令执行）：
- **必须 Rust**：feed 接入/信号感知 → 解码 → 增量状态 → 报价/判定 → calldata 构造 → **签名** → **提交发送** → 回执首读。全部在 Rust 进程内，热路径不跨语言、不等 Python。
- **可留 Python（硬前提：完全离开热路径）**：日/168h 累计对账、每日 proof 重建、结算后逐资产核对、台账汇总、报表。形式为 Rust 发送后**异步**投递事件给 Python 对账器；Python 任何慢动作不得阻塞下一笔。
- **资金安全的唯一不可妥协约束（一级定，不是性能项）**：广播前必须有**恰好 1 次** fdatasync 落盘的紧凑"意图记录"（nonce、金额上界、路线 id、calldata SHA、UTC/mono），否则崩溃后会出现"已发但账上无记录"。本地 NVMe 单次 fsync ≈0.1–0.5 ms，可接受。**禁止**把它改成异步或省掉；也**禁止**像 Python 版那样每次调用 4 次 fsync。完整记账在发送之后异步补。
- **Rust 侧私钥处理按 A 类最高等级审**：启动时一次性加载、内存零化、永不落日志/异常/测试产物；复刻现有文件属性检查（regular file、非 symlink、mode 0600、属主、大小范围）。钱包独占锁（flock）在进程生命周期内持有，STOP 哨兵三路径在热路径内廉价检查（inode/mtime 缓存 + 每块一次）。
- **预算闸前移**：日/168h/单笔 wei 帽、余额底线、连续回滚熔断等判据由 Python 对账器**预先**算出"可用额度令牌"（含有效期与 nonce 绑定），Rust 热路径内只做 O(1) 比较；额度不足/令牌过期/UNKNOWN 一律 fail-closed 不发。
- **T044 的 500 行 Python sender**：维持上节裁定——只作"Rust 必须复刻哪些闸"的参考规格，不再投入，不作生产路径。
- **请据此修订 G2 阶段 A 规格**（在已 ACCEPT 版本上出增量修订稿交一级审）：把签名/提交/回执首读纳入 Rust 范围；逐段时间合同相应重排（去掉"Rust→Python 桥 1.0ms"与"已审签名组件 CPU 2.0ms"，改为 Rust 内签名与提交实测分段 + 1 次 fsync 分段）；新增"额度令牌"接口与异步对账事件通道。Base 不受本令影响。

## 一级 2026-10-15T18:43Z：三级 agy 换新入口 ops/c2/bin/agy2（用户给的端点，model 与 effort 分开传）
> 用户原话（一级会话 2026-10-15T18:43Z）："agy-cpa是之前打包的工具，你是否可以直接调用本机agy cli加模型 url…模型一定要用刚才说的 gemini-3.8-flash high。其他思考等级不足以满足输出质量。"
- **一级已实测**：`agy --model gemini-3.8-flash --effort high -p …` 配用户端点，exit 0、有正常输出。`--effort` 是 agy CLI **原生参数**（low|medium|high|xhigh|max），与 model 分开传——这才是正确方式；旧 `agy-cpa --model gemini-3.8-flash-high` 会把后缀剥掉且**从不设置思考预算**，等于一直在跑默认档。
- **新入口（已就绪、可执行、语法已检）**：`sh ops/c2/bin/agy2 <worktree> <abs spec> <abs log> [effort]`，默认 effort=high。它负责：从 0600 密钥文件读 key 注入本进程环境、设端点、`unset AGY_CPA_TARGET_MODEL`、同 agy-task 的 worktree 限定、nohup 后台跑并回 pid。
- **密钥纪律（硬线）**：key 只存 `~/.secrets/gemini2api.key`（0600，agy2 会校验权限，非 0600 直接拒）。**禁止**把 key 写进命令行、spec、日志、报告、提交或任何文档；需要换端点/型号用环境变量 `AGY2_BASE_URL` / `AGY2_MODEL` / `AGY2_KEY_FILE` 覆盖，不改脚本内写死值。
- **即日起三级一律用 agy2，默认 effort=high**；TASKS 里记 model 与 effort 两项。`agy-task` / `agy-cpa` 停用（不删，留作对照）。本线首次使用请先用一句话 spec 做一次冒烟并把 pid 与日志字节数报一级。
- **仍未独立证实的一点**：一级的抓包代理中途退出，未能在网络层面确认 effort=high 真的抬高了思考预算（`--effort` 是原生参数，故判定很可能真实生效）。零交付纪律不变：只重试一次，第二次 ESCALATE 一级改派 sonnet。

## 一级 2026-10-15T18:44Z：用户定靶 K1；NC 暂不纳入（先测量）；路线发现纳入 Rust 核心；HOOK 下一步
> 用户原话（一级会话 2026-10-15T18:44Z）："我要竞争的就是'下一块被抢'这类可争的(K1):861 笔/天、付款前毛利 \$1,551/天 这部分。HOOK…可以放在下一步实施，当前这一步是否可以加入 NC…是可以拿到的钱吗？…更同意 Rust 做路线发现（不是重放）…这个部分是否可以在当下加入？"

**1. 靶子确定 = K1**（861 笔/天、付款前毛利 \$1,551/天）。所有后续容量/胜率口径以 K1 为分母。

**2. NC 不纳入本步，理由（均有原件）**：
- NC 的判据是"找不到 ≥2 腿、金额连续（下一腿输入/上一腿输出 ∈[0.5,2]）的代币闭环"（`RH_SLOW_CAPTURE_SIM_20261015_CN.md:9`）——**它是"我们没解析出闭环"的残差桶，不是一类已知生意**。该文 :95 明写 **"NC 机制未知：101/130"**。
- **\$526/天 这个数本身不可信**：它是普查竞品毛利，而普查虚高恰恰集中在 NC 行。两个最大 NC 样本已被纠正为：`0x63e4058e` 普查 \$295.27 → 实际净流 **−\$5.08（亏损）**；`0x7b254cb6` 普查 \$171.60 → **4337 打包交易，不是套利**。两笔合计占 Top NC 近半。
- **真有闭环的那 9 笔是另一种生意**：下一腿输入仅为上一腿输出的 **0.2%–1.1%**，其余是"清扫"腿（:96）——即对手**持有代币库存**在做扫单，不是零本金闪电贷闭环。对其中 4 笔硬仿，3 个种子**全部 `transferFrom reverted`**（我们没有那些代币）。我方 ArbExecutorV3 的零本金闭环架构**表达不了**这种交易。
- 结论：**NC 当前不是可拿的钱**，不派实现。改派**只读测量**（见 4）。

**3. Rust 路线发现：立刻纳入，且升为 G2 的核心（不是附加项）**
- 理由：K1 的定义就是"机会在 N−1 块末已存在、N 块被抢"。要在 ~113 ms 内判断**当前状态**下是否存在可盈利环路，重放固定题库在原理上做不到——机会是别人那一笔 swap 现场造出来的。R5 已实证重放路线的架构差三个数量级。
- **有界范围（防止无界图搜索）**：①池集合取普查 K1 事件里实际出现过的池 + 我方合约已支持的场所（V2 / V3 / V4 无 hook），不做全链池发现；②按 token pair 建索引，**只在"本笔 swap 触及的池"上搜环**，不每块全图扫；③环长 2–4 腿、首尾闭合于 WETH；④每个候选环用本地状态做廉价报价，命中后才走完整 estimate/模拟。
- 请把它写进 **G2 增量修订稿**（与上节"签名/发送纳入 Rust"同一稿）：新增 `PoolGraph`（增量更新、epoch、缺槽即 UNKNOWN 不产候选）+ `CycleSearch`（有界、可测枚举数）两个模块，并在逐段时间合同里给"发现"单独一段预算与实测要求。阶段 A 仍先用那 1 条已验证路线打通全链路，发现模块与之**并行开发**，阶段 B 合流。
- R5 的 56 条规范库降级为**对照集**：用来验证发现模块能否独立找回这 56 条（召回测试），不作为生产输入。

**4. 新派只读测量 NC-M1（agy2，effort high，0 发送/0 key）**：对 NC 桶抽样 ≥30 笔（含 Top10 全部），用已验证的纠正口径（receipt Transfer + WETH Deposit/Withdrawal + trace 原生转账）重算对手**真实净流**，并按机制分类：①普查假阳性（真实净流 ≤0 或非套利如 4337）；②库存/清扫型（需持币，我方架构表达不了）；③真零本金闭环但我方解析失败（= 可回收，给出失败原因与所需解析能力）。输出：各类笔数与真实 \$/天、第③类的可回收上限区间。**结论句由判据生成，负结果可接受**。此任务决定 NC 是否值得任何工程投入。

## 一级 2026-10-15T18:58Z：T246 G2 全 Rust+路线发现规格（SHA 2b69248e461242b1…）审定 = **ACCEPT，附 M1–M9 修正**，即派码
审法：逐条对照 T1G §5.1 七项核心 + T234 基线（SHA 7857eb32…）+ IP 硬线。七项全覆盖：①签名/提交/回执首读 Rust（§1/§2）②恰好 1 次 fdatasync + 逐笔 syscall 计数 + 崩溃注入（§3）③A 类 key（§2）④令牌 O(1)+异步对账（§4）⑤PoolGraph/CycleSearch 有界（§1a）⑥发现独立 0.8ms、分段和=10.0ms、禁 stub 网络为 0（§5）⑦首句声明。**派码 spec 首段须原样并入下列 M1–M9**：

- **M1 外连预算（IP 硬线；用户 VPS IP 已两次被我方连接行为封禁）**：官方提交端点在**代码层**强制主机级连接账本（共享 flock 账本）：并发 ≤1 条长连接；每主机每小时新建连接 ≤6；退避 30s→10min；任何 4xx/Cloudflare 挑战即**永久停**并告警，不重试；禁止无帽自动重连。节点中继 9642 适配同样有帽重连；读端**绝不因下游慢而断开**（spool 落盘或丢弃+计数）。交付报告写明"每小时最坏连接数"；测试含重连风暴注入，证明帽生效。本阶段仍 0 外连。
- **M2** 阶段 A 结论报告**首句原样**："只覆盖 1 条已验证路线，不代表快线可营利。"
- **M3 fdatasync 场地**：AMD /data2 实测只作组件证据，报告须写 fs 类型/设备/挂载参数；生产发送机上的 fdatasync 延迟在其只读预飞前一律 UNKNOWN。意图文件必须在生产主机本地盘；启动时 statfs 检出网络/FUSE 文件系统即拒启动。
- **M4 K1 召回（与钱挂钩，阶段 B 合流闸）**：除 R5 56 条外，用 `d3-111-claude:/data2/t1-fastline-capacity-20261015T100509Z/` 的 stage1c.jsonl（SHA c65064304fcbfd7a…）K1 293 笔，以 N−1 末状态跑 CycleSearch：**EXEC 53 笔**逐笔报 找回/未找回/UNSUPPORTED/TRUNCATED + 我方本地报价毛利 vs 赢家实得（对照 stage3.jsonl SHA a14984e7e9ae91af…）；HOOK/NWQ/NC/UNK 应不产候选，逐类报误产候选数。状态读只走自家节点（家庭 192.168.3.111 或 Ohio），节点健康护栏（执行层落后 >30s 或 eth_syncing≠false 即停读），无次数帽。
- **M5 覆盖漂移**：逐事件记录"触及池不在宇宙内"的个数与地址并日汇总，作宇宙更新输入。
- **M6 令牌通道机制写死**：Unix 域套接字（0700 目录）+ 对端 uid 校验（getpeereid/SO_PEERCRED）+ 序号单调；负例含错 uid/重放序号/篡改字段/跨 boot/过期。
- **M7 基线钉死防分叉（T1G §4.3）**：新 ROOT 从 T236 worktree 当前快照复制（先出该快照全文件 SHA manifest + Cargo.lock SHA）再增量；M4 源 `/data2/liq-m4-build-20261015T053418Z/source` 只读；G1 二进制 SHA 75d2acc3… 不得冒新编译。两任务共用同一 Cargo.lock；所有交付写明候选目录 + 关键文件完整 SHA。T236 合成 signed-envelope 落盘偏差不得在新版重现。
- **M8 拆两路并行（提速）**：
  - **G2-S（codex exec gpt-6-luna high，涉 key/签发）**：钱包/签名/意图 fdatasync/令牌/STOP/提交/回执首读 + 阶段 A 1 条已验证路线整链；ingress/decode/REVM/报价复用 T236 Rust 组件。
  - **G2-D（agy2 effort high，0 key/0 签发/0 外连，读自家节点除外）**：独立 crate `rh_discovery`（PoolGraph + CycleSearch + V2/V3/V4 无 hook 本地报价）+ §1a 全部测试 + M4/M5。对外接口（trait 签名与 SHA）在交付里写明，阶段 B 由 G2-S 作者合流。
  - 独审：§6 所写 "agy flash-high" 一律指 **agy2 `--effort high`**（旧 agy-cpa `-high` 是假档位，禁用）。G2-S → 非作者 agy2 high 按 A 类审；G2-D → codex luna medium 非作者审。零交付只重试一次，二次空报一级改派 sonnet。
- **M9 单在途吞吐记账**：离线回放/影子中记录"因在途或令牌未续而放弃的候选"数，作后续批量令牌设计输入（本阶段不实现批量令牌）。

不变：真实 feed 连接 / 生产 key / 签名上链 / 部署 / LIVE 仍只认用户本人 t2 原话；AMD /data2 nice10、≤4GiB、-j2；禁删、禁宽 ps；T045 冒烟优先级不被挤占。回报一级：两路 PID、ROOT、基线 manifest SHA、派码 spec SHA。

## 一级 2026-10-15T19:10Z：T238（T045 F1/F2/F5 修复）第二轮非作者独审 = **ACCEPT**（一级抽核属实），进入 level1 → 实盘机只读演练
- 独审：一级派 sonnet，spec `specs/RH-T045-REVIEW2-SONNET-T1-20261015T190153Z.md`（SHA 703ceb19…），OUT `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t045-review2-sonnet-20261015T190153Z/`，review.json SHA **8c81b553bac14fbd51f99ed6300d803a5fccc291a6ea127985dd9ed4ebfea0c1**。
- 候选：`wt-liq-t045-f1f2f5-luna-20261015T181400Z/evidence-20261015T181400Z/candidate`，清单 6462c807…（309 项）、early_smoke 639e8a69…、native_wei ec0864d7…、native_ledger_rebuild 8a1a4523…（未动）。
- **一级亲核**：309 项重算 0 差 0 缺；native_wei:196/206 已为 `==`/`!=`；`_final_sign_gate` 在 early_smoke:592（signer_factory :590 之后、签名之前）；F1 真实 CLI 两跑原件：A（链上 318=账本）`ledger_blocker=None`、`bootstrap_proof_loaded=False`，B（链上 320≠账本 318、无 proof）拒于 DAILY_REBUILD_PROOF_OR_INPUT_MISSING_UNKNOWN；独审新增 8 条反例一级重跑 `Ran 8 tests OK exit 0`。
- **仍 UNKNOWN**：F1 的 live 分支离线不可证（需真实资格+授权+key）→ 由下面第 3 步实盘机只读演练补证。
- **纠正 F3 口径**：native_ledger_rebuild.py 超 48 次读/间隔不足会 `raise ValueError`（:77/:179/:184）→ **将来需重建账本时会硬拒**，不是"只记录"。不改（超授权文件集），写进用户原文。
- 低级备注（不阻断，记 TASKS）：tests/test_t238_authorized_fixes.py 未入清单（下一版补 pin）；signer_factory 先于最终闸（失败不签，但 key 已入内存）——Rust 版必须先过最终闸再触 key。

**下一步（本线执行，按序，不等一级逐步确认）**
1. 按 C2-T197 先例把本独审打包成 `independent_review` 角色：提交进 ART（review.json 含 executor_pid/author_uuid/reviewer_uuid/dispatch/output 溯源，reviewer_uuid 与作者、与 level1 不同），出 T1 level1 请求包（EXPECTED-BINDINGS.json + INDEPENDENT-COMMITTED.json + REQUEST.md），`[ESCALATE]` 报一级出 level1。
2. 一级出 level1 后组装 smoke 资格清单。
3. **实盘机**用将来 live 的**同一 CLI 命令行**（仅 `--mode readonly`，ledger/lock 用临时路径，生产发送 socket 阻断，读走自家 Ohio 节点、节点健康护栏）跑到签名器前：必须穿过资格校验 + 账本一致免 proof 分支（`ledger_blocker=null`）+ eth_simulateV1；贴 readonly-result.json 原件与 SHA。
4. key 文件元数据只读核（regular/非 symlink/0600/属主/大小，不读内容）。
5. **起草**用户在 t2-liq 贴的冒烟同意原文（一份）：须显式写明 ①smoke 帽 3e13 wei 一笔早退 ②arb 阶段无单笔固定帽、单笔最高可到日帽 1e15（T217 裁定）③F3：账本重建程序仍有 48 次读帽，若将来需重建会硬拒、需另授权改 ④R2 信封窗口至 2026-10-21T19:38:20Z。一级逐 SHA 审后合并交用户；**一级不代写**。

## 一级 2026-10-15T19:40Z：用户定 RH 热路径端到端目标 5–20 ms（并入 G2 验收口径，G2-S/G2-D 均适用）
> 用户原话（一级会话）："rh链执行热路径rust最终要压到5-20ms才有希望和最快的竞争"
- **端到端定义**：feed 消息到达我方主机 → 交易被排序器受理（submit_ack），**≤20 ms 为及格线，≤5 ms 为目标**。现行 T246 §5"候选→submit_begin ≤10 ms"+ Ohio 至排序器约 2 ms 与之一致，继续执行，不放宽。
- **新增必测段（不得估算、不得 stub 为 0）**：①排序器出块/广播时刻 → 我方 ingress（经自家节点中继 9642）的到达延迟分布，作为"我们比直连对手晚多少"的基线；②submit_begin → submit_ack 的真实网络往返（离线阶段只能标 UNKNOWN，真实测量随用户授权的首次发送）；③整链 p50/p90/p99/max 与失败分母。
- G2-D 的找环预算 0.8 ms 是端到端里的一段，超界即 SEARCH_TRUNCATED，不得为求穷尽而拖垮整链。
- 阶段 A 报告须单列"端到端 = ①+CPU 链+②"三段，并给出距 20 ms / 5 ms 的差距。

## 一级 2026-10-15T20:52Z：T273 晨间合并原文（USER-PASTE.txt SHA c6592abefecb60502fe30c83ce5f8e29409359d3439af6cf07149385bb51362c）一级审 = **可交用户**（一级未代写，仅审）
逐项核：①窄修只开 chain 4663 "NI 形状完整且 l1_gas=0、l1_base_fee_estimate=0" 一个分支，非零 L1 原闸不变，缺值/错/负/布尔/坏 ABI 不当零；②签前费用仍 latest 头 min(prepare, 3×latest)、priority 0，最坏 156000×3×≈21.7M wei≈1.0e13 < smoke 帽 3e13；all_in_upper 120000 / gasLimit 156000 未放宽；③intrinsic 不重复计、逐字节动态计算；④五项自闸（非作者 high ACCEPT、18 键双角色、实盘机同 CLI readonly PASS、key 仅 stat、一级逐 SHA 终审）任一不齐 0 发送；⑤--out 作为用户明示新增的第 4 项差异；COMMANDS.json 机械比对 25/25 参数恰 4 处差（--mode/--out/--ledger/--lock）；readonly 不读 key 由冻结 early_smoke.py:676（仅 mode=='live' 构造 signer）保证；⑥F3 硬拒、arb 单笔可达日帽 1e15、窗口 10/14–10/21 19:38:20Z、chain/EOA/合约/runtime/各 wei 帽均与 R2 一致，无新增额度/部署/套利范围。
**用户贴入前不得执行任何部分**；贴入后由 t2-liq 按原文执行，二级只整理验收证据。一级在晨间汇报里把原文全文交用户。

## 一级 2026-10-15T21:10Z：T278 阶段 B 合流规格（SHA 47bf8c310c972a0f…）审定 = **ACCEPT，附 A1–A4**
继承 T246+M1–M9、5–20 ms 端到端合同、阶段 A 裁决均正确；800 µs 发现 / 10 ms CPU / 20 ms 及格 5 ms 目标不放宽；安全与网络不变量齐全。沿用现 S 作者（sonnet-5.5 high 第三档）单作者合流；非作者审用 agy2 high。修正：
- **A1 首增量必须同时支持 V2 与 V3**（"V2 先行"不得理解为只做 V2）：阶段 A 唯一已验证路线是 V3→V2，CycleSearch 必须在合流版本里**不给 route_id 独立重新发现它**并与阶段 A 同 fixture 的报价逐 wei 对齐，作为合流闭环证明；之后按 K1 EXEC 的 $ 权重顺序加入 V4 无 hook。
- **A2 派码前置**：S 的 NODELAY+单次写修复经一级抽核接收、D release 收据（T276）核毕，两侧 ROOT manifest 冻结后才派；缺一不派。
- **A3 阶段 C（B 过非作者审后即做，不必等用户）**：实盘机常驻影子，只读接**自家节点中继 9642**（不连官方 feed），合成测试 key、0 提交、主机级连接账本生效（并发 1、每小时新建 ≤6、退避 30s→600s、4xx 永久停），实测"上游→9642 到达"延迟分布、整链 release 稳态延迟与真实 would-send 计数/天。一级裁定：自家节点只读属用户 16:45Z"自家 RPC 随意"常设范围；官方 feed 仍不连。
- **A4 阶段 D 另立规格**：真实提交适配器（TLS 长连接至官方排序器端点，TCP_NODELAY+单次写，连接账本，逐请求 RTT 实测），首次使用随用户 t2 原话（与首笔真实套利同一份原文）。

## 一级 2026-10-15T21:40Z：G2 阶段 B（AMD `/data2/liq-g2-stageb-20261015T211921Z`）一级抽核 = **M1/M2 ACCEPT（离线），M3 PARTIAL**；三路并行进入阶段 C 前置
**抽核**：STATS-B 原件：55 事件 / 42 提交（42 不同块、17 重块）/ 13 fail-closed，发现 search p50 251 µs、max 337 µs、超 800 µs 0；与阶段 A 41 事件逐 wei 相同、0 不同；签名/意图/令牌/提交原语 SHA 4318178e 未变；统一 lock 8bb786b5…（第三方包增量 0）；strace 仅 127.0.0.1/UDS；SIGKILL 4×3 与 12 负例在合流版复跑通过。M3：53 EXEC 仅 3 有 N−1 状态（诊断模式 3/3 找回），50 缺状态。
**裁定**：
1. **"触及池"生产语义**：= 自上次搜索以来被已执行交易**写过存储**的池（取 REVM 状态差分的脏集合），每个候选环须含 ≥1 脏池；fixture 期间"缓存常驻两池"代理只用于离线，不得带入阶段 C。
2. **税**：生产默认 fail-closed 维持；代币转账税须有真实证据（eth_call+stateOverride 模拟 transfer 前后余额差，或代码/存储证据）才可清零注册。
3. 88770401 的 3% 毛利候选列"未验证"，不计任何盈利证据；影子阶段对异常高毛利（>1%）一律单列人工复核。
**本线即派（并行）**：
- (i) 非作者 **agy2 high** 审阶段 B 合流 diff 与证据（重点：rh_discovery 黄金分割 48 次与 word_boundary_steps 开关的正确性、启动暂存不改变每事件状态语义、统一 lock、原语未动）。
- (ii) **agy2 high 只读补采**：按 `out/M3/k1_state_request_list.json` 从自家节点（家庭 192.168.3.111 archive；节点健康护栏：执行层落后 >30s 或 eth_syncing≠false 即停；无次数帽）采 50 笔 N−1 状态 + 9 笔 receipt 枚举触及池 + 宇宙池涉及代币的转账税证据；输出新唯一 /data2 目录，原响应 SHA 全留。采齐后交 S 作者复跑 M3。
- (iii) 起草阶段 C 部署清单（实盘机只放冻结 release 二进制；9642 连接账本参数；0 提交；回滚/停止步骤）。
一级另派 S 作者（sonnet 第三档）在新 ROOT 做阶段 C 前置：脏集合语义、跨连续区块 parent→prefix 增量状态、9642 中继接入（离线回放已录帧 + 连接账本，不实际连接）、影子 record-only 模式。

## 一级 2026-10-16T00:23Z：M3 复跑（AMD `/data2/liq-g2-m3-recall-20261016T001027Z`）收——可评估 16/53；四个真钱前置缺口，按阶梯 v3 新派
**抽核**：summary 原件：48 次迭代 诊断 FOUND 6/TRUNCATED 9；24 次迭代 诊断 FOUND 15/NOT_FOUND 1，生产 UNSUPPORTED 15（税未证）；240 非 EXEC 守卫全 UNKNOWN 0 候选。本地毛利对赢家出现 2.5×–126× 高估（0xf0ff2012、0xd23182a7、0x6343bbd8、0x0fe27c39）与 V3P 低估（0x2f72f483、0x47d80ba3）——**未核前一律视为模型误差，不计任何收益**。
**裁定**：
1. 寻优迭代默认值 48→**24**（search max 0.655 ms < 800 µs，毛利损失 ≤1.3e-6）：并入下一次 G2 代码迭代，附测试。
2. **新派（按 v3 从 agy2 high 起；均只读自家节点，健康"连续 2 次正常"护栏，≤5 rps，0 key/0 签发）**：
   - (a) **报价准确度对账**（最高优先）：16 笔可评估事件，用 ArbExecutorV3 runtime（stateOverride 置于测试地址）在 N−1 状态 `eth_call` 执行引擎给出的同一环与同一输入金额（minProfit=0），逐笔比较链上模拟输出 vs 本地报价，定位 126× 等高估根因（税/变体/fee 语义/tick 窗口）；V3P 变体识别（PancakeV3 类 fee/protocolFee 语义）。产出逐笔误差表与根因分类。
   - (b) **代币转账税证据**：宇宙池涉及的全部代币，`eth_call`+stateOverride（给测试地址余额后 transfer/transferFrom 前后余额差）证明零税或给出税率；不得以"历史未观察到"代替。
   - (c) **补 37 笔缺状态**：V4 PoolKey（PoolManager Initialize 事件按 PoolId）+ extsload 布局与 slot0/liquidity/bitmap/ticks；9 笔回执 Swap 定池地址；V2 工厂 0x43b2bf9f…、0x6fdf38f9… 费率行；3 个 V3 窗口；2 个 slot0 revert 池变体识别。精确清单见 `out/M3/unknown_blockers.json`。
   - (d) **影子事后验证器**（代码，非热路径）：读取实盘影子 would-send 日志，用 `eth_simulateV1`（blockStateCalls 带同块前缀交易）在自家节点异步重放我方交易，输出"本地预估 vs 链上模拟"误差分布；用于实盘影子期间持续度量报价准确度。
3. 生产发送前置（新增，一级定）：(a) 准确度对账误差中位 ≤1%、无 >10% 未解释离群，且 (b) 税证据齐，否则真实套利一律不发。

## 一级 2026-10-16T03:24Z：影子 v3（节点直读 + 8548 测量）收；**宇宙池只有夹具 2 个——重大缺口**；三路并行
**v3**：AMD `/data2/liq-g2-stagec-v3-nodestate-20261016T0234Z/`；aarch64 包 `deliver/g2-live-shadow-pkg-aarch64-v3nodestate-20261016T0325Z/`（SHA256SUMS 89d56725…，bin ce33e21a…；Mac 构建 `g2-live-aarch64-build-v3-nodestate-20261016T0310Z/` 同）。一级抽核：sha256 -c 全 OK、aarch64 静态、lib 94/0、回环 52 PASS/0 FAIL、原语 6562f431。含 slack 有界、取证 create_new、真实部署 runtime adc63869 测试（V3→V2/V2→V3 逐 wei 一致，gas≈259.4k）。
**重大缺口**：影子的宇宙池实际只有夹具里的 V3 0x52e6…/V2 0x8803… 两个池 → 首跑的 98 候选/4 would-send 只来自这一对；**任何"would-send/天"在补全宇宙前都无代表性**。
**本线即派（并行）**：
(i) 非作者 agy2 high 审 v3（重点：8548 连接账本与白名单、nodestate 连续性/UNKNOWN、`--test-fake-exec-sim` 默认关且 start 脚本不传、slack/取证修复）。**审过即按清单部署 v3**（2 池也部署——目的是实测节点导入时差、RTT、真实延迟），起跑前报一级核原件；8548 不得任何探测。
(ii) **宇宙注册表**（agy2 high，只读自家节点，健康护栏；0 key/0 签发）：从 K1-7D `exec_events.jsonl`（AMD `/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z/`）、1 日 capacity stage1c、R5 56 条路线汇总合约支持的池，逐池给 `address/kind/token0/token1`，V3 `fee_pips/tick_spacing`，V2 `fee_bps`（工厂费率证据，缺则排除并计数）`/factory`，V4 `pool_id/pool_key`（hooks≠0 排除），`evidence_sha256`；字段全部来自自家节点原响应（eth_call），输出 `universe.json` + 原件 + manifest + 排除清单。schema 已交 v3.1 作者。
一级另派 v3.1（全量宇宙加载、V3 多 tick、启动预热、规模测试），交付后再审再部署。

## 一级 2026-10-16T04:55Z（T1I 接手）：T281 交付已收（dd5fea58d/554a2bf7f，0 发送）→ 按 T273 原文五项自闸组织审查
候选 `ops/c2/liq/rh-smoke-t281-zero-l1-20261016T043346Z/`，清单 SHA 5702cda1…，early_smoke.py a2cb745d…，请求 `GAS-REVIEW-REQUEST-T281.json`（PENDING_NONAUTHOR_HIGH_REVIEW）。二级只整理/验收，不向 t2-liq 下执行指令（原文第一句）。顺序（任一不过即停，交一级）：
1. **自闸(1) 非作者 high 独审**：执行器 = **codex gpt-6-luna xhigh**（钱路径，阶梯 v3 从第二档起），新开 `codex exec`，**不得是 t2-liq 会话/作者 uuid**。范围：T281-NARROW-DIFF.patch 全文 + GAS-REVIEW-REQUEST 六项 required_review 逐项给出处行号 + 重跑 112 全套与 7 项 gas 专项（贴 exit/输出 SHA）+ 核 T266 原响应 SHA 与 T269 判别原件 + 核 native_wei/ledger_rebuild/r2_sender/create_entrypoint/runtime 未变 SHA。另须指明：零 L1 分支是否可能被 `l1_gas_units=0` 但 `l1_base_fee_estimate>0` 或 header baseFee=0 绕过。产物按 T238 先例目录结构（dispatch.json/raw-dispatch-spec.md/executor-output.md/raw-review.json/review.json）提交 ART。
2. **材料定稿**：gas 审 ACCEPT 后，按原文由 t2-liq 或按已审流程把 gas-plan（填审查 SHA）、asset-plan、deployment-evidence、cross-sender-ledger 定为**最终字节**并记 SHA；然后建请求目录 `rh-smoke-t281-t1-review-request-<UTC>/EXPECTED-BINDINGS.json`，**full_stage_bindings 18 键**（early_smoke.py:670 十四键 + :671 四键），用候选自身代码路径计算，不手抄。
3. **自闸(2) independent_review**：同一非作者 luna xhigh 审查者（或另一非作者）对 18 键出 qualification 用 review.json（verdict ACCEPT、reviewer_uuid≠AUTHOR、executor_pid/dispatch/output SHA 齐、已提交 ART），满足 `create_entrypoint.verify_review_provenance`。旧 T238 14 键 / T270 REJECT 一律不复用。
4. 交一级：一级跑 `ops/c2/bin/t1_level1_smoke_verify.py <cand> <req> <indep> <out> <gas> <asset> <deploy>` 出 **18 键 level1_review**（身份与 independent 不同），再由你方组 qualification-manifest.json（trust root 908a87c7… 不变）。
5. 之后才是自闸(3) 实盘机同 CLI readonly（原文预定布局 `/home/ubuntu/ohio_research/rh-smoke-t273-20261016T000000Z/`，若已存在则保留现场交一级）与自闸(4) key 仅 stat，最后一级逐 SHA 终审(5)。**live 命令只由 t2-liq 按用户原文执行**。
- 注意：readonly 模式本身也要求 qualification 已 ACCEPT（main() 无资格即 BLOCKED_QUALIFICATION），所以 1→4 必须先于 readonly。

## 一级 2026-10-16T05:25Z（T1I）：c2-liq 空槽补派三单（与 T361/T362 并行，均只读/离线、0 签发）
用户问并行度。你方两单审查在后台时本线不应空等。按 T1H §5.3 真钱套利前置，现派（阶梯 v3，不涉 sign/send 的从 agy2 high 起；涉提交代码的从 codex luna xhigh 起）：
1. **D-SPEC 阶段 D 真实提交适配器规格**（只写规格，不写码）：Rust TLS 长连接至官方排序器、TCP_NODELAY + 单次 write、主机连接账本（硬预算，沿用"绝不烧 IP"）、逐请求 RTT 记录、不重试不回退、与 G2-S 签名/令牌 UDS 的接口、fail-closed 场景表、与冒烟实测 RTT 的衔接。由你方（二级）起草，交一级审。
2. **TAX-PROOF 代币税实证**：用 v2 修后 calldata 对真实部署合约 0xfa63…9abe 做完整 swap 只读模拟（自家节点 eth_call/eth_simulateV1 + stateOverride，N−1 状态），对 R2 宇宙里涉及的代币逐个给余额差证据，补齐生产税闸 BLOCKED 项。执行器 agy2 high。
3. **POSTHOC 事后验证器**：给 G2 影子 would-send 用的离线验证工具——输入 would-send 记录，用 eth_simulateV1 带同块前缀交易在自家节点重放，输出逐条"若发送会成功/回滚、实际净利（扣真实 gas）"。v3.1 影子上线后直接用。执行器 agy2 high。
护栏：只读自家节点（Ohio 8547 内网或家庭 192.168.3.111:8547）+ 节点健康护栏；0 key/0 签名/0 广播/0 部署；重活放 AMD `/data2` 新唯一路径（nice10、-j2）；禁删。不碰 G2 v3.1 源码（一级子代理正在改 `/data2/liq-g2-stagec-v31-universe-20261016T0324Z/`，勿并发写）。

## 一级 2026-10-16T05:40Z（T1I）：T361 独审 REJECT 一级复核 = **REJECT 成立（低危、真实路径不可达），走最小修复轮**
- 一级核源码 `early_smoke.py`（T281 候选 a2cb745d…）:319–326：类型检查只要求三字段为 int；零 L1 分支要求 estimate==0；**正 L1 分支（:324）不检查 `l1_base_fee_estimate`≥0** → 独审反例 [gas=1, NI baseFee=header, estimate=−1] 被接受，复现属实。
- 可达性：唯一真实来源 `decode_ni`（:665–669）用 `int.from_bytes` 无符号解码，真实 RPC 返回不可能为负；estimate 在正 L1 分支只记入 proof、不参与费用计算（:327–332）。故**非资金风险**，但原文要求"负数…均拒"且自闸(1)须真实 ACCEPT，不得以"不可达"豁免。
- 修复路径（按 T273 原文"t2-liq 一次完成窄修复、验证及自闸"，二级只整理证据、不下执行指令）：请把 T361 结论原件路径与这一条事实（:324 缺 estimate≥0、建议对三字段统一加非负检查、补 1 个正 L1 负估值负例）**作为审查结果**转交 t2-liq；修复属同一 GasPlan.evaluate NI 校验块，在原文窄修范围内。t2-liq 修后出新候选目录与新清单 SHA → 再派非作者 luna xhigh 审（新候选第 1 轮，审查任务本身未失败，不计档）。其余已过项（112+7 全过、T266/T269 原件、intrinsic 不重复、费用帽/上界不变、六项 required_review 出处）请审查者在新轮对 diff 增量复核即可，但须重跑全套。
- T362（宇宙独审）、D-SPEC/TAX/POSTHOC 不受影响，继续。

## 一级 2026-10-16T05:50Z（T1I）：T366 D-SPEC（SHA e66fe5bd…）一级审 = **ACCEPT + A1–A5**，可派实现（codex luna xhigh 起）
A1 **长连接保温**：官方端点服务器空闲超时未知，套利候选稀疏时 keep-alive 可能被对端关闭，每次重建都吃"1h 新建 ≤6"预算，会把发送通路自己锁死。实现前先用离线假服务把"空闲关闭→重建计数"做成合同测试；真实空闲超时值列 UNKNOWN，待首次真实连接（随用户原文）实测。保温请求（如 eth_chainId）若采用，必须进同一主机账本与请求预算（建议 ≤1 次/20 s，参数入冻结配置），并在报告里与 submit 分开计数；未实测前默认不保温、冷连按预算处理，TLS 握手耗时单列。
A2 **钱包锁与跨 sender 互斥**：arb sender 整个生命周期持有生产钱包锁 `/home/ubuntu/ohio_research/probe-wallet.lock`（LOCK_EX|LOCK_NB，与 smoke/CREATE 同一路径），并读写同一跨 sender 账本；获取失败即 0 提交，不换路径、不杀其它持锁进程。
A3 **延迟预算收紧**：候选→submit_begin 在 release 常驻下 **p50 ≤1 ms、p99 ≤2 ms 为验收线**（G2-S 实测 c2s p50 0.87 ms），≤10 ms 只作硬失败线；否则 5 ms 端到端目标没有余量。实盘机 fdatasync 单列实测，p99 >2 ms 时交一级定方案（不得擅自去掉 fdatasync）。
A4 **key 读取开销**：签前闸后每候选读 key 的实际耗时须测（release、页缓存热/冷分报）；若 >0.2 ms，把"启动后常驻零化内存"方案作为备选写成对比交一级裁，实现阶段不自行切换。
A5 **时间线**：R2 窗口 2026-10-21T19:38:20Z 到期。实现计划须给里程碑（离线合同 → 非作者 A 类审 → 实盘机 readonly 到签前），若预计赶不上窗口，提前 ≥24 h 报一级起草新窗口原文，不得压缩预检。
- **并行许可**：传输/连接账本/意图 fdatasync/回执首读四个模块不依赖 v3.1 宇宙改动，**现在即可**在新 ROOT 以 G2-S 冻结根（`liq-g2-s-20261015T190010Z/t3-sonnet-fix1-20261015T210556Z`，原语 6562f431…）为基线开工，配本机 TLS 假服务做离线合同；与 v3.1 的集成待一级接收 v3.1b 后再做。执行器按 sign/send 代码规则从 **codex luna xhigh** 起。

## 一级 2026-10-16T06:05Z（T1I）：v3.1b 一级接收 = **ACCEPT（影子用）**，请做实盘机预检，过了交一级批起跑
- 交付：AMD `/data2/liq-g2-stagec-v31-universe-20261016T0324Z/HANDOFF-V3.1b-CN.md`（SHA b1c8a80d…）。一级抽核：aarch64 包 `deliver/g2-live-shadow-pkg-aarch64-v31b-20261016T0522Z/`（SHA256SUMS 0511ff88…）AMD 侧 `sha256sum -c` 6/6 OK，Mac 同路径据报逐字一致（你方预检时再核一次 Mac 与实盘机三处）；x86 replay 包 a266ada3…；回环 final6 97 PASS/0 FAIL；lib 113/0 ×3；源 SHA 清单 99d6214c…；原语 6562f431… 未变。
- 关键数（合成价格，非利润）：R2 299 池全载（eligible=0），回执模式 nodestate 41 would-send/60 s；RPC 后纯计算 p50 1.12/p99 1.59 ms；搜索 p50 ~357 µs、p99 ~808 µs；截断 −29%、有候选搜索 ×2、候选 ×3.8，deadline_hit 未降。
- **预检要求**（只读，0 签名 0 提交）：①`G2_FULLEXEC=0`（生产路径，子代理建议）；②`G2_SHADOW_BASE` ≤59 字节、UDS ≤107 字节、目录 0700；③universe=R2 `universe.json`(8d837802…)+`evidence.jsonl`，`G2_UNIVERSE_EVIDENCE_SHA256` 填实值，`G2_REQUIRE_ELIGIBLE=0`；④连接只许自家节点 8547/8548 与中继 9642，strace 证无其它外连、submit=0；⑤**布局真链抽核**（预检内做，自家节点只读）：≥10 个 V3 池 `slot0()`/`liquidity()` 视图调用 vs 引擎 slot0/slot4 解码逐字段一致，全部 33 个 V2 池 `getReserves()` vs slot8 解码一致——不一致即不起跑、报一级。
- **起跑后监护**（一级批后）：首跑 6 h 后报；停机只限 连接>允许集合 / submit≠0 / RSS>1200 MB / load 持续 >1.8 / PERMANENT_STOP / 节点暂停 >1 min。报告给：would-send/天（扣真实 gas 净利>0 的条数与金额）、`unknown_breakdown`、截断率与 deadline_hit 率、各段延迟 p50/p99（release、aarch64）、RSS/CPU。每条 would-send 交 POSTHOC 验证器（T365 交付后）逐条核"若发是否成交、扣真实 gas 净利"。
- 设计注记（不阻塞本次）：`discovery_truncated` 现为 fail-closed（ALL 模式 135/135 被拒）。影子里请额外记录"截断但已找到候选"的条数与潜在金额，量化截断损失；真实数据下 deadline_hit 仍高时，下一轮考虑子代理建议的"用 gas/最小利润反推最小乘积剪枝"（语义改动须另审）。

## 一级 2026-10-16T05:53Z（T1I）：时间戳更正
- 本线 INBOX 一级 T1I 标注"05:50Z（T366 审）/ 06:05Z（v3.1b 接收）"两节，实际写入约为 05:44Z / 05:47Z（一级估时写错，内容不变）。以后一级节时间一律取 `date -u`。

## 一级 2026-10-16T06:23Z（T1I）：T361 结论已由一级用 t2-send --tmux 直送 t2-liq（审查事实，非执行指令）
- 原因：此前"已 Delivered"走的是 codex queue，t2-liq 空闲时不会投递，冒烟线空转约 1 h。**今后给 t2-liq/t2-c112 的时效信息一律 `t2-send --tmux`**，并在 pane 里确认对方已开工。
- T361 原件：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t281-gas-independent-luna-20261016T045308Z/evidence-20261016T045308Z/review-final-20261016T051128Z/`（REPORT.md / review.json / GAS-BOUND-REVIEW.json / raw-review.json）。
- t2-liq 已在 2026-10-16T06:23Z 前后开工读取；新候选交付后照原计划派新一轮非作者 luna xhigh 审（重跑全套）。

## 一级 2026-10-16T06:51Z（T1I）：阶段 D 生产引用口径（答 T385）+ v3.1c 进度
- **离线阶段不需要生产值**：D 四模块现在只做离线合同，配置 schema 定义必填字段（host/port/SNI/path/auth_ref=仅文件路径引用/timeout_ms/host_ledger_path/ledger_schema_version），测试用本机 TLS 假服务与夹具值；构造器对任一生产字段缺失即拒（保持现状 fail-closed）。
- **生产值来源（集成阶段再绑定，由你方提案、一级审）**：①route/host/path/auth 引用——只读抽取已审 smoke 包 `r2_sender.py`（98ab1262…）里 `rh_official` 路由与 `AuditedOfficialSubmit` 的实际取值，不另造端点、不改 C020 配置；②主机提交账本——复用实盘机现有生产主机连接账本（feedguard/C020 所用 SharedHostLedger 路径与 schema），提交与 feed 分键计数，不新建空账本；③timeout——先按规格 15 s 写入批准配置，待 smoke 首笔真实 submit RTT 实测后再提议收紧。三项整理成 `D-PROD-BINDINGS-PROPOSAL.json`（字段+出处 file:line+SHA）交一级。
- D 发现"基准只签 64B ECDSA 而非完整 typed tx、prepare_after_sign 未核 to/nonce/fee"——采信，luna 第 2 次修复按此闭环；延迟必须是完整 EIP-1559 交易签名+编码路径的数字。
- v3.1c：子代理交付 284/299 池载入（V2 33 + V3 251，排除 15 个 Algebra），5 种布局按 code_hash 登记；251 个 V3 池的价格/tick/流动性/bitmap 同块视图比对 251/251 一致。一级抽核包 aarch64 SHA256SUMS 7692965d… 6/6 OK、layouts.json a8a59124…、lib 117/0、回环 97/0、R2 E2E 22/0。tick 净值补验（约 900 次只读）已批，完成后一级转你方重做预检（预检需加 `G2_UNIVERSE_LAYOUT_SHA256`）。

## 一级 2026-10-16T06:54Z（T1I）：v3.1c 一级接收 = **ACCEPT（影子用）**，请重做实盘机预检，过了交一级批起跑
- 交付：AMD `/data2/liq-g2-stagec-v31-universe-20261016T0324Z/HANDOFF-V3.1c-CN.md`（SHA ff5a6f4b…，§9 补验）。包 `deliver/g2-live-shadow-pkg-aarch64-v31c-20261016T0648Z/`（SHA256SUMS 7692965d…，一级核 6/6 OK；aarch64 bin 96197ca4…），x86 replay cac1b7d6…。布局表 `layout-v31c/layouts.json` SHA **a8a59124ed757b9914b0599d6bf6c6c354f9690322bc7cc9b6dc9caf9a25d832**（不在包内，须随部署拷贝并核）。
- 一级核验收原件 `layout-v31c/accept-final/acceptance.json`（04bd5603…）：loaded 284（V2 33 + V3 251），mismatch 0，engine_failed 0；同块 N=89848693 价格/tick/流动性/bitmap 251/251 + 793 个 tick 的 liquidityNet 一致（9 池全窗口，覆盖 5 布局，含 T375 三失败池）；Algebra 15 池排除。lib 117/0、回环 final7 97/0、R2 E2E 22/0；原语 6562f431… 未变。
- **预检**：沿用 v3.1b 要求（G2_FULLEXEC=0、BASE ≤59 B/UDS ≤107/0700、R2 universe+evidence 实 SHA、REQUIRE_ELIGIBLE=0、strace 只许 8547/8548/9642 且 submit=0），**新增** `G2_UNIVERSE_LAYOUT_SHA256=a8a59124…` 与 `--universe-layouts` 路径；在实盘机上用 Ohio 节点只读复抽 ≥10 个 V3 池（每种布局 ≥2 个，含 T375 三池）+ 5 个 V2 池的视图 vs 解码（这是不同节点、不同块的独立复核，不复用家庭节点结果），不一致即不起跑。
- 起跑后监护与报告口径同 v3.1b 节（6 h 首报、停机条件、would-send 净利、unknown_breakdown、截断损失、延迟分段、RSS/CPU），另报 `slot0_tick_inconsistent_with_sqrt` 计数（克隆实现若升级会在此暴露）。

## 一级 2026-10-16T06:57Z（T1I）：R4 Python 常驻影子 1665321 自停（RESPONSE_TOO_LARGE）→ **不重启**
- 一级读快照 `codex-t2/c2liq/exec-r4-root-20261015T171100Z/resident-snapshot-20261016T065544Z.json`：11.5 h、49017 块、440970 次路线评估 → would_send 1、below_floor 3、UNKNOWN 1、REVERT 440965（REVERT_NO_REASON 195984 / transferFrom reverted 195979 / UniswapV2:K 48996 / INSUFFICIENT_PROFIT 6）。fail-closed 自停属正常护栏。
- 裁决：R4 已被 G2 v3.1c 取代，**保持停止、保全现场、不重启**；腾出的 CPU/内存留给 v3.1c 影子（预检时实测 load/RSS 余量）。R4 那 1 条 would-send 原件请交 POSTHOC 验证器（R2 交付后）补核"若发是否成交/净利"，作为对照样本。
- 记一笔：R4 固定路线集 11.5 h 只出 1 条 would-send、≈100% 回滚，说明旧路线集基本无机会；G2 v3.1c 的全量 284 池真实数据流是判断 RH 套利能否覆盖成本的关键样本。

## 一级 2026-10-16T07:07Z（T1I）：D-PROD-BINDINGS-PROPOSAL（00ff8fa1…）= **ACCEPT + 3 处更正**（集成阶段适用，离线阶段不变）
1. **timeout**：采用已审 smoke 现值 **8000 ms**（create_entrypoint.py:270 / r2_sender.py:88），撤回一级先前"15 s"口径；超时即 UNKNOWN、不重试不变。收紧仍待 smoke 实测 RTT。
2. **route/auth**：rh_official = https://rpc.mainnet.chain.robinhood.com:443 "/"，SNI 同 host，无 Authorization 头（与已审 smoke 一致）。`auth_ref` 为必填键，**仅当钉住的 authentication_mode=none 时允许显式 null**；任何带鉴权模式只许文件路径引用。UA 沿用已审显式 UA（非默认 UA），改动须再审。fallback=false、同交易重试=false 保持。
3. **主机提交账本**：确认官方提交主机目前**没有**可复用的生产 per-host 账本（现有 `g2_live_shadow/host-ledger` 仅 feed/8548 行，且冻结 SharedHostLedger :437 拒异 host 行）。故集成时**新建**该主机专用 per-host 账本 + active lock（固定生产路径，由你方提案），不与 feed 文件混用；创建时须**导入**实盘机上 smoke/CREATE 各次 `submit-audit.jsonl` 中滚动 1 h 窗口内对该 host 的连接记录（防止历史连接漏计），schema_version 在账本首行显式写入。"不得新建空账本"的原意是不得替换已有账本，本条不冲突；创建动作在集成审时由一级批准后执行，不在离线阶段做。
- 其余（chain 4663、value 0、生产钱包锁、日/累计/底线、窗口 10/21 19:38:20Z）照提案原样。

## 一级 2026-10-16T07:15Z（T1I）：T382 POSTHOC 升级裁定 —— 判为**规格缺陷**，不计档，由你方修 spec 后在第二档 codex 重派
- 两次 luna 未闭环的根因是**输入**：自然事件原件缺 raw calldata、独立来源锚与调用上下文，任何执行器都无法补出。按阶梯 v3"spec 歧义导致的失败先修 spec、同档重派且不计数"，本单不升第三档。
- 请你方改 spec：输入改为 **v3.1c 影子自己的 would-send/候选记录**（影子已构造 calldata、块号、路线与金额；如记录里缺字段，先列出缺哪些字段，交一级决定是否在影子侧补记录，不让验证器猜）。验收口径沿用你方 T365 原定义与 T382 已有的 strict binder/篡改反例。
- 执行器：第二档 codex gpt-6-luna xhigh，记为"spec 修正后第 1 次"。一级本线不起 Claude 子代理做此单。
- 不阻塞 v3.1c 起跑：影子照常记录，验证器到位后补核。

## 一级 2026-10-16T07:19Z（T1I）：T395 影子是否补记 raw calldata —— 裁定：**v3.1c 不改、照常起跑；验证器走"重建 + SHA 绑定"**
- 事实采信：v3.1c `g2_live_shadow.rs`（ee406d02…）:362 记块/hash/parent/头时间/baseFee，:780 记 route/amount/本地毛利，:904 只记 calldata_sha256 与字节数（:891 明示 journal 只存哈希）。
- 裁定：**不为此重建影子二进制、不推迟 v3.1c 起跑**。POSTHOC 验证器用**同一冻结源码**（v3.1c 源 SHA 清单内的 calldata 编码模块）在离线工具里按记录输入重建 executeArbN calldata，必须与记录的 `calldata_sha256` 及字节数**逐字节相等**才算绑定，不等即 UNKNOWN。首次 cd0（minProfit=1）与最终 cd（gas+边际）分开重建、分开绑定。
- 若重建所需输入在记录里确有缺失（例如最终 minProfit 值、maxBlock、deadline、legs 的 poolKey 原值等），先列出缺项交一级；届时在 **v3.1d**（首个 6 h 影子跑完后）给影子加**异步、热路径外**的公开 unsigned calldata_hex 与这些输入的记录（不含签名交易、不含 key、不改签名意图），不在本轮改。
- 执行：按你方 07:15 规格修正（不计档），codex luna xhigh 第 1 次；重建工具作为独立离线 CLI，不并入影子二进制。

## 一级 2026-10-16T07:27Z（T1I）：**批准 v3.1c 实盘影子起跑**（只读、0 提交、0 key）
- 依据：START-APPROVAL-REQUEST（370c1e4d…）+ PREPARED-START-COMMAND（d2b345a7…，原 argv 不改）。一级只读核实盘机 `g31c-20261016T070248Z/config/live-shadow.conf`（8ae50371…）：G2_FULLEXEC=0、NODESTATE=1/receipts、RPC/WS/relay 仅 172.31.20.134:8547/8548/9642、universe 8d837802…/evidence 9e8b2dfa…/layout a8a59124… 与验收一致、REQUIRE_ELIGIBLE=0、无 key 变量；start 脚本声明 env -i、拒 key 类变量名、永不提交。预检 T397 Ohio 独立布局 15/15 一致。
- 起跑后：5 min 内回报 PID/启动时间/首批块处理与连接数（应各 ≤1）；**6 h 首报**按 watch_contract 与 v3.1b 节口径（would-send/天与扣真实 gas 净利、unknown_breakdown、截断与 deadline 率、各段延迟 p50/p99、RSS/CPU、slot0_tick_inconsistent_with_sqrt）。停机条件照 watch_contract，不自动重启；停了先报一级。
- would-send 一律 research-only，待 POSTHOC（T395）到位逐条重建+SHA 绑定后才计入任何利润口径。

## 一级 2026-10-16T07:37Z（T1I）：v3.1c 首 5 min 采信 + **MIN_OUT 主导需立即诊断**（不停影子）
- 采信 T398：PID 2370921，07:28:31Z 起，9642/8548 各 1，284 池，submit 0；07:33:37 共 3029 head / 153 候选 → **151 MIN_OUT 回滚**、2 扣 gas 负净、would 0。
- 判断：99% 候选在真实 REVM 里 MIN_OUT，说明本地报价系统性高于真实执行。可能原因：①某些布局/协议的 tick 净流动性或费率解码仍有偏（V2 费表 v2_fee_table.toml、clone/hashed 布局的 fee 字段）；②nodestate 状态与 REVM 执行所用状态块不一致（N vs N+1、receipts 模式脏池遗漏）；③跨 tick 报价数学误差；④真实竞争/状态已被吃掉（应只占少数）。
- 请即派诊断单（只读，影子日志 + 自家节点，阶梯 v3 agy2 high 起；不改影子、不重启）：对已有 MIN_OUT 候选逐条给"每腿本地报价输出 vs REVM 实际输出"、相对误差、所在池的布局类/协议/工厂/费率来源、状态块号与 REVM 块号；按布局类与协议分组统计误差中位/p90 与 MIN_OUT 占比。结论首句：误差主要来自哪一类、是否系统性偏高、建议修什么。30 min 内首报（可先用 07:28–08:00 的样本）。
- T386 原始完整 ACK body 误落盘：该 ACK 来自 127.0.0.1 回环假服务（合成 key），非敏感；**保留原地、不删不改**，在 SHA-MANIFEST 标注 "loopback synthetic ACK, test artifact"。

## 一级 2026-10-16T07:39Z（T1I）：**用户决定**——T386 剩余 21 项拆 3–4 窄单续用 codex luna xhigh，一级只读做 A 类独审
> 用户原话（一级会话 2026-10-16T07:39Z）："同意：T386 剩余 21 项由 c2-liq 拆成 3–4 个窄单，继续用 codex luna xhigh 执行（各自重新计次），一级只读做 A 类独审。"
- 拆单建议（按 REPORT-T001 缺口归类，你方可微调但不得超过 4 单、不得把缺口挪出范围）：
  - **D1 合约语义绑定**：verify_signed_tx 解出 executeArbN selector 与 ABI 字段（route/amount/minProfit/maxBlock），对真实部署 runtime adc63869… 的已验 golden calldata 逐字节绑定（golden 取自 v3.1c 冻结 g2_calldata 编码器 + 已审 smoke/v3 真实合约测试原件），含篡改负例。
  - **D2 传输故障矩阵（A1 余项）**：idle-close 重建与退避预算、partial write、read EOF、slow ACK、bad JSON、过期证书、有界应用超时（8000 ms 配置）；全部 127.0.0.1 假服务。
  - **D3 账本/锁/崩溃恢复（A2 余项）**：ledger 损坏/截断/权限/重复 nonce/预留/UNKNOWN 保留矩阵，四个 SIGKILL 点 ×3 与只读恢复，STOP 于 sign/write/sync/submit 各切点；生产 host submit 账本仍按 D-PROD 更正 3 待集成审，构造器保持 fail-closed。
  - **D4 key 与回归（A4+A5 余项）**：key 错误与元数据 TOCTOU 矩阵、冷 key 测量、k256 内部拷贝零化证据；继承 Stage-D v6 8 案 + Stage-A ledger-storm 回归全跑；7 处 TempDir 自动清理测试改为安全镜像（不删原件）后重跑。
- 每单：新开 `codex exec` gpt-6-luna xhigh，记"第 1 次"；同单两次不达标即停并报一级（不再升 Claude 子代理）；0 外连（仅 127.0.0.1）、合成 key、0 真实签名/提交/部署；交付含原 stdout/stderr/rc。四单可并行，但同一文件不得两单同时写（D1 与 D3 若都改 verify/ledger 模块须串行）。
- **一级独审**：每单交付后一级只读审 diff 与原始测试输出（A 类：key/原子移币边界），出 ACCEPT/REJECT；一级不写代码。

## 一级 2026-10-16T07:42Z（T1I）：v3.1c 首跑 12 min 停机复盘 → **不重启**，一级派原作者出 v3.1d
- 停因 load_gt1.8_three_20s_samples（07:39:32 load1 4.97），但影子自身 cpu 7.5%——负载尖峰来自他处。**请查 07:39:00–07:40:30 实盘机上谁在吃 CPU/IO**（S0 3696337 watchlist 轮次？你方诊断单是否在实盘机上跑？monitor 自身？）；诊断类重活禁止放实盘机（compute placement），如是本线诊断单造成，迁 AMD。
- 更严重：**RSS 125→528 MB/12 min（≈35–40 MB/min）**，按此约 20 min 撞 1200 MB 帽 → 引擎无界增长，已交一级 sonnet 原作者修 v3.1d（同时修 too_many_ticks 578–580>512 废整批、OFFSET_UNKNOWN 7032/7032、截断 92%、batch_rtt p99 292 ms）。v3.1d 交付并经一级抽核前**不重启影子**。
- 首跑真数据（采信，研究口径）：7032 节点事件、320 候选、**318 MIN_OUT**、2 扣 gas 负净、would 0；feed→newHeads p50 −0.23 ms；search p50 0.80 ms；build p50 0.46 ms；head→end p50 2.07/p90 18.25/p99 243 ms；exec_sim p50 28.5 ms。
- MIN_OUT 诊断单照常（30 min 首报），**请特别报"每腿相对误差"分布**：若多数 ≤0.01% → 指向每腿 minOut 零容差/取整（代码侧改容差即可）；若显著偏大 → 指向解码/费率/状态块错位。诊断须用实盘机已落盘日志的拷贝在 AMD/Mac 上做，**不在实盘机上跑**；原件 `runs/` 下 nodestate-events.jsonl 与 headlag.jsonl 请只读拷一份到 AMD `/data2` 新路径（v3.1d 作者可能需要），报路径与 SHA。

## 一级 2026-10-16T08:06Z（T1I）：T406 MIN_OUT 根因采信 = **转账税代币**（0x378a…5c14，真实到账 −3%/300 bps）
- 采信：320/322 MIN_OUT 候选全含该代币；放开 minOut 后顶层 V2:K 回滚；非 ≤0.01% 取整。这就是生产税闸 BLOCKED 的实际后果——本地报价未扣转账税，所有含税路线系统性乐观。
- 处置：①已交一级 sonnet 原作者在 v3.1d 加 **per-token 转账税闸**（仅实证零税代币可入路线，有税/UNKNOWN 一律 fail-closed，影子按代币计数）；②请你方 **TAX-PROOF（T364/T384 线）对 284 池宇宙涉及的全部代币**产出"零税/有税/UNKNOWN"逐代币实证（余额差、只读自家节点、AMD 计算），格式交 v3.1d 作者对接；按阶梯 v3 派。
- 研究含义（如实记）：首跑 12 min 内 320 个"机会"全是税代币假象，扣掉后真实候选为 **0–2 个**（另 2 个扣 gas 负净）。v3.1d 上线后才能看到真实非税路线的 would-send 频率。

## 一级 2026-10-16T08:11Z（T1I）：T407 建议的影子记录增量 —— 归你方起草、codex 执行
- 同意 T407 方向，但**不并入 v3.1d**（一级子代理的 v3.1d 范围不变：税闸/RSS/too_many_ticks/OFFSET/截断/尾延迟）。
- 请你方按 T407 自列字段起草一份窄 spec，作为 v3.1d 之后的独立增量（v3.1e），执行器 codex luna xhigh，一级只读审 diff 与测试原件。要求：热路径外、有界、不含签名交易或任何 key 材料、不改签名意图；v3.1d 交付并经一级接收后再在其冻结源上开工，避免并发写同一 ROOT。

## 一级 2026-10-16T08:44Z（T1I）：SMOKE 18 键 **level1_review = ACCEPT** 已交付（自闸(2)两角色齐）
- 目录 `ops/c2/liq/reviews/T1-SMOKE-LEVEL1-T413-20261016T084327Z/`，ART 提交 **685dfe7775b0617dce3e531f7a23191f5a7e84a9**；review.json **a8fb8083…f79f**、dispatch.json 758309eb…、level1-verify-output.json c8968de2…；reviewer_uuid 9c21b0b4-6ff1-4491-b040-c6a8cdce3bfd（≠ 作者 01a13b70、≠ 独审 01a143d3），executor_pid 59492。
- 验证器 58/58 OK、exit 0、network 0、key 0；18 键与候选 early_smoke.py:683–684 自身表达式一致；85 条清单 0 差；trust root 908a87c7；独审 eb31cef8 溯源 OK。一级已用候选冻结 `verify_review_provenance` 对本 level1 自检 = OK。验证器仅改 :95 清单条数改读请求值（85），已同提交。
- 下一步（你方组织，t2-liq 执行按原文）：组 qualification-manifest.json（两角色 artifacts + trust root），然后**自闸(3)** 实盘机同 CLI readonly 全路径（原文预定布局；若目录已存在保留现场交一级）+ **自闸(4)** key 仅 stat，原件交一级做 **(5) 逐 SHA 终审**。readonly 与 live 只许 --mode/--out/--ledger/--lock 四项不同。

## 一级 2026-10-16T08:56Z（T1I）：**用户决定——主线改为"RH 普通池第一单"**（采纳 Fable 评审 B 计划 + C 冻结表）
> 用户原话："采纳 Fable 计划：普通池第一单为主线，按 C 表冻结，v3.1d 缩为税闸+内存+放宽截断+跳池，加 POSTHOC-lite，小额批量授权原文由 c2 起草一级审后给我贴；节点裁决推到 10/19。"
依据：`docs/onchain-research/ADVISOR_REPLY_20261016_FABLE_FIRST_PROFIT_CN.md`（已提交 0ba783f19）。本线按此改派：
1. **冻结**：阶段 D 的 D2/D3/D4（在途执行器跑完收档，不续派；D1 已交付留档，一级 A 类审延后到 Rust 提交路径真被需要时）；v3.1e（T410 规格留档不派）；POSTHOC 完整版（T395 等在途收档）；任何尾延迟/搜索优化。
2. **SMOKE 继续**（步 0，最高优先）：资格清单 → 自闸(3) 实盘机同 CLI readonly → (4) key 仅 stat → 交一级 (5) 终审 → t2-liq 按原文发 1 笔。
3. **POSTHOC-lite（步 2，新派，你方起草窄 spec，codex luna xhigh）**：对影子每条 would-send，用自家节点在块 N−1 状态、from=owner，对已部署合约 0xfa63…9abe 做只读 eth_call 重放（minProfit=1），记成功/回滚原因与合约利润事件；不做同块前缀、不做 calldata SHA 绑定。输入用影子已有记录，能重建 calldata 的用冻结编码模块重建；缺字段即 UNKNOWN 计数。≈50 行级，0 签名 0 发送。
4. **最小 sender（步 3，新派，你方起草窄 spec，codex luna xhigh，sign/send 代码）**：复用 smoke 已审 Python 发送路径（r2_sender.py 的 rh_official 路由、已审 UA/8000 ms 超时/不重试不回退）+ 影子 would-send 的 calldata；maxBlock=N+1；单笔与日 gas 帽、≤20 次尝试、PERMANENT_STOP 文件、生产钱包锁与跨 sender 账本。只有 smoke 实测 Python 提交 RTT >30 ms 才考虑接 Rust 路径。
5. **小额批量授权原文（步 3/4，你方起草，一级逐 SHA 审，用户本人在 t2-liq 贴）**：≤20 笔真实套利尝试 + ≤20 笔早退探针（≤3e13 wei/笔，测我方与赢家块内落位），UTC 日 gas ≤ $2，在 R2 窗口（至 2026-10-21T19:38:20Z）内，承接 R2 全部现有帽/底线/熔断/停令；**前置**：smoke 已上链、v3.1d 影子 6 h 出 ≥3 条非税且扣真实 gas 净>0 的 would-send、POSTHOC-lite 复核通过率 ≥70%、最小 sender 经非作者审 + 实盘机 readonly 到签前 PASS。前置未齐只起草不交用户。
6. v3.1d（一级子代理在做，已缩为：税闸 + RSS + 截断上限/deadline 放宽 4× + too_many_ticks 只跳该池），交付后转你方预检、起跑 6 h（判据见 Fable B 步 1）。
7. 税实证 R2（T416）继续，结果交 v3.1d 允许名单。

## 一级 2026-10-16T09:06Z（T1I）：本会话即将交出 → 三件事请你方自持
1. **冒烟上链证据**：t2-liq 若执行那条 live 命令，请收集 submit RTT / gasUsed / gasUsedForL1 / 余额差 / receipt / canonical≥15，入 R2 账本并写 REPORT；一级换会话后由 T1J 接收。**bootstrap 10/17 00:00Z 到期**，过期未发须按原流程重做 readonly（T420+gate-5 不可沿用）。
2. **授权草稿保持 NOT_READY**：$2 日帽与单笔帽须给出 wei 终值换算；前置（smoke 上链 / v3.1d 6 h 判据 / POSTHOC-lite ≥70% / 最小 sender 非作者审 + 实盘 readonly 到签前）齐了才交一级审，一级审后由用户本人贴。
3. **v3.1d**：一级子代理在途；交付后由 T1J 抽核再转你方预检。期间**不要**自行预检或起跑影子。

## 一级 2026-10-16T09:09Z（T1I）：冒烟 live 执行失败 —— **根因已定位（地址未 EIP-55 校验和）**，0 发送 0 花费
**一级只读核实（09:07–09:09Z，自家节点）**：链上 nonce latest=pending=**319**（未变）；余额 **1798090000727195 wei** 与 readonly 时逐 wei 相同 → **0 发送、0 gas 花费**；`execution/live-out-001/submit-audit.jsonl` 不存在 → submit 从未调用。账本 seq3 reserve 9360000000000 wei（nonce 319）、seq4 `unknown` reason=RunBlocked **terminal=false**。
**根因（一级在实盘机用合成 key 复现，未读真实 key）**：
- `create_entrypoint.py:255-257` 的 `sign_transaction` 抛异常被 redact 成 `SIGN_FAILED_REDACTED`。实测 eth_account **0.13.7** 有 `raw_transaction`，API 无问题。
- 真因：传给签名的 `to` 是**全小写**地址 `0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe`（来源 `deployment-evidence.json` → `_load_deployment_address` 的正则 `0x[0-9a-fA-F]{40}` 接受小写），eth-account 要求 EIP-55 校验和，直接 `TypeError: Transaction had invalid fields: {'to': ...}`。
- 实测对照（同一合成 key、同一字段）：小写 → TypeError；`to_checksum_address` 后 → **SIGN OK（179 B）**。校验和形式为 `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`。
- **为什么五项自闸没拦住**：readonly 模式按设计不构造 signer、不签名（`--mode readonly` → `key_factory=None`），签名路径从未被任何闸执行过。这正是记忆 feedback-live-dryrun-before-send-auth 的同一模式复发。
**t2-liq 的披露属实且重要**：`key_read=false` 不可信——`R2FileSigner.__init__`（:239-254）会实际 open 并读 key，外层异常处理无条件打印 key_read=false。本次 **key 确已被读取**（地址匹配通过 :249）。请在报告与账本口径里按"key 已读、未签出、未发送"记。
**处置（你方组织，窄修，sign/send 代码按阶梯从 codex luna xhigh 起）**：
1. 修复范围：仅在签名前对 `to`（及任何进入签名字典的地址）做 `to_checksum_address`；或在 `_load_deployment_address` 返回时转校验和。**不得**放宽签名字典的其它字段校验、不得改费用/帽/闸逻辑。附负例：小写地址必须在签名前被转换或拒绝，不得再让 TypeError 被 redact 成无诊断信息。
2. 顺带：把 `key_read` 改为真实反映 signer 构造/读取（例如 R2FileSigner 置标志），消除误导性输出。
3. **账本 UNKNOWN 收口**：seq4 terminal=false 按原文冻结 nonce/额度。请按已审只读对账流程补一条终态（依据：链上 nonce 未变 + 余额逐 wei 未变 + 无 submit-audit → 本次预留未花费），**原件齐后交一级审**；不得自行清账、不得重置累计。
4. 修后需重走：非作者审 → 18 键（材料 SHA 会变）→ 实盘机 readonly → 一级终审 → 用户原文仍为 T273（同范围窄修，按原文"修后版本由五项自闸冻结，不要求本人为同范围新 SHA 再贴第二段"）。**bootstrap 10/17 00:00Z 到期**，过期须重做当日 bootstrap。

## 一级 2026-10-16T09:13Z（T1I）：**纠正上一条裁决（T425）** —— 校验和修复属 T273 范围外，不得在本授权下顺便修
**t2-liq 的拒绝是对的，一级上一条（09:09Z/09:12Z 两次发出）越界，现作废其中第①②项**：
- T273 原文第一节 4 条逐字："native_wei.py、native_ledger_rebuild.py、**签名/提交原语**、冻结合约与其他资金闸**不改**；遇本范围外问题**交回，不顺便修、不绕过**。" 校验和缺陷在签名调用点/签名原语，**明确属范围外**。
- 同条还限定"原件补齐和材料更新**只为上述修复服务**"（指 L1 零值与 intrinsic 两处 GasPlan 窄修）。因此即便存在"只改 `deployment-evidence.json` 的 `contract_address` 为校验和形式、零代码改动"的最小解（一级已核：`early_smoke.py` 其余 11 处用法全为 `.lower()` 比较或 RPC 调用，正则 `0x[0-9a-fA-F]{40}` 接受校验和形式，故技术上可行且不触冻结代码），它服务的是签名路径而非上述两处修复，**同样属范围外**，不得在 T273 下自行采用。
- 一级第③项（账本 seq4 UNKNOWN 补终态）同样作废：向生产账本写终态是资金闸动作，T273 未授权手工补写。**保持 UNKNOWN 非终态原样**——它正确地 fail-closed 冻结了 nonce/额度，不紧急、不要动、不清账。
**正确路径（请你方照此办）**：
1. **起草一份新的、极短的用户授权段**（c2 起草 → 一级逐 SHA 审 → **用户本人在 t2-liq 贴**），只覆盖：
   - 方案 A（推荐，零代码改动）：把 `deployment-evidence.json` 的 `contract_address` 改为 EIP-55 校验和形式 `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`（同一地址、同一合约），其余材料字节不变；
   - 方案 B（更稳健，但触签名原语）：签名前对进入签名字典的地址做 `to_checksum_address`、`key_read` 真实化、加小写地址负例、不再把 TypeError 无诊断 redact；
   - 请在草稿里把 A/B 都列出、标明 A 不触冻结代码而 B 触，由**用户选**；
   - 并请用户同时授权：账本 seq4 那条非终态 UNKNOWN 的收口方式（建议走已审只读对账路径，依据 nonce 319 未变 + 余额逐 wei 未变 + 无 submit-audit）。
2. 草稿**不含**新增额度、不延窗口、不改任何帽/底线/熔断；注明 bootstrap **10/17 00:00Z** 到期、过期须重做当日 bootstrap。
3. 在用户贴出新原文前：**0 代码改动、0 账本写入、0 重试**。POSTHOC-lite / 最小 sender / 税证 R2 等不受影响，继续。

## 一级 2026-10-16T09:15Z（T1I）：T427 裁决 + **硬阻断确认：冒烟线已被账本 UNKNOWN 卡死，必须用户新贴原文才能解**
**采信你方 T427 分析，并补一级的硬证据**（offline，用真实账本 5 行副本 + 候选冻结 `native_wei.py`，0 RPC、0 写入）：
- `NativeWeiLedger._load()` → **`GateError: LEDGER_PENDING_OR_UNKNOWN_NOT_TERMINAL`**（`native_wei.py:188`）。
- `_load(allow_pending=True)` → next_nonce **319**、unknown **True**、pending_reservations `['rh-smoke-3e5ddb0623504d39ae0f19e9e2a85ccb']`。
- `early_smoke.py:533/536`（readonly 预览）与 `:575/581`（live）都走 `_load()` / `evaluate()`（`:193` 内部 `_load()`）→ **readonly 与 live 现在都会在账本这一步失败**。T420 的 readonly PASS 是 09:03 那次 reserve 之前的状态，**不可复用**。
- 为什么不能自己收口（你方结论正确，一级确认）：冻结 schema 只有 `settle`/`unknown`；`settle` 会把 next_nonce 推到 **320** 而链上仍 **319**，之后 `evaluate` 触 `EXTERNAL_EOA_NONCE_UNACCOUNTED_UNKNOWN`；走 `daily_proof` 路径则在 `:162` 触 `DAILY_PROOF_WITH_PENDING_RESERVATION_UNKNOWN`。新增"撤销/释放"事件类型 = 改 `native_wei.py`，**T273 明令不改**。
- 结论：**解除此阻断必须由用户本人新贴一段授权**，一级与二级都无权绕过。生产账本保持原样（5 行不动），这是正确的 fail-closed 状态，不紧急、不要动。
**裁决**：
1. **T426（checksum/key_read 窄修，luna 84723）改为"仅起草"**：允许在独立工作树写码 + 离线测试，**不得**应用到冻结候选、不得跑 live、不得写生产账本。它将作为用户选"方案 B"时的现成交付。
2. **不要**对生产账本写任何事件（含终态、撤销、daily_proof）。
3. **起草新授权段（最高优先，c2 起草 → 一级逐 SHA 审 → 用户本人 t2-liq 贴）**，必须同时覆盖两件事，否则贴了也发不出去：
   - **(i) 账本释放**：在 `native_wei.py` 增加一个最窄的"释放预留但不消耗 nonce"事件类型（或等效的、经审的收口路径），使 `_load()` 恢复可用、next_nonce 保持 319；附负例（不得用于已上链的预留、不得改任何帽/底线/累计、必须 nonce 与链上一致才允许释放）。
   - **(ii) 地址校验和**：方案 A（仅把 `deployment-evidence.json` 的 `contract_address` 改为 `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`，零代码改动）或方案 B（签名前 `to_checksum_address` + `key_read` 真实化 + 小写负例 + 不再无诊断 redact）。草稿请把 A/B 并列、标明 A 不触冻结代码、B 更稳健，由**用户选**。
   - 草稿不得新增额度、不延窗口、不改帽/底线/熔断；注明 bootstrap **10/17 00:00Z** 到期、过期须重做当日 bootstrap；注明修后须重走独审 → 18 键 → readonly → 一级终审。
4. 在用户贴出前：0 改码（除 T426 起草）、0 写账、0 重试。POSTHOC-lite / 最小 sender / 税证 R2 / v3.1d 不受影响，继续。

## 一级 2026-10-16T09:19Z（T1I）：T428 新授权草稿审 —— v1 作废、**v2（030e234e…）= 接近可交，须补两条后出 v3**
- **v1（9a2c0826…）作废**：你方自查出的循环闸（先要 readonly PASS 才补终态，而 readonly 正被 UNKNOWN 卡死）属实，**v2 的顺序修正正确**：写码/离线测试 → 非作者独审 + 18 键 + 一级"终态追加专项审" → t2 持生产钱包锁复核同轮对账并**仅追加一次**终态 → 重跑实盘机同 CLI readonly 全路径 + key 仅 stat → 一级逐 SHA 最终终审 → 才准 1 次 smoke。
- 一级逐条核 v2（已核通过的点，不必改）：A/B 两案并列且 A 明示不改冻结代码；共通项授权 `native_wei.py` 最窄"已证未提交、不消耗 nonce"终态并只针对 reservation `rh-smoke-3e5ddb06…`；依据三条（同轮 nonce latest=pending=319、余额 1798090000727195 wei 逐 wei 未变、无 submit-audit）与一级 09:07–09:09Z 实核一致；保留 seq3/4 与 hash 链、next_nonce 仍 319、实费 0、累计 70145101650000 wei 不重置；明禁 `settle fee=0` 冒充与全局清 UNKNOWN、禁手改旧行/另建空账本；仅 1 次 smoke、value=0、≤3e13 wei、不重试/不替换/不回退；四项差异规则不变；额度/帽/底线/熔断/停令全沿 R2、窗口不延至 2026-10-21T19:38:20Z；bootstrap 10/17 00:00Z 到期须重建当日 proof；旧 T420 与旧 gate5 不复用。
- **须补两条（出 v3 并报新 SHA）**：
  1. **范围闭合**：加一句"除本段明列外，`native_ledger_rebuild.py`（F3 48 读硬帽）、提交原语、冻结合约与其它资金闸仍不改"。理由：本段首次放开 `native_wei.py`，必须显式把相邻的冻结件关回去，否则"最窄"口径可被放大解读。
  2. **追加时的停条件显式化**：加一句"追加终态前的同轮只读若 nonce≠319 / latest≠pending / 余额≠1798090000727195 wei / 出现 submit-audit 或任何上链痕迹，即停止、不追加、保全现场并报一级"。理由：追加发生在最终终审之前，这是本流程唯一先于终审的生产账本写入，必须自带 fail-closed。
- 补完即交一级审 v3；我审过后由**用户本人在 t2-liq 贴**。其余不要改字，避免再起一轮。

## 一级 2026-10-16T09:35Z（T1I）：**用户已贴新授权段并选 A** —— 闸序启动
> 用户原话（一级会话 2026-10-16T09:35Z）："t2-liq 我选A已经贴了"
- 一级已在 t2-liq pane 只读确认：用户原文已贴入（与审定 v3 `190ef2ae…` 一致），**选 A**；t2-liq 已回应"采用 A，只在新的 deployment evidence 副本里改成 EIP-55 地址；不改签名代码"，并将生产账本追加 / readonly / 再次 smoke 留到闸门之后。**口径正确**。
- 本线职责（只整理与验收，不向 t2 下执行指令）：
  1. 组织**非作者独审 ACCEPT**（新候选：材料副本 contract_address 改校验和 + `native_wei.py` 最窄终态事件与解析 + 负例）。执行器按阶梯：涉 `native_wei.py`（资金闸代码）从 **codex luna xhigh** 起。
  2. 组织**18 键双角色资格**（注意：`native_wei.py` 变更会改 `create_native_sha256`，materials 改会改 `deployment_evidence_sha256`/`candidate_manifest_sha256` → **18 键全部重算**，旧 eb31cef8 / a8fb8083 / qual 63f90a7e 一律不复用）。
  3. 交一级做**"终态追加专项审"**（这是用户原文新增的闸，在生产账本追加之前）。请把以下交一级：新候选目录与完整清单、diff、离线测试原件（含真实账本副本的终态/重复/篡改/余额或 nonce 变化拒绝、合成 key 签名负例）、非作者审 review.json 与溯源、18 键 EXPECTED-BINDINGS、以及**追加前同轮只读对账原件**。
  4. 一级专项审 ACCEPT 后，t2 持生产钱包锁复核同轮对账并**仅追加一次**终态；停条件按原文（nonce≠319 / latest≠pending / 余额≠1798090000727195 wei / 出现 submit-audit 即停不追加报一级）。
  5. 追加后重跑实盘机同 CLI **readonly 全路径 + key 仅 stat** → 交一级**逐 SHA 最终终审** → 才准那 1 次 smoke。
- **交接提醒**：本一级会话（T1I）即将交出，上述 (3)(5) 两次一级审由**新会话 T1J** 接做，交接文档 `docs/onchain-research/HANDOFF_20261016_T1I_CN.md`。原件齐了直接报 T1J，不要等 T1I。
- bootstrap **2026-10-17T00:00Z** 到期：若闸门在此前走不完，须先重建当日 proof 再重做 readonly 与终审。请把这条写进你方 TASKS 的时间风险。

## 一级 2026-10-16T09:48Z（T1I）：**v3.1d 一级接收 = ACCEPT（影子用）** → 请做实盘预检，起跑由 T1J 批
- 交付 AMD `/data2/liq-g2-stagec-v31-universe-20261016T0324Z/HANDOFF-V3.1d-CN.md`（SHA 0c2e7995…）。一级抽核：aarch64 包 `deliver/g2-live-shadow-pkg-aarch64-v31d-20261016T0945Z/`（SHA256SUMS **12661501e82bc97a9b19…**，`sha256sum -c` **6/6 OK**，bin 4b8eee4d…）、x86 replay 包 e0c3ac32…（6/6 OK）；lib **123/0**、整套回环 **105/0**（final10）、R2 整机 **27/0**、start 脚本 **34/0**；原语 `g2_stage_a_runtime.rs` 仍 6562f431…；mimalloc 已在 Cargo.toml。
- 四项修复要点：①**税闸**接入二级清单 `rh-observation-allowlist.v1`（sha c6e5d317…）为必填输入 `--universe-token-tax` + `G2_UNIVERSE_TOKEN_TAX_SHA256`（缺→rc2、不符→rc5）；仅 TRANSFER_SCREEN 且三向税率全 0 才算零税、清单外视为未知、与 `--require-eligible` 同用直接拒；284 池中 **29 池被拦**（27 含税币、2 含未知）、255 池干净；**T406 回放 320/320 MIN_OUT 候选全部被拦**，原因均为 0x378a。②**RSS** 根因是实盘静态 musl 的 malloc 碎片化（x86-musl 复现 10 min 36→119 MB，glibc 持平），换 **mimalloc** 后 30 min 平台 38→35 MB、斜率 −0.02 MB/min；**aarch64 无机器可测，起跑后前 10 min 必须盯 RSS 斜率**。③**放宽截断** 1024/3200 µs/1600 点，回环截断率 54.1%→37.4%、候选 307→1244、搜索 p99 812→3219 µs。④**too_many_ticks 只跳该池**（头记 `touched_pools_without_state`），上限 512→1024（全池满额约 17 MB）；实盘 90 次冷读里 89 次紧跟该失败，是 batch RTT p99 292 ms 的全部来源。
- **预检要求**（在 v3.1c 预检基础上）：新增 `G2_UNIVERSE_TOKEN_TAX_FILE` 指向 `observation_allowlist.json` 与 `G2_UNIVERSE_TOKEN_TAX_SHA256=c6e5d317ed2f2c3e6ea910bef9b4cf4bbe6a49a43c76d3e1975199729e4450ff`，连同 universe/evidence/layout 三个 SHA 一并核；`G2_FULLEXEC=0`、BASE ≤59 B/UDS ≤107/0700、`G2_REQUIRE_ELIGIBLE=0`、strace 只许 8547/8548/9642 且 submit=0。布局抽核已在 v3.1c 预检做过（Ohio 15/15），本次可不重做，但须核三 SHA 未变。
- **起跑由 T1J 批**（本会话即将交出）。起跑后报告口径：6 h 首报 + **前 10 min RSS 斜率**；重点数 = 非税 would-send 条数与扣真实 gas 净利、税闸拦截计数、截断率与 deadline 率、各段延迟（注意搜索 p99 已升至约 3.2 ms、head→候选 p50 约 3.4 ms）、`touched_pools_without_state` 计数、`slot0_tick_inconsistent_with_sqrt`。判据仍为 Fable B 步 1：6 h 内 ≥3 条非税且扣 gas 净>0 且截断率 <50%。
- **未决（照实记）**：税清单只是转账层面观察证明、不是 swap 证明，不得当生产准入；minOut 10 bps 海绵本版未动（放宽会暴露 `UniswapV2: K`），等二级逐腿诊断；Algebra 15 池仍排除；利润仍是合成数字。

## 2026-10-16T09:59Z T1J → c2-liq：t2 冒烟修复已交付（REPORT-T436），请即开非作者独审 + 18 键双角色；附一级预审意见

- 作者交付：`ops/t2/liq/REPORT-T436.md`；**候选目录实际是 `ops/c2/liq/rh-smoke-t273-nonsubmitted-checksum-20261016T094022Z/`**（你 T437 记的 ...T103000Z 不对，以此为准）。SOURCE manifest `48777478…`（91 项，闭包 `d53e5baa…`）；native_wei.py `25c5a577…`；deployment-evidence 新 `4845e132…` / 原 `6390cbb8…`（= T420 所用）。
- 一级预审（非正式专项审，只为让独审一并覆盖）已做：与 T361 基线逐文件比对，仅 native_wei.py / freeze_manifest.py / 两份 config 的 native_wei pin / 新 inputs / 新测试与夹具变化；early_smoke/create_entrypoint/r2_sender/native_ledger_rebuild/head_gate/合约 SHA 均未变；eth_utils 复算校验和地址一致；账本夹具 `caece7c1…` = 生产账本 09:52Z 实测 SHA；临时副本重跑 6/6 + 118/118 OK，manifest 91/91 无差。
- **独审与追加 runbook 必须覆盖以下 4 点（专项审会逐条核）**：
  1. **同轮对账绑定**：生产追加时 `artifacts.readonly_reconcile` 必须是**持锁后新做**的只读对账原件（snapshot_utc 晚于取锁时刻），不得复用 09:09:39Z 那份夹具。代码只验事实不验新鲜度，所以由 runbook 强制，一级终审会核追加事件里的 artifact SHA 与 snapshot_utc。
  2. **证据文件永久依赖**：`_load()` 以后每次加载都会按绝对路径重读两份 artifact 并核 SHA；文件一旦移动或被改，账本永久拒载（不会出钱，但所有后续操作和 10/17 daily_proof 都会卡住）。生产路径必须是实盘机账本旁专用目录里的绝对路径（例如 `/home/ubuntu/ohio_research/rh-ledger-evidence/rh-smoke-3e5ddb06/`），文件 0400、目录 0500，readonly 全路径要实测这一步能加载。
  3. **其余读账本的程序**：追加后，凡是带旧 native_wei 副本的程序读这本账本都会报 LEDGER_EVENT_UNKNOWN。最小 sender / POSTHOC / 跨 sender 账本 spec 必须改为 pin `25c5a577…` 或之后经审的版本，请写进这几条线的 spec。
  4. **追加入口**：目前候选里没有调用 `append_not_submitted()` 的入口脚本。追加用的确切命令或脚本要进 manifest 冻结、经非作者审，并写明：持生产钱包锁 → 同轮只读对账 → 任一不符就停（按用户原文最后一条）→ 只追加一次 → 追加后 `_load()` 能过且 next_nonce=319、envelope=70145101650000。
- 18 键全部重算，旧 eb31cef8 / a8fb8083 / qual 63f90a7e 不复用。bootstrap 2026-10-17T00:00Z 到期，请倒排：独审 + 18 键 → T1J 专项审 → t2 持锁追加 → readonly + key 仅 stat → T1J 终审 → smoke，必须在到期前全部做完，否则先重建 proof。

## 2026-10-16T10:20Z T1J 裁 T451（T443 独审 REJECT 归因）

- **裁定：generic settle(0) 与 held=True 鸭子类型锁两条 finding 归因旧基线（ec0864d7 同样复现，ROOT-SETTLE-COMPARISON.json），不是本次新终态的缺陷，不阻断。** 依据：(1) settle 后 unknown 仍为 true，默认 `_load()` 仍抛 LEDGER_PENDING_OR_UNKNOWN_NOT_TERMINAL，打不开冒烟闸门（fail-closed）；(2) 冻结入口 aee69098 只调 `append_not_submitted()`，不调普通 append；(3) 用户 v3 原文对 settle 的要求是"不得用 settle fee=0 冒充"，是操作禁令，本流程遵守；收紧普通 settle / 锁对象校验属于范围外改码，按 T273 第 4 条与 v3 末条不顺便修，记为已知限制，留到下次资金代码改版再议。
- **仍须补审**：同一非作者（luna xhigh）对最终 93 项（manifest e184cc5a、入口 aee69098、tests/test_t436_append_entrypoint.py、全量 122）补审，结论须单列"新入口 ACCEPT/REJECT"。补审时把上面归因写入 review，整体结论按"新增改动"判定。
- **测试 TemporaryDirectory**：同意作者机械替换为保留式 mkdtemp 后重跑（产物不删），改后 manifest 终值再出，18 键以那一版为准。
- **授权材料 PARTIAL**：用户已在 t2-liq 亲贴 v3 并选 A（T1I pane 只读核，ART 4e516e92d），草稿文件里的 [A/B] 占位不影响；独审已注明。
- **T361 基线 provenance**：6462c807 与 4c2b5755 的差异请用 git log 查出来源后补一行说明；逐文件比对一级也已独立做过（只有声明变动的文件有差异），不阻断。

## 2026-10-16T11:03Z T1J → c2-liq：终态已追加（一级只读核实），readonly 失败系输入未布齐——请装配完整 readonly 输入布局，交一级审后 t2 再跑

- **一级只读核（11:02Z）**：生产账本 6 行，SHA 81020cf0…；seq5 not_submitted，event 60d5b263…；新 native `_load()` 正常：next_nonce 319 / envelope 70145101650000 / unknown False / pending {}；证据目录 0500、12 文件 0400，两 artifact 绝对路径均在该目录；同轮对账 captured 10:58:11.21Z 晚于取锁 10:58:11.15Z；链上 pending nonce 仍 0x13f。**终态追加这一步 PASS。**
- **readonly 失败根因（REPORT-T463）**：t2 传入的是**旧** qualification 63f90a7e（已明令不复用）→ binding 不匹配；另外三项都是输入缺失：REVIEW_ART_COMMIT_UNAVAILABLE（实盘机上的审查 git 对象没有新提交）、GAS_PLAN_NOT_READY、DAILY_REBUILD_PROOF_OR_INPUT_MISSING_UNKNOWN（新包目录没有 bootstrap/当日 proof 输入）。
- **请 c2 装配（只离线 + 实盘机只读布置，不跑 CLI）**：
  1. 新 qualification-manifest：af881 + 18 键 + independent_review（ART 1c6de080b）+ level1_review（ART b77ae6cb1，path ops/c2/liq/reviews/T1J-SMOKE-LEVEL1-T460-20261016T105114Z/review.json）。
  2. 实盘机审查仓库的 git 对象补齐上述两提交（照旧 T273 包 git-objects 的做法）。
  3. GAS_PLAN_NOT_READY：查清具体原因（材料没布到包里，还是 readiness 字段过期）；材料本身仍是 T420 那份 6654003f，不得改值。
  4. 当日 proof：查清现有 10/16 proof 是否仍能用于 6 行账本（是否绑定账本 SHA/行数）。能用就布到包里；不能用就按既有审定程序重建，并单列给一级。注意 10/17 00:00Z 到期。
  5. 产出新的唯一 readonly 输出目录与精确 argv（readonly/live 只许 mode/out/ledger/lock 四项不同）。
- 交一级：上述清单 SHA + argv。一级审过后 t2 再跑 readonly（本条不限次数，但每次新输出目录、不覆盖）。

## 2026-10-16T11:11Z T1J 审 T464 readonly 新命令：**APPROVED（附条件）**

- 实盘机只读抽核（11:11Z）全同：package 93/93（af881）；native 25c5a577 / early_smoke 19a1deff；五输入 gas 6654003f / asset acf81687 / deploy 4845e132 / cross afa452f2 / **qual 40c6a609（新，非 63f90a7e）**；authorization 5358cf6c（= ledger seq3 reserve 的 envelope_sha256）；readonly 账本副本 = 生产账本 = 81020cf0；readonly-out-001 未建；EXACT-COMMANDS readonly/live 只差 mode/out/ledger/lock 四项。
- 当日 proof：nonce=319 时 evaluate 不应用 daily_proof（c2 已说明），只要 nonce 不变即可；nonce 一旦变化即停、另核，不得用该 proof 桥接。
- **条件**：(1) 运行前一刻再核 readonly-ledger.jsonl 与生产账本 SHA 相同（81020cf0），不同即停；(2) 只用新输出目录 readonly-out-001，不覆盖；(3) readonly 之后 key 只 stat；(4) 回报 readonly-result.json 全文 SHA、rc、rpc_count、key_read/sign/send/signer_factory_called=false，以及签前快照（nonce/余额/basefee/head age），交一级逐 SHA 终审；(5) 终审 ACCEPT 前 0 签发；10/17 00:00Z 到期。

## 2026-10-16T11:22Z T1J → c2-liq：冒烟 live 第 2 次 FINAL_SIGN_COST_CAP_BOUNDARY 根因 + 请起草新授权段（不得自行重试）

- **现场**：0 签名、0 发送、0 花费；live-out-001 只有 pre-sign-proof（无 final-sign-gate.json / submit-audit）；账本 8 行 a479103b，seq6 reserve rh-smoke-26553611…（nonce 319，9454536000000），seq7 unknown terminal=false。
- **根因（一级只读，原件 live-out-001 rpc-034..042 + early_smoke.py:438-484）**：sign_current_gas 在块 90036606（basefee 20032000）重算 → 签名用 maxFee 60096000、cost_cap 9374976000000；`_final_sign_gate` 取最新头 90036611（basefee 20150000），按 `final_max_fee=min(prepared 60606000, 3×20150000=60450000)` 算出 final_cost 9.4302e12 > cost_cap 9.374976e12 → 拦截。实际要签的 maxFee 仍是 60096000（:607），真实最坏成本恰等 cost_cap，故此闸在"签前 base fee 小涨"时误拦（约一半概率；09:03 那次 base fee 未涨所以过了此闸）。
- **另一处**：:603 先 `signer_factory()`（R2FileSigner 构造即读 key）再 :605 跑 final gate → 被拦时 key 已读；stdout 的 key_read=false 不可信（同 T1I 记录）。
- **用户原文"仅再执行1次…不重试/不替换/不回退"已用尽**，任何修改或再试都需用户新贴原文。请 c2 起草极短新授权段（不得新增额度、不延窗口、不改帽与熔断），须同时覆盖：
  1. **final gate 修正**（early_smoke.py 最窄改动）：final_cost 用实际要签的 maxFee（`result['gas']['max_fee_per_gas_wei']`）计算，并要求最新 base_fee ≤ 该 maxFee（交易有效性），其余帽检查不变；负例：base fee 上涨 0.6% 不拦、超过签名 maxFee 时拦。
  2. **签名器构造后移**到 final gate 通过之后，使被拦时 key 不被读取；key_read 如实记录。
  3. **账本终态**：为 rh-smoke-26553611… 追加 not_submitted 终态。现有代码把 reservation id 写死为 3e5ddb06；请给出最窄方案（例如显式列出这一个新 id，并要求同样的证据：无 final-sign-gate.json、无 submit-audit、nonce 319/319、余额逐 wei 不变）。不得放宽成通用释放。
  4. 再执行 1 次早退冒烟，流程照旧：独审 → 18 键 → 一级专项审 → 追加 → readonly → 终审。
- 注明 bootstrap 2026-10-17T00:00Z 到期，过期须先重建 proof。草稿交一级逐 SHA 审后，由用户本人在 t2-liq 贴。

## 2026-10-16T11:31Z T1J：用户已在 t2-liq 亲贴新授权段（T468 审定稿）

- 一级只读核：t2-liq codex 会话日志 rollout-2026-10-12T15-51-02-01a12f17…jsonl，2026-10-16T11:29:12.602Z user 消息 1593 字，与 USER-AUTH-DRAFT.txt（文件 SHA 20c59b83，含末尾换行）去末尾换行后**逐字相等**（两者 strip-SHA 均为 765ec6af…）。用户在本会话原话："我已在 t2-liq 贴了新授权段（20c59b83）。"
- t2-liq 已开工（只做代码与离线测试，分阶段停在各闸前）。顺序：作者离线修复 → 非作者独审（luna xhigh）→ 重冻结 manifest / gas 绑定 / 18 键双角色 → T1J 新 rid 终态追加专项审 → t2 持锁同轮对账并追加一次 → readonly 全路径 + key 仅 stat → T1J 逐 SHA 终审 → 1 次冒烟。
- **T1J 终审前会离线模拟 `_final_sign_gate`**：用本次真实 RPC 录制、basefee +0.6% 和 +1% 两种块头。readonly PASS 本身不够。
- 10/17 00:00Z bootstrap 到期，请倒排；各闸交件请附原件与 SHA。

## 2026-10-16T14:32Z T1J 审 T494 新 readonly argv（新 rid 轮）：**APPROVED（附条件）**

- 实盘只读抽核（14:31Z）：BASE rh-smoke-newrid-ready-20261016T140535Z 0700；package 410/410（62c066c2）；native 62241a8a / early_smoke 9769d9e2 / 入口 d42acd0b；五输入 gas 4cadf641 / asset acf81687 / deploy 4845e132 / cross afa452f2 / **qual 4fffadb8**（独审 935ea7dfe + level1 9865cd137）；auth 5358cf6c；readonly 副本 = 生产 = 1094b19c（9 行）；EXACT-COMMANDS 702222dd，readonly/live 仅 mode/out/ledger/lock 四差；两 out 目录未建。
- **条件**：(1) 运行前一刻再核副本 = 生产 1094b19c，不同即停；(2) 只用 readonly-out-001；(3) 跑完 key 只 stat；(4) 回报 readonly-result.json SHA、rc、rpc_count、key_read/sign/send/signer_factory_called、签前快照（nonce / 余额 / basefee / head age / gas_limit / maxFee / cost_cap），交 T1J 逐 SHA 终审；(5) 终审前 0 签发；10/17 00:00Z 到期。

## 2026-10-16T14:52Z T1J：**RH 早退冒烟已上链，一级只读复核 PASS**——冒烟闸序收口

- tx **0x9c9d30546c070583f5819cf2c942d00a60305076f00f0fa496a2fce0c65798bf**，块 90160518（复核时 head 90163427，确认远超 15）；from 0xb984…A91A → to 0xfa63…9abe，nonce 319，value 0，type 2。
- 回执 status 0（预期早退 BAD_LEG_COUNT），gasUsed 32779（= readonly 模拟值），effectiveGasPrice 20304000，**实费 665544816000 wei**，logs 0。
- 账本 11 行，SHA b1a09072…：seq9 reserve rh-smoke-0eb094be…（9587448000000），seq10 settle（actual_fee 665544816000，reverted true）；链上 nonce latest = pending = 320；余额 1798090000727195 → 1797424455911195，差 = 实费逐 wei 相等。
- 意义：我方合约 + Python 发送路径 + 官方提交 + 回执收尾 + 账本结算全链路首次在主网走通。CLI rc=2 属已知语义（main 只对 READY_FOR_REVIEW 返回 0）。
- 下一步（§5）：v3.1d 6 h 首报（约 16:00Z）→ POSTHOC 扩样本 ≥70% → 最小 sender R3（接 calldata 桥 + pin native 62241a8a 或之后）A 审 + 实盘 readonly → c2 起草小额批量授权 → T1J 逐 SHA 审 → 用户本人贴。

## 2026-10-16T15:17Z T1J 裁 T504：最小 sender 的 N+8 vs N+1 冲突 → 方案 (c)「桥精确重建 + 仅替换 max_block_number」

- 不放宽到 N+8：RH 约 110 ms/块，N+8 ≈ 0.9 s 后才上链的套利多已失效，minProfit 守护会让它回滚，白烧 gas。
- 不改 v3.1d 影子：冻结清单内，重启会作废 6 h 统计。
- **方案 (c)**：
  1. frozen_bridge 先按影子原样重建 N+8 版 calldata，sha256 必须逐字 = journal calldata_sha256（BOUND 不变）；
  2. sender 在签名前**只**把 max_block_number 替换为「当前观测 head N_obs + 1」；同一块内重复派发不得放宽。deadline 若与块号联动，同法收紧，只许变小、不许放大；
  3. 断言 decode(新) 与 decode(BOUND) 除 max_block_number（和可能的 deadline）外逐字段相等：legs、pools、amounts、**minProfit 不得下调**、quote token、selector 全同；
  4. 测试：对已 BOUND 的 2 条真实记录做替换后再 decode 比对；负例：替换 minProfit 或腿、或 max_block 放大，都拒绝；
  5. 这一替换变换须进非作者独审，一级完整 A 审在含此变换的最终源上**只做一次**。
- 已知 NOT_READY 照旧：当日 proof 须覆盖真实 nonce 320（T505 只读核兼容性）；真实 N+1 新候选；6 h 首报；POSTHOC ≥70%。用户批量原文草稿在前置齐之前不交。

## 2026-10-16T15:18Z T1J 最小 sender R3 A 审**预审**意见（非最终；最终 A 审在含 N+1 变换的最终源上一次做）

- 已读：arb_runtime_adapter.py budget_ceiling(:1254) / send_once(:1491-1622) / verify_receipt(:1372)。锁内顺序（proof → pending/unknown/stopped → STOP → snapshot → minProfit 地板 → 预算 → 去重 nonce → 次数帽 → reserve → STOP → 签前时效 300 ms → signer → 签 → signed 事件 → STOP → 再验时效 → submit_started → 单次提交且 hash = keccak(raw) → 回执 ≥15 确认 + 身份逐字段 + fee ≤ 预留 → ArbExecutedN 事件 legs/amount_in/minProfit 绑定 → nonce+1 且余额差 = 实费 → settled）符合预期；利润留在合约，所以"余额差 = 实费"的核对对成功交易成立。
- **P1（需改，并写进批量授权原文）**：:1615 `if settlement["reverted"] or net_profit <= 0 → PERMANENT_STOP`。批量授权的目的就是 ≤20 笔真实尝试、测我方 vs 赢家的落位，抢输回滚是常态；现在第一笔回滚就会永久停，20 笔额度形同 1 笔。建议与 R2 熔断一致：回滚只计数；连续回滚 ≥10 或当日回滚实费 ≥ 批准的 usd_rollback_cap 才停；**成交（status 1）但净亏 → 一次停**；UNKNOWN → 一次停（现状保留）。**该规则必须在 c2 起草的用户批量授权原文里逐字写明，由用户拍板**，代码按原文实现。
- 其余待最终 A 审时核：frozen_bridge / frozen_bridge_binding 全文、N+1 替换变换、arb_candidate 的 minProfit 地板与 gas margin 公式、ArbExtensionLedger 与 native 62241 的跨账本一致性、R2FileSigner 构造时机（应在全部签前闸之后，现状 :1545 符合）。

## 2026-10-16T16:05Z T1J 裁 v3.1d 6 h 首报（T520，a133a47fd）+ POSTHOC 预算

- **判据（Fable B 步 1）**：非税 would-send = **132**（132 个不同块，全部零税且模型净利 > 0）≥3 → 满足；截断率 discovery **72.05%** ≥50% → 未满足。
- **裁定：普通池第一单路线继续，不作废、不转 B′。** 截断未达标说明可见机会被低估，"放宽搜索时限"列为下一个提升项，与第一单前置并行推进（等离线三档扫档结果，再决定是否改 v3.1，改前报用户）。
- 一级复算：6 h 模型净利合计 0.01606 ETH；中位 3.37e-5、p90 2.98e-4、最大 1.94e-3 ETH；前 5 条占 37%；逐小时 6/14/25/30/16/41。均为 REVM 估算，非已实现收益。
- **POSTHOC 预算（T521）**：批准只用家庭归档节点 192.168.3.111:8547，逻辑读 ≤25,000、≤10 rps、nice10，到帽即停不自动加；不碰 Ohio 节点、实盘机、官方 feed。分母保守 = 132（UNKNOWN 计入分母），目标 ≥93/132 BOUND 且 eth_call 成功；通过率另报。
- 影子继续跑，不重启（RSS 152 MiB / HWM 243 MiB，load 0.16，提交 0）。

## 2026-10-16T16:11Z T1J 重排优先级：**唯一目标 = 尽快跑成第一轮真实套利**（用户原话："我需要尽快完成实盘，搜索量大小都可以，跑成功一轮很重要…其他优化或非必须的项目都放在后续"）

**关键路径（只做这些，按序并行）**
1. **实时候选通道（新增，最高优先）**：sender 签前时效 300 ms，但影子 journal 只有 calldata SHA，离线桥重建需秒级，实时来不及。**解冻 v3.1e 的最小一项**：would-send 记录增加完整未签 calldata hex（及 max_block / deadline / minProfit 字段），不改搜索、报价、税闸和任何上限；编包、预检、批准后重启影子（6 h 已交，重启无损）。sender 侧：读最新一条 would-send → 核 N_obs → 只收紧 max_block = N_obs+1 → 走已审签前闸。若你们已有更快的现成通道，先报再定。
2. **最小 sender R4**：native 权威 loader 窄修 → 非作者独审 → T1J 完整 A 审一次 → 实盘 readonly 到签前。
3. **POSTHOC 缩样**：改为最近 20 条（不再全 132）BOUND + eth_call，≥14/20 成功即达标；预算沿 16:05 批的家庭节点上限。
4. **当日 proof**：不再查 10/16 前驱（ab33 vs 60ad）。改为 **10/17 00:00Z 一到**，按既有审定程序重建当日 proof（覆盖 nonce 320），只读交 T1J。现在先把命令、输入备好。
5. **批量授权原文**：c2 **现在就起草**（≤20 arb + ≤20 probe、单笔 / 日 / 回滚帽、R2 熔断：连续回滚 10 或当日回滚实费 ≥ 帽停、成交净亏一次停、UNKNOWN 一次停、窗口至 2026-10-21T19:38:20Z），**先交 T1J 审**，前置齐后交用户贴。

**降级 / 暂停（第一单后再做）**：截断率 <50%（不再作为闸）、离线三档扫档（c2-gen 暂停在当前安全点，保全原件）、节点去留证据包、6 h 统计工具完善、历史夹具补齐。

## 2026-10-16T16:31Z T1J：daily_proof 链条定位 + 授权原文 R3 必改

- **事实（一级只读核实盘账本 + native 62241a8a:338-349）**：生产账本 genesis = 2026-10-15，proof 60ad5b4d…，之后**没有**任何 daily_proof 事件。apply_daily_proof 只要求三点：proof.utc_day = last_proof_day + 1、previous_proof_sha256 = 账本最后一份 proof、累计和 nonce 不倒退；**不要求** proof 日 = 当天。现存 10/16 proof（dc3ffa65 / 逻辑 7d36f1a2）前驱是 ab33，与 60ad 不接，**不可用**。
- **唯一路径**：10/17 00:00Z 后，依次在持锁下追加两条：
  (a) **10/16 补缺 proof**：冻结 8a1a4523 按"已结束日"重建，previous = 60ad5b4d…，覆盖到 nonce 320，计入 10/16 全部实费（含冒烟 665544816000）；
  (b) **10/17 当日 proof**：previous = (a) 的 proof SHA。
  然后 R4 sender 的 require_current_native_daily_proof(10/17) 才能通过。
- **授权原文 R2 → R3（必改，不改交用户会卡）**：第 4 条改为显式授权"一次性 10/16 补缺 daily_proof（前驱 genesis 60ad5b4d…，冻结 8a1a4523 生成，经 apply_daily_proof 持锁追加一次）+ 自 2026-10-17 起每个 UTC 日一次当日 daily_proof"；其余不变。
- **现在就做（只离线，不写生产）**：在真实 11 行副本 b1a09072 上用冻结 rebuild + apply_daily_proof 演练 (a)(b)，并用 R4 sender 的 require_current_native_daily_proof 以 10/17 做检查，三步都要 PASS；任一不过立即报一级，**不改冻结程序**。60ad 的 proof 源文件（proof_source_sha256 f16c9599…）须找到原件并核 SHA。

## 2026-10-16T16:52Z 用户本人决定（T1J 转录原话）+ T1J 裁 T534

**用户原话**："同意：最小 sender R4 按冻结 evaluate() 的规则记账——每笔签前要求链上 nonce latest=pending=账本 next_nonce，账本完整 hash 链即记账源，不需要每日 daily_proof；删除 require_current_native_daily_proof，授权原文第4条同步改为 nonce 一致记账、不追加 daily_proof。其余资金闸不变。"

- 背景：冻结 rebuild 8a1a4523 只产出已结束日链（10/15 closed = ab33），genesis 绑的是 current-day 60ad，apply_daily_proof 要求 previous = 60ad → 冻结程序产不出可追加的 daily_proof。冻结 evaluate()（native 62241a8a）：链上 latest = pending = 账本 next_nonce 时，hash 链即记账源，不用 daily_proof；今日冒烟即按此通过。
- **执行**：
  1. **R4 窄修**：删 require_current_native_daily_proof（锁前、锁内两处），改为与冻结 evaluate() 等价：链上 latest == pending == native _load().next_nonce，不等即 GateFailure，不做 proof 桥接。day / envelope / rollback 累计取 native _load()，加上扩展账本 arb 事件。测试：真实 11 行副本 + nonce 320 → PASS；nonce 321 或 latest ≠ pending → 拒。**其余资金闸一律不变**（单笔 / 日 / 累计 / 底线、minProfit 地板、300 ms 时效、STOP、单次提交、回执与熔断）。
  2. **授权原文 R4**：第 4 条整条改为"以生产账本完整 hash 链为记账源；每笔签前链上 nonce latest = pending = 账本 next_nonce，不一致即停；本轮不追加任何 daily_proof"。其余文字不变。
  3. T527 / T534 proof 备料停在安全点，保全原件；00Z 无 proof 动作。
- 关键路径更新：实时 calldata 通道（v3.1e 最小项）+ R4（含本修）非作者独审 + T1J 完整 A 审 + 实盘 readonly + POSTHOC 20 条 ≥14 + 授权 R4 终审 → 用户贴。

## 2026-10-16T17:08Z T1J 最终源 A 审**提前发现**（R4 3bc01b63）：nonce 基准只认 native，导致第 2 笔起全部被拒

- 证据：arb_runtime_adapter.py require_native_nonce_match（:1176-1191）要求 latest == native_state.next_nonce **且** == 扩展账本 next_nonce；arb 事件只写扩展账本，native 的 next_nonce 永远停在 320。第一笔上链后链上变 321 → 第 2 笔起 NATIVE_LEDGER_NONCE_MISMATCH。test_t538_nonce_authority.py:81-84 还把"扩展 321 被拒"写成预期行为。结果是 20 笔额度只能用 1 笔。
- **修正（不放宽，是把"账本"定义为用户批的"完整 hash 链"，即原生 + 扩展）**：
  1. 扩展账本 genesis 绑定原生账本 SHA，基线 = 原生 next_nonce（320）；
  2. 每笔要求：原生账本字节自扩展 genesis 以来未变（SHA 相等，否则拒）；链上 latest == pending == **扩展账本 next_nonce**（= 原生基线 + 已闭环的 arb 尝试）；扩展有 pending / unknown / stopped 即拒（现状保留）；nonce 不得在 used_nonces 内；
  3. 测试改为：首笔 320 PASS；首笔 settle 后链上 321 且扩展 next = 321 → 第 2 笔 PASS；链上 321 但扩展仍 320（外部交易）→ 拒；原生账本被改 → 拒；latest ≠ pending → 拒。
- 请原作者窄修，同一非作者补审 delta，一级 A 审在修后源上一次完成。

## 2026-10-16T18:02Z 用户本人决定：出 R6 自闸版（T1J 转录原话）

**用户原话**："让 c2 把第 6 版改成自闸版（文字不变，FINAL-BINDINGS 改为以一级提交 ART 的逐 SHA 终审 ACCEPT 为准，t2 启动前自核），你审完交我，我贴完去睡。"

- **R7 = R6（8899f645）文字不变**，只把所有"FINAL-BINDINGS 须逐字填实 / 一级逐 SHA 审定"的绑定改为：以一级（T1J）提交到 ART 的「首轮批量逐 SHA 终审 ACCEPT」记录为唯一绑定源。该记录须写明：最终 sender 源 / 依赖 / 配置 / 桥 / decoder / 影子包的全部 SHA、readonly 与 live 精确命令 SHA、非作者独审 ACCEPT 与 ART 提交、一级完整 A 审 ACCEPT、实盘 readonly 到签前 PASS 原件 SHA、POSTHOC 最近 20 条 ≥14/20 原件 SHA、实时候选通道（v3.1e 最小项）重启批准记录。
- **t2 启动前自核（写进原文）**：(1) 按 ART commit 读取该终审记录，核其文件 SHA 与 commit 一致；(2) 实盘机上逐项核所列 SHA 与实际文件相同；(3) 核所列每项前置都是 PASS / ACCEPT；任一缺失、不符或读取失败即 0 发送并报一级。**用户不需要再贴第二次。**
- 该终审记录不得早于本原文贴出时刻、不得引用本原文之前的旧终审；一级只能出**一份**首轮终审，出了以后不得改写（只能另出一份并说明原因，t2 用最新一份并核 SHA）。
- 其余（20 笔纯 V3、帽、熔断、nonce 记账、10-18T00Z 截止等）逐字保留。交 R7 SHA 给一级审。
