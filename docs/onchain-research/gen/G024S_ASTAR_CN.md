# G024S Astar 普查与闭环诊断报告

- 端点与标识：公共免费端点 `https://evm.astar.network`，chainId=592（0x250）；首快照 block 15027086 / timestamp 1791676842，观测 UTC 滞后约 1.65 秒（FRESH），无 STALE_ENDPOINT_SNAPSHOT。
- 覆盖窗口与边界：真实时间戳冻结输出窗口 block 15026543–15027086，timestamp 1791673242–1791676842，跨度 3600 秒（544 块）；按真实边界块 timestamps 二分法精确锚定。
- Swap 日志与候选：窗口分片检索受支持 V2/V3 Swap logs（chunk 500 blocks），返回 0 条合格 Swap logs；qualified 候选 tx 为 0（>=2 Swap）；V4/hook 日志 0 条，非标事件未穷尽，保持 UNKNOWN；全候选量单列为 0。候选 0 仅支持特定 topic 特征，不证明机会不存在、不称真实闭环 0、不称 bot 为 0 或 ABANDON；logs 覆盖度（cobertura）保持 UNKNOWN。
- 候选抽样与闭环：合格候选量 0，receipt 抽样量 0；无候选输入公共 `tools/onchain_research/cycle_closure.analyze`；closed_loop 保持 UNKNOWN，不称真实闭环 0；observed token cycle 计数 0 仅供诊断。
- 诊断与证据限制：closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；原生符号/decimals 未绑定不充 ETH；路线、净利润、bot 数量与基础设施成本均 UNKNOWN；证据待齐不做 G015 定档。
- 区块费用追溯：确定性抽样 20/544 块（覆盖率 3.68%）；因无候选 tx，candidate top3 to 为空，匹配到 0 笔目标交易；未扫块费用与全窗失败成本保持 UNKNOWN，不把样本零失败当全窗 0。
- 账本与审计：Astar 累计跟踪请求 84 笔（首轮探测 46 笔含 1 笔读取超时无 body 异常 astar-000033，本轮增量 38 笔补全 20 抽样块，两轮不拼连续），ledger 记录 168 条事件，无 429 速率熔断；83 笔有效响应 body 与 SHA-256 全量一致，1 笔超时无 body 异常另计且不能算作 SHA 通过；外置持久化于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024s/astar`；预算覆盖状态受全任务未入账探针影响标为 UNKNOWN_UNLOGGED_PROBES。

