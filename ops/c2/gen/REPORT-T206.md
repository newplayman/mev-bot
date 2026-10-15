[ESCALATE] T206 用户授权单次试跑已先只读重核；暂停state schema不符，遵约未启动，新增0CU/$0。

2026-10-15T10:28Z。授权已登记为用户10:22:24原话，仅observer/max_paid_cu20000/600+600s/日1.9M CU与$.57/月$10；不动S0/S1/钱包。不再请求同一动作授权，但发现不符后按用户明确停止条件不启动。
- 新机10:24:30Z只读paid核：5模块SHA全部等T203；profile8719379b/provider drpc_paid/enabled true/rates3.4/1.4/proof匹配；原账seq880/SHA bf2c94a82cb671da0d3ab7c44b2d7d4aee2db5e0f2c75e2cd75e22da30c40960/anchor821有效。
- 今日dayCU0/$0；当月与累计paid$.002196，本地预存余额估算$9.997804（非提供商实时余额）；方法剩余H21600/G21610/B51790，日CU余1.9M；key/socket hook0。只读核未构造producer、未扣账。
- 首个明确不符：/home/ubuntu/base/c112/run_7d/runtime/gate.json SHAaf1d2001顶层只有active_endpoint_idx/active_alias/endpoints/hourly_counts/key2_cu_spent_this_task/updated_at_utc，不存在endpoint_pauses与last_endpoint_dispatch字典；冻结8dfa _pause_state同时要求两文件该schema，必会paused_dispatch_state_unknown:gate拒。host /tmp/c112_host_rate_limiter.json两字典存在。未把缺字段视为暂停0。
- cursor52599934/gaps8保持旧值；旧209868/209869均不活。精确argv重核10:25:39Z observer列表空，S0 3696337 hash9c0a481100367a6b3c407a294007210e160412dbd8faf3439b9e08a498510ef0仍在。第一次broad cmdline自身预检1311283误匹配不采信，已用PID-EXACT-ARGS纠正，不报新增observerPID。
- 没进入apply/monitor、没发链RPC、没新PID/改cursor/写gap/生产文件，新增CU0/$0；R5最后209/300余91、24封存不动。未完成其余全部前置（S1/U26D当前保护身份等），不冒称全PASS。单次试跑未实际开始，不自行复用该批准去跑新SHA/修scope。
- 原证DATA/observer-authorized-trial-precheck-b9ozcumr/{PRECHECK-EXEC.json,PRECHECK.json,PID-EXACT-ARGS.json,ROOT-NOT-STARTED-T206.json}。
- 必须另裁暂停schema兼容范围；没有修改/重开冻结controller。继续零RPC离线诊断：agy medium75840/supervisor75831，10:27:41Z起210s，OUT DATA/observer-native-pause-schema-diag-diwl2ede，仅native/host字段映射、物理与逻辑计数证据、≤10行文字scope/反例计划。不得写补丁/部署/开跑；结束回报一级决定。
- ROOT已核冻结producer _persist_state:323–347本来就写endpoints[alias].backoff_until/total_requests，非两顶层字典。现controller publichead仅blockNumber/真实头timestamp未知也在既有审查中保留，不暗加RPC或放宽head6s。
- RH第一/Base第二、本线单槽，不占RH；本次已授权准备执行未因等一级空等，按用户不符即停条款收口生产部分。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
