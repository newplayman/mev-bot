# NCV 验收:Base 00/04/08 top-20 手验(c2-nevm,2026-10-11T22:40Z)
- 执行器 agy flash-medium,产物 wt-c2nevm-nc-verify@a22d59e9(ncv/RESULT.json、REPORT_CN.md、tables/、raw/ SHA 全 OK)。
- 二级独立抽查 3 笔(直接取 Base 回执):00 窗 #1(+294.59 USDC,gas≈\$2.19)、#3(+0.0539 WETH≈\$134)、#2(+202.06 USDC,但 gas 单价 248 gwei≈\$183,净仅 \$18.5)——与 agy 表一致。
- 结论:
  - 00 窗 20/20 真实闭环套利,top-20 复算净 \$1278(headline \$769);top1 bot 58.1%、top3 86.3%——集中度高,且 #2 显示竞价 gas 吃掉约 90% 毛利。
  - 04 窗 headline \$58,260 的前几笔是 Uniswap V3 Burn/Collect(撤池),不是套利;non-suspect 里 15 笔真实仅 \$29.45。**普查工具的 suspect 规则漏判 LP 撤池,04 窗不得计入判据**(同类假象可能也出现在 Gnosis h05/h09 的 top1≈0.95–0.99)。
  - 08 窗 20/20 真实,top-20 净 \$20.9(headline \$38.7);工具 trimmed \$30/h,但扣除已观测失败成本后仅 \$13.1/h(≈\$313/日,<\$500)。
- 判据状态(trimmed 日净 ≥\$500 且 top1 <60%):Base 目前三窗为 00 窗高(~\$222/h,但 top3=86%)、08 窗按失败成本调整后不达标、04 窗无效;结论待 12/16/20 窗与 Arc 补齐后再下,倾向"不达标/待补"。
- 残余风险:m10 同签名失败费用多数窗为 UNKNOWN(failure_coverage=PARTIAL),真实净额只会更低;agy 报 0 新请求(211 缓存命中),我抽查的 3 笔与其一致。
