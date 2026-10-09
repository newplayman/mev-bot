[DONE] T-027 只读诊断完成：差值365.849ms真实可复算，但不能定责本地发送器；已排除每单冷TLS/绕开SNI，给出观测与client候选方案

复核时间 2026-10-08T11:05:03.516164+00:00。用户A/B结果与通道建议已收尾至REPORT-T016；本任务不改生产、不改代码、不启动进程、不签名/发交易。

## 核心结论与区间

第二轮固定首版11单（20261008T051321Z），④→⑤ P50 `463.377375ms`，range71.065050–1019.048738ms；本次同SEQUENCER工具10单 request.start→feed P50 `97.528539ms`。描述性median差 `365.848836ms`、比 `4.751198`。两批不同时间、不同交易、不同接收器和请求起点，不是同期匹配实验，数字有效但**因果归因不可识别**；不能因工具更快就判定“我方冷TLS/IPC导致463ms”，也不能证明本地实现没有问题。

已定位463ms落在成功submit流程返回之后，到另一个直连feed观测器首次记录交易hash之间。这个区间仍包含内核/TCP队列、公网/网关路由与接受/转发、排序/纳入、feed发布和接收器调度；历史样本没有子阶段独立戳，无法把463ms精确拆分或判定哪一层承担365.849ms差值。原sender已经keep-alive；“加keep-alive就能修复”不是本次可证结论。

## 发送路径逐项核实

固定实盘源码 `0a743b4fa408249318db0f7a686658772be7f79e`（wt-p4-int5c，clean），与当时实盘Linux二进制SHA955bef8d… 的T021/proc证据对齐。工具源码 `7e123500096feb42bcf0c676876a9fb10661f7f9`（wt-t016-lprobe-tls，clean）。

| 问题 | 已证事实与实际边界 |
|---|---|
| 3.141.111.43直连IP？ | Sender::new先解析允许域名sequencer.mainnet.chain.robinhood.com:443，取首个SocketAddr；TcpStream对该IP连通，但TLS ServerName仍是hostname/SNI，HTTP Host也仍为域名，并非用IP身份绕证书。sender.rs185–194/connection.rs62–66。05:27 peer快照两条均3.141.111.43；当前只读DNS仍该IP。两次快照不能证明每笔同peer，AB历史peer未记录。 |
| 每单冷TLS？ | init预热两条TLS并完成握手（sender.rs230–239，connection.rs47–104）；TCP_NODELAY=true；send仅复用健康连接并排空TLS.write_tls，绝不inline重连。不能断言运行时无重连，但不存在每单新建TLS的源路径。 |
| keep-alive？ | 手写HTTP/1.1、Connection:keep-alive；独立maintenance每50ms检查，idle≥15s做无害ping；重连继续用初始化的地址。sender.rs659–723/connection.rs250–289。AB一个endpoint一个reqwest Client，pool_max_idle_per_host(1)，5s timeout；Client对象复用已证，JSON keep_alive_client_pool_reused=true本身是固定输出，**不证明逐笔TCP复用/无冷连接**。 |
| ④戳在哪里？ | engine/order_flow.rs592–595现场打t_end，发生在整个submitter.submit_order返回后；633把它命名t_send_returned，643传diag。不是精确send_raw入口/写完/HTTP响应戳。630–632的signed/journal戳用SubmitTiming durations累加重建，不能当现场采样。 |
| bridge/IPC/签名位置？ | submit先plan/gate reserve/签名/commit_sent_with_raw fdatasync，再send；permit/kill检查和JSON/hex编码也在write之前。833–839调用send_raw，随后取last request bytes、传播halt、整理SubmitOutcome再返回；没有等待HTTP响应。OrderPath④之后的bridge settle/ACK用于后续账本/下一单，不在此sender字节写入前。 |
| conditional方法差别？ | submitter.rs811明确timestamp_max=None，故实盘sender443–447选普通eth_sendRawTransaction，与工具一致；不能把本批463ms归因conditional检查。 |
| HTTP响应在哪里？ | bytes TLS→socket write/flush后，send_raw投递InFlightTx到单reader并立即返回（sender.rs558–585/connection.rs139–165）；reader在另一线程读响应，未保存逐笔response/accept时间戳。fire-and-forget的返回不等于排序器已接受。 |

T021.B固定11单重算：pipeline_done→④P50 1.893898ms、max2.349783ms；signed→重建journal P50 .486748ms；重建journal→④P50 .091967ms、max.121988ms。它们已在④之前；不能把64.007ms eval、签名/IPC或持锁时长再次加到④→⑤里。注意journal戳是重建代理，.092ms不是纯socket写用时；即使把pipeline后的2.350ms全部算给本地发送尾段，也比365.849ms描述性差小363.499ms。

## 与工具的有效差异和混杂

- AB起点是带限速闸门后的Request.send调用前；响应戳在HTTP status和JSON读完之后（ab.rs1273–1293）；wire-write戳为null。同步HTTP响应P50 SEQ74.655ms，不能与实盘瞬时send_raw return时长比较。
- R2 feed来源为T006 Python独立official-feed collector，完整frame解析边界取monotonic，再解压/解码，offline保留原frame戳；AB在WebSocket.read_message返回后取戳，再识别hash（feed.rs69–91）。均是客户端观测，不是排序器接收时刻；两个WS连接和调度不受控。不能把后续离线解码耗时凭空加到已保留frame戳里，但socket读取调度/积压仍未知。
- AB均21000 gas的EOA零金额自转；R2实际executor交易gas44918–53043、中位47247。call payload/执行工作、相位、block负载、运行时段和客户端请求栈都不同。基于gas差不能推出延迟差，只有未控制混杂。
- 本轮SEQ10/10原trigger qb+1，R2quote还包含此前node日志滞后/评估时间；落quote+N不是④→⑤。R2 pipeline eval64ms影响机会过时，但不直接构成④之后463ms。
- A/B同一receipt块与并发T017旁路feed到达差P50约5.3–5.6ms、max31.373ms；说明不同接收器确有偏差，只能界定此时段，不能拿它替代R2时段实际偏差。

## 源码风险：需修复/测试，尚未证明触发本批延迟

1. connection.rs302–335仅Content-Length framing，缺失默认为0，不处理chunked、不设body上限；如果实际网关用chunked可能残留字节/错误分类。历史HTTP头/body缺失，触发状态UNKNOWN。
2. 单reader跨两连接FIFO，持connection mutex读完整response；read超时检查名义5s但socket read_timeout10s，可能阻塞回包处理/后续写。reader/maintenance竞争与channel send忽略错误是稳健性风险；这些通常影响回包、下一笔或④之前，不可自动解释已write/flush完成的本笔④之后463ms。
3. 旧reader分类匹配hash，缺明确JSON-RPC request id/连接generation绑定；同连接多在途响应、旧连接替换/keepalive交互需要mock证据。R2实际乱序/重传/丢包/HTTP拒绝/接受排队均UNKNOWN。
4. DNS只取一次且maintenance固定addr，无法在长期连接重建时重新选择peer；AB历史peer没录，当前DNS相同不能排除曾有sticky gateway或路由差异。禁止据此自行改节点网络。

## 修复与验收方案（只设计，未改生产）

第一步先把语义补准：保持旧字段兼容，新增真实monotonic `submit_enter / plan_complete / gate_reserve_complete / sign_complete / journal_sync_complete / socket_lock_acquired / request_write_start / request_write_complete / http_headers / rpc_accept_or_error / own_feed_first_seen`，同order/hash/id关联；记录connection slot+generation、重连原因、peer别名、原始长度、HTTP framing、队列深度、采样重传统计。URL/header/key不落日志；接受戳只是网关声明接受，也不能冒充排序器排序戳。缺数据或跨钟都显式UNKNOWN。

第二步候选驱动复用工具已跑通的 reqwest/rustls+ring EndpointClient配置与标准JSON-RPC，进程常驻、一endpoint一client、pool cap1、5s有界timeout、无redirect、response id/hash核验与有限body解析；候选可采用已预批834b5105广播实现，保持默认关闭。**不能直接把阻塞式request.send放进engine热线程**：工具SEQ响应P50约74.7ms，直接同步替换会堵住评估；应预签名数据交给专用发送worker，以bounded队列、原子STOP/permit二次检查、同nonce/hash单次意图与独立响应事件衔接，并记录enqueue/dequeue/write实际戳。不能把enqueue当已发字节，不能在模糊timeout后换nonce重签/重复记单或释放最坏费用。过期/BR令牌不足立即skip，不排队阻塞；保留既有live/STOP/额度/ACK/去重不变量。源码834b5105是候选，不是本轮0a基线性能验证。

第三步在本地mock比较legacy vs候选相同signed bytes、相同payload/响应时序：keep-alive正常/close重建、chunked/length截断、wrong id/hash、旧响应、reader退出/排队超时、持锁竞争、STOP出现在enqueue至write之间、fee/nonce/账本不变、BR<5s立即skip。测队列→write、write→gatewayaccept与feed独立段，不以业务成功标签代替时间证据。生产同机器/同feed双观测的真实对照须另行一级部署批准和用户发送授权，本任务不执行。

现阶段建议保留既有实盘通道作为基线，先加观测后决定迁移；SEQ+EIRA同hash fanout可作为受控候选，BR只在≥5s令牌可用时参与。本次30笔轮流不是fanout-identical验证，现有证据无法承诺迁移节省365.849ms。

## 实际命令与证据

root `PYTHONDONTWRITEBYTECODE=1 python3 ops/t2/node/T027-logs/analyze_ab_and_r2.py` 实际exit0：AB30唯一hash/nonce201–230，三方各10，fee12705378000000，R2固定11逐笔raw返回戳及原own_tx_feed戳一致；nearest-rank与type7同时保存。节点只读receipt核验30次RPC exit0，全部status1；当前根盘63%，P4在位则不做RPC。本轮只有读，无生产写。

三级AGY两次foreground分别300s/180s超时仅PARTIAL，无交付；按协议转Luna写独立输出目录。root逐项核实际SHA/clean与git blob、抽样源码和JSON数值，修正时间戳语义/因果限制，非照抄worker结论。未宣称旧AGY后端已停止；分开目录避免迟到交付冲突。

主要证据：
- [复算脚本](T027-logs/analyze_ab_and_r2.py)、[逐笔JSON](T027-logs/ab-and-r2-analysis.json)、[实际stdout](T027-logs/parent-ab-and-r2-analysis.log)。
- [原A/B记录](T027-logs/ab-user-run-20261008T104423Z.jsonl)、[链上回执核验](T027-logs/ab-node-receipt-validation.json)、[父级结果验收](T027-logs/parent-results-acceptance.json)。
- [源码逐项验收](T027-logs/parent-source-verification.json)、[三级源码审计](T027-logs/source-audit-luna/SOURCE_AUDIT_CN.md)、[机器审计](T027-logs/source-audit-luna/findings.json)。
- T021-logs/A/analysis.json及B/analysis.json、当时node-peer-readonly.log与node-live-binary-readonly.log；冻结T006051321Z，未混后续快照。

T026继续按12:00Z后真实首探、不部署；T017只读常驻保持。
