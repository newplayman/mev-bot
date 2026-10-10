二级最终验收附注：仅接受有界诊断；Polygon当前窗口UNKNOWN，3599秒只历史窗；Kava16笔闭环UNKNOWN，Rootstock3559秒仅时间锚。净利/路线/G015证据待齐，无第三审、无补采。

# G024J Polygon zkEVM 普查与陈旧快照诊断
- 端点与标识：免费端点 `https://zkevm-rpc.com`，chainId=1101；观测时间 2026-10-10T23:11:39Z。
- 快照陈旧性：latest block 33391890 timestamp 为 1783094144（即 2026-07-03T15:55:44Z），滞后 8579755 秒（约 99.3 天）。
- 状态定性：该快照判定为 `STALE_ENDPOINT_SNAPSHOT`，所测 3599 秒窗口（block 33390799–33391890）为历史诊断窗，非近 1h 或当前机会。
- 当前态与原因：当前实时窗口、当前候选及竞争格局均为 UNKNOWN；链暂停或公共端点陈旧具体原因 UNKNOWN，不作无据推测。
- 历史候选诊断：历史窗口内返回 0 条受支持 Swap topic logs，0 个合格候选 tx；仅作为独立 raw 证明的历史诊断，不能推导当前无套利。
- 确定性抽样与闭环：候选量 0，receipt 抽样量 0；未触发 `cycle_closure.analyze`；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 费用核算：20/1092 blocks 确定性抽样，因无候选 tx 无 candidate-derived top3 to，匹配 tx 0；0 匹配不等全窗失败费为 0，全窗失败费 UNKNOWN。
- 证据与定档：route、净利、bot 数、基础设施成本、币种/USD 费用均 UNKNOWN；依据三级规范证据待齐，不冒父验收，不作 G015 定档。
- 请求与账本核数：累计唯一请求 45（含 1 笔 502 Bad Gateway 恢复重试），ledger 90 条，无 429；全部 45 笔 raw（含 1 笔非 JSON 502）SHA-256 全量一致。
