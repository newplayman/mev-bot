[DONE] N-004：SOL 唯一 v1 请求数据集及版本记录已验收（统计为采集中快照）。
1. 最新裁决：INBOX N-004；maxSupportedTransactionVersion=1 为解析能力声明，不是只取v1交易。
2. 原600-slot冻结计划不变；v0失败slot用v1重取；不另建v0样本，版本0交易保留在唯一数据集内。
3. 修订源SHA d5a0f9f555cf38b1a982177f5c5834d7d1b7faae；主线合入81772077，前置4cbd37b8。
4. 二级实际复跑 test_01_version_classification_exhaustive / test_07_real_cached_block_agreement：Ran 2 tests, OK (0.029s)。
5. 权威快照：/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/enriched_v1_corrected_20261009_165914/summary.json。
6. 快照UTC 2026-10-09T16:59:25Z；成功169/600计划slot，218482笔；实际窗口slot母体327330，当前入样率169/327330=0.05163%。
7. version分布：legacy 135713(62.1163%)；0 39306(17.9905%)；1 43463(19.8932%)；UNKNOWN 0。
8. written_records_count=total_transactions=218482；缺失/None/bool版本均归UNKNOWN，计划外26slot已排除。
9. 旧 enriched_v1 的117-slot/152878笔统计无效，保留作纠错证据；不得引用为正式样本。
10. 采集PID1981继续；当前执行旧进程，最终版本记录由修订工具从计划内raw离线提取，不额外RPC。
11. 以上仅版本分布；候选调用/小费计数并非完成严格套利与净利归因。N-002/N-003继续。
