# V2 canary 对账（2026-10-03，主脑 0927-4）

## 运行
- 04:30:00Z 用户执行 `engine_canary_v2.sh 7200`（先由用户删除 LIVE_STOP）。代码 `~/rh/engine_36736cf`（r20/local2-coverage 36736cf，**保留最终闸门**），venv `live_venv_cc`（coincurve），限额 `live_limits.approved.v2.toml`（sha 23094294…，skip_counts_as_failure=false，window 上限 200），税缓存 `rh_tax_probe_cache.engine.20261003.json`（sha 18188d51…），白名单 `pools_whitelist.20261003w.json`（1117 池）。V2 `0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D`，state `~/rh/live_state_v2`（首跑标记已写）。
- 启动检查 18/18 OK。04:37:4xZ 发出 1 单后 max_orders_reached，exit 0。04:4xZ 主脑重新 touch LIVE_STOP。

## 逐笔对账（RUNBOOK §8）
| 项 | 值 |
|---|---|
| tx | 0x542381b64062630e341fb469063d2c59d24e9b035ee87947c4953aab21abd504，nonce 7 |
| 回执 | status 1，块 78807739，块内 index 1，gasUsed 47,336，effectiveGasPrice 29,904,000，费用 1,415,535,744,000 wei（约 $0.0038） |
| 事件 | V2 合约发出 ArbSkipped（guardIndex 0）→ 结算 `skipped_onchain` |
| 钱包 | 2,760,190,456,878,000 → 2,758,774,921,134,000，差额 = 费用（逐 wei 相等） |
| nonce | latest = pending = 8 |
| Governor | daily_gas_wei_used = 1,415,535,744,000 = 回执费用；consecutive_failures 0（空操作不计连败）；orders_total 1；pending 空 |
| ledger | register → bind_tx → settle 三条齐全，settle gas 与回执一致 |
| submitter | in_flight None，halted None，n_sent 1 |
| V2 合约 | 余额 0，runtime 96759764… 未变 |

## 结论
- V2 实发链路（带守卫 calldata → 链上守卫 → ArbSkipped → 结算记账 → 空操作不计连败）**全部按设计工作**。空操作 47,336 gas，约 $0.0038。
- 延迟：信号/报价块 78807734（闸门在该块 OK_PROFIT）→ 上链 78807739，**晚 5 块**；detect→sign p50 406ms，log→send_raw 232ms，dequeued→send_raw 143ms（n=1，DEGENERATE）。保留闸门的链路太慢，守卫因状态已变而失败——这正是 guard-gate（守卫替代闸门、feed head、gasPrice 缓存）与 durability 要解决的。

# V2 window 对账（2026-10-03，全提速版 engine_3160bf9）
代码 `~/rh/engine_3160bf9`（r20/engine-final3 3160bf9：local2 + v2-guard-replaces-gate on + submitter-head-source provider + gas-price-cache background + durability strict），venv `live_venv_cc`，限额 v2（23094294…），税缓存 20261003（18188d51…），白名单 20261003w（1117 池）。

## window #1（06:08:43Z 启动，`engine_window_v2.sh 60 14400`）
- nonce 8：tx 0x2a749d87…，块 78861067 idx 17，gas 45,596，费用 1,319,183,472,000，skipped_onchain。报价块 78861064 → 落块 +3。
- nonce 9：tx 0x7adbb5e1…，**发送时 5 秒传输超时**（复用闲置 8.5 分钟的排序器长连接）→ submitter halt `transport_error`，引擎 exit 4（06:17Z）。链上核实：该 tx 已在块 78865974 上链，gas 45,356，费用 1,277,678,520,000，skipped_onchain；nonce 推进到 10。资金安全，fail-closed 正确。
- 恢复：主脑写 `~/rh/user_tools/resolve_transport_halt_v2.sh`（核实链上已收录 + nonce 推进后把 halted 改为 in_flight_unresolved_at_start，带备份），用户 06:40Z 执行；下次启动自动对账入账（ledger settle seq 9，gas 与链上一致）。

## window #2（06:43:24Z 启动，同参数；07:08Z 主脑为交接 touch LIVE_STOP，exit 0 kill_file_present）
| nonce | 块 | idx | gas | 费用 wei | 结果 |
|---|---|---|---|---|---|
| 10 | 78889687 | 12 | 45,630 | 1,289,230,020,000 | skipped_onchain |
| 11 | 78891394 | 10 | 45,961 | 1,297,019,420,000 | skipped_onchain |
| 12 | 78891396 | 17 | 45,961 | 1,303,178,194,000 | skipped_onchain |
| 13 | 78892347 | 6 | 47,943 | 1,328,021,100,000 | skipped_onchain |
| 14 | 78893921 | 4 | 48,208 | 1,359,176,352,000 | skipped_onchain |
| 15 | 78894263 | 34 | 46,633 | 1,290,708,174,000 | skipped_onchain |
| 16 | 78894595 | 20 | 47,173 | 1,319,428,810,000 | skipped_onchain |
- 合计费用 9,186,762,070,000 = 钱包差额（2,756,178,059,142,000 → 2,746,991,297,072,000）= Governor daily_gas 增量；nonce 17；unresolved []；submitter in_flight/halted 为空；V2 合约余额 0。
- 延迟（n=7）：log_arrival→send_raw p50 79ms / p90 295ms；dequeued→send_raw p50 55ms / p90 128ms；log→order_built p50 6.7ms。抽样 2 单落块均为报价块 +3。

## V2 累计（canary + window #1 + #2）
- 10 单全部 skipped_onchain（链上守卫失败空操作），gas 合计 13,199,159,806,000 wei（≈ $0.035），V2 Governor：consecutive_failures 0，orders_total 10，cumulative_loss $0.03535。
- 会话总资金变化：2,866,293,455,478,000 → 2,746,991,297,072,000 = V2 部署 106,102,998,600,000 + V2 10 单 gas 13,199,159,806,000（逐 wei 相等）。
