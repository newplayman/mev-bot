# 0 级顾问往来记录

## #2（2026-10-11 ~20:50Z 一级汇报 → 顾问回复）
- 汇报要点：Base Morpho C107r2/C111（用户裁决推进 → C112）；R-046 工作日 C002 + C007 父块重放（30/40 机会先存）；C110 严格净 $245/h；新机 / 闸门 / 1010 / C006。
- **(a) R-046 终判判据**：不再看 k=0 份额，改看"机会松弛度" slack = N − c（c = 父块状态逐块回溯首次可盈利的块，往前一块必须不盈利；抽 20 笔核单调性）。可达份额（$）= Σ[slack≥2 净利] + Σ[slack=1 净利 × 探针逐对胜率]。按金额分层，并看长 slack 是否集中在某类池或触发；排除依赖块 N 预言机更新的情形。**过线 = 可达日净（扣 gas 与 revert）≥ $50/天，且 slack≥2 部分单独 ≥ $25/天**；只靠 slack=1 抽签过线不算。
- **(b) C112-A 必测四个数**：①逐事件 k（预言机更新块 → 清算块，分安静日 / 崩盘日，按 $ 加权）；②抵押品退出净额（滑点 + 闪电贷费 + gas，代替 LIF）；③失败成本（同块及后两块的 revert 清算尝试数）；④我方反应块数（WS newHeads → 发送 → 上链，含 Flashblocks）。**立项式：60 天回测中 Σ(k_event ≥ 我方反应块数 的事件净额) ≥ $1,500/月 才立项 C112-B**，否则只做崩盘日待命。
- **(c) 新机 feed 首连**：R-046 终判不需要 feed（trace 重放 + RPC 探针即可）；触发源可先用第三方 WS newHeads。顺序：①R-046 终判为正；②闸门先对本地 mock server 跑过（断线、101 后重置、429；重连 ≤1 次/5 min、每小时硬上限、kill switch）；③UA 用正常客户端标识；④只读单连接、10 min、人在场、**用户当轮授权**。任一不满足就不连。
- 一级采纳：全部采纳。(b)④ 在 Base 上发零值探针需要 Base EOA 与 gas，不在现有探针授权内 → 先只测被动部分（newHeads 到达延迟 + 发送链路模拟），真实探针等用户授权。

## #3（2026-10-12 ~05:50Z 一级汇报 C112-P R=0 / B2 fork → 顾问回复）
- 核心：R=0 只证明"同块可达"，不证明"同块能赢"；$63k/月和 11% 均分都不得进提案，份额必须由影子发送实测。资源向 C112 的证伪和影子倾斜，R-046 只收尾、不加码。
- **(a) 证伪四项**：①flashblock 内排序规则（OP Stack / rollup-boost 默认按优先费降序？若是，k=0 份额取决于愿付的费）；②gas 体量依赖（清算 600k–1M gas，sub-block 快满时会被推后）→ 用约 700k gas 的探针重测 R；③崩盘日可迁移性（10/8 预言机 transmit 落在块内第几个 sub-block、填充率；若常在最后 1–2 个，k=0 物理上不存在）；④现任 k=0 赢家是谁、RTT 与出价。判定：①按费排序，且②③表明清算体量在崩盘日仍能落在 transmit 同块，k=0 才算可达；否则回到 k≥1 的原账。
- **(b) 上线路径**：S0 影子发送（7 天或 ≥30 事件、含 ≥1 个波动日，签名不广播，逐对比较）——提案收益数只能来自这里。S1 受限实盘（用户当轮授权）：独立热钱包 ETH ≤$50、白名单市场、单笔 repay ≤$500、链上 minProfit ≥3× 预期 gas 且 ≥$5、日 gas ≤$2、日尝试 ≤20、主机级发送预算 + kill-switch、每日余额对账；通过线：≥10 次尝试、revert ≤50%、累计净 ≥0、无卡单。S2 分档放量，崩盘日高 gas 档需再授权。合约由第二模型独立审（回调重入、滑点、fee-on-transfer、approval 范围）；发送端走 codex，Claude 只审。
- **(c) 资源**：C112 新增算力 70% 投 (a) 与 S0，30% 写闸门提案；(a)①–③出结果前不扩执行栈功能；Base 影子走免费 flashblocks WS 与公共 RPC，不碰 key2（已 679k/800k）。
- 一级采纳：全部采纳。补充：(a)② 用零值自转账、gasLimit 设约 700k 实现（仍在用户"零值自转账"授权内，不部署合约）；(a)① 先做被动分析（历史 flashblock 内 tx 是否按优先费排序），主动双笔对照需要第二个 EOA，等用户另行授权。

## #5（2026-10-12 ~10:50Z 新一级接手汇报，用户要求听取顾问意见 → 顾问 ~10:55Z 回复，见本节末尾）
- **现状**：①新机 feed 24 h 长录制 10:13Z 起连续（runtime 619499，闸门正常、未封禁）；C006 守候在跑。②接手时三个 c2 被 "Teach auto mode" 弹窗卡 70 min（09:20–10:35Z），已解；LC-B 轮询（09:03Z 死）、c112-sync（09:05Z 不写盘）已由用户本人重启恢复。③**C112 S1**：一级亲审合约通过，发送端 F1（minProfit 单位按借款币各自精度/价格）、F2（status=0 且 gas<100k 判早退）必修、F3（链上 ETH 价偏离 >5% 停机）应修；修复令接手时才补发给 c2-gen → t2-c112（此前漏发，t2-c112 空等 1.5 h）。之后：G2 注册表一级人审 → S0 "本可发送"引用 → 交用户注资 → 上线前检查 → 部署。④**R-046 / C020 批 1（欧盘 09:36–10:06Z）0/20**：c2-liq 归因并经一级亲核为**确定性代码缺陷**——controller 只认 `calldata`，真实 sidecar 事件只有 `raw_tx` 且被 runtime pop 掉；E2E 假事件自带 calldata，所以测试通过、实盘永不触发（窗口内路由+选择器命中 11,367 笔）。已令 codex 修（只改 C020 包、录制不变、真实结构回归 + 批 1 录制离线回放），修复版需用户当轮再授权后再在美股窗（≤20:00Z）开批。⑤R-046 终判仍定 10/13 02Z。
- **请顾问裁决的三个问题**：
  - **Q1 R-046 终判口径**：探针批次至今 0 有效数据，slack=1 部分没有逐对胜率。选项 (a) 02Z 照常终判，slack=1 × 胜率按 0 计（保守），只看 slack≥2 能否单独过线；(b) 推迟到修复版批次出数后。一级倾向 (a)，若修复版今晚出数则并入。
  - **Q2 S1 上线前 S0 门槛**：#3 写 "S0 7 天或 ≥30 事件"，PROPOSAL §4.2 / §7 写"至少一次完整'本可发送'记录 + S1 每笔配 S0 对照"（用户选了 S0/S1 并行的方案 B）。一级理解按后者执行；F1/F2/F3 之外是否还有必须先核的项？
  - **Q3 流程教训**：测试用的假事件结构与真实 feed 不一致，导致一个批次窗口白跑。是否应立规"所有实盘路径的测试必须用真实录制的事件作 golden fixture"，并立即对 S1 发送端的信号输入（observer → 机会生成器 → sender）和 C006 做同类结构核对？
- **顾问回复**：
  - Q1 选 (a)：02Z 照常终判，slack=1 × 胜率按 0 计，只看 slack≥2 能否单独过 \$25/天；写成"条件结论"，slack=1 部分标 UNKNOWN 待补测。修复版批次今晚若有 ≥20 笔有效数据，并入后同口径重算一次，不另开终判。理由：探针缺陷不改变 slack≥2 的可达性判断。
  - Q2 按方案 B，但第一笔真钱前必须满足：①至少 1 个**波动时段**的 S0"本可发送"记录；②F1 修复后，对 ≥3 个不同借款币市场的 minProfit 换算做人工复核；③用真实录制回放发送端的信号输入，端到端产出"本可发送"，只过单元测试不算。其余按 PROPOSAL §4.2 / §7 与 #4 执行。
  - Q3 立规：凡是触发真实发送的路径，测试输入只能用真实录制的事件（golden fixture），E2E 假事件只能作反例；立即对 S1 与 C006 做字段 / 结构核对；observer 入口加字段存在性断言，缺字段就报警停机，不能静默。
- **一级采纳**：全部采纳。Q2② 一级已用假地址核过四种借款币的换算（`ops/c2/gen/REVIEW-T1-F123_CN.md`），上线前检查再用真实地址核一次；Q1 写入 c2-liq INBOX；Q2 ①③ 和 Q3 写入 c2-gen / c2-liq INBOX（S1 → codex 加断言、agy 做真实回放；C006 → agy 做核对）。

## #6（2026-10-12 ~12:25Z 一级快问：Q2① 的替代方案 → 顾问回复）
- 问：(a) 10/08 崩盘日真实数据经 G3 → 生成器 → sender 影子回放；(b) 实时 S0 至少 1 条本可发送记录（任意时段）；(c) fork 彩排跑通部署 → 发送 → 对账——三项合起来能否替代 Q2①（必须等一次实时波动时段）。
- 顾问：**三项齐全可以替代**，附两个条件。①(a) 必须按原始时间戳的节奏定时喂事件（不能批量灌入），让生成器和 sender 在突发密度下真实排队；产出要逐对比较每条"本可发送"的 flashblock 落位与对手的实际落位。(c) 的 fork 彩排要让 LIVE_STOP 文件、累计净亏 \$10 止损、余额 <\$40 停机三条各实际触发一次。②拿到真实波动时段的 S0 记录之前，S1 只能在**非崩盘状态**下运行（例如 Base 上 1 分钟内 Morpho 清算事件 ≤3 笔），崩盘日的高 gas 档保持关闭；第一次出现真实波动时段时，先停 S1、看 S0 记录，再由用户决定是否开档。
- 一级采纳：全部采纳。P3 / P4 的验收条件写入 c2-gen INBOX；崩盘状态闸门属于 sender 代码，一级派单时被分类器拦下（判为 Real-World Transactions），已转请用户决定由谁下发。（后续：用户选 A 亲派，P7 / P7c 已完成。）

## #7（2026-10-12 ~14:52Z 一级求助：C020 激活接连撞环境问题 → 顾问回复）
- 背景：用户要求今晚必须跑通 RH 探针，供明早判断是否自建节点；激活连续 5 次在发送前失败，支出 \$0。
- **环境缺陷清单**（顾问要求每次失败都要登记）：①没有 C020 专用资金配置生成器（已补 C028）；②stage-budget 调用方式不对（cwd / PYTHONPATH）；③sidecar 路径指向不存在的 trigger-pack（已改为 recorder-pack 下同 SHA 的二进制）；④启动环境缺 RUST_FEED_URL / PYTHONDONTWRITEBYTECODE；⑤r046_refresh_preflight 报 approved_canonical_endpoint_or_auth_invalid（14:42Z PASS → 14:4x FAIL；续7确认是把 C020 key3 bearer 配置传给要求 auth=none 的 helper，HTTP 前校验拒绝，不是 401/403）；另：t2-liq 的角色卡残留旧机 IP，codex 连了已删除的旧机（续3）。
- 顾问：①14:42Z 通过、几分钟后失败，最像 key2 额度闸门（679k/800k，≥760k 硬停），不像认证坏了——先看 CU 台账再动代码。②回执和状态的只读查询可以走家庭节点或 RH 官方公共 RPC，但 **nonce 必须从实际发送端点（rh_official）读取**：家庭节点落后 5–8 块，用它取 nonce 会撞 nonce 或发出陈旧交易。③先对本地 mock feed 跑一遍完整激活彩排，最便宜地一次暴露剩余问题，而且不占每小时 6 次的 feed 连接额度；通过后再连真 feed。④更快的长期路径：sidecar 不再另开连接，直接从在跑的 24 h 长录制进程分流事件流（本机 socket 或文件尾随），互斥和连接额度问题一起消失。⑤同意"诊断—修复—重试"，加一条护栏：每次失败都登记进本清单，**同一类失败连续 3 次即停手上报**，不许无限重试。
- 一级采纳：①②③⑤ 今晚执行（转给用户贴进 t2-liq）；④作为 C029 设计任务（要改代码，走 codex 写 + c2 / 一级审）。
- 续7核查：可见 key2/L-B 共享 CU 台账累计 43,790（截至 2026-10-12 01:59Z，非账户全局账单）；顾问较新全局参考 679k/800k，未达 760k 停线阈值。一次只读 `rh_official` pending nonce 调用 HTTP 200、nonce 256。代码核对发现 C020 controller 原先从 canonical 而非 `rh_official` 取 nonce；本地最小修复和 mock 回归测试待一级快审，未部署。
- 续7续跑（15:20Z）：全量本地 ProductionBackend mock E2E 第 2 轮 9/9 PASS（611.40s）；一级批准 controller SHA `200e74e89c85a07259e10ed73c2139fcd5e4c073a5ff508b6c4b079552ecc4cf`。新增两项已纠正的调用缺陷：①guard status 首次从错误 cwd 调模块，`ModuleNotFoundError: scripts`，未联网；以 recorder-pack 根目录及原 venv/PYTHONPATH 重跑成功。②首次 verify-only 误把 fund 子配置当 controller 配置，schema 拒绝，未联网；改用 accepted controller config 后 PASS。stage-budget fresh PASS：今日 `$0`、累计 `$0.0627742242384663010`、coverage complete。key2 最新可见全局记录为 2026-10-12 13:21Z、低于 760k；L-B 专线账本 43,790 截至 01:59Z，不作为全局账单。新机 C006 watcher pending/plans/attempts 均空，c109 预测文件仍 0 B；PROBE_STOP/FEED_FROZEN 均 absent。真实批次尚未启动。
- 续7失败记录（15:38Z）：C020 activation 的 pre-feed runner import 报 `ModuleNotFoundError: No module named 'scripts'`；环境漏了 accepted runner `src` 根的 `PYTHONPATH`。guard 没有新 feed attempt、无 live lease；没有 signer load、签名或广播。离线复现 `PYTHONPATH=candidate` 失败，使用 immutable runner 根 `/home/ubuntu/ohio_research/probe-timed-06151d32-20261011T1900Z/src` 后 runner 与 `r028_funds_path` / `r011_send_prepare` 导入均 PASS；拟仅改启动 PYTHONPATH 后重试。
- 续7失败记录（15:41Z）：修正 PYTHONPATH 后 accepted runner 导入通过，但 sidecar 在建立 Unix socket 前退出，错误 `path must be shorter than SUN_LEN`。guard hourly attempts 1→2、无活动 lease，sidecar 未能握手 feed；无 signer load/签名/广播。根因是 C020 新 `record_root` 导致 socket path 过长；只缩短 `record_root` 后再试，资金/节奏/停止参数不变。
- 续7离线诊断追加：PYTHONPATH 在 Python 启动后通过 `os.environ` 修改未更新 `sys.path`，导致 runner 依赖导入失败；另一次只读检查把 runner 路径写成包根下 `scripts/...`，漏掉 immutable `src/`。两者均为诊断调用路径错误，不是 feed/认证失败；未请求 feed、无签名/广播。改用启动前 `PYTHONPATH=<immutable src>` 且正确文件路径后 runner / funds_path / send_prepare 导入通过。
- C027 16:12Z 新鲜 stage-budget 首次 BLOCKED：helper 报 `independent empty run journal required for runner budget validation`，原因是新预飞目录尚无 0-byte `validation-journal.jsonl`；调用未联网、未触发 feed、无 key/sign/broadcast。将按 helper 契约在隔离预飞目录创建空校验日志后重跑一次。
- C027 16:17Z 实际 batch1 首笔发送后 UNKNOWN：nonce 256 记录 `SIGNED` / `SEND_START` / `UNKNOWN(route_send)`，runner receipt recovery 30s 后 `UNKNOWN(receipt_timeout)`；send result tx hash `0x228af42b84d88839b88bc955b4958c0988c0650976a0e7554d341c0309faf194`。`rh_official` 与 canonical 的 tx/receipt 查询均 NOT_FOUND，send endpoint pending/latest 256/256，canonical balance 与批前相同。nonce 保留、无重试/无 batch2；controller 已退出。短连接后 feedguard 2 consecutive failures、需退避约600s，禁止提前尝试恢复录制。

## #8（2026-10-12 ~16:22Z 一级：C020 batch1 实跑约 40 s，57 STALE + 1 UNKNOWN → 顾问回复）
- 事实：16:16Z 用户本人授权后实跑；58 个触发中 57 个 TRIGGER_STALE，1 个 TRIGGER→SIGNED→SEND_START→UNKNOWN（回执超时）；tx 0x228af42b… 在 rh_official 与 canonical 上都 NOT_FOUND，pending/latest nonce 仍为 256，余额不变 → 实际未上链，支出 \$0。feed 会话不足 300 s，feedguard 进入退避。
- 顾问：①**释放 nonce 256 须同时满足**：距发送 ≥120 s；eth_getTransactionByHash 在 rh_official 与 ≥1 个独立端点上都 NOT_FOUND（家庭节点须已追平）；两端 pending 与 latest 都等于 256；长录制该时间窗的 feed 流中查不到这个 hash。任一不满足就继续保留 UNKNOWN；之后若复用 256，第一笔要用同 nonce 的零值替换交易，不直接发真单。②57/58 个 STALE 出现在连接后 40 s 内，几乎肯定是连接时的历史积压，或者陈旧判定用的是 wall clock。改法：陈旧判定改用 feed 序号 / 块号相对 head 的差，而不是时间戳；"激活后丢弃前 N 秒事件再开窗"只是补丁，根治是从长录制分流（C030）。③rh_official 不收单的核查顺序：(1) route_send 的实际 HTTP 响应（返回 hash、错误体，还是 POST 本身超时——超时 ≠ 已受理）；(2) 是否被 Cloudflare 按 UA / 速率拦截（1010 / 429）；(3) 交易本身：chainId、maxFeePerGas 是否低于当前 base fee、gas limit、签名 v——用 eth_estimateGas / eth_call 跑同一笔原始交易看拒绝原因；(4) nonce 来源是否为落后节点；(5) 若曾被受理，在录制的 feed 流里找这个 hash，区分"sequencer 丢弃"和"从未受理"。先做 (1)(2)，10 分钟内可定位。
- 一级采纳：①③(1)(3)(4)(5) 转 c2-liq 做只读核查；③(2) 中"用 curl 重发一笔零值交易"属于真实发送，不在只读范围，需另行请用户授权；②与 C030 合并推进。

## #9（2026-10-12 ~17:30Z 一级：S1 去向 / P7 崩盘锁是否放宽 → 顾问回复）
- 事实：`ops/c2/gen/REPORT-C112-G3B-P4.md` 末节——k≥1 检验证伪"信号在 fb0"；平静日 EV <\$5/月；10/08 最密 10 分钟乐观上界可赢 258/462、毛利 69.5%；收益几乎全在崩盘日，而 P7（1 分钟 >3 笔 Morpho 清算即暂停）恰在崩盘时锁停 S1。S0 自 13:22Z 起 0 条本可发送；S1 合约已上主网、LIVE=false。
- 顾问：①**暂不开 LIVE，阻塞项是 S0 为 0 条而不是 P7**。平静日约 1.7 个可争事件/天，S0 至今 0 条，说明影子链路本身可能没在工作（与 C020 同类的静默失败），此时开 LIVE 验证的是运气不是管线。开 LIVE 前置：S0 在平静日产出 ≥3 条本可发送，且每条能与实际清算事件逐对对上（落位、对手优先费）；满足后按原合同开 LIVE，平静日 EV≈0 无妨，目的是跑通发送、revert、对账。
- ②**P7 从"暂停"改为"崩盘限额档"**（崩盘态 = 1 分钟 >3 笔 Morpho 清算）：不暂停，切到崩盘档——单笔 repay 上限 \$200；minProfit = max(5×gas, \$10)；发送时退出报价深度 ≥3×repay；优先费上限仍 min(10%, \$1.50)。预算独立：崩盘档日 gas ≤\$6（平静档 \$4 不变）、每 10 分钟 ≤10 次尝试；累计净亏 \$10 止损与余额 <\$40 停机不变（最终护栏）。熔断：连续 2 次 revert 或 1 次已实现净亏 → 崩盘档停 30 分钟；崩盘档每次自动退出后写一条对账。分级放行：**第一个真实崩盘窗口只允许在用户当轮授权且人在场时参与**，之后才允许自动参与。10/08 回放的 258/462 是乐观上界（未计对手反应与退出滑点），只作参与理由，不作放行依据。
- 一级采纳：①派 c2-gen 做 S0 召回核查（13:22Z 起 Base Morpho 实际清算逐笔对 S0 / observer，找出 0 条的原因并修）；②崩盘档属于合同参数变更（PROPOSAL §7–§10），先由 c2-gen 出规格与改动清单，**须用户本人同意后**才派 t2-c112 实现；首个崩盘窗口须用户当轮授权、人在场。

## #10（2026-10-15 ~07:58Z 一级：ASSESSMENT_20261015 复核 → 顾问回复，原文要点）
- ①概率与工期偏乐观：历史工期滑 2–3×，"首笔尝试"≠"首笔成交"。顾问数：RH 两周内 ≥1 笔净正 15–25%；Base 10/28 前 25–35%（崩盘日 60%+）；两线合计 35–45%。一个月内稳定 $10–100/天 ≤10%，月净 ≥$300 的爆发型 15–20%。工期按现行 ×1.5：RH 7–12 天、Base 4–7 天；减负后 RH 4–6、Base 3–5。§0 改为三个概率分报：首笔成交 / 可达净额 ≥ 基础设施成本 / 稳定收入。
- ②爆炸半径分级：采纳，与 §A.2 不冲突（B 类=②信封内改码）。加：A 类补"密钥加载/日志路径、任何能在原子交易之外持有或移动代币的代码（sweep/approve/owner 函数）"；B 类前提是该合约不变量复核（回调鉴权、spender、利润校验位置、不得用合约余额补贴）已作为 A 类做过一次；C 类凡喂闸门的数字（G1、普查阈值、S0 候选数）须一次非作者对原始数据抽核 ≥3 条。流程帽：B/C 复核最多 2 轮，第 3 轮由一级裁"带已知问题接受"或"重写"，禁止因措辞/计数口径/路径写死退回。
- ③节点 G1：12Z 判**有条件通过**。条件：10/16 12Z 前 n≥20 且含 ≥5 个盘中重块（swap 数 ≥ 普查 p75），p50 ≤5 ms 且重块 p95 ≤10 ms；任一不满足改判 FAIL、弃 A 线、提议关节点。G1 只测离线，G2 实时 feed→上线链路才是 <9 ms 真检验，需用户当轮授权；引擎迁节点 = 换签名钱包，须用户确认。
- ④普查阈值：先 C 类抽核（≥5 事件对链上回执），再按"我方可达"分桶：路线类型（2 腿/3 腿/股票代币/hook）× slack（0/1/≥2）× 我方合约可执行；每桶给 净≥$0.20 事件数/天、剔前 1% 后 $/天、top1 占比。判定：slack≥2 可执行桶 ≥10 事件/天且 ≥$25/天 → B 线继续（股票代币盘中占 ≥70% 则"只做股票代币盘中"即正确范围）；slack≤1 可覆盖桶剔尾 ≥$150/天（折 10–20% 份额 $15–30/天）且 G1 过 → A 线继续，否则 A 停、节点无保留理由；两桶都不达 → 仅保留股票代币盘中（≥$15/天）否则整线待命。节点去留总判据：A 桶×可赢份额 + B 可达 ≥ 1.5×$16.8/天。
- 给用户：两条线都还在"工程资格"而非"市场"阶段，距第一笔真实尝试约一周，"能覆盖基础设施成本"尚无可信数字；最大杠杆是分级验收让真实尝试流动起来，其次今天做出普查终表与 S0 候选数。
- 一级采纳：全部采纳；概率/工期以顾问数为准写回 ASSESSMENT；普查分桶口径下发 c2-liq；分级验收待用户同意后写入流程；G1 按"有条件通过"于 12:07Z 检查点报用户。
- 用户 2026-10-15T08:01Z 原话：“同意按顾问修订版分级验收：A 类（动本金/密钥/原子外移币代码）保留全套；B 类最坏只损 gas 的发送代码在合约不变量复核做过一次的前提下，一次非作者 high 复核 + 一次真实只读预飞即进信封运行；C 类喂闸门的数字须非作者抽核 ≥3 条；B/C 复核最多 2 轮。” 已转 c2-liq / c2-gen 执行。t2 真钱窗口仍按其已贴信封；信封内版本规则如要按此简化，须用户本人在 t2 窗口说明。
