# R040b 澄清规格，同档重派（不计执行器失败）
一级12:06Z接受bfc3baec解码：17509帧、13778事件、双向差0，Rust36µs；基准旧无间隔连灌Python17.5ms不代表实速。R040旧deadline由此新60min预算取代。开始2026-10-10T12:07:50.354563+00:00，截止2026-10-10T13:07:50.354563+00:00。用户明确luna medium，不升级。
复用原独立树 wt-liq-r040-rust-feed/branch liq/r040-rust-feed，保留bfc3baec及已进行返修，不删除/reset旧证据。新交付diff相对bfc3baec，并附完整base4cae121f累计diff各SHA。

## 一级明确要求
（一级 12:06Z）：R-040 审查 bfc3baec —— 解码接受，补实时传输和按节奏基准（spec 歧义，同档重派）
- 接受：Rust 解码与 Python oracle 双向差 0（17,509 帧 / 13,778 事件，错误分类计数一致）；Rust recv→match p50 36 µs / p99 0.82 ms；cargo 10 + Python 11 + 回归 60 通过。
- 未完成（一级 spec 写"只做离线"导致误解，不计执行器失败）：
  1. **sidecar 只有 replay 命令，没有实时 WebSocket 传输**，不能上线。补上实时模式：TLS + permessage-deflate + 回 pong + 断线 fail-closed（不自动重连，退出让 Python 停），持有 `liq-feed.lock`，全机器仍只 1 条连接。优先复用 `rh_hotpath`（da242df2）的 `ws.rs` 及其 `tests/{deflate_feed,tls_feed}.rs` 夹具。测试用**本地假 WebSocket 服务器**（含 deflate、ping、断线、超大帧），不连真实 feed。
  2. **基准测法**：现在是 17,509 帧无间隔连灌，Python 端排队导致 p99 17.5 ms，不代表真实情况。改为**按 R029 记录的原始到达间隔回放**（可再加一组 2× 速度），报 Python 收到事件的 p50/p99。如果 p99 仍 >1 ms，查清楚是 JSON 解析还是 socket 读取方式（轮询 vs 阻塞读），并优化到达标或说明原因。
  3. runner 的 main 能按配置选 Rust sidecar 作为 TriggerSource（Python 负责拉起和关闭 sidecar 进程，sidecar 异常退出时不发送）。
- 约束不变：不连真实 feed、不签名、不广播、不碰 ~/rh。执行器 luna medium（资金路径例外），60 min，交 diff 给一级审。


## 根补充验收反例及边界
旧候选真实socket反例已落T001/R040-PARENT-INITIAL-VERIFY.json：peer写event2+heartbeat100后断开，消费暂停时latest_seen_seq=None；next_event仍返回event2且latest仅2。需后台独立有界reader，保证控制器准备/30s cadence期间仍更新seq；EOF/协议错/崩溃/queue overflow终态优先弃队列failclosed，不发旧排队trigger。小容量真socket溢出测试、进度只非match心跳更新测试；运行R028 fake adapter+真实journal验证NOT_SENT_DISCARDED/零send。正常离线回放结束可显式END供benchmark排空，异常EOF与END必须区分，不能以bench收全目的破坏生产failclosed。
Python要负责启动/关闭Rust进程（Popen命令只可审binary/path/config引用；日志不能泄密），连接和exit监测；close唤醒所有线程/子进程≤2s，明确terminate→wait有界，不删锁文件/抢锁。Rust唯一真实feed锁固定/home/ubuntu/ohio_research/liq-feed.lock，mock/replay使用私有目录可配置测试锁，不触真实feed。TLS必须校验证书/hostname，仅本地测试CA引用允许，生产不能accept-invalid-cert。实时模式需deflate扩展协商、ping→pong、分片/压缩/最大帧/断线不自动重连；source归属及对上游ws.rs最小移植diff必须列明。
runner main可以配置选sidecar，本次明确允许provider工厂/必要main接线；presign、ARMED、stale、cadence、双路发送、journal资金逻辑不变。优先在provider.connect里启动已绑定binary及reader实现生命周期，不用修改控制器流程。若必须修改runner必要接线记录精确diff待一级审。
接收时间在WS传输读到帧时即时打CLOCK_MONOTONIC ns；deflate要计入decode区间，真正decode与match分别打点，不能用相同decode=match样本伪造分段；离线明确当前回放注入到decode含哪些成本。
Ohio同机离线原速1x回放按R029 summary first_arrival_monotonic_ns（SHA join原frame）间隔，全部17509帧/约1799.7s；生产feed不连接。先跑编译fake与静态交叉部署再尽早启动1800s基准，预算包括此30min；optional2x可省略，不能拿2x替代1x。时间间隔绝对deadline而非sleep累积漂移，留帧schedule vs实际注入lateness分布。保每事件原始arrival/decode/match/python-receive ns（seq/hash关联）和frame raw samples，根可独立复算p50/p99；保TLSmock teststdout/机器CPU/version/binSHA/远端文件SHA/资源/退出码。结果未达1ms要分JSON/读取/排队测量明确原因，不能丢事件优化统计。
全量oracle100%不回退；cargo tests+Python fake新测+原60通过，保存原命令stdout/exit。原61? 以实际count为准不硬填。
继续仅离线：不真实feed/RPC/签名/广播/secret文件读取/~/rh/live节点服务；SSHOhio只授权离线产物ohio_research/r040-offline新run，代码agent本地，大产物外置盘。不升级、超deadline冻结未完BLOCKED交一级。完成commitclean/diffSHA/原始JSON/hashmanifest/<=25行报告，notify根一级，执行器退出。仍遵守R040原规格反造假三禁令。
