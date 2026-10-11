# G024S Fuse 普查与闭环诊断报告

- 端点与标识：公共免费端点 `https://rpc.fuse.io`，chainId=122（0x7a）；首快照 block 44525867 / timestamp 1791676910，观测 UTC 滞后约 2.57 秒（FRESH），无 STALE_ENDPOINT_SNAPSHOT。
- 覆盖窗口与边界：真实时间戳冻结输出窗口 block 44525147–44525867，timestamp 1791673310–1791676910，跨度 3600 秒（721 块）；按真实边界块 timestamps 二分法精确锚定。
- Swap 日志与候选：窗口分片检索（chunk 500 blocks），返回 8 条受支持 Swap topic logs（分散在 8 笔不同 tx，每笔各仅 1 条 Swap 日志，无 >=2 Swap 之多跳交易）；qualified 候选 tx 为 0；V4/hook 日志 0 条，非标事件未穷尽，保持 UNKNOWN；全候选量单列为 0。候选 0 仅支持特定 topic 特征，不证明机会不存在、不称真实闭环 0、不称 bot 为 0 或 ABANDON；logs 覆盖度（cobertura）保持 UNKNOWN。
- 候选抽样与闭环：合格候选量 0，receipt 抽样量 0；无候选输入公共 `tools/onchain_research/cycle_closure.analyze`；closed_loop 保持 UNKNOWN，不称真实闭环 0；observed token cycle 计数 0 仅供诊断。
- 诊断与证据限制：closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；原生符号/decimals 未绑定不充 ETH；路线、净利润、bot 数量与基础设施成本均 UNKNOWN；证据待齐不做 G015 定档。
- 区块费用追溯：确定性抽样 20/721 块（覆盖率 2.77%）；因无合格候选 tx，candidate top3 to 为空，匹配到 0 笔目标交易；未扫块费用与全窗失败总费用保持 UNKNOWN，不把样本零失败当全窗 0。
- 账本与审计：Fuse 累计跟踪请求 78 笔（两轮运行各 39 笔，首轮 39 笔，本轮增量 39 笔，两轮不拼连续），ledger 记录 156 条事件，无 429 速率熔断；全部 78 笔 raw body 与 SHA-256 全量核验一致，外置持久化于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024s/fuse`；预算覆盖状态受全任务未入账探针影响标为 UNKNOWN_UNLOGGED_PROBES。

