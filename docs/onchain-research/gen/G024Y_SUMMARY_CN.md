# G024Y 三链普查汇总报告

- 普查目标与范围：ThunderCore / OKTC / MAP Protocol 的约 1h 真实时间戳冻结输出窗口；严格只读公共免费端点，不使用任何 key/私钥/外部 feed，零资金交易。
- 端点快照与 Freshness：OKTC（滞后 4.82s）与 MAP（滞后 -1.56s）最新块时间均为 FRESH，无 STALE_ENDPOINT_SNAPSHOT；ThunderCore 两处免费端点均返回 HTTP 503，无可用快照，其 identity 与 window 保持 UNKNOWN。
- ThunderCore（预期 chainId 108）：所试主备免费端点均实证 503 Service Temporarily Unavailable（仅证明当时所试端点不可用）；identity、window、candidate 均保持 UNKNOWN，不以 0 充填。
- OKTC（chainId 66）：3599 秒输出窗口（948 块），受支持 V2/V3 Swap 日志 0 条，qualified 候选 tx 0 笔；候选 0 仅限 topic 特征，不证明机会不存在、真实闭环 0、bot 0 或 ABANDON；logs 覆盖度 UNKNOWN。
- MAP Protocol（chainId 22776）：3599 秒输出窗口（700 块），受支持 V2/V3 Swap 日志 0 条，qualified 候选 tx 0 笔；候选 0 仅限 topic 特征，不证明机会不存在、真实闭环 0、bot 0 或 ABANDON；logs 覆盖度 UNKNOWN。
- 闭环与经济诊断：三链抽样候选量均为 0；未向公共 `tools/onchain_research/cycle_closure.analyze` 输入候选；closed_loop 保持 UNKNOWN，不称真实闭环 0；observed token cycle 计数 0 仅供诊断；真实 closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；资产符号/decimals 未实证不充 ETH；路线、净利润、bot 数量与 infra 成本均 UNKNOWN；证据待齐不做 G015 定档。
- 费用追溯：根据“无候选不额外追空fullblocks”规则，未发起 fullblock 抽样；三链 candidate top3 to 均为空；未扫块费用与全窗失败总费用均保持 UNKNOWN，不把样本零失败当全窗 0。
- 审计核数与预算状态：已跟踪请求共 42 笔（ThunderCore 2 笔、OKTC 20 笔、MAP 20 笔）；所有 42 笔响应 body SHA-256 全量核验 100% 一致；单链 ≤ 1 rps、全局 ≤ 3 rps 严格遵守，零 429 触发；无任何 unlogged probe，预算覆盖状态 PROVEN_COMPLIANT（42 <= 4500）；全量原始响应与账本外置于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024y`。
- 离线验证：offline 单元测试包含链标识、freshness、ledger 恢复去重、429 全局熔断、预算覆盖度与闭环诊断 unknown 保持，8 项测试全部秒级通过。

- 二级有界验收：42 PRE/POST唯一id与42 body SHA通过；两链四个真实边界块复算各3599s；逐链请求起始间隔>=1s。budget合规仅所核执行路径与账本范围，不证明外部所有请求。FRESH仅1h阈值，负时差不证明时钟同步；ThunderCore未测候选为UNKNOWN，三链经济G015证据待齐。
