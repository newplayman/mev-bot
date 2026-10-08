[DONE] T-007 OP 74-pair 近30日首版覆盖检查点，冻结快照时间 2026-10-08T21:57:34Z。
窗口固定为 2026-09-08T21:13:55Z–2026-10-08T21:13:55Z（OP head 157947629，hash 0x826f…780ba）。
机会证据：去重后 1,190 个 Swap event / 1,175 笔独立 tx；15 笔跨 pair tx，占 tx 1.28%。
覆盖：36 pair 分页到达窗口下界；只有2 pair有cutoff后日志，23 pair最新可见日志在窗内，12 pair早于窗口，37空页未证。
利润：日志可证明事件与批量调用形态，不能单独证明 tx.from、完整现金流或净利润；费用后净利仍未知。

本版只回答“现有免费 Blockscout PRO 分页能覆盖到哪里”，不把所有地址空页解释成30天无活动。冻结 cutoff 保持不变，完整 freeze 尝试及 request IDs 在外置 `freeze_attempt_history.json` 和共享 RpcPool ledger 中。首轮较早的 freeze raw 被后一次同名 freeze 文件覆盖，覆盖事实已记录；其两个 head/header 请求仍保留在 ledger 并计入本任务公共请求预算。

| 指标 | 本快照结果 |
|---|---:|
| pair inventory / 已请求首页 | 74 / 74 |
| PRO 页面 | 88 个已保存 raw page；89 次 address-log attempt（含1次成功但本地序列化失败、1次显式恢复） |
| 外置数据目录占用 | 冻结快照时 12,322,166 bytes；本次本地刷新为 12,563,698 bytes；预算上限 200 MB |
| 窗内原始匹配日志 / event-key 去重后 | 1,240 / 1,190；50条重复来自WETH/WETH来源重叠，canonical payload冲突0 |
| 独立 tx / 多 pair tx | 1,175 / 15（1.28%）；30条 event 属于多 pair tx（2.52%） |
| 时间覆盖 | 31个UTC日期；首尾日为部分日，逐日计数见外置 CSV |
| pair状态 | 36 `boundary_reached`，1 `r009_overlap_reached`，37 `empty_page_unproven`，无活动分页游标；全局Blockscout indexed-head未证明 |

固定窗口、每个 pair/page 的 raw 摘要、request/attempt IDs、事件逐日统计、event key 去重与地址状态表保存在外置：

- 冻结摘要：`/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/coverage_summary_checkpoint_20261008T215734922595+0000.json`
- 冻结逐日表：`/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/daily_swap_counts_utc_checkpoint_20261008T215734922595+0000.csv`
- 冻结采集状态：`/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/scan_state_checkpoint_20261008T215734922595+0000.json`
- 可刷新的当前摘要：`/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/coverage_summary_r012.json`
- `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/raw-pages/`
- `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/scan_state.json`
- `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/freeze_attempt_history.json`

PRO 的37个 `items=[]` 响应没有分页游标；没有索引头或完整区间证据时，它们只表示本次响应为空，不足以判定对应30天没有成交。36个 `boundary_reached` 表示向前分页已越过窗口下界，不自动证明该地址索引已赶上冻结cutoff：23个地址的最新可见日志落在窗内，12个地址的最新可见日志早于窗口，另有2个地址返回了晚于cutoff的日志。Blockscout未提供这次查询可用的全局indexed-head证据。8个高活动 pair 的后续页均读至最早 timestamp 越过窗口起点；页面原始块范围和cursor逐页留存。公开 RPC 对 WETH/WETH pair 的 block 157940999 做单块抽核，OP PublicNode 返回1条，和 PRO 按 address、blockHash、txHash、logIndex、topics、data 规范化后完全一致（request `8b9d84faa8b94ebc8c47168604f5af6c`）；此单点匹配不能替代其余73地址的双源覆盖证明。

WETH/WETH 复用 R009 的801条旧事件，不重拉历史页。新 PRO page1 的50条日志全部与旧R009首页面事件重合，最新可见日志仍为 block 157940999 / 2026-10-08T17:32:55Z，比冻结cutoff早3小时41分。`r009_overlap_reached` 只表示同一历史段按 blockHash/txHash/index 对齐，不表示补到冻结head；cutoff之后是否有成交或Blockscout索引是否滞后仍未知。组合旧样本和新页后，e288在窗内有120条唯一事件（新页50条均与旧事件重合）。inventory内可确认3个同币pair，均为WETH/WETH：`0x294a…02c7` 有9条窗内唯一事件、`0x64a3…d315` 没有窗内唯一事件且最新可见日志早于窗口、`0xe288…698c` 有120条窗内唯一事件；pair级明细以冻结JSON为准。

数据只含 TPDA `SwappedExactAmountOut` logs。decoded sender/receiver 是事件字段，不等于交易发起账户；本版未对全部 tx 拉 receipt/transaction，因此执行者集中度和 per-tx gas/L1/operator fee、余额/残余库存、完整收入与净利润均未知。`amountOut - amountIn` 不作为盈亏。15笔跨pair tx 仅是当前已覆盖日志样本中的批量调用比例，不外推到37个空页未证的地址。

统一请求台账：`/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`。本任务 PRO 计数由 `scan_state.json` 记录；最新共享 credit 状态快照剩余87,250（与T005等任务共用，不归因为本任务消耗）。OP PublicNode在本任务尝试窗口共观察到16个begin（包含两轮freeze的head/header/health检查与1次单块`eth_getLogs`）；本版未使用Alchemy。未触达600 PRO页、50公共begin、200 MB上限，也无三连失败。所有当前cursor已耗尽；37空响应无游标，若需将其升级为完整30日无成交结论，需另有已授权、能证明索引范围的来源。

复现命令：

```bash
python3 research/base/scan_op_recent30d_r012.py --batch-pages 1
python3 research/base/summarize_op_recent30d_r012.py
python3 research/base/crosscheck_op_sample_r012.py --recompute-existing
python3 -m pytest -q tests/research_base/test_t007_op_coverage_summary.py
```

本次实际复核输出：`py_compile` 成功；pytest 为 `3 passed in 0.01s`；无待处理游标的采集命令输出 `{"consecutive_failures": 0, "first_pages_done": 74, "page_attempts": 89, "pages": 88, "pairs_needing_more_pages": 0, "raw_data_bytes": 12563698, "stop_reason": "all_addresses_at_window_boundary_or_incomplete_status"}`；本地摘要刷新输出 `{"conflicts": 0, "duplicates": 50, "multi_pair_tx": 15, "page_count": 88, "window_unique_events": 1190, "window_unique_tx": 1175}`。采集命令在本检查点没有待处理游标，仅刷新本地状态，不会发 API 请求。页采集脚本已用 `cursor_repeats` 阻止重复cursor；数据摘要以 `(pair,txHash,logIndex)` 去重，比较 payload 时另核 blockHash/topics/data。测试：`test_event_key_normalizes_hex_and_decimal_log_indexes`、`test_summary_deduplicates_overlap_but_preserves_cross_pair_transaction`、`test_repeated_cursor_guard_is_order_independent_and_does_not_flag_new_cursor`（3 passed）。T006 原监控 PID 81174 仍在运行，本任务未停止或重启。
