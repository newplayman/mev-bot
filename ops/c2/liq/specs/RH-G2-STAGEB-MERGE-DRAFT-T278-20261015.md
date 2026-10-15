# T278 G2 阶段 B 合流增量规格 R1（待一级审，未派码）

只覆盖 1 条已验证路线，不代表快线可营利。阶段 A 已由一级按 11 签发事件＋52 候选事件接收；这是离线合成测试 key／本机提交桩证据，不代表真实排序器受理或真钱放行。本稿只准备合流，不启动任何真实 feed、key、发送或部署。

禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/Delete File/覆盖重建；所有产物追加至新唯一路径。禁止宽 ps/args/cmdline/environ、读取 secrets、修改 AGENTS、生产锁/STOP/LIVE/服务或节点 ~/rh。模型及编译仅 AMD /data2、nice10、≤4GiB、-j2；不在实盘机/节点机编译。默认 socket 全阻断，仅显式允许本机桩，0 新 RPC/外连/官方 feed。若确缺状态，先列请求清单交一级，不能自行放开。

## 1. 依据与输入闭包

继承 T246 SHA 2b69248e461242b165494c7e4395a1e62240d84d723c5cd8d17e6cef08bf3e65、一级 M1–M9、19:40 用户端到端合同及本轮阶段 A 裁决。签名/提交/意图原语不另写第二套。

| 输入 | 当前地位 | 派码前冻结项 |
|---|---|---|
| G2-S 第3档 sonnet，交付标识 t3-sonnet-20261015T204626Z | 一级阶段 A 接收；NODELAY＋单次写最小修在途 | 完整绝对 ROOT、修后源/依赖/lock/binary/fixture manifest 与一级验收原件，当前未获完整清单不编造 SHA |
| G2-D T274 release交付 /data2/liq-g2-d-xhigh-20261015T195401Z/out-release-followup-20261015T204913Z | 非作者 T276 收据核在途；计时/覆盖尚不判通过 | 真实源码/trait、锁、fixture、release 二进制、原命令与逐事件记录 SHA；PARTIAL/UNKNOWN保留 |
| T236 初始快照 | 溯源基线，禁止从旧 R8 或 Python sender 分叉 | manifest 3a8588ad2cc8a243393f1043bf04966596c6b46e90da05fcbd019b2a527f55e0；原 lock ba1c1886ff26cbe40c5ffc26a900f516f043e49ff86f3e4427f992610d9df631 |
| K1 293（EXEC53） | 本地发现召回分母 | stage1c c65064304fcbfd7af7b0081f657f944b10439b7c5bbfdd03727373a7f7e59794；stage3 a14984e7e9ae91af0d3e49c872831250e4ae3267d44f86649dd55de5b26c1560 |

S 作者是最终 shared Cargo.lock 的唯一维护者；D 隔离实验锁不是已合流公共锁。合流新 ROOT 从已接收 S 修后快照复制，再引入 D；闭包冲突逐项解释，不能拿旧 lock SHA 冒最终 lock 同。S/D 同一候选、同一锁、同一 release binary 接受后才冻结。

## 2. 合流范围与作者边界

交一级指定现 S 单作者续作合流，不另开签名/提交作者；本稿 ACCEPT 前不派码。涉 sign/send/deploy 仍按 v3 第二档起或一级既有第三档续作。非作者 agy2 gemini-3.8-flash effort high 审合流 diff 与证据，A 类 key/资金原语全套保持，不能用性能测试代替。

阶段 B 首个增量以 V2 先行：真实 ingress 录制→触及池增量 REVM→PoolGraph 更新→CycleSearch→当前本地报价/金额寻优→现有 S 资格/令牌/STOP/nonce→测试 key 签名→一次 fdatasync→本机桩提交/ACK。V3/V4 无 hook 逐类按实际实现加入；未支持不伪装零利润。HOOK/NC/税或变体未知仍 UNSUPPORTED，不在本阶段扩大合约能力。

D 输出必须携带 chain/parent/block/prefix/epoch、触及池、方向化环与金额、当前本地状态来源、报价毛利、缺槽/截断状态；S 逐字绑定同一 epoch、calldata SHA 与费用闸。不得读取旧 sim 收益或赢家利润作为本地报价，不固定题库路线 ID，不用 stub 0。发现包含至少一触及池、WETH闭合2–4腿；完整搜索＋报价＋金额预算800us，超界标 TRUNCATED并不发送。

## 3. 常驻增量与状态正确性

- 一进程连续多事件，ClosedCacheDB/图/签名器/TLS 桩连接只在启动初始化；每事件不得再装载整包 cache 或起新进程。
- 一级已见预载 p50 3.2ms/max12ms：只能单列 startup，不从稳态计时中隐性转移同步工作；阶段 B 必须消除逐事件全量预载，交每事件 cache miss/账户槽加载数与加载时间。
- 按 parent→prefix 增量执行，真实池后态与同 N/prefix 的既有 oracle 逐槽比较；缺槽、gap、reorg、错 boot/epoch受影响状态 UNKNOWN，不产候选。五个 reorg/恢复事件与原阶段 A 恢复负例须贯穿发现到 S。
- 单在途、未续令牌、旧 epoch、预算耗尽丢弃分别记账，禁止队列积压后使用过期候选。读端慢不得通过断连逃避积压；有界 spool/丢弃必须有计数。

## 4. 安全与网络不变量

保持 Rust 持 wallet flock、令牌 UDS0700/uid/序号/boot/期限/O(1)金额闸、最终闸先于生产 key 获取、内存零化、原始私钥及 signed tx 字节不落盘。当前仍只合成测试 key。
广播前每笔恰一次紧凑意图 fdatasync；失败不发，崩溃不自动重发、不换路由、不自动增 nonce。签发令牌及持久化不因合流异步省略。复核 4点×3 SIGKILL 与12负例在合流版本仍成立。
保留主机级共享 flock 连接账本：官方端并发1、每小时新建≤6、30s→600s退避、任意4xx/挑战永久停；中继同样有帽，不新增真实连接。NODELAY＋单次写修补先确认一级已收，禁把旧 Nagle 81ms桩ACK当成真实公网RTT，也禁删该尾部记录。

## 5. 时间合同与证据

所有判定仅 release（原构建命令、优化 profile、无opt-level=0、二进制SHA）。稳态一条事件一个ID/同boot mono：ingress→decode→apply→search+quote+amount→ABI→token/STOP→sign→write/fdatasync→submit_begin→ACK；每段与连续整段均留原行。
发现完整段≤800us、既有 CPU 合同≤10ms不放宽。端到端我方收到feed→排序器submit_ack≤20ms及格、≤5ms目标；上游广播→9642我方到达的额外基线另列。当前无真实网络测量则ACK公网/到达延迟/真实端到端UNKNOWN，不拼旧事件或把桩0当通过。
报告 release p50/p90/p99/max、unique真实fixture数、重复次数、warmup剔除规则与全部拒绝/UNKNOWN/TRUNCATED/丢弃分母；事件常驻计时不含启动，但启动和cache装载完整列出。阶段 A 11签发/52候选不是20不同块证明；不得把同fixture重复扩大真实样本数。

## 6. 合流验收与交付

1. 先冻结 S 修后及 D 原件，给接口字段/trait签名、源与依赖SHA映射；未完成源闭包不得写合流PASS。
2. 常驻release在真实可用fixture上跑整链；先交同一事件find→quote→S→桩ACK证据，再扩样本，真实样本不足按实际n报，禁合成充数。
3. K1 EXEC53逐笔报找回/未找回/UNSUPPORTED/TRUNCATED/UNKNOWN及本地毛利与赢家实得对照；50状态未齐不得按3成功推53。240非EXEC缺状态guard通过不等于已证明0误报；逐桶拆已知拒绝/状态不足，R5 56只作召回对照。
4. 负例覆盖缺槽/错epoch/reorg/缺token/过期/在途/STOP/短写/同步失败/拒绝ACK/连接风暴，逐笔fdatasync→首次submit顺序；不放宽任何资金帽。
5. 输出 manifest、源码差异/统一lock、原release命令/stdout/stderr/exit、逐事件JSONL、syscall/崩溃原件、人口对账与不足清单。文件系统类型/设备/挂载参数写明；AMD sync不冒实盘机sync延迟。
6. 非作者审＋一级审后仅得到离线阶段结论。真实 feed、生产 key、真钱提交或首次上链仍由用户 t2 原话及相应信封闸控制，本稿不授权。

当前待一级：确认阶段 B 先V2合流顺序及沿用现S作者；确认修后S完整ROOT/manifest与D收据已齐再派码。本稿不启动实现、不抢占SMOKE已授权后关键路径。
