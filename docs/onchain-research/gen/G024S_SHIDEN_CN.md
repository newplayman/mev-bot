# G024S Shiden 普查与方法限制诊断报告

- 端点与标识：主端点 `https://shiden.api.onfinality.io/public`，chainId 预期 336（0x150）但因网关超时未完成链上验证，当前 identity 保持 UNKNOWN；仅实证 2 笔 HTTP 504 Gateway Timeout（底层 `dial tcp 10.103.197.101:9944: connect: operation not permitted`）。只凭 2 笔已证 504 不证明全链或所有免费端点不可用。
- 备选端点实测声明撤回：此前声称备选端点（evm/rpc.shiden.network、publicnode、drpc）出现 SSL 重置与 403 阻断，因无 ledger 记录、无 raw body、无 SHA 且无原 stdout，实测声明全部撤回为 UNKNOWN；不硬编 HTTP 403/SSL 退出原因，备选可用性保持 UNKNOWN。
- 窗口与覆盖：首快照、边界块时间戳及覆盖窗口均因端点网关超时未建立，当前 window 保持 UNKNOWN，不以 0 充填。
- 候选与闭环：因公共端点受限无法拉取区块与日志，candidate 保持 UNKNOWN（不充 0）；未执行 `tools/onchain_research/cycle_closure.analyze`；closed_loop 保持 UNKNOWN，不称真实闭环 0；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；路线、净利润、bot 数量与基础设施成本均 UNKNOWN；证据待齐不做 G015 定档。
- 费用追溯：无可用区块数据，未扫块费用与全窗失败总费用均保持 UNKNOWN，不强填 0。
- 账本与审计：Shiden 已跟踪唯一请求 2 笔（shiden-000001、shiden-000002 均为 HTTP 504 错误响应），ledger 事件 4 条，无 429 速率限制；2 份错误 body 经 SHA-256 全量核验一致，持久化于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024s/shiden`；全任务总请求因存在未入账探针标记为 UNKNOWN（已跟踪 164 笔已证），预算覆盖状态定为 UNKNOWN_UNLOGGED_PROBES，不声称全任务请求完整或已证明预算遵守；离线核对证据外置于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024s/repair-offline`。

