# T317 自家8548 newHeads相对现有feed到达测量（1h，只读）
# T313 报价准确度16笔（最高优先），只读家庭节点0签发
禁止rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理/Delete File/os.replace覆盖目标/Path.replace覆盖/覆盖重建；所有产物新唯一OUT追加，临时目录mkdtemp或Rust keep/into_path只建不删。禁宽ps/args/cmdline/environ/凭据搜索转写，仅已知PID安全字段；禁secrets/生产key/真实签发/部署/LIVE/STOP/生产锁/账本/服务/节点~/rh/AGENTS。AMD仅/data2 nice10/≤4GiB/-j2，仅自家RPC按本spec额度/0外部或9642/官方feed连接；测试仅loopback/UDS，socket默认拒。单一模型前台交付，不派后台Task/Agent/子模型，不只计划，不请求再确认；modelgemini-3.8-flash原生efforthigh，档1第1次。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。



一级当前裁：新只读实验，在实盘机只订自家8548 newHeads一条WS，记feed收块N→newHeads到N的差值分布1h。不代表节点池态直读已可代替全量执行，先测时差/可观测性/缺口。档1第1次agy2 gemini-3.8-flash effort high。请实际写代码+离线测试+部署命令，不只计划。
本机控制工作树/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-newheads-feed-20261016T004412Z，输出/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-newheads-feed-20261016T004412Z/evidence-20261016T004412Z，全部新唯一路径。代码agent仅Mac/AMD；禁止在实盘机跑agent/编译/重研究job。实盘机只准root验收后安装轻量测量器，不得worker自行起WS。本单先交离线可审代码/真实入口帮助检查/单测，root核后运行1h；不要为等满1h把模型挂住。
实盘机ubuntu@18.188.1.151，ssh key仅引用~/.ssh/aws-rh.pem，不读内容。只读现有影子PID2031668及日志：/home/ubuntu/ohio_research/g2-live-shadow-20261016T001948Z/runs/20261016T002624Z/events.jsonl 与 audits.jsonl。保护现有tmux/影子/9642/旧R4 PID1665321，不改不重启不发信号。禁止任何新9642或官方feed、第三方RPC连接。本实验唯一新增网络=ws://172.31.20.134:8548的eth_subscribe newHeads，单连接、一次open、关闭/异常/4xx即停止无重试；总计≤3600s，到期主动close。若已有本实验进程/连接即拒重复启动。单次setup不改系统配置、不安装下载依赖；先只读检查现有Python websocket库可用性，缺依赖交root，不能静默替代curl轮询。
测量器须capture newHeads每帧刚取到字节时的CLOCK_MONOTONIC_ns+REALTIME_ns（parse前），保留原帧SHA/原字节或最小完整header；不做receipt/trace等重读。现有feed日志用其真实recv_mono_ns/recv_wall_ns，不用tail观察/落盘时刻。逐块匹配必须同时N+canonical hash一致；以feed_seq当N前先证实日志/审计映射，缺证UNKNOWN。记录block/hash/feed timestamps/head timestamps/有符号差值ms，允许负值，不截0。两端都同主机仍须核源码CLOCK_MONOTONIC基准：Rust若是自定义进程epoch，不直接相减。可用同主机recv_wall_ns配实时mono/wall交叉校准和时钟跳变拒例，证明clock domain再算；不跨主机相减mono。若单帧含多块，标批内时间复用，不能伪造每块独立接收时刻。
增量追读现有event文件：从启动EOF开始、保留不完整行、固定chunk≤1MiB、hash/N pending有界TTL/总条数/内存(≤64MiB)，新heads先于feed的情况缓冲join，不忙轮询，文件flush延后不污染已嵌入接收时间。若日志轮转/截短停止记UNKNOWN，不改生产文件。记录tail处理lag、采样队列/丢帧/待配对/超时/重复/重组/clockjump/被过滤、raw字节与SHA、boot_id/时钟源；drop必须真实计数而非缺字段默认0。每分钟统计和结束总表p50/p90/p99/max/min/n及负值比率、未配对分母、拥挤/有冷读块分层（可读日志字段则带，缺则UNKNOWN）。实验只测已到达两信号时间差，不冒充排序器→节点或真实套利延迟。
资源RSS≤128MiB、轻量CPU，单实例启动锁仅本实验新路径，不能获取生产wallet/feed锁；本实验ledger追加记录一次连接URL无key/UTC/mono/PID/结束原因。submit=0，任何未知网络/额外WS尝试须fail-closed。health无需另开WS或HTTP：复用现影子日志现成头年龄/暂停状态；现影子停止、现成node pause>60s、RSS超限则实验停，不碰影子。不要新增全量目录扫描/ps宽查。不要把shadow dropped UNKNOWN冒充实验丢帧0。
输出源码+冻结SHA manifest+本地离线实际stdout/exit+测试（同hash匹配、负差、heads先到、跨块批帧、错hash拒、clockjump拒、epoch不同比较拒、局部JSONL/文件截短、1h截止、意外断线不重连、重复启动拒、队列上限真丢计数）+DEPLOY命令/STOP仅本实验PID+REPORT≤60行。命令新目录0700，原件只追加。代码依赖少，不要求Rust重编整个引擎。真实1h运行尚未做应如实写PENDING，不能报完成。

边界澄清：首段“0真实feed连接”不禁止本单明示获准的1条自家8548 newHeads；现有9642/feed只读文件，不新增连接。
