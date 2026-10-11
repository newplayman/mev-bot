unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
R046B 08:48Z一级口径澄清，指定luna MEDIUM同档重做，不算升级；今天内交付，等待A/probe释放名额派发，不能现在第3个luna。基于855e2b1c离线修：eligible必须>=2识别Swap；没有任何池子的Mint/Burn/Collect/ModifyLiquidity，无ZERO地址mint给tx.from或to合约(WETH Deposit除外且必须真实wrapper证据)；起始资产净增>0其它资产dust内，trace原生流入流出计入。不满足非套利/流动性/路由，不进eligible。根反例loss100->80加mint100误eligible1必须生产E2E归0，并加流动性事件/合法WETH/未知ABI/真实trace严格身份反例。未知流动性ABI不可默认为没有，计coverageUnknown。保留collection<=100/batch<=50/concurrency<=8/node lease，worker完全离线，尚无realfeed/probe数据，不能造结论。报告<=30line/commit/SHA/tests原始输出，预算派发后30min。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
