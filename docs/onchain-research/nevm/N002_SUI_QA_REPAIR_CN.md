[DONE] T-002

结论：完成 Sui N-002 修复和离线证据验收；collector PID 3695 未停止或重启，本任务未发起 RPC。

代码提交：`4a7c6ee6fa999c53f9cd5d66326244a68df2b886`（此前实现提交 `6fc472b26131e145d423c341538b4f283e530bd0`）。

真实 fixture：`checkpoint_331737320.json.gz` 解压 SHA256=`cf17262bbebcd9afe47b14461d664e6da6384458a79480b8e9c8d7549f28fceb`。解析实际 `balanceChangesJson.address/coinType/amount`，输出：
- `7HtUd4RreWC3mHyoroanRWgGATeY2cLJ8B2WPtenzAKJ` sender `0x0feb54a725aa357ff2f5bc6bb023c05b310285bd861275a30521f339a434ebb3` SUI Δ `-4814604`
- `3Cu3CK6aqHaU2Fbz4vbkv6UFrBme3UcoG88ePQxLBWLT` 同 sender SUI Δ `-1874280`
- `FJ3nFy6KrPDV6Yfxhw4CbwAzv1VAmFFUZgGoZXCUoUvZ` sender `0x3fc614bbd33a8c0f996f70db8c8c1e64d0ae3f6b36b31fb3f083d81c1f8228f5` SUI Δ `-447688`

测试：`python3 -m unittest tests.test_nevm_sui_collector.TestSuiCollector.test_real_checkpoint_fixture_sender_sui_deltas -v` → OK；`python3 -m unittest tests.test_nevm_sui_collector` → 11 tests OK；py_compile 和 `git diff --check` 成功。回归测试断言上述三个 digest、sender 与整数 delta。

Raw replay：仅从封闭 gzip 的 `run_20261009_corrected/raw_pages` 离线重建，coverage 位于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/qa_replay_20261010T000002Z/coverage.json`：150 页、93 checkpoint、4,974 digest 去重记录、9,856,912 输出字节。快照仅覆盖当前可见 93/2,500 计划 checkpoint，不宣称完整样本。

解析口径：gas 缺值为 null 并带 missing flags，缺 RGP 时 ratio=null；payer 仅取 `transactionJson.gasPayment.owner`。balance changes 是净 Δ，不再二扣 gas。DEX package 命中只表示调用证据；order/management 不算 swap，也不推断成交或收益。解析与 replay 文档已包含于本文件及代码提交。
