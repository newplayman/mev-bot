[ESCALATE] R009父验收：审计产物可复核，基准未通过、延迟分布UNKNOWN。
- 作者终态c29ffbda51dda6c4fdf0e69992dba94cba296fd6，父rev-parse匹配/status为空；原代码1c72ef6c SHA be4dd160、tests SHA86816de0均实核。
- 父实际复跑test_handshake_403_stops_without_reconnect及test_prior_connections_are_included_in_four_attempt_hard_cap：2 PASS/0.001s；作者9 fixtures PASS，未跑全量。
- 父独立解析raw length-prefix，11+10 payload hashes逐帧对应summary，PASS；续测恢复raw SHA08251aabc0d1ee5c2ade9037308501cd7fe388669d33b3b4e80557669637e5ee。
- 父重算HTTP：初316 unique、min0.270053171/p500.273336679/max0.426842037s超2rps；续118 unique、min0.520771687/p500.523245343/max0.578495637s合规。原违规不被新样本抵销。
- 父从恢复raw解码nested messages，四blockHash分别与真实RPC返回hash/number一致，seq=84232227/84232231/84232811/84232815，仅四样本offset0；4calls start间隔>=5s、HTTP200，原RPCraw SHA1c41c3d7fcefd4cad266fe05aff46a17c6611c8360c5f56fb197b06471186c05。
- 官方首见精确N样本只有1，p50/p90/p99 UNKNOWN；head>=N阈值不能冒精确区块首见，>=0.5s轮询量化不能解为纯网络优势。
- LAST-ACK时第二feed socket/初轮超限/zstd --rm删自建raw三偏差ESCALATE；stop/ss终态仅SSH，4连接3重连额度耗尽，无新增feed。原/压缩/恢复件及v1/v2保留，不合入有默认删raw副作用的runner。
