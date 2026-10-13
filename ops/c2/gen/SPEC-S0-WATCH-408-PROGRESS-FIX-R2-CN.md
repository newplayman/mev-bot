unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级agy gemini-3.8-flash-high，同任务首medium31554质量失败1次，第二质量轮，不派下级/不第三同spec。deadline2026-10-13T19:50Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-watch-408-diag-20261013
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-watch-408-progress-fix-20261013/r2
先读上层SPEC_CN.md、parent-review/counterexamples.json/manifest.json。首6tests/0.041s二级过，报告120/3.12s全回归无完整stdout/exit，不能当交付真证。
首质量失败：真实watch loop消费者面对3完全相同quote_block1/no_route_quote/amountNone/routeNone行，watch_size1→coverage3.0，写正式cache，假成功。首test只旧cache不提高coverage，未测新partial混坏/旧/重复行。不能用mock句或临时夹具当真实生产成功。
只local/mock，不SSH/RPC/联网/生产启停/钱包key2/签发/删除/提交，RSS<300MiB/TMP外置。仅route_quote_producer.py/multicall_batch.py/watchlist_precompute.py及必要research tests，不改host_rpc_guard.py（生产29ee12f9已换source9204...）、S1最终15文件/配置/budget冻结不动；另medium63359只诊断真实947s gate等待不改这里。候选代码不扩重构。
必要同scope修复：
1. partial rows成功性/完整性/时序：必须已完成current head/state_block报价、quote_status quoted、关键金额/route/market身份schema完整且有限合法。独立(mid,borrower)去重，只有当前watch集合里的成功rows才进coverage，0<=coverage<=1。UNKNOWN/no_route/stale/半行坏JSON留诊断但不冒作成功，不让旧/坏行覆盖已有有效cache。用可验证head来自本轮rpc/state而不是信任row自己宣称；真实cache写失败不声称已持久成功。
2. 408 skip-group后HB不能只ok隐藏异常，应有partial_timeout/stop_reason/unknown_groups统计、coverage仅真正成功份额；429仍dual pause600s/立即停止后续请求，partial落盘不清/绕ban；正常budgetstop留rows但不得漏计物理attempt。不要只测试另一个mock gate抛429，就宣称原pipeline后续0dispatch。
3. execute_multicall3 size与batch界：hard<=50即使显式batch_size>50；测真实客户端实际JSON(含id长度/字段)HTTP<=20KiB，不能仅id1估计称完全精确。单call超界UNKNOWN/0HTTP，顺序完整性失败不当正常解码；408有界split不重发已成功子包。state precompute fallback当前除GateTrip外会整个pb.collect_state：新增RpcTimeout若掉进fallback，不能重发已成功state子包或烧逐仓无限，给真实层次反例；未知部分可退出本轮UNKNOWN，不伪建完整state。
4. 当前生产新候选line339在19:00:47也因原GateTrip408停，rowbudget5/offset未退。你新增RpcTimeout继承RpcFailure是否触发现s0_candidate_loop UNKNOWN持久+offset推进必须通过真实run_loop入口mock验证（源码isinstance RpcFailure已有分支，不先改candidate源码）。若不足，明确局限报，不自行改sender/额外第三任务。至少包含本行408后下一行仍能处理/坏budget不会推进、nonce/资金代码未参与。
5. 专题+原P0/quote相关回归完整stdout/exit，至少450/120/2400原budget物理请求入口test，别把cap5或手工round_requests+=当上述所有PASS。测试Timeout不使用真实外网，fixtures全保留，不TemporaryDirectory删除/unlink/rmtree；原测试如需运行用持久KeepDir，不要执行删目录。
交REPORT<=40行、SHA/blob/diff、完整tests stdout/exit、二级反例翻转JSON、真实入口mock cache/HB/request ledger(只汇总不把大calldata整段打印)；标已证/UNKNOWN与可审S0部署文件范围。三级不部署，不给予READY证书。原2质量轮纪律照旧，第二仍不足如实部分收口。
