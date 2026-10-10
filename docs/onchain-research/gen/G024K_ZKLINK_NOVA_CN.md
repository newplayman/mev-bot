二级验收附注：接受有界诊断。25笔Fraxtal闭环均未验证，不能称真实闭环0；3笔抽样失败执行费9530754196836 wei已核实，完整窗费用/net/路线/G015仍证据待齐。193请求/192bodySHA，1无body超时保留。

# G024K zkLink Nova
- 免费端点 chainId=810180（0xc5cc4）；首快照 block 8358420 / 2026-10-10T23:17:22Z。
- 实际窗口 block 8358416–8358420，timestamp 1791669604–1791673204 UTC，3600 秒；二分法锚定真实时间戳。
- 窗口块生成间隔较长（1h 仅 5 块），返回 0 条受支持 V2/V3 Swap logs，候选 tx 0 笔；全量候选 0。
- 候选抽样 0/0（上限50）；无真实 tx/receipt 需闭环诊断。
- `closed_loop=true` 0；observed token cycle 0；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 路线、净利、bot 数、基础设施成本均 UNKNOWN；证据不足不做 G015 定档。
- 同 to 费用抽样：5/5 blocks（100.0% 窗口块覆盖）；因无候选 tx，无 candidate-derived top3 to 目标地址。
- 抽样块匹配交易 0 笔；已知失败数 0；全窗失败费、未扫块费用、L1 fee 均 UNKNOWN，不强算。
- 原生资产符号/decimals实证未绑定，不充 ETH。
- 唯一请求 27（chainId/latest/边界探测/getLogs/5 full blocks）；ledger 事件 54，无 RPC 429 与错误，raw SHA 全部一致。
