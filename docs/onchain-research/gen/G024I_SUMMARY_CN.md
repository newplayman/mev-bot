二级验收附注：仅接受有界诊断；Moonbeam/Moonriver TLS失败只证明所试端点不可得，不证明全链无免费数据。Metis 3595秒窗口、31候选和同to抽样失败费已核实；闭环、全窗失败费、完整费用、净利及G015定档均证据待齐。原始数据保留，父验收副本见外置 gen/g024i/accepted-source。

# G024I 三链摘要
- 普查目标：Moonbeam/Moonriver/Metis 的近一小时真实 timestamp 锚 Swap 事件候选；不重复资金/清算机制研究。
- 每链最多50 receipt 候选；全量候选数单列；请求上限4500总/1500链，限速1请求/链/秒、3总/秒。
- Metis：窗口3595秒，116 logs、31候选、31 receipts；chainId及窗口锚真实可审。
- Moonbeam、Moonriver：首个 chainId 请求各遇 TLS handshake failure；没有窗口或候选证据，未重试换端点。
- 累计唯一 RPC 请求：Metis112、Moonbeam1、Moonriver1；总114；ledger事件228。HTTP/RPC错误都未充空值。
- Metis receipt 样本通过公共闭环诊断；闭环、route、净利、infra、bot、native/WETH验证仍 UNKNOWN/NOT_TESTED。
- 费用仅 Metis 窗口20/127块样本；候选 to top3 内8笔实receipt，7成功/1失败；已知失败execution费原始wei，不能推全窗成本。
- 三链覆盖不足以定 G015 三档；没有证据支持“已验证循环”或可执行 bot 判断。
- 离线测试5项通过；真实 raw/tx/receipt、SHA、request ledger、stdout/manifest 均在外置 `gen/g024i`。
