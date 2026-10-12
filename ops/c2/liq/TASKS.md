# c2-liq TASKS

| UTC | 任务 | 执行器 / 档位 / 理由 | 工作树 / PID / 截止 | 状态 | 证据 |
|---|---|---|---|---|---|
| 15:15Z | C001-R044G collector 运行 + 交集 + 最终报告 | agy flash-medium / 首派 / 现成工具只需跑+分析 | wt-c2liq-r044g / PID23189 guard23194 / 18:15Z | 接受并合入：E 16,362 次失败 100% 含 Algebra 池（二级独立复算），修复=Algebra 改用 globalState；RH 执行层转待命 | specs/C001-R044G.md |
| 15:15Z | C001-LBLOOK L-B 回看 ~14 周末（Swap 事件价 × HL 1h K 线） | agy flash-medium / 首派 | wt-c2liq-lb-lookback / 已合入 | 数据接受/结论驳回（异步口径→实为永续1h反转；同步01:00Z 47.2%/−2.6bps）| specs/C001-LB-LOOKBACK.md |
| 15:15Z | C001-LCA2 LC-A 重做：按代币 topic 过滤找池 + 链上自洽绑定（绕开 registry 闸门） | agy flash-medium / 旧 luna 修两轮未过，换方法 | wt-c2liq-lca2 / PID23340 退出 c3688202 | 接受并合入 e4c1b9f1：独立复核 193/194 窗口前已 mint（BND 从未 mint），新币 0 成立 | specs/C001-LCA.md |
| 15:15Z | C001-R046AN 可赢性分析脚本（对手侧真数 + FAKE 探针调通） | agy flash-medium / 首派 | wt-c2liq-r046-analysis / PID23362 退出 | 首验不合（只用35笔样本/k跨182块/5测试）→R2 | specs/C001-R046-ANALYSIS.md |
| 15:15Z | L-H1 luna high（codex 派）验收 | c2 验收 | PID486 退出0 15:17Z | 部分接受：28/28 状态采集+54 测试合入 8a87afc9；模拟全 UNKNOWN（V4 主池未绑定）| codex-t2/remote-liq/LH1-T002-followup |
| 15:15Z | L-B 今晚夜控监控 | c2 | PID51833 guard18458；23:20Z 提醒18460 | 等窗口 | codex-t2/lb/LB-night-home20-20261011-093135Z |
| 15:15Z | LC-B 轮询 | 照常 | PID29815/guard29816 至 10/25 | 运行中 | codex-t2/lc-b-20261011 |
| 15:30Z | C001-LH1BIND trace 解 PoolKey(keccak=poolId 已证) 补绑定 + 离线重算 28 笔 | agy flash-medium / 二级提供新证据，非重复返修 | wt-c2liq-lh1-bind / PID28849 guard28854 / 18:30Z | 绑定接受(3/3 keccak)；卖腿判定错（BalanceDelta 符号读反+二级规格写窄为wsNET）→R2 | specs/C001-LH1-BIND.md；codex-t2/c2liq/lh1/key_from_trace.out.json |
| 15:32Z | C001-R046AN-R2 对手侧全量（11,017 候选）+ V4 绑定改用 trace PoolKey keccak（codex adapter 绑定仅 56.9%） | agy flash-high / 第二轮升档 | wt-c2liq-r046-analysis / PID29344 guard29349 / 19:30Z | 部分接受：绑定98.77%(trace PoolKey)有效；套利分类缺"其他资产≤dust"→聚合器卖单被计为套利($163k/天不可信)；二级小修 f86e3fc5+回归测试9过，重跑完成：941笔/trimmed $35.7/天/k0 $46.4% → 快线不满足判据；已合入 | specs/C001-R046-ANALYSIS-R2.md |
| 16:23Z | C001-LH1BIND-R2 卖腿=NET/wsNET→USDG（主池 USDG/NET V4 0x0d662a）+ BalanceDelta 调用方视角，重算 28 笔 | agy flash-medium / 二级规格更正，不计执行器失败 | wt-c2liq-lh1-bind / PID45265 guard45270 / 19:00Z | 接受并合入：27/28 有 NET→USDG 卖腿（V4 60%/V2 40%）；USDG 侧 13 笔 eligible，日均净额 <$1 → 预置式在该市场经济上可忽略；12 笔<80M 块 UNKNOWN | specs/C001-LH1-BIND-R2.md |
| 16:27Z | C002-R046WD 工作日盘中对手样本 W1 10/8 + W2 10/9（13:30–20:00Z）+ W0 周末同流水线扩展指标；通用窗口采集器 | agy flash-high / 关键路径（终判 10/13 02Z） | wt-c2liq-r046-analysis / PID46447 guard46452 / 20:30Z | 部分接受(248ae1a5)：W0 扩展指标与通用采集器接受；W1/W2 全量 raw 预估 36/29GB 触发熔断（正确）→ 二级改 4×20min 分段抽样，本地 PID59940 顺序跑 | specs/C002-R046-WEEKDAY.md |
| 16:28Z | C002 10/12 盘中窗口补跑 | c2 用 C002 命令 | 提醒 10/12 20:15Z | 等窗口 | — |
| 16:28Z | C002 #4 与 c2-gen G-H 对账 | c2 | 等 G-H（c2-gen C104 第二轮）交付 | 等依赖 | — |
| 16:28Z | R-044G engine 修复（Algebra 用 globalState） | 一级挂起 | 视 R-046 终判与 wsNET 定时清算结果再派 | 挂起 | REPORT-R044G-FINAL.md |
| 17:55Z | C002 工作日切片重试 | c2 | PID82568 已停（采集器内存累积，20min 开盘段 4GB 卡死） | 改 5min 子段 | codex-t2/c2liq/r046/weekday/ |
| 18:12Z | C002 开盘 3 段改 5min×4 子段（10/8 13:30、15:30；10/9 13:30） | c2 | 本地 PID1056 | 进行中 | codex-t2/c2liq/r046/weekday/run_sub5.out |
| 18:12Z | C003 feed 闸门新机部署（不连 feed） | c2 亲做 | — | DONE，已 ESCALATE（rh_official 403/1010） | REPORT-C003-FEEDGUARD-DEPLOY.md |
| 18:20Z | C004 定时 runner 部署+离线空跑+predwatch | c2 亲做 | predwatch PID4496 | DONE / 预飞阻塞已 ESCALATE | REPORT-C004-TIMED-DEPLOY.md |
| 18:25Z | route_identity 补 1 次核验（UA rh-probe/1.0；新机 route_identity_ua.py） | c2 | 等一级 transport UA 新 SHA 验收 | 等依赖 | — |
| 19:36Z | C007 k=0 机制复核（H1 同 tx/H2 同实体/H3 连发/H4 CEX；feed 录制离线，seq=块号已证） | agy flash-high / 终判依赖 | wt-c2liq-k0 / PID46765 guard46770 / 22:30Z | 进行中 | specs/C007-K0-MECHANISM.md |
| 19:40Z | C006 验收（codex t2-liq 实现，用户 19:37Z 亲自下达） | c2 验收 | 已交付 f8e7f943/d83e0301 | 部分接受：23 passed+被动部署；PROBE_STOP(10-05)+时刻表源阻断真实空跑→ESCALATE | specs/C006-TIMED-AUTOFIRE.md |
| 20:55Z | C008 slack 终判新判据（逐块回溯、单调性核、可达 $ 与过线） | agy flash-high / 终判关键 | wt-c2liq-k0 / 见 dispatch / 23:30Z | 进行中 | specs/C008-SLACK.md |
| 21:58Z | C009 覆盖率审计（slack'≥2 $ 落在 engine watchlist / 池类型；Algebra 单列） | agy flash-medium | wt-c2liq-coverage / PID2695 guard2700 / 00:30Z | 接受（V4 口径二级重算）：FULL 5–25% | specs/C009-COVERAGE.md |
| 21:58Z | C010 R-044G Algebra 修复实施（globalState，cargo 离线测试，不部署） | agy flash-high | wt-c2liq-algebra / PID2715 guard2720 / 01:00Z | 进行中 | specs/C010-ALGEBRA-FIX.md |
| 21:58Z | C011 feed 闸门 mock 沙盒（断线/101 重置/429/403/挑战页/kill switch；Rust 握手补 UA） | agy flash-high | wt-c2liq-fgmock / PID2737 guard2742 / 01:00Z | 接受 defd746c：17+58 passed；默认退避仍 30 s 待一级定 | specs/C011-FEEDGUARD-MOCK.md |
| 22:20Z | C012（一级 C010）覆盖工程账：累计覆盖曲线、前 N 池类型与需补项人日、三档方案 | agy flash-high / 终判定性依据 | wt-c2liq-coverage / 见 dispatch / 01:30Z | 接受 38c19919：中档 1.5–3 人日 $50.09 | specs/C012-COVERAGE-PLAN.md |
| 22:20Z | C010-ALG Algebra 修复 | 降为最低优先级：做完就收，不追加 | d2d6343d | 接受（仅状态初始化，28/28），收尾 | — |
| 22:55Z | 闸门定稿：默认退避 300 s + 测试（c2 小修 9bc5566b，pytest 88 / cargo 17 过）；UA rh-feed/1.0 | c2 | — | DONE | 分支 c2liq/feedguard-mock |
| 22:55Z | C013 交叉编译带 UA 的 aarch64 静态 sidecar（之后 c2 重建新机部署包，不连 feed） | agy flash-medium | 4e935986 | DONE：部署包 v2 就位 | specs/C013-SIDECAR-BUILD.md |
| 22:45Z | C014 中档实现：V2 getReserves 启动读取 + 无 hook V4 联调 + 名单补齐 + 回放验收（实测覆盖率） | agy flash-high / 一级 22:39Z 开工 | wt-c2liq-midtier / 见 dispatch | 首轮部分接受：V2 bootstrap+测试+名单接受；回放用 Python 近似且回退用执行后价格→驳回，R2 | specs/C014-MIDTIER.md |
| 2026-10-11T23:24Z | C014-R2 中档回放改用 Rust engine 报价、禁执行后价回退、两口径×含/不含股票 | agy flash-high / 第二轮 | wt-c2liq-midtier | 进行中 | specs/C014-MIDTIER-R2.md |
| 23:44Z | C014-R2 重派（首次 agy 传输错误 Remote end closed，0 产出，不计轮次） | agy flash-high | PID61558 | 进行中 | specs/C014-MIDTIER-R2.md |
| 00:2xZ | C014-R2 改派 Haiku xhigh（agy 连续两次传输错误；接续未提交半成品 replay_engine.rs） | Haiku 子代理 | — | 接受 05790c34/384f9e13 | specs/C014-MIDTIER-R2.md |
| 00:55Z | C015 状态漂移逐笔归因（c 态 traceCall 真值 vs engine；DRIFT/MATH/PATH/HOOK_TAX；修复后严格可达） | Haiku xhigh / 最高优先 | wt-c2liq-midtier | 接受 e2cf46e9/b436318d | specs/C015-DRIFT.md |
| 00:55Z | C016 hook 缺口做账（权限位、字节码聚类、人日、累计覆盖） | agy flash-medium | wt-c2liq-coverage / 见 dispatch | 接受 69a56a04 | specs/C016-HOOK-GAP.md |
| 01:35Z | C015 PATH 13 笔可修性（原因分类、可捕获子集 $、人日） | Haiku high | 2649622 | 接受：可修仅 $1.59/窗口，建议不修 | — |
| 01:35Z | C017 10/12 盘中窗口全管线重跑（采集→slack→覆盖→C014 engine 回放→C015 漂移；三档×两股票×两覆盖；大单尾部单列） | 待 10/12 20:15Z 提醒后派 agy flash-medium（失败→high→Haiku） | — | 待窗口 | specs/C017-1012-RERUN.md |
| 02:05Z | C018 两个动态费率 hook（离线支持 + 严格回放） | Haiku xhigh | 2f5a07c8/5e19a7b9 | 接受 | specs/C018-DYNFEE-HOOKS.md |
| 02:20Z | L-B 低成本待命（触发：池价或重开后 RH 报价偏离 >40 bps 持续 ≥5/10 min；监控：60 s 轮询池价 + HL mid，周日 23:30–01:00Z；月预算 $0 / key2 ≤20k CU；到期 2026-10-26） | c2 | 10/18 23:00Z 提醒已挂 | 待命 | LB-STANDBY_CN.md |
| 04:58Z | 用户答复：股票代币池可计入 → R-046 终判口径定为 宽·含股票（稳健 $66.1）；C017 照旧 20:15Z 检验 | 一级/用户 | — | 已记录 | INBOX 04:55Z |
| 04:58Z | C006 验收（codex t2-liq 修接线：SSH -i、预建目录冲突、预飞入口参数）：验空跑证据 + 首个 PID/锁文件 → [DONE] 报一级 | c2 验收 | Ohio 轮询守护 PID 86155（120 s，至 23:59Z） | 等 codex 交付 | REPORT-C006-TIMED-AUTOFIRE.md |
| 05:17Z | C019 断档：spec 第 3 条笔误含 LIVE_STOP → codex 05:13Z 停 PID 91666（attempts=0、未发交易）；改为只看 PROBE_STOP 须用户决定 → ESCALATE | c2 | 守候停止中 | 等用户 | specs/C019-C006-PERSIST.md |
| 05:36Z | C019 ACCEPT：完整版 2b4c095b 上线，Ohio 116901→watcher 116902→117304、Mac mirror/bridge 均实测续期；仅 PROBE_STOP；33 passed | c2 | — | 完成 | REPORT-C019-ACCEPT-C2.md |
| 05:40Z | 资源调整（一级/顾问 #3）：R-046 只收尾——C017（20:15Z）+ 10/13 02Z 终判照做，不开新工程项；C006 照常值守 | 一级 | — | 已记录 | INBOX |
| 06:40Z | C020 新机长录制 + R-046 触发式零值探针（单连接 trigger-pack；批1 20×官方0ms，批2 0/8ms×官方/BlockRazor ≥40；与 C006 共锁共预算） | codex（用户 06:39Z 亲派） | c2 守护：feed 单连接/FEED_FROZEN 60 s（c020feedwatch）+ nonce 监视（256→+20） | 执行中 | specs/C020-FEED-RECORD-PROBE.md |
| 06:50Z | 新机 unattended-upgrades 06:44Z 起自动升级，06:46–47Z 重启 ssh/networkd → Mac C006 监督器 06:47:15Z 远程 STOP 检查 UNKNOWN 停机（镜像器/桥停，Ohio 守候盲跑）；C020 尚未连 feed | c2 | aptdonewatch PID 49813；已 ESCALATE（复位 Mac 监督器 / 是否关自动升级 由用户/一级定） | 等裁决 | — |
| 07:35Z | C021 ACCEPT：Mac 监督器恢复（67099；mirror/bridge 实测续期），b757502a 残留标记修复，35 passed | c2 | — | 完成 | REPORT-C019-ACCEPT-C2.md |
| 08:34Z | C020 原生 50 笔：步骤① recorder 已起（runtime 460898 / sidecar 460900），c2 实查 ss ESTAB :443 = 1（172.66.147.70），无 FEED_FROZEN；C006 08:3xZ 仍续期（469115）——步骤② 控制器开发前须已暂停 | c2 验收 | nonce 守护 256→306（PID 2591） | 进行中 | INBOX 08:23Z |
| 09:03Z | C020 改走 R4 控制器（8f67c603，batch1 20 笔官方 0 ms，用户 09:01Z 亲派），native 弃用。c2 实查：native 08:47Z 计划内重启（flush recv 时间戳），08:51:30Z 闸门以 300 s 退避拒连 1 次（feed_guard_refused，非 4xx），现 recorder 507769/518322 ESTAB=1；nonce 仍 256；nonce 守护改回 →276（PID 50920，撤 2591） | c2 验收 | — | 进行中 | INBOX |
| 09:10Z | 执行器纪律（用户 09:02Z）：非交易三级活一律先 agy flash-medium→high→Haiku；codex 仅签名/发送/部署/主网；[DONE] 注明执行器。c2-liq 待派：C017（20:15Z）、C020 批 1 排位分析（批 1 后）、L-B 周一开盘补记（14:05Z）→ 均 agy | c2 | — | 已记录 | INBOX 09:02Z |
| 09:20Z | C022 R4 批次排位分析器 ACCEPT（执行器：Haiku，agy 因 git EPERM 不可用）：codex-t2/c2liq/c022/c022_rank.py，c2 复跑 14 passed；fixture 20 行全进表，j=-1 是假节点块号所致（trigger 1002 > own 1001），工具正确；Wilson 区间核过 | c2 | — | 完成，待批 1 实数据 | codex-t2/c2liq/c022/SPEC.md |
| 09:20Z | tmux 重启接续核对：git 正常；codex t2-liq 09:18Z 恢复在核批1（R4 8f67c603）；nonce 守护 50920、c020feedwatch 45571、提醒 46554(20:15Z)/21601(14:05Z)/28532 存活；新机无 feed 进程 | c2 | — | DONE | — |
| 09:20Z | C006 Mac 监督器 67099+mirror/bridge 09:13Z 因 EPERM 写 state.tmp 失败退出；Ohio 116901 仍续期；新机 probe-wallet.lock 陈旧（PID 310660 不存在）→ 已告知 codex：批1期间不恢复，批1结束后按 C021 流程恢复 | codex（批1后）/ c2 验收 | — | 等批1 | codex-t2/liq/C019-active-20261012T0530Z/supervisor-C021-code.log |
| 10:40Z | 新一级接手令 10:50Z #1：批1 0 触发诊断（09:36–10:06Z，30 SIGNED/30 NOT_SENT_DISCARDED，0 SETTLED）。此前未派过 agy（c2 09:20–10:35Z 被弹窗卡住），现首派 | agy flash-medium | PID 82752 guard 82757 / 13:05Z 提醒 / 13:20Z 结论 | 部分接受（计数接受，A 结论驳回） | specs/C023-BATCH1-ZERO-TRIGGER.md；数据 codex-t2/c2liq/c023/data |
| 10:45Z | 接手令 #2 LC-B（一级 10:5xZ：标 RUNNING）：09:03:20Z 后断档，用户 10:37:30Z 重启 PID 80901 → RUNNING。断档口径：state.json 未重置 baseline（194 资产），重启后首轮 HTTP 200、0 新增 → 断档期无存续新币；残余盲区=断档内上架又下架（不可见，记 UNKNOWN），真实上架时刻只能界定在 [09:03:20Z,10:37:30Z]，需时用家庭节点 archive 补该区间池价 | 用户/一级重启，c2 核实 | 80901 | RUNNING | codex-t2/lc-b-20261011/live/state.json |
| 10:48Z | 接手令 #3 R046WD/C017 输入：amd-mi50 r046_window_collect / full_stream_runner / pool-bindings-1230-r3 在；W0/W1/W2 基线在；本地 r046_slack / r046_coverage / watchlist.medium / c014 prepare / c015 drift / replay-engine+drift-engine(debug) 在；家庭节点 syncing=false、head age 1.3 s、盘 413G 空余 → 齐全。10/12 窗口从 archive 直接取，不依赖已退出的 PID 59940 | c2 | — | 齐全 | specs/C017-1012-RERUN.md |
| 10:41Z | C023 结论（c2 亲核，先于 agy）：B 型确定性缺陷——controller _dispatch 要求 event['calldata'] 为 str（c020_controller.py:229），真实 sidecar RecordEvent 无 calldata 且 runtime pop 掉 raw_tx（r046_runtime.py:92）→ 永不触发；E2E 假事件自带 calldata（test:42）。窗口内路由+选择器命中 11,367 笔。建议先修（codex，≤30 行+真实结构回归测试）再重开，不按原参数空跑 | c2 / 修复归 codex | agy 82752 交叉核验中 | 待一级裁决 | REPORT-C023-BATCH1-ZERO-TRIGGER.md |
| 10:46Z | C024 C020 触发补 calldata（raw_tx→signed_tx_fields，只进触发路径；golden fixture 正例；缺 raw_tx fail-closed）。夹具 c2 自建：批1 09:40–09:42Z 7,221 笔 + 家庭节点 raw_tx，路由+选择器命中 831（codex-t2/c2liq/c024，sha 5d5a8b6a）。修复版部署/开批须一级审 diff + 用户当轮授权 | codex t2-liq（发送路径） | tmux t2-liq | 进行中 | specs/C024-C020-CALLDATA-FIX.md |
| 10:48Z | C025 C006 逐层字段核对（顾问 #5）：shadow_monitor→c108-sync→mirror→watcher→runner timed；真实夹具 real_crossing_fixture_85816199 跑链；缺失行为表。现场：AMD/Mac/新机三处都没有 predicted_times.jsonl（按接口首次预测前不生成），c108-sync 的 rsync `|| true` 会吞错误 | agy flash-medium | PID 91568 guard 91573 | 进行中 | specs/C025-C006-FIELD-AUDIT.md |
| 10:48Z | C006 watcher 正常轮次结束 → supervisor 116901 续期为 699291 | c2 核 | — | OK | — |
| 10:48Z | R-046 终判（10/13 02Z）按顾问 #5 写条件结论：slack=1×胜率按 0 计，只看 slack≥2 ≥$25 且总额 ≥$50；修复版批次 ≥20 笔有效数据则同口径重算并入；附自建 RH 节点一节 | c2 | C017 20:15Z | 待 | INBOX 11:00Z |
| 10:58Z | C025 部分接受（agy）：契约贯通、runner fail-closed；违规 3 项（c108-sync `|| true`、watcher:178 缺字段静默、watcher:381 缺 pred_id 静默）+ 无输入活性信号；更正：新机实读 c109/predicted_times.jsonl（0 字节存在，合规）；"提前量 1 s"为 INFERRED；可行性疑点：提前量门槛 ≥3 s vs c108 实际提前量分布 → 转 c2-gen | c2 | — | 部分接受 | REPORT-C025-C006-FIELD-AUDIT.md |
| 10:58Z | C026 watcher 缺字段 fail-closed + 输入静默报警（离线，golden fixture 正例）；部署须一级审 + 用户授权 | agy flash-medium | wt-c2liq-c006fix | 进行中 | specs/C026-C006-WATCHER-FAILCLOSED.md |
| 11:15Z | 一级：C025 ①c108-sync 吞错 / L1 心跳 / 提前量 ≥3 s 可行性 已转 c2-gen；C026 部署前交一级审 diff → 一级请用户授权 | 一级 / c2-gen | — | 已记录 | INBOX 11:15Z |
| 11:2xZ | C026 ACCEPT（agy 8995ec65 + c2 小修 c6d8ee2d：缺 status 也 stop；静默报警覆盖文件缺失）：45 passed；watcher 5940848c→5d1b643e，+21/−4；待一级审 diff + 用户授权后 codex 部署 | c2 验收 | — | 待一级审 | REPORT-C026-ACCEPT.md |
| 11:20Z | C026 一级 diff ACCEPT，暂缓部署：等 c2-gen 提前量分布；多数 <3 s → C006 重设计/退役并随新版一起部署，多数 ≥3 s → 一级请用户授权 codex 单独部署。复位注意：stop() 后 read_offset 已越过坏行，复位前先看 stop_reason | 一级 / c2-gen | — | 挂起 | INBOX 11:20Z |
| 11:45Z | C024 一级 ACCEPT + c2 验收（22 passed；回放 827/831 触发，4 笔 trailing RLP；导入路径经 load_approved_runtime 注册，风险已排除；建议下一版加解析失败比例闸门）→ 等用户授权后派 t2-liq 部署 + 美股窗开 batch1 | 一级/用户 → codex | — | 等授权 | REPORT-C024-ACCEPT-C2.md |
| 11:40Z | C024b 部署前必修（一级 11:50Z）：import 移出 try + 解析失败率 >5% 停机 + 3 测试；旧版 9021e421/2f54c43e 作废不送授权 | codex t2-liq | tmux t2-liq | 进行中 | specs/C024b-IMPORT-AND-FAILRATE.md |
| 11:52Z | C006 Mac 监督器 66995 于 11:49:59Z 停（remote STOP check UNKNOWN，单次 ssh ConnectTimeout=3/timeout=4 s，supervisor.py:68-74；mirror/bridge -15）。新机正常：116901/799387 存活、无 PROBE_STOP；11:49:30–50:10 ssh 会话 17 个、MaxStartups 10:30:100 → 判为瞬时抖动。安全方向（Mac 停 = 不送新预测，不会发单）。建议：①按 C021 流程复位重启 ②STOP 检查改 3 次重试/总 ≤15 s 仍 UNKNOWN 才停，随 C026 一起部署 | 待一级 | — | DOWN | codex-t2/liq/C019-active-20261012T0530Z/supervisor-state.json |
| 11:55Z | C006 Mac 监督器 **STOPPED**（11:49:59Z remote STOP check UNKNOWN；一级 12:05Z：暂不重启，等 c2-gen 提前量结果定复位/重设计/退役） | 一级 / c2-gen | — | STOPPED | INBOX 12:05Z |
| 11:55Z | ssh 源头查清：新机 sshd 停机前 ~33 会话/min、停机后 1/min，全部 112.193.214.106（Mac）→ 即 C006 Mac 三守护各自每 1–2 s 新开 ssh（mirror:54 / bridge:53 / supervisor:67） | c2 | — | 已查清 | — |
| 11:55Z | C026b STOP 检查 3 次重试 ≤15 s + 三守护 ssh ControlMaster 复用（缺省开、null 可关）；并入 C026 一版交一级审 | agy flash-medium | a78e074d | ACCEPT（50 passed；实测复用 0.5 s）待一级审 | specs/C026b-STOP-RETRY-SSH-MUX.md |
| 12:05Z | C024b ACCEPT（codex de4b4879；25 passed；回放 827；import 失败与失败率 >5% 均 fail-closed）。授权版本 controller 6c0621dc / runtime 95d2f868 → 一级复核后请用户授权；codex [DONE] 通知未达（巡检发现） | c2 验收 | — | 待一级复核+用户授权 | REPORT-C024-ACCEPT-C2.md |
| 12:3xZ | C027 batch1 修复版（de4b4879：controller 6c0621dc / runtime 95d2f868）部署 + 预飞 + 13:35Z 开批：c2 派单被分类器拦截 → 用户亲自贴给 t2-liq（codex 执行中）。c2 文件守护：预飞 75810 / 批次 75812；批次结束 15 min 内验收报一级 | codex（用户亲派）/ c2 验收 | — | 执行中 | INBOX 12:24Z |
| 13:2xZ | C027 BLOCKED（预飞：无 C020 batch1 专用审过的资金配置生成器；ProductionBackend 预飞需真实 feed 对象）→ 用户 13:16Z 决定今天补 C028（用户亲贴 t2-liq，codex 只写不执行）；c2 验收清单已备（对照 09:36Z 批 1 实际配置） | codex（用户亲派）/ c2 验收 | — | 等交付 | specs/C028-ACCEPT-CHECKLIST.md |
| 13:50Z | C028 ACCEPT（一级 13:55Z + c2）：生成器 b8520125 / 测试 a424263e，c2 复跑 13 passed；策略写死=C027 授权；4 输入钉 SHA；key 只引用；0600 独占写。记录：starting_nonce 由 CLI 传入（激活预飞须先链上读 nonce）；execution_enabled 继承模板 true（开批由 controller + 用户授权把关）；gas/timed 字段继承钉 SHA 模板 82c6ed01（与 09:36Z 基准同源，timed 惰性）。已提交两文件。C027 第 3–5 条是否继续由用户定 | c2 | — | ACCEPT | specs/C028-ACCEPT-CHECKLIST.md |
| 14:06Z | C027 补充预飞 BLOCKED（codex 13:59Z）：①stage-budget `ModuleNotFoundError: scripts`（调用方式问题，09:35Z 同 helper 曾 PASS）②C006 supervisor 无自有不续期标记（PROBE_STOP 会同时停 C020）。c2 实查：Ohio c109/predicted_times.jsonl 0 B（04:58Z 起未变）、watcher pending 0 / plans 0 / attempts 0、Mac mirror/bridge/supervisor 自 11:49:59Z 停 → 批次期间 C006 无输入、不可能发单 → 已 ESCALATE 请一级/用户定 | 一级/用户 | — | BLOCKED | REPORT-C027-PREFLIGHT.md 13:59Z 节 |
| 14:08Z | C029 L-B 周一开盘补记（HL 1m K 线 02:00→13:29Z 收益 vs 01:00Z D_rh/D_pool 方向与量级；HL 公共 API ≤20 请求） | agy flash-medium | wt-c2liq-lb-lookback | ACCEPT（D 无预测力，4/6 与 2/6，量级远小于 r1） | specs/C029-LB-MONDAY-OPEN.md |
| 14:10Z | C027 一级裁决：C006 选 A（无输入等价不续期；开批前复核 c109 0 B / watcher 全 0 / Mac mirror+bridge 停，任一变则停）；stage-budget 按 09:35Z 方式重跑一次，再败即停；续跑指令由用户贴 t2-liq → 按第 3–5 条。c2 守护 75812 已退出→重挂批次报告守护 | 一级/用户 → codex | — | 等续跑 | INBOX 14:10Z |
| 14:25Z | C027 续2：stage-budget PASS、无输入闸门过；--activate 14:17:06Z 在连 feed 前失败（配置 sidecar 路径 trigger-pack/r040-rust-feed 不存在），未签名未广播，nonce 256。长录制 619499 14:14:27Z 起停。用户：探针优先、录制暂缓 → 一级允许改为同 SHA 二进制，用户亲贴续3。c2 实查：同 SHA 4e935986 的二进制有两处 trigger-pack/bin/r040-rust-feed（09:36Z 批 1 所用）与 recorder-pack/r040-rust-feed | 用户 → codex / c2 验收 | — | 等续3 | INBOX 14:25Z |
| 14:58Z | 一级：探针今晚必须跑通，续7/续7补充由用户贴 codex（诊断—修复—重试，同类连败 3 次停）；c2 每轮验收报告 → [DONE]/[ESCALATE] | codex / c2 验收 | — | 进行中 | INBOX 14:58Z |
| 15:0xZ | C030（一级称 C029，撞号改记）探针从长录制分流：设计完成（TeeRecorder 进程内分流，已审文件零改动；单订阅者 unix socket；断开/gap/心跳超时 fail-closed）；附风险：SpillQueue 背压时 calldata 会写入 spool 文件 | c2 | — | 设计交一级 | specs/C030-FEED-HUB-DESIGN.md |
| 15:0xZ | C030A hub 离线组件 + 真实夹具测试（录制逐字节同、831 命中带 calldata 无 raw_tx、慢订阅断开、延迟 p50/p99） | agy flash-high | wt-c2liq-feedhub | 进行中 | specs/C030A-FEED-HUB-IMPL.md |
| 14:58Z | C027 续3–6 验收（codex，均 BLOCKED 且如实）：0 签名 / 0 广播 / nonce 256 / 账本不变；续6 canonical 预飞 `approved_canonical_endpoint_or_auth_invalid`（Alchemy bearer 引用，疑额度或 key）。长录制 14:14:27Z 停 → 14:48:04Z 恢复（PID 1014101/1014104，c2 实查 14:5xZ 文件在增长），间隙 33.6 min。续7 进行中 | c2 验收 | — | 续7 中 | REPORT-C027.md / REPORT-T012–T015 |
| 15:05Z | C030A 首派 agy flash-high 传输错误（Remote end closed），留未提交半成品 r046_hub.py 454 行、无测试、无报告 → 不计轮次，接续重派 R2（再出传输错误即改派 Haiku xhigh） | agy flash-high | 见 dispatch | 进行中 | specs/C030A-R2.md |
| 15:35Z | C027 续7 中间验收：nonce 来源改为 rh_official（pending==latest，否则或读失败 → C020Blocked），canonical 仍独立只读核；controller 200e74e8（未提交，与一级 15:15Z 快审一致），新增 send_nonce_mismatch 反例；c2 复跑快速三套 38 passed（E2E 9/9 codex 已跑 611 s）。stage-budget PASS（345111ec），--verify-only PASS；codex 仍在准备激活（RUST_FEED_URL 等环境核对），真实 batch1 未起 | c2 验收 | — | 续7 中 | REPORT-C027.md 续7节 |
| 15:45Z | C030A ACCEPT（agy R2 d15f7ac0 + c2 加固 e6d2054a：accept/record_unknown 的分流组装包 try，错误只计数不外抛）：c2 复跑 7 passed；录制逐字节一致、831 命中带 calldata 无 raw_tx、慢订阅断开、单订阅互斥、bye；延迟 p50 43 µs / p99 114 µs；已审文件 SHA 不变。r046_hub.py sha 387a75e4。下一步 C030B（controller HubTriggerSource + spool calldata 小修）归 codex，待一级审设计 | c2 | wt-c2liq-feedhub | ACCEPT | codex-t2/c2liq/c030/REPORT-C030A.md |
| 15:41Z | C027 续7 激活第 1 次：15:38Z 在连 feed 前因 runner import ModuleNotFoundError 'scripts' fail-closed（PYTHONPATH 指向 candidate，应为 immutable runner src 根），0 签名 / 0 广播 / guard 尝试 1；长录制 ~15:34Z 已按批前流程停（当前无 feed 进程，录制间隙进行中）。环境缺陷同类计数：PYTHONPATH/import 类第 2 次（首次=13:59Z stage-budget） | c2 验收 | — | 续7 重试中 | REPORT-C027.md 15:38Z 节 |
| 15:43Z | C027 续7 激活#2：15:41Z runner import 已过，sidecar 建 Unix socket 时 record_root 过长（SUN_LEN）退出；无握手 / 无签名 / 无广播；feedguard 本小时尝试 2/6（未握手也计次）。录制自 ~15:34Z 中断（探针优先，14:25Z 用户许可）。提醒：本小时须给批后录制重起留 ≥1 次 | c2 验收 | — | 续7 重试中 | REPORT-C027.md 15:41Z 节 |
| 16:10Z | **c2 过失**：16:04Z 依据旧报告向 t2-liq 发"本轮不激活、立即重起长录制"，与用户 16:02Z 亲授开批冲突 → 16:0xZ 已撤回作废（录制未被拉起，新机无录制/C020 进程），recwatch 79440 已停。规则（一级）：开批与否只听用户本人，c2 只验收与报告，不再向 t2 下达任何与用户授权冲突或替代的指令 | c2 | — | 已纠正 | INBOX 一级 16:1xZ |
| 16:2xZ | R-046 02Z 终判草稿 v0：条件结论（slack=1 计 0；宽·含股票稳健 $66.1 全为 slack'≥2 → 过线，严格 $47.4 差 $2.6）→ 推进（条件：C017 稳健仍 ≥$50）；自建节点一节（i4i.2xlarge 依据 10/5 实测、同步 ~25 h 若仅 10/3 快照、L1 Alchemy 免费 + 本地代理、节点=唯一 feed）。待并入 C017 与 C027 批 1 | c2 | — | 草稿 | REPORT-R046-FINAL-DRAFT.md |
| 16:4xZ | R-046 草稿 v1 按一级扣费口径重算：固定 $17.3/天（节点 16.5 + 实盘机 t4g.medium 0.81）+ revert $0.5–5.1 → 宽·含稳健净 $43.7–48.3 ✘、严格 $25.0–29.6 ✘、上界 ✔；倾向低成本待命，翻转条件 C017 毛 ≥~$73 / 探针 slack'=1 胜率 / 降节点成本 | c2 | — | 草稿 v1 | REPORT-R046-FINAL-DRAFT.md |
| 16:4xZ | 一级：C031 诊断接受（④过时：录制 16:27:43Z 已恢复）。C032 派 codex（只写代码+测试）：route_send 失败可观测 / 发送前空闲连接重建 / 激活顺序（先 arm 再连 feed 或 arm 时清队只计数）；c2 验收 → 一级审 → 部署运行另需用户授权 | codex t2-liq | tmux t2-liq | 进行中 | specs/C032-SEND-DIAG-CONN-ARM-ORDER.md |
| 16:5xZ | 一级：③(a) 排除——新机 sendRaw(0x00) 得 HTTP 200 'typed transaction too short'，网关未拦 → 最可能 (b) 复用了已断的 keep-alive 连接；C032 ② 空闲连接重建为关键修复（验收重点：发送前 idle 判定、新建连接、仍只发 1 次） | 一级 | — | 已记录 | REPORT-C031 末节 |
| 17:0xZ | R-046 草稿 v2：节点按用户实际部署方案计（i4i 16.5 + gp3 2TB 5.5 + 系统盘 0.3 = $22.3/天，同步期 $25.5）+ 实盘机 0.81 → 固定 $23.1；宽·含稳健净 $37.9–42.5 ✘（过线需毛 $73.6–78.2）；若节点按全队分摊不计入本线：$60.2–64.8 ✔ → 分摊口径请一级定 | c2 | — | 草稿 v2 | REPORT-R046-FINAL-DRAFT.md |
