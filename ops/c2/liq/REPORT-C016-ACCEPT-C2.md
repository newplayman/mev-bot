# REPORT-C016-ACCEPT-C2（c2-liq 验收 hook 缺口做账，2026-10-12T02:0xZ）

结论：**接受**（agy 69a56a04，`wt-c2liq-coverage/ops/c2/liq/REPORT-C016-HOOK-GAP.md`、`out/hook_gap/{hooks.csv,summary.json}`）。最划算：前 2 个 hook（0x08e52564…a080：8 池 60 笔；0x06a88987…6080：1 池 4 笔）均为**纯动态费率**（权限 0x2080 = beforeInitialize|beforeSwap，地址低 14 位与解码一致），`currentFee(bytes32,bool)` view 可复现（执行器实测返回 500 / 700），合计 1.0–2.0 人日覆盖 $19.17 中的 $17.00（88.7%）。
- 其后递减：第 3 个 0x64e9ae10…（0x2088，含 beforeSwapReturnDelta 自定义记账，128 笔但仅 $0.83）需 2–3.5 人日；全部 22 个实现 25.5–47.5 人日，仅再加 $2.17。
- 口径提醒（终判须写明）：$17.00 是对手**实得**、且未过 engine 严格闸门；C014 经验严格可构造仅占 29–44%，C015 漂移类再按 c 态计。故"+$29.63/天 加权"是 100% 捕获上界；稳健增量需在实现后用 C014/C015 管线回放。0x06a88987 单池 4 笔贡献 $8.51，集中度高。
- 周末同类 UNKNOWN（沿用 0.0519 $/h）。
