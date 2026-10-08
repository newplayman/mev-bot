[DONE] T-007 首版离线反事实分析
结论：OP WETH/WETH pair 冻结30日窗口已捕获120条，但本地日志止于block 157940999，冻结头为157947629；窗口尾段缺失。详情覆盖8条，其中4条严格sender/fee完整。
机会证据：三档目标净额的已捕获静态条件计数均为0；已证严格计入额为0，策略日净收益下限不可识别，真实策略可能亏损。
下一步：R-010 801详情完成后重算；接入 T-003b 74-pair 分页结果报告覆盖和缺口。
待批：无；本轮没有链上/PRO 请求。

验证命令与输出：

```text
$ PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. pytest -q tests/research_base/test_analyze_op_t007.py
..                                                                       [100%]
2 passed in 0.01s

$ PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 research/base/analyze_op_t007.py
captured_utc=2026-10-08T21:15:36.184506+00:00
cutoff_utc_wall_clock=2026-09-08T21:13:55Z; denominator_days=30
window_end=2026-10-08T21:13:55Z; end_block=157947629
observed_pair_logs_total=801; recent_pair_log_events=120; recent_detail_count=8; latest_pair_event_block=157940999; coverage=incomplete
each target (0.0001/0.0003/0.001 WETH): strict sender+fee rows=4; conditional_static_event_count=0; verified_strict_count=0; strategy_daily_net_lower_bound=null
```

证据文件：外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/T-007/op_t007_interim.json`；原始事件和已获交易详情位于 T-003b/OP-r009、OP-r010。日志尾段未覆盖冻结头，因此120条是部分窗口下界；不将分母除法解释成完整事件频次。R-010详情仍在采集，首版不把50条时间分层样本外推。严格数要求阈值前至少两个实测区块及对应lot source cap；当前证据缺失，因此计入额为0而不是策略收益保证。PoolTogether官方helper需V3换路并支付gas，WETH/WETH至少需中间资产双跳，手续费、滑点与OP helper部署/成功receipt未确认。
