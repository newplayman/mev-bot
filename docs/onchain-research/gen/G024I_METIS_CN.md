二级验收附注：仅接受有界诊断；Moonbeam/Moonriver TLS失败只证明所试端点不可得，不证明全链无免费数据。Metis 3595秒窗口、31候选和同to抽样失败费已核实；闭环、全窗失败费、完整费用、净利及G015定档均证据待齐。原始数据保留，父验收副本见外置 gen/g024i/accepted-source。

# G024I Metis
- 免费端点 chainId=1088；首快照 block 23263082 / 2026-10-10T22:53:56Z。
- 实际窗口 block 23262956–23263082，timestamp 1791669241–1791672836 UTC，3595 秒；结束锚取 latest block timestamp。
- 窗口返回 116 条受支持 Swap topic logs，31 个至少含两条 shape-valid V2/V3 Swap 的候选 tx；RPC archive/pruning 完整性 UNKNOWN。
- 确定性 hash 排序抽样 31/31（上限50），保存真实 tx/receipt；receipt 日志交公共 `cycle_closure.analyze(tx,receipt)`。
- `closed_loop=true` 0；观察到的 token cycle true 0；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- route、净利、bot 数、基础设施成本、币种/美元费用均 UNKNOWN；不做 G015 定档。V4及其他非标事件未穷尽，UNKNOWN。
- 同 to 费用：20/127 blocks（15.75%）确定性抽样；top3 来自候选 tx `to`，匹配 8 笔真实 tx+receipt，status 8 known：7 success、1 failed。
- 已知失败 execution fee 4612566857523352 wei；不折算币种/USD。未采区间、全窗失败费、L1/特殊费用 UNKNOWN；此比例不外推。
- 唯一请求 112：chainId/latest/边界/日志/31对 tx+receipt/20 full blocks/8 receipts；ledger 224事件，无 RPC 错误，raw SHA 全部复核一致。
