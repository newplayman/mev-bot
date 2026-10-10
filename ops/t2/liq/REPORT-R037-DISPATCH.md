[DONE] R036对账/短报告已补齐；R037 luna medium40min离线返修已派。
执行器/root/r037_offline_repair，gpt-6-luna medium，唯一writer；实际08:12Z派发，硬截止2026-10-10 08:52Z。
隔离树wt-liq-r037-router-trigger，branch liq/r037-router-trigger，base fab10c35（R036已审SHA5addbc71）。
四项：阻塞reader<=2s正常退出；G018前5池已证路由+swap类selector宽触发/真实R029回放>=2/min；实际发送间隔>=30s/run<=1800；离线canonical receipt/logs池与其他地址竞争归因。
要求provider/main证据完整接线、来源SHA/去重/真实Swap join，触发只称router-selector proxy，实际池事后确认，不伪造池标签或因果bot。
保留ARMED nonce/reserve、UNKNOWN停止零重试、TTL60、陈旧闸门、唯一feed、热路径零RPC/签名/fsync及旧schema兼容；全部fake/offline，不SSH/RPC/feed/key/真钱。
交净scope diff、代码/证据/配置SHA、完整定向测试stdout、机器回放JSON、禁用max20模板与<=25行报告；不新增worker或独立复审，不超过原40min预算。
R036父独立read-only对账0触发/0广播/$0/nonce224/未决0/feed锁已释放，12行REPORT-R036-LIVE.md和T001/R036-CLOSEOUT已落盘。
R036自动报告失效直接原因：等待收尾SSH被remote host关闭exit255，控制器未进入对账；父已补齐，未重启真钱run。
新版本只交一级审，审过后仍需要用户再次确认才运行；R036a授权不自动延伸到R037真钱。
规格T001/R037-OFFLINE-SPEC.md；派发后本轮结束，收到三级完成通知再按SHA/测试/回放判据父验收。
