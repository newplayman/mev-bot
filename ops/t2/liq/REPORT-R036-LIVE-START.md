[DONE] R036a已按授权启动；真钱窗口与自动只读收尾正在进行，尚未完成20次报告。
审过超时补丁合入fab10c35；runner SHA256 5addbc717265df08e67d04a103e162cb3c4c03f0991e794d26ffdd7e8c52fe08，Ohio全部依赖SHA PASS。
配置刷新链上nonce与ETH/USD后SHA256 9d3c38c9be23a931d2034a4fd303365069eb34f3312ceea183fccd38e7d77eaa；目标/路由/gas/钱包/max20不变，旧caf3551f价格已过期不能复用。
2026-10-10 06:26:29Z重新PREFLIGHT_PASS，key_opened=false，chain4663，latest=pending=224。
预算历史当日upper$0.0058315348815030010/累计upper$0.0256833362808269390；20笔worst reserve upper$0.1975335120，日$1/累计$3内。
06:26:58.486184Z启动外层PID205782；max20/run5400/外层5460，窗口预计最晚约07:58Z结束外层。
运行目录 /home/ubuntu/ohio_research/r035-trigger/run-20261010T044056Z，独立journal-r036-live.jsonl / journal-r036-live.jsonl.results.json；收尾复制同字节results-r036.json供归档。
启动前确认0其他feed进程/连接、统一flock可取；运行期间唯一feed由runner持有。
supervisor每50ms检查资金status UNKNOWN，仅终止本次进程组，不重试、不释放nonce；到5460秒由外层timeout终止。
本线抽查运行未退出，SIGNED/ARMED3次、未发discard2次、当前nonce224，尚未见SEND_START/SETTLED/UNKNOWN；这是当时快照。
收尾控制器已在本机有界启动：等live-exit→只读canonical自转范围/gas/余额/nonce/journal未决→真实Swap竞争代理→各段分位数与stale/fsync统计。
自动产物 ops/t2/liq/REPORT-R036-LIVE.md（≤25行）和T001/R036-LIVE-EVIDENCE/；完成或收尾错误均自动t2-notify一级，未设cron/生产服务。
竞争代理按触发后256块内首个同池canonical V3 Swap，不推因果；触发若无法证明trigger_tx/bot_tx角色明确写未知。
启动/预飞/SHA与执行收尾脚本证据 T001/R036-LIVE-START/；真实结果以最终journal/results/canonical对账为准。
