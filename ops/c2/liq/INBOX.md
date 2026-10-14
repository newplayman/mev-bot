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
