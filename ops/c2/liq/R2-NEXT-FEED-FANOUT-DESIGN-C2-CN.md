# Producer 本地扇出：供用户醒后决定的设计稿

当前状态：NOT_IMPLEMENTED / NOT_RUNNING。今晚保持原 producer、录制与 feedguard；此稿不授权重启或连接。

现有段文件摘要可保留原接收时间、tx hash、seq/ordinal，但缺 boot/epoch、完整帧基数与实际候选。只读追读无法补回已丢弃字段；可见延迟、封口等待和覆盖均 UNKNOWN。在现有可信 admission 合同下不能认定节点臂新增新鲜净正机会。

拟由唯一 upstream owner 向两个本地消费者分发同一不可变完整帧：原 recorder 与影子 subscriber。帧载 boot/source/owner/epoch/seq、原 recv mono、完整 tx 列表/基数、heartbeat、drop、队列龄；不另接 upstream。原 recorder 仍优先，影子有界队列满时只丢影子并标无法观察，不背压原 owner。

V2 实际 discovery 单独写 candidate_seen（版本、ID、两池/资产/amountIn、借款币与保护条件、canonical block/hash、exact tx/ordinal cause）。影子双 quote 用同候选，记两端可用块末状态及结束 mono。UNKNOWN 不算 remote 失败；仅 node 已证 fresh/economic positive 且 remote 已证无法成交才计增量。

零改动延迟测量若另行开展：同机同 boot 的首次完整行 observed_mono 减原 recv_mono；保存段名/offset/首次观测，分开原 owner backlog、gzip 可见等待与消费者 queue。封口段仅回放，不能重打当前 recv 当实时；缺完整 frame/heartbeat 的区间仍无法观察。当前没有这项实测值。

一次受控重启的实际风险：停旧连接至新连接间会产生观测缺口；重连可能计入主机 IP 预算或触发退避；producer/schema 改动可能使 recorder 拒帧；分发锁或磁盘写入可能放大积压。不能承诺零间断。用户决定后须指定执行窗口、允许重连次数与总预算，保存原 binary/config SHA、当前段/lease/锁持有者和 gap-journal 边界；不获取或释放已有生产锁，不触钱包或 LIVE。

拟验收：先离线真实录制 golden 与断帧/满队列拒例，确认 shadow 零发送、LIVE关、默认 fanout 关；批准后由指定执行窗口做一次受控切换，验证唯一 feed/lease、原 recorder 持续写、drop/queue/health 行可核，所有切换缺口入“无法观察”。跨进程 RPC 主机预算需共享账本或唯一调度器，现 prepared CLI 的进程内2/s不等价。

回滚设计：fanout 必须提供本地运行期开关，异常时停止影子订阅并关闭 fanout，保留原 owner→recorder路径与已有 upstream，不通过重启规避退避。旧 binary/config 只留存，不删除证据。若修复必须再次重启或新连 upstream，超出这“一次切换”的范围，留用户另定；不自动第二次重启。
