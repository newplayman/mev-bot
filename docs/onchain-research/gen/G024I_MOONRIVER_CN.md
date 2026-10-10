二级验收附注：仅接受有界诊断；Moonbeam/Moonriver TLS失败只证明所试端点不可得，不证明全链无免费数据。Metis 3595秒窗口、31候选和同to抽样失败费已核实；闭环、全窗失败费、完整费用、净利及G015定档均证据待齐。原始数据保留，父验收副本见外置 gen/g024i/accepted-source。

# G024I Moonriver
- 状态：端点不可用，窗口/候选/覆盖均 UNKNOWN；不代表无 Swap。
- 免费端点：`https://rpc.api.moonriver.moonbeam.network`；chainId 探测 TLS 握手失败。
- 首次快照及边界 timestamp：未取得；窗口起止 UNKNOWN。
- 原窗口候选总量、receipt 抽样量：UNKNOWN / 0；未发起日志扫描。
- 累计唯一请求 1（chainId 探测）；ledger 事件 2（dispatched + error），HTTP status 无。
- 错误：SSLV3_ALERT_HANDSHAKE_FAILURE；未换端点/未重试。
- raw body 无；manifest 与错误 ledger 保留在外置 `gen/g024i`。
- 闭环、route、net、费用、infra、bot 与 G015：UNKNOWN；未测试。
