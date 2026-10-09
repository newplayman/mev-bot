[ESCALATE]
本v2补充并修正 [REPORT-R009-LATENCY.md]：原结论的整数相等本身不作为映射证据；原报告、raw与日志保留。
14:45:44.361590Z–14:45:59.490721Z仅追加4次官方只读`eth_getBlockByHash(hash,false)`；起点间隔5.056564/5.023564/5.024348s，4/4 HTTP200、0×429、0×4xx。没有新feed连接。
每次返回hash均等于feed payload `messages[].blockHash`，number分别为84232227、84232231、84232811、84232815，均等于同帧`sequenceNumber`；独立证实这4个样本offset=0，不外推固定全局偏移。
合规HTTP续测中只有1个`eth_blockNumber==N`精确首见观测，N=84232231，feed→response为868.131ms。另5个仅能确认首次返回head≥N，上界观察值868.131–907.459ms，不是精确N首见。p50/p90/p99均UNKNOWN；0.52s左右轮询有区间量化，不能解释为精确网络优势。
错误与越线保持：[R004首轮超限3.656rps]、[旧LAST-ACK未消失时新建第二feed TCP]、[FeedRecorder的zstd --rm删除续测raw]均未被本次哈希核验抵销。恢复件从保留zst解到外置盘新文件；恢复raw SHA、帧数及summary哈希核对见v1。
官方四次请求原始JSONL（完整params/response/status）在`/home/ubuntu/ohio_research/liq-r009-latency-20261009T143642Z/alignment-v2/results/eth_getBlockByHash.jsonl`及外置盘`.../alignment-v2/eth_getBlockByHash.jsonl`，SHA256 `1c41c3d7fcefd4cad266fe05aff46a17c6611c8360c5f56fb197b06471186c05`。
离线摘要`alignment-v2/alignment-v2.json` SHA256 `3d541233eb79ab3f9e4d5200b80af9f7a5d45b57c5ec8b93082faa70208b2fcb`；probe源码SHA256 `da8bbc8501c7d7dd553c16233e9d0eaafc4540f0b3abed8592f8a5359366e451`；stdout SHA256 `a1601e16370b4a4d9159a81f0f79899169918ee968a81038222130de2f3d3cc5`。
请求命令、启动/结束`ss`、stdout均存于`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-r009-latency-20261009T1428Z/alignment-v2/`；未打印代理值，Ohio `urllib` proxy scheme列表为空；请求完成后无probe进程或非SSH TCP连接。
Chainstack主/影子与Alchemy凭据仍因禁触`~/rh`而UNKNOWN/[NEED-APPROVAL]；没有追加访问。
v1冻结代码commit `1c72ef6c4ccc1648c459fcb8b6d949c4926a0253`、v1报告commit `81be68b00063a5ae99c03f4555a65bf6e5f3013f`均保留；本v2只新增审计报告。
