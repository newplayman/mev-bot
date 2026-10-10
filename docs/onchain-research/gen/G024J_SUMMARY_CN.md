二级最终验收附注：仅接受有界诊断；Polygon当前窗口UNKNOWN，3599秒只历史窗；Kava16笔闭环UNKNOWN，Rootstock3559秒仅时间锚。净利/路线/G015证据待齐，无第三审、无补采。

# G024J 三链普查与修订诊断摘要
- 普查目标与范围：离线核查 Polygon zkEVM、Kava EVM、Rootstock 免费端点快照、Swap 候选、闭环诊断及失败费。
- 预算与限速：请求上限 4500 总 / 1500 链，每链 ≤1 rps、总 ≤3 rps；实际请求 128，ledger 事件 256，未触发 429。
- Polygon zkEVM：latest block 33391890 timestamp 1783094144（2026-07-03），滞后观测约 99 天（8579755 秒），判定为 `STALE_ENDPOINT_SNAPSHOT` 历史诊断窗；当前实时窗口/候选/竞争/原因均属 UNKNOWN；历史 0 候选不能推导无套利；45 请求。
- Kava EVM：覆盖 3597 秒（631 blocks），50 logs、16 候选全量抽样；公共闭环诊断 `closed_loop` 全部为 `None`（未验证/UNKNOWN），严禁称“真实闭环 0”；`observed_token_cycle=1` 仅诊断标记；20 抽样块 top3 to 匹配 0 笔，0 匹配不等全窗失败费 0；69 请求。
- Rootstock：采集因 `eth_getLogs` RPC -32601 退出致原始 manifest `window=null`；真实 raw 证明 3600 秒目标对应的 timestamp anchors only（3559 秒）；coverage/candidate UNKNOWN；探测（14 请求/14 秒）与冻结窗口分列。
- 累计账本与 raw SHA：累计唯一请求 128（Polygon zkEVM 45、Kava 69、Rootstock 14）；全部 128 笔 raw body（含 1 笔 502 非 JSON body）SHA-256 全量核验一致，原件未修改。
- 闭环与费用：无已证明经济闭环，未测试 closed fixture，WETH/native 未验证；同 to 抽样 0 匹配不充全窗 0，全窗失败费 UNKNOWN。
- G015 定档：三链证据待齐，不冒父验收，不强行定档。
- 自动化与外置证据：单测离线全部通过；离线对账、父样例映射、raw-binding 及 stdout 完整外置于 `gen/g024j/repair-offline/`。
