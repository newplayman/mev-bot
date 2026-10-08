[DONE] T-007 首版离线反事实分析
结论：OP WETH/WETH pair冻结30日窗口已有120条事件，但本地日志尾至block 157940999、冻结头157947629；120条均未见三档目标的实际毛差。
机会证据：现有297/801笔详情中，窗口内覆盖8条、严格sender/fee完整4条；三档静态条件与已证严格计入额均为0。
下一步：继续有限只读影子验证；R-010详情全量后重算，再接入T-003b 74-pair分页；factory清单含3个WETH/WETH pair，其余71个输出资产尚未定价。
待批：无；本轮没有链上/PRO 请求。

验证命令与输出：

```text
$ PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. pytest -q tests/research_base/test_analyze_op_t007.py
....                                                                     [100%]
4 passed in 0.01s

$ PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 research/base/analyze_op_t007.py
captured_utc=2026-10-08T21:17:22.130767+00:00
cutoff_utc_wall_clock=2026-09-08T21:13:55Z; denominator_days=30
window_end=2026-10-08T21:13:55Z; end_block=157947629
observed_pair_logs_total=801; recent_pair_log_events=120; latest_pair_event_block=157940999; coverage=incomplete
all_captured_R010_details=298/801; recent_detail_count=8; recent_strict_sender_fee_rows=4
each target (0.0001/0.0003/0.001 WETH): observed event gross>=X=0/120; strict sender+fee rows=4; static_condition_count=0; X*count/30=WETH/day scenario=0; verified_strict_count=0; strategy_daily_net_lower_bound=null
```

证据文件：外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/T-007/op_t007_interim.json`；原始事件和交易详情位于 T-003b/OP-r009、OP-r010。分析显式纳入当时已抓取的298条详情，剩余503条尚未完成；日志尾段未覆盖冻结头，因此120条是部分窗口下界，除以30只作固定分母观察。T004离线factory清单记载74个pair中3个WETH/WETH、71个WETH→非WETH；异币输出资产未定价，不能直接做raw差。零费实际事件毛差诊断只用于辨别样本是否连毛差都不足，非利润上界。原R-010均匀50样本跨越2026年3月至10月，其净proxy中位数不代表最近30日；窗口内120条已知毛差均低于最小目标。条件计数乘X/30只是假设每个独立事件可重复获得X的情景，不模拟前一成交对价格/库存的改变。严格数要求阈值前至少两个实测区块及对应lot source cap；当前证据缺失，因此计入额0而不是策略收益保证。继续有限只读影子验证，当前不支持实现/放行策略。PoolTogether官方helper需V3换路并支付gas，WETH/WETH至少需中间资产双跳，手续费、滑点与OP helper部署/成功receipt未确认。
