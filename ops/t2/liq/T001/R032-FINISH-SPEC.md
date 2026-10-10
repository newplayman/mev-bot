TASK R032 用户一级00:20Z明确luna medium 30min收尾（资金路径），新独立树CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r032-finish branch liq/r032-finish，基线17c883f8（R031 provider局部一级接受）。先读本树REPORT-R031.md、r028_feed_provider.py/r028_trigger_runner.py/r028_phase2.py/r028_funds_path.py与相关tests。根已复制已审R018 tools/feed_recorder.py@9c559088到本树未提交输入，SHA38d55217bc4e8f95085f846b8e2933011d82b0aef83b2f03b0fc399abdee5c27；旧基线内feed客户端未修，不用旧版，最终diff要纳入这份已审源。
一级R032明确澄清且用户本会话原文授权：runner进程允许持有全机器唯一feed连接，连接数限制不是Nitro进程限制。旧协议时间禁连条款被R028/R029/R032本会话用户指令覆盖，根已更新权限矩阵，不能再以文件旧限制留下main无运行路径。此任务实现真实路径但只执行offline/fake：禁止真实feed/HTTP/RPC/SSH/key读取/真钱签名广播、不能碰18.191.158.48/家路由/节点~/rh/production/systemd/cron/路由。秘密仅引用路径不得打印env/token/key，不删除rm/reset/forcepush，不改他人分支或合根。tmp/cache/测试产物全外置。
只收尾这五项与必要回归，不能重构无关代码：
1 main的live路径真正build_feed_runner，provider.connect→runner.run→finally provider.close，adapter也关闭。不再JSONL/file poll或子进程，无provider无条件拒绝占位。生产main所有配置/预算/预飞SHA闸门保留，默认off；fake测试直接调用main全路径，以fakeclient/transport/signer替代真实IO，不能另接口旁路冒充。connect失败无发送NOT_SENT_DISCARDED，无nonce锁；实际broadcast后UNKNOWN即停，不重试/释放。
2 默认且配置统一锁 /home/ubuntu/ohio_research/liq-feed.lock 或等价Ohio home路径，flock复用已审feed_recorder acquire_feed_lock与已有连接检查（不得多个不同锁）；fake可注入测试临时锁，不运行真实socket。4xx立即停，其他重连>=60s且有界3次。close必须释放flock不删文件，异常finally同样处理。
3 R028 main一律自己的AppendOnlyJournal，独立R028文件/UTC时间戳/按日预算，不能再构建R011 SafetyJournal。独立journal reducer识别NOT_SENT_DISCARDED无未决nonce/reserve，保留历史R011仅只读carry-in对账，不改R011源码。未签/签后未发NOT_SENT_DISCARDED；实际send_attempt后未知UNKNOWN锁nonce。已settled后provider错误不伪造同nonce UNKNOWN。
4 配置模板写trusted_router_selectors+target_pool，唯一probe EOA/key路径，canonical/routes沿已审R011C/BR6s；max_triggers默认5、独立journal/carry-in证据/报价文件路径可模板占位但不让伪证据通过。选择真实router+selector基于外置阶段2 /Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/R029-phase2 的feedraw/summary/rpc_raw，完全离线。按真实signed交易to+input前4byte+calldata中目标池出现的次数聚合，唯一tx去重，选命中最多且可信池/WETHUSDG等registry有依据；报告top候选/n/来源SHA/block或tx样本/选择依据，不能编造地址selector/次数，不把calldata恰有地址等同真实成功swap。若无足够匹配明确UNKNOWN failclosed配置，不造PASS。代码/provider和配置的字段名一致，CLI默认/target_pool_evidence一致且可实际运行，不重复要求未知字段。附偏差：calldata中出现池地址的匹配漏掉不带池地址V2/V3路由调用，仅触发采样代理，不影响冒烟而不能称完整市场流量。大扫描只本地外置，无新网络采集。
5 next_event同帧命中后缓存剩余交易（包含后续多个messages/seq）供后续next_event；不得读新frame前丢尾。保留每个event同一frame真实recv_ns/seq/txhash及decode/match timing。不把一个frame共享时间戳后生成时间当到达；无目标剩余tx也正确遍历。避免重复触发已消费event/重复签发。
测试至少main fake E2E recv→批次解码→calldata匹配→fake send→fakecanonicalreceipt→SETTLED；同帧2目标tx连续两次next_event且read_frame只调用1次、next_event遇无目标交易跳过保序；flock与阶段2同路径互斥/异常释放；独立journal重启NOT_SENT_DISCARDED无reserve且UNKNOWN仍锁；mainconnect/解码/预算失败无发记录NOT_SENT_DISCARDED且key/sign次数符合阶段；已有37R028/48R011回归按修改影响跑，保留原stdout。fake不得连外网，也不得读取真实key。每一个PASS必须具体stdout/测试名，fake通过不得称现场预飞PASS。
30min硬预算，截止后停止交已有成果，不扩预算/常驻模型等待。交冻commit+clean，每个runner/provider/decoder/feedclient/config SHA、原测试stdout、<=20行REPORT-R032.md；完整相对17c增量diff（不要把patch自身纳入生成diff递归）以及相对本线未合代码列表，供一级审。可以准备预飞与5触发命令但不执行，标审过后才运行；命令不含秘密，仅文件引用。完成notify根 [DONE]/[BLOCKED]中文<=400字，根有现成t2-notify绝对路径 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify；不等待批准，不合根不冒烟。
反造假三条禁令（原文）：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
