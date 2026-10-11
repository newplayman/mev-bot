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
