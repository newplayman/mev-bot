[DONE] T229 R4 首条阳性已保全，后续三块未延续
- 原块 89403692，路线 0x70e84845，金额 48,700,541,748,132,367 wei；6 份原始请求/响应逐 SHA、长度、id、区块与 ABI 核对通过。
- probe/final 均 status=1；ArbExecutedN 仅接受已部署合约事件，毛利 104,441,654,912,331 wei；estimateGas 574,796→gasLimit 747,235；floor 68,053,188,380,000；差额 36,388,466,532,331 wei。
- Ohio 对 N+1..N+3 历史状态不可用，8 次只读原件保留。家庭归档节点健康闸通过，改用同冻结 R4/42 SHA 同路线同金额逐块重建 deadline/maxBlock；三块均 REVERT_NO_REASON（不是把 gross 当 0）。
- 正对照：家庭同 N 复算成功，毛利/gas/floor 与原阳性逐值全同，N 的 hash/stateRoot 与原件一致；支持“后续三块未延续”，不推断此前存活时长或快线胜率。
- 家庭实际 29 RPC（健康3+后续17+对照9），Ohio8；原始/Ohio/家庭共74条 raw SHA/字节核对通过；0 feed/key/签发，历史域不产新 would-send。
- 原候选 slack=0、incomplete=true，借款容量及逐跳身份/资产快照 UNKNOWN；不满足慢线≥2或真钱准入。
- 证据 ops/c2/liq/r4-first-positive-three-blocks-20261015T174500Z/；manifest c670ac17…；完整外置原件路径见 root-verdict.json。
- 一级17:34更正已登记：R5暂停未派；17:26所谓新 t2 原文作废、不得登记为授权。后续 AGY 一律 gemini-3.8-flash-high，现有效 c3b4 代码授权范围不扩。
