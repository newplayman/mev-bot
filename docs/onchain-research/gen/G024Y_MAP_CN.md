# G024Y MAP Protocol 普查与闭环诊断报告

- 端点与标识：公共免费端点 `https://rpc.maplabs.io`，实测 chainId=22776（0x58f8）；首快照 block 26584440 / timestamp 1791678172，观测 UTC 滞后约 -1.56 秒（FRESH），无 STALE_ENDPOINT_SNAPSHOT。
- 覆盖窗口与边界：真实时间戳冻结输出窗口 block 26583741–26584440，timestamp 1791674573–1791678172，跨度 3599 秒（700 块）；按真实边界块 timestamps 二分法精确锚定，不以固定 blocktime 倒推。
- Swap 日志与候选：窗口分片检索受支持 V2/V3 Swap logs（chunk 500 blocks），返回 0 条合格 Swap logs；qualified 候选 tx 为 0（>=2 Swap）；V4/hook 日志 0 条，非标事件保持 UNKNOWN；全候选量单列为 0。候选 0 仅支持特定 topic 特征，不证明机会不存在、不称真实闭环 0、不称 bot 为 0 或 ABANDON；logs 覆盖度（cobertura）保持 UNKNOWN。
- 候选抽样与闭环：合格候选量 0，receipt 抽样量 0；无候选输入公共 `tools/onchain_research/cycle_closure.analyze`；closed_loop 保持 UNKNOWN，不称真实闭环 0；observed token cycle 计数 0 仅供诊断。
- 诊断与证据限制：真实 closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；原生符号/decimals 未实证不充 ETH；路线、净利润、bot 数量与基础设施成本均 UNKNOWN；证据待齐不做 G015 定档。
- 区块费用追溯：根据规则“无候选不额外追空fullblocks”，未发起 fullblock 抽样；candidate top3 to 为空，匹配到 0 笔目标交易；未扫块费用与全窗失败成本保持 UNKNOWN，不把样本零失败当全窗 0。
- 账本与审计：MAP Protocol 累计跟踪请求 20 笔（全量完成无报错），ledger 记录 40 条事件，无 429 速率熔断；20 笔有效响应 body 与 SHA-256 全量一致；外置持久化于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024y/map`；预算覆盖状态 PROVEN_COMPLIANT。
