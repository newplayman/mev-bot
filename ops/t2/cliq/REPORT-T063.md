[ESCALATE] T063：旧witness断连不通过；M4/G1同块200块新范围已实际派出2个flash-high，G1 UNKNOWN。

- 旧59585：原日志HTTP500/grpc2，execution退出3，error_id9b6bc85d-7dc4-4cf7-8813-5cf73a758d31-74；无修复产物，不把截止/退出当通过。旧入口消费者反例保留，任务SUPERSEDED。
- 一级14:40裁：LAT T062观测部分接受，不再追“节点vs官方最快”；不新建任何feed/WS连接，不改录制。
- 本轮按一级明确指定flash-high；共同新契约m4_g1_blockpack_v1；独立新WT与外置证据，不续旧混块/假池基准。

|任务|实际/包装/启动PID|退出/截止守护|开始UTC|短单截止UTC|
|---|---|---|---|---|
|M4-G1-200BLOCK-PREP-R1|80885/80878/80871|80891/80892|2026-10-14T14:48:11.932268+00:00|2026-10-14T15:06:11.932268+00:00|
|M4-G1-200BLOCK-CORE-R1|80908/80900/80899|80912/80913|2026-10-14T14:48:12.553338+00:00|2026-10-14T15:06:12.553338+00:00|

- 2026-10-14T14:55:04.848999+00:00，仅按已知PID安全字段pid/ppid/etime/stat/comm实核，agy在跑2，上限4无下限。
- PREP：家庭RH节点历史闸，目标≤同步head−100、非初始同步；同N block(true)+prestateTracer+逐笔receipt；按census真实swap块升序预注册200、不挑快块。
- PREP预算≤1500 RPC/512MiB响应/每次8MiB/≥1.05s请求间隔，nice10/256MiB/单线程/oom1000；只2块真实smoke，本单交可审脚本与原件后root启动有限200块后台。
- CORE：RPC预算0，消费新包；全部交易按序执行，cache misses必须0；成功/revert逐笔对receipt，unsupported/invalid不可冒充revert；真实census池后态与预计算环路。
- CORE：同event解码→全块→真报价/找套利→测试key签名，保留逐块原samples；NO_CANDIDATE/非盈利测试签名另列，不填假池凑数。
- 隔离benchmark仅复用luna已验测试签名算法，不改生产signer/key/send/nonce API；AMD nice10/≤4GiB/j1/oom1000，实际CPU必报，AMD结果不外推节点CPU。
- 闸门：≥200同N、receipt一致、cache0有效样本与真实全段p50/p90/p99；节点级CPU p50≤5ms才可判G1；现尚无合格200块，G1 UNKNOWN。
- 新spec首段带防删/禁宽ps/唯一目录；反造假规则；0真钱/真实key/发送/LIVE/停机文件/节点服务变更。
- 证据：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/m4-g1-200block-20261014T144809Z` 的items/各dispatch与root-dispatch-verified.json；spec列入TASKS；旧原日志在m4-canonical-input-witness-r2-20261014T141633Z/M4-G1-CANONICAL-INPUT-WITNESS-R2。
- 下一步收到退出即抽查源码/删除调用/原输出与SHA，合格后root启动流式200块；M4断连立即按协议重派，不以提醒当交付。
