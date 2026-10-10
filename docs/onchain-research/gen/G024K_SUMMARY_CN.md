二级验收附注：接受有界诊断。25笔Fraxtal闭环均未验证，不能称真实闭环0；3笔抽样失败执行费9530754196836 wei已核实，完整窗费用/net/路线/G015仍证据待齐。193请求/192bodySHA，1无body超时保留。

# G024K 三链汇总
- 普查目标：BOB / zkLink Nova / Fraxtal 的约 1h 真实时间戳冻结窗口；仅用免费公共端点，无 key / 无账户。
- 速率与预算：每链 <=1500 请求，全局 <=4500；每链 <=1 rps，全局 <=3 rps；遇 429 立即整任务停止。
- BOB（chainId 60808）：3600 秒窗口（1801 块），0 候选 tx；唯一请求 44，无 RPC 错误。
- zkLink Nova（chainId 810180）：3600 秒窗口（5 块），0 候选 tx；唯一请求 27，无 RPC 错误。
- Fraxtal（chainId 252）：3600 秒窗口（1801 块），204 条 Swap logs，25 笔合格候选（>=2 Swap）；抽样 25/25。
- 闭环诊断：Fraxtal 25 笔候选经公共 `cycle_closure.analyze` 诊断，`closed_loop` 25笔均为None（UNKNOWN/未验证）；observed token cycle真值计数0仅诊断。
- 诊断限制：closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；路线、净利、bot 数量与 infra 成本均 UNKNOWN。
- 费用追溯：Fraxtal 抽样 20/1801 块，top3 to 匹配 3 笔失败交易，已知失败 execution fee 9530754196836 wei；全窗失败费 UNKNOWN。
- BOB 与 zkLink Nova 因窗口内 0 候选，无 candidate top3 to 目标，同 to 匹配交易为 0。
- 累计请求：BOB 44，zkLink 27，Fraxtal 122（含1次超时探测），三链总请求 193（<< 4500）；ledger 386 条。
- G015 定档：三链均证据不足，保持 UNKNOWN，不强行定档。
- 离线验证：6 项 offline 单元测试全部通过；全部 raw body、SHA 审计与账本持久化于外置 `gen/g024k`。
