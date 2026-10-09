# N007 二级第一轮验收记录

结论：四链均执行三笔原始数据检查，原会计整表不予直接采信；仅有限证据写入N003。未经验收源提交未合入主线。

| 链 | 原交付提交（工作树干净） | 原始检查 | 整表未通过原因 |
|---|---|---|---|
| SOL | 5eaf55ac67ace7f3c33d8ae53586c7d576788af3 | 三笔payer/整数余额/fee/调用核对，净变化13934、15882、13272 lamports | 同mint多账户覆盖而非相加；无控制权证明却称owned program；失败费任意归第一个程序；tip必须核实际转账出资方，日志需限定调用栈 |
| XRPL | dda92bcd803c7d2445a1eb4c7056b6375d8ce526 | 三笔排除样本hash/fee/余额差；不足三笔合格套利 | Modified RippleState省略旧Balance应不变，不能当旧余额0；DeletedNode差分遗漏；Offer/AMM触碰不等于实际成交；不能以无智能合约推断循环不可能 |
| SEI | 8929f1e7c1c193ff4a63cc39637b10eb18e6e41a | 三原receipt与原缓存完全相同；独立重算Transfer、gas，成功净0.00703184995/0.00732159915/0.05564537528 USD | 缺原生余额和归属证据不等于严格0；无失败/tips不能报完整净；已知6h固定总和不是未来24h收益，iid块重采样不构成该实测的置信区间 |
| XLM | 82343ea2e6066168ac55c84914c408719ab69797 | 三成功effects/fee-bump与三失败原页重核，净1173 stroops | 交付表USD多10倍；中位419应492；原生协议不能当自有程序；单账户子集100%不代表全链垄断；价格OHLC均值与未来未收盘bar须纠正 |

实际复跑：四链verify_samples.py均exit0，输出保留在 `ops/t2/nevm/N006/<CHAIN>-T2-verify.log`。这些脚本部分只打印派生字段，二级另从原始响应重算，见 `T2-INDEPENDENT-RAW-AUDIT.txt`；不能把脚本exit0当整表通过。
SOL三个原gzip SHA：5d8d4e65a7f03ee11a2c1ce072909be6c6fef1755458ef1839c12f5488052754（两例同slot）、d61ac9de9a36a803b036996addb7c86941626ebdd06c3d2ccfbb4b2c20066f54。
SEI原receipt缓存SHA：b2876950b53f655f39e854e82d348499a5b5ea98e038905e61e101d8327c8994；每笔签名者、调用地址、各token原子单位差分见独立检查输出。
XLM三成功gzip SHA：1fc56171810b1acdb198f1222b0389c26af1ce55fbe7ae70d524b5e80e8cedf0 / b3fa1da20a569d045a40a840b9f4a503ad12d8e4359abfc9300be85b3fdc9793 / 40d3a850dda41bbe4c196ab38651c899689c0e04077ed1182c2ff00d9873ba4b。
XLM三失败原页SHA：339d774f17c961d000932d5b384847b0e9fd116df8f714f4980d5202652862f2 / 09d898a6f6a0b28b80c8d95ffc7e7187f533d346f5b38e24269b1b860d7a8b9e（两例同页）。
XLM窗口内23个完整小时bar真实成交量比价0.1921259365733277307585690605 USDT/XLM；缓存gzip SHA994eacd558c3a735faf2f81c0541aee4dd8cc234488b13ea7c5ce1206b26544b，USD代理采用USDT平价。原子账本2373-600-600=1173，定价净0.00002253637236005134 USD。

四链修订已并行派同级agy flash-high，规格/真实启动PID在 `ops/t2/nevm/N007/*-SPEC.md` / `*-STARTED.json`。这是第一轮退修；下一交付只允许第二轮独立验收，仍不一致升级一级，不开第三轮。
SUI已由脚本启动会计，STRK仍脚本接续；本轮不轮询模型或等待，通知到达后继续处理。
