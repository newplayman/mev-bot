unattended, do not ask Proceed
你是 t2-liq 的三级执行器。所有报告简体中文，代码标识/commit英文。独立工作树仅改本任务文件，不改本线或别人分支。不删除任何文件，不 rm/reset/force push；不改systemd/cron/账号/路由/iptables，不停生产服务，不启停nitro/live引擎，不碰18.191.158.48或家路由器。临时/输出只外置盘；Ohio仅用户授权的只读探针/测试目录，不碰其他~/rh内容。凭据仅经获准路径由程序加载，绝不输出env/token/key，不复制私钥。不得签名或发送真钱。遇安全阻塞写[NEED-APPROVAL]，其余继续。用户当前本会话授权R018/R017/R028派发，最新规则覆盖旧feed禁连：全机器同时最多1条feed连接，现场检查已有连接/进程，统一Ohio /home/ubuntu/ohio_research/liq-feed.lock锁，无法排除已有连接即不新连；4xx立即停止+notify，断线≥60s再连，最多3次，禁止无限恢复。Ohio磁盘90%：只允许本任务有界小输出，gzip总≤500MB，不能删除清理。
反造假三条禁令（原文）：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
冻结交付commit+clean状态、每个改动文件SHA、具体测试命令和原stdout、原始数据路径/哈希，报告≤20行。未完成现场验收不得宣称PASS。进度与完成都经本地 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify 中文告警（≤400字）。阶段成果可以notify根后结束，不靠模型轮询持续监督。长周期监控仅交脚本与启动命令，须由根安全抽查后启动，不能伪称监控在跑。

TASK R029 阶段2离线首见分析；用户一级22:05Z明确agy flash-high；CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r029-offline-analysis，branch liq/r029-offline-analysis；35min硬预算。
已完成现场：Ohio /home/ubuntu/ohio_research/r029-phase2/run-20261009T210800Z/，1800.09s，17509帧，seq84461901..84479378/0gap0dup，四源齐全，产物约59.5MB，feed连接已退出。只能scp/rsync只读取这目录到外置盘 /Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/R029-phase2/（无--delete），或用已有本地副本；不再连feed、不发任何HTTP/RPC、不读secret/env/key，全部分析离线。SSH仅ubuntu@3.18.104.246引用~/.ssh/aws-rh.pem，不18.191.158.48代码agent。可读此run manifest/metrics/summary/raw.gz/rpc_raw四jsonl，但不要写Ohio或改原始证据。
原已冻phase2工具5a926e1a，已有 tools/r029_align_feed_rpc.py 当前n=0原因是summary没有内层tx hashes，**不得只复述DEGENERATE后停工**：优先离线解码gzip中4byte大端len+raw_frame，使用本地现有feed/RLP/Nitro解码器和已有可信库（Rust rh_hotpath源或Python已有库），正确解析JSON/base64 L2Message type/envelope、拆出真实signed tx字节并用keccak(tx_raw)与RPC完整block transaction hash交叉对证。绝不把L1 header.blockNumber当L2块、假定seq=block或硬编码偏移；不能对真实二进制frame求整包hash假当txhash。检查一次frame可能多seq/多tx，raw按frame_sha256与summary同条绑定recv时间，不能把解码/写文件时间当首见。
已知SHA：feed_raw/feed_20261009_21.raw.gz 9a6751c35daf52c064e9cdb5a28110751ccf5403261304108a3f1c939325a343，feed_summary.jsonl 7b3c907cc81576664d7605b5c5d3721fdacc718042746be6700516e7730dc092。先核所有manifest SHA、原行数和帧长度无截断。输出schema/解码成功失败数量与类别、真实txhash join列表(seq,block,txindex,frameSHA,recv_ns,source,row_ref)，完整可复算样本，不伪造缺失字段。
每源 official/chainstack_main/chainstack_shadow/alchemy：相对feed首见delta_ms=(RPC首次成功响应end_mono - feed_recv_monotonic_ns/1e9)*1000，**正值表示RPC晚于feed**，不能沿旧工具feed-RPC反号后宣称优势。同Ohio时钟基准，若任何源timestamp是另主机clock则不能直接相减。块级样本每(block/source)只算一次，tx级结果单列，不能同块多tx重复加权。优先feed该块最早/最晚txrecv bounds，RPC eth_blockNumber首次见N与eth_getBlockByNumber首次见fullbody单列，说明额外取块延迟，不把二者混为首见。
交每源p50/p90/p99(ms)、n(unique block/tx)、min/max、是否n>=100、覆盖/缺口/seqblock偏移分布及原始来源SHA。用真实最后null/旧height与首成功响应构造轮询区间/censoring，明确采样相位误差；数不足或decode失败可以DEGENERATE/UNKNOWN，但必须交具体失败字节位置、成功分母、已尝试验证和可修的断点，不装出ms精度。报告各源不用形容词替代数值；结论负可接受。极端值不静默截断，列分布并解释。
允许只改tools/r029_align_feed_rpc.py/新增本任务离线decoder与其tests、ops/t2/liq/T001/R029-OFFLINE-*文档；不改交易代码，不合根。内存≤1GB、输入gzip解压stream，不写Mac主盘缓存；大产物只OUT_DIR外置盘。
新增必要反例测试：RLP真实hash匹配(可信已有vector)、延迟正负号/秒ns单位、同块多tx去重、无匹配不能算、首见与fullbody时间区分。至少一个真实raw frame→txhash→RPC block完整抽样链。冻结commitclean/SHA/测试原stdout+命令、RESULT.json、≤20行REPORT-R029-OFFLINE.md、逐源结果CSV/完整join evidence；完成或阻塞中文notify，含真实n/四源p50而非只有“有结果”。
