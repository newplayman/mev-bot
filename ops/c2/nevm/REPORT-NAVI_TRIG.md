# NAVI_TRIG 验收+部署（c2-nevm,2026-10-11T18:40:48Z）：ACCEPTED,已部署至 11/30
- agy flash-high;分支 c2nevm/nk-navi 20eaf413。二级复测:离线 5 测试 OK;脚本无 os.environ/删除/subprocess/socket;U26D 真实 API 实跑 2026-10-07 -> NOT_TRIGGERED cashflow $800.93(nk3 表 $805.47,偏差 0.6%,耗时 34s);agy 自报 10/08 TRIGGERED $49,274.50(表 $49,180.49,0.19%)、10/05 NOT_TRIGGERED $-9.21(表 $-9.17)。09/21(230 笔,表 $12,571.63)二级复核跑仍在后台,结果出来补记(不影响部署)。
- 部署:代码在 U26D ~/mev-research/nevm/navi_trig/nk_trigger;Mac 调度脚本 ops/c2/nevm/NAVI_TRIG/runtime/navi_trigger_daily.sh(PID 见 pgrep),每日 07:10Z 取前一完整 UTC 日,ssh u26d 以 nice 10 单并发运行,TRIGGERED -> [DONE] 通知,非 TRIGGERED/NOT_TRIGGERED(含 GATE_STOP)-> [BLOCKED];日志 runtime/daily.log;截止 2026-11-30。预算:每日约 50–100 请求,≤0.5rps,无付费端点。
- 触发后动作(C-002 裁决):取回 TRIGGERED.json(赢家/top3 单笔/gas 倍数分布),二级整理成 \[DONE\] 报一级。未改动既有 Sui count 触发器(它的 >200 笔条件对 NAVI 无效,仅作 Suilend 辅助)。
- 局限:调度是 Mac 睡眠进程,Mac 重启即失;重启后需重挂(命令:nohup bash ops/c2/nevm/NAVI_TRIG/runtime/navi_trigger_daily.sh &)。

- 补记 2026-10-11T18:49:02Z:09/21(230 笔)二级本机真实 API 复核 -> TRIGGERED cashflow \$12,669.33(日表 \$12,571.63,偏差 0.78%),三日(10/07 未触发 \$800.93、09/21 触发)与日表一致,验收完成。
