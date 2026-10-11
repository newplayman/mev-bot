# G024Y ThunderCore 普查与闭环诊断报告

- 端点与标识：探测公共免费端点 `https://mainnet-rpc.thundercore.com` 与备用 `https://mainnet-rpc.thundercore.io`；两端点均返回 HTTP 503 Service Temporarily Unavailable；仅实证当时所试免费端点不可用，不证明全链或未来端点不可用；未获取到最新快照，chainId（预期 108/0x6c）实证状态为 UNKNOWN。
- 覆盖窗口与边界：因端点 503 阻断，未取得区块高度与 timestamp；输出窗口、边界块号及覆盖区间均保持 UNKNOWN，不以固定 blocktime 倒推，不填补伪造数据。
- Swap 日志与候选：未进入日志检索阶段，受支持 V2/V3 Swap logs 与合格候选 tx 均为 UNKNOWN（全候选量单列为 UNKNOWN，不填 0）；V4/hook 及非标事件保持 UNKNOWN；不称机会不存在或真实闭环 0。
- 候选抽样与闭环：合格候选量 UNKNOWN，receipt 抽样量 0；无候选输入公共 `tools/onchain_research/cycle_closure.analyze`；closed_loop 保持 UNKNOWN，不称真实闭环 0；observed token cycle 计数 0 仅供诊断。
- 诊断与证据限制：真实 closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；原生符号/decimals 未实证不充 ETH；路线、净利润、bot 数量与基础设施成本均 UNKNOWN；证据待齐不做 G015 定档。
- 区块费用追溯：无候选 tx 且无可用块快照，未执行 fullblock 抽样与 receipt 追溯；candidate top3 to 为空；未扫块费用与全窗失败成本均保持 UNKNOWN，不把样本零失败当全窗 0。
- 账本与审计：ThunderCore 累计跟踪请求 2 笔（2 笔探测均遭遇 HTTP 503），ledger 记录 4 条事件（2 dispatched, 2 error），无 429 速率熔断；2 笔 503 响应 body 写入 raw 文件且 SHA-256 全量校验通过；外置持久化于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024y/thundercore`；预算受账本全量约束。
