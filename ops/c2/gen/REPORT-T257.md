[DONE] T257 T254远端原件取回及费用纠正（指定getter原证30/30；完整准入仍UNKNOWN）

- 2026-10-15T21:07:11.681807+00:00：worker62708在1201.5s截止被停，本地未交REPORT/COST/raw；root只读新机发现实际采集已在20:57:41完成，精确采集进程无残留。保留远端目录collection-t254-20261016T0452Z，仅取回665600B tar到新目录，不重跑/不删除。
- 固定B52654112，head52654113，30/30批准eligible市场，物理275=eth_call274+head1，HTTP200 275/275、RPC error0。root全部raw bytes/SHA/id/selector/to/tag逐项核过；30单scale+官方vault/four-feed mulDiv整数floor重算price差额全0。所有双侧vault实际均为0且sample1原证齐，assets1是此合约分支语义，不是伪造RPC返回。
- 账本真实seq1109→1384，原前缀字节完全相同，新增275条先记账paid attempt/5500CU/$0.001650。root用原冻结observer_paid_min._read_ledger+anchor复验通过：预付付费累计17400CU/$0.005220；当日全provider10080CU/实费$0.003024，离$7告警尚$6.994780。原collector把旧免费CU算钱而报累计$0.008304，拒该累计值，保留原COST不改；增量正确。
- missing：49个唯一非零oracle/proxy/aggregator的codehash raw、独立块头hash、latestRoundData时间/round、实际physical dispatch单调时戳（当前只有响应结束时间+四舍五入耗时，不能倒推精确发出间隔）。代码设1.05s节流，但不冒称已实测物理≥1.05s；后续窗口显式补发出时刻与余量。
- 含义：指定vault/agg/scale/price原证已齐，不能称registry VERIFIED、实时HF<1、可发送或盈利；按点状B留证，不冒称历史无升级/当前新鲜。
- 根证据 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t257-t254-audit-39zeukjn：REMOTE-AUDIT、REMOTE-ARCHIVE.tar、remote-snapshot原字节、AFTER-LEDGER、ROOT-RESULT/ROOT-30-PRICE-RECHECK/RAW-MANIFEST/MISSING-CODEHASH-CONTRACTS。本轮root只读SSH/0新RPC，生产服务/S0/S1不动。
