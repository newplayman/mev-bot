二级验收附注：接受有界诊断。25笔Fraxtal闭环均未验证，不能称真实闭环0；3笔抽样失败执行费9530754196836 wei已核实，完整窗费用/net/路线/G015仍证据待齐。193请求/192bodySHA，1无body超时保留。

# G024K BOB
- 免费端点 chainId=60808（0xed88）；首快照 block 39406106 / 2026-10-10T23:16:38Z。
- 实际窗口 block 39404306–39406106，timestamp 1791670599–1791674199 UTC，3600 秒；二分法锚定真实时间戳。
- 窗口返回 0 条受支持 V2/V3 Swap topic 日志，合格候选 tx 0 笔；V4/hook 日志 0 条；全量候选 0。
- 候选抽样 0/0（上限50）；无真实 tx/receipt 需调用 `cycle_closure.analyze`。
- `closed_loop=true` 0；observed token cycle 0；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 路线、净利润、bot 数量、基础设施成本均 UNKNOWN；证据不足不做 G015 定档。
- 同 to 费用抽样：20/1801 blocks（1.11%）确定性抽样；因无候选 tx，无 candidate-derived top3 to 目标地址。
- 抽样块匹配交易 0 笔；已知失败数 0；全窗失败费、未扫块费用、L1 fee 均 UNKNOWN，不补 0。
- 原生资产符号/decimals实证未绑定，不充 ETH。
- 唯一请求 44（chainId/latest/边界探测/getLogs/20 full blocks）；ledger 事件 88，无 RPC 429 与错误，raw SHA 全部一致。
