[ESCALATE] S0 P0首轮REJECT-1：方向可保留，但物理请求漏计/403停同仓/损坏账本failopen；不部署不重启。

- medium91512与guard92223已退出；三级43tests/1.417s/OK只能作为其输出，二级另跑真实对象反例，不把mock的logical计数当HTTP硬预算。
- DATA/s0-p0-progress-20261013/parent-review/counterexamples.json：RoundBudgetedRpc limit=1，主端点525后免费回退成功；实际super.request调用2次，但row_accounted=1、hour_accounted=1。真实120/2400上限会被轮换突破。
- 同文件：hourly_requests.json损坏为`{`后gate仍返回0x1；get_persisted_hourly_requests/record_hourly_request与调用方吞错误重置成空，无法证明重启预算未逃逸。
- parent-review/archive-counterexample.json：实际candidate_loop+HTTP403 GateTrip，exit3/offset0/HB gate_tripped/UNKNOWN文件不存在。生产无max_iterations时会600s后继续同仓，archive403仍可能重现卡批。
- 逐仓120仍reset_round_budget放在每次报价入口；429/hourly暂停后重进同input可能重新获得120，跨重启同仓累计未证。
- 新测试test_s0_p0_progress.py:58引入shutil.rmtree，违反禁止删除；未跑该重复fixture清理路径。部分实测写共享guard也须隔离DATA。
- UNKNOWN append到pricer_cache后推进是正确方向，但save_offset仍无fsync；需确认UNKNOWN先durable再提交，不能仅内存已写。
- 已冻结五候选文件及test至parent-review/r1-source/，SHA复核manifest.json；未合ART/生产。生产原offset已到338行EOF，旧未完成批处理仍UNKNOWN，不倒退。
- 同任务首medium质量失败一次，按PROTOCOL升agy high做R2；保留原P0范围，非第三轮。修后原一级16:12Z S0管线预授权持续；16:46:40Z保守预算窗口及STOP规程保持。
