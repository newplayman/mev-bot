# G024AD 三链只读普查总结

- 本批新测 Cronos zkEVM、ZetaChain、Morph；外置目录未发现这三链此前 ledger/manifest，故无重叠成功窗口可复用。
- 原窗口结果：Cronos 403、ZetaChain 端点停用，两链均无快照/时间窗口，覆盖与候选量 UNKNOWN；Morph 成功覆盖真实时间 3599 秒，块 28100785–28102637。
- 候选：Cronos UNKNOWN，ZetaChain UNKNOWN，Morph 5/5 receipt 样本；其 5 笔 tx/receipt 只交公共 closure analyzer 诊断。
- 本批累计请求：Cronos 1，ZetaChain 1，Morph 62（含 3 次首次失败探测），合计 64；均在本目录 ledger 核对，低于每链 1500 / 总量 4500 上限；全球其他运行请求完整性 UNKNOWN。
- 每链 1 rps、总量 3 rps 限速；全程无 429。每个请求有唯一 ID、pre/post 状态、时间、方法、区块跨度及有响应时 raw SHA256。
- Morph 同 to 费用样本 20/1853 块，top-3 `to` 匹配 0 笔，样本无匹配，费用推断 UNKNOWN；未扫块/完整窗口费用 UNKNOWN，非全窗零费用。
- Morph receipt 样本地址集中度：signer top1/HHI 0.40/0.28，to 0.40/0.36（各 n=5），不是 bot 识别指标。
- 三链 native symbol/decimals、USD、route、net profit、infra cost、bot count 均 UNKNOWN；closed fixture NOT_TESTED、WETH/native NOT_VALIDATED、非支持事件 UNKNOWN；不作 G015 定档。
- 离线测试 5 项验证 topic/shape、时间戳括界、pre/post/raw SHA、账本恢复、429 停止；不构造经济闭合样例。
- 网络证据与逐笔原始材料：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ad/`；实际 stdout 位于其 `actualstdout/`。

- 二级有界验收附注：64PRE/POST/64bodySHA全核；Morph初探3请求与成功窗口59请求分开，2原锚3599s/1853块；5原对复跑None。20块同to匹配0，旧输出失败费0仅空样本记账，费用推断UNKNOWN。Cronos403与Zeta端点RPC停用错误仅端点证据；全费/net/G015UNKNOWN。 source UTC与latest差只支持阈值，时钟同步UNKNOWN；不追加采集，不声称全球请求完整性。
