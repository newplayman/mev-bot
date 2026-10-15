[ESCALATE] T249 旧 continuous 端点已证；六次逐项断因/慢读因果缺原证，保持停机并给晨间修复点

时间：2026-10-15T19:46:04.933131+00:00。本轮仅SSH只读明确源码/既有日志，**未重连、未探测该端点**，不宽ps、不读key、不改生产。

① **连的是哪个端点**：新机真实repo a1_flashblock_order.py:14 `WS_URL = wss://mainnet.flashblocks.base.org/ws`，s0_continuous.py:11导入、:59直接connect。生产s0_continuous SHA780b93a5054089be2f3cde076be7e1342fdd3d62ce71925a72701ebad82b133a；端点源SHAfb27eff100ad590dc2b8e19db594b1b90cf6c2bb9101dcdac35969c47446cebc。该URL无userinfo/query/fragment（非凭据URL），没有向它发请求。

② **六次各自原因/状态码**：无法恢复。指定s0目录匹配s0.log*和continuous/既有stdout类文件，仅s0.log一份185字节，只有末结果stopped_connection_budget/six connections in one hour，mtime18:21:24.687601Z/SHA3acdb426…；没有六次的UTC、握手结果、HTTP code、WS close code/reason或CF标志。第1/2/3/4/5/6次上述字段均记UNKNOWN，逐项表见原件SIX-ATTEMPT-EVIDENCE-GAPS.json。源码:57在握手前将尝试记入deque，所以“六次”准确是滚动1h六次**连接尝试**，不是已证六次成功建连后断开，最终在尝试第7次之前停。

源码:97–100对正确识别为InvalidStatus且status_code在400–499的情形立即返回stopped_http_4xx；因此本次末记录不是“已识别4xx退出路径”。但:101一般except吞掉异常，InvalidStatus非4xx也不记录细节；没有握手header/body挑战记录。**不能据此宣称六次没有4xx、没有Cloudflare挑战或端点已可安全恢复**；挑战/异常分类漏认仍UNKNOWN，永久停信号不被免除。接收wait_for 30s超时:63–64只是continue，本身不会增加连接次数；六次不能直接归因六次无消息超时。

③ **是否我方慢读导致**：UNKNOWN，无法从原日志作因果判断。:65–93在event loop中同步解码/逐tx keccak与effective_tip、文件mtime变化时全读JSON校验及潜在同步sign/write；:60的base_by_block/tx_hashes_by_block每连接初始化、无逐块淘汰，具备读端CPU/IO/内存压力风险。load_map_if_changed是mtime变更才重载，不能误说每帧都读全文件。没有recv/处理耗时、队列深度、event-loop lag、ping/pong/1011关闭原文、当时CPU/GC等，故不能证实慢端、也不能排除。

末日志errors=139713不是断连计数：源码:77及:94在tx解析/帧处理异常递增，外层连接异常反而不递增此数。frames1518852/positions171/signed0/broadcastfalse只属汇总，不能推出每次断开原因、签名前是否进过key函数或处理速度。旧程序独立HB未找到，最后recv/最后帧墙钟未记录；父wait退出码仍UNKNOWN（源main按此status推导2，不冒实测）。

**晨间修复点**：S0-DISCONNECT-FIXPOINTS-T249-CN.md已落：append逐连接审计+最终exit；4xx/CF挑战永久禁用跨重启保持、六连预算/退避不放松；recv/处理/队列/loop lag取证，接收与同步重活解耦、缓存按有效块窗有界，落后/队列满明记gap与UNKNOWN。只先离线mock异常/慢读，原端点不自动重连或探测；若已有获准可用本地输入可复用，未证可用则继续停。修复点由一级纳入T244最终冻结新版的晨间本人原文，涉t2文件只走t2-c112，本轮不擅改受保护文件或部署。

原件目录：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-six-disconnects-t249-tbid4r4b/REMOTE-SOURCE-AND-LOG.json、SSH-RESULT.json(exit0)、SIX-ATTEMPT-EVIDENCE-GAPS.json。取证只读/0该端点连接/0RPC/paid0/key0/生产写启停0。旧continuous继续停，角色监视10541保持分角色去重；T248档2/model=gpt-6-luna/effort=xhigh/第2次14954仍继续代码任务。
