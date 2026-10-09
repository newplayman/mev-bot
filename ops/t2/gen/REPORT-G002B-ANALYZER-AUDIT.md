[ESCALATE] G-002b analyzer 隔离夹具核验

- 只读调用源码：`wt-gen-g002-fix/tools/onchain_research/gen_g002b_analyze.py` SHA-256 `e8bb2d33d72a4cc81714cbdac360a4b2be801a188c0fba895547a49f1596b7fb`，基于 commit `584376d4`；fixture/output 全在外置 `.../gen/g002b/analyzer_audit/fixture_20261009T115351712312Z/`。
- 两个不同 token 地址同 symbol SAME，quote $2/$4；Alice token A `+100000000000000000007` raw、token B `-5000000000000000000` raw，输出价内 delta `$180.000000000000000014`，负值按各自地址/decimals/quote扣减，无symbol碰撞。
- 20位以上 raw 精确保留；两重叠叶窗共5条raw log输出4条唯一；self-transfer raw 777 的日delta为0、gross in/out各777且 active=true。
- 未定价 token C `-9000000000000000000` 保留于资产/`unpriced_assets`；summary写明 unpriced legs omitted、incomplete/not profit。
- 7日窗口仅覆盖5块：输出 `covered_blocks=5,total_blocks=7,full_window_complete=false,gap_ranges=[[105,106]]`。已覆盖无转账日为 `active=false, USD=0`。
- **BUG**：未覆盖日期 2026-10-06/07 同样输出 `active=false,USD=0,empty deltas`，与完整覆盖的零事件日不可区分；`daily_partition_complete=true`仅表示UTC边界连续，不表示RPC数据覆盖完整。
- 日价内delta逐日合计 `$180.000000000000000014`，与窗口汇总相等；但gap日期零值是漏数伪零，不能当作观测结果。
- 修复建议：逐日由 covered block union 计算覆盖数/完整性；未完整覆盖日将 `active` 与净额标为 UNKNOWN/null，或显式附 `day_coverage_complete=false`，禁止归为inactive zero。
- 无RPC、无源码修改。fixture JSON/输出可复核：`run/manifest.jsonl`、`daily.json`、`out/analysis.json`。
- 后续已解决：worker1b9ff464合入b332e6ed；二级2项日分区/覆盖抽测通过，并实际复跑同夹具：gap日期active/USD=null、active_days=null、价内180.000000000000000014；输出root_verified_20261009T115752992482Z。本首标签保留首次审计历史。
