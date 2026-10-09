[DONE] N013 SOL 深挖（冻结样本归因）

数据与口径
- 仅用 N012 冻结的 600/327,330 slots（覆盖 0.183301%，扩展系数 545.55），窗口 2026-10-08 16:29:26 至 2026-10-09 16:29:24 UTC；710,063 笔原始交易。
- 延用 N012 的 285 笔严格循环候选；样本 A 毛利 $112.468628，按抽样外推 $61,357.26/天。去掉最大 3 笔为 $32,548.89/天。均是候选子集外推，不代表全网利润或我方可达收益。
- 全部候选的获利 A mint 为 WSOL 247 笔、USDC 38 笔；环路中的其他交易 token 类型缺失，故长尾 meme 分类 UNKNOWN。池创建 slot/time 无冻结证据，<24h 新池 UNKNOWN；不以 Pump/Bonding Curve 标签代替池龄。

签名者成本（USD 均用同窗口冻结 SOL/USDT VWAP $109.395）
- 84 signer 的样本成功候选费 $4.867694、小费 $39.904390；各自日化为 $2,655.57 与 $21,769.84。
- 同 84 signer 在全部冻结块内共 9,790 笔失败 tx（50 signer 有失败；另 34 个观察到零失败），fee 600,447,421 lamports = 样本 $65.685946、日化 $35,834.97；identified failed-tip 0 lamports。失败成本按 signer 汇总一次，不重复分摊到成功候选；这些失败未必属于套利，按要求计入 signer 已知成本压力口径。
- 按“候选 A 毛利 − 成功候选 fee − 候选 tip − 同 signer 全部失败 fee”计，合计已知净额样本 $2.010598 / 外推 $1,096.88/天。其余成功非候选成本不并入；全成本和总体净利 UNKNOWN。
- signer 已知净额日化分布：$10–300 为 5 个，>$300 为 9 个，$0–10 为 30 个，≤$0 为 40 个，费字段 UNKNOWN 为 0。净额合计 $1,096.88，top signer b619… net $4,500.90，按全体净额作分母 top1 份额 410.34%（>100% 是因其他 signer 净亏抵消，正分母；若分母≤0 按 DEGENERATE）。

Tip 与类别（category 成本含成功候选 fee+tip；未把失败费按策略类别猜分）
- tip/gross：单笔 p50 12.70%、p90 58.96%（285 笔）；按 signer 合并 p50 10.87%、p90 53.02%（84）。最大 tip/gross 为 38.6529 倍（3,865.29%），不截断 >100% 比例；tip=0 的 tx 仍纳入。
- tip presence 169/285。块内 tx index/(block tx count−1) 的 p50/p90：有 tip 60.15%/92.74%，零 tip 52.71%/89.74%。仅表示块内相对位置；块密度与类别混杂，不能推断 tip 导致排序。tip_presence 是 Jito 使用代理，bundle_confirmed=UNKNOWN。
- hops：2 跳 172 笔/61 signer，样本毛利 $105.778、日化 $57,706.99，候选 fee+tip 日化成本 $24,074.21，top1 毛利份额 39.6%，单笔毛利中位 $0.00458；tip/gross p50/p90 0%/63.55%。3 跳 84/43，毛利日化 $3,178.42，top1 60.0%，单笔中位 $0.00124，tip ratio 16.28%/55.13%。>3 跳 29/12，毛利日化 $471.85，top1 85.0%，单笔中位 $0.00156。
- DEX 顺序组合前三：PumpSwap→Meteora DLMM 35/20 signer，top1 62.1%，tip ratio p50/p90 0%/62.72%，单笔毛利中位 $0.06579；Meteora DLMM→PumpSwap 40/18，top1 56.9%，0%/48.00%，中位 $0.03165；Meteora DLMM→DLMM 11/10，top1 41.5%，15.18%/50.62%，中位 $0.00109、成功费 tip 后中位 $0.000064。
- 用“至少 10 signer、较低 top1、较小单笔净额”排序，DLMM→DLMM 是分散且单笔小的复核入口；两条 PumpSwap/DLMM 路由参与者更多、tip 中位为零，但 top1 更高且 p90 tip 比例高。仅描述冻结候选；token 类型未知、样本稀疏，不能证明可竞争入口或我方净利。
- 完整 token / DEX 组合 / hop 分类毛利、候选成本、笔数、signer、top1 USD 与 tx share、单笔中位和逐类 top3 见外置 `category-top3.json` 与 `RESULT.json`。

复核与限制
- 原始复核命令从 600 冻结 gzip 重算 3 笔：高 tip 4a8Neg…（$34.240136，tip 250,396,352 lamports，fee 5,000，index 376/1056）；零 tip RmwC5…（$9.372728，tip 0，fee 742,848，index 585/1008）；3-hop 5wiQif…（$3.497372，tip 0，fee 73,953，index 62/1176）。A exactint、fee、tip、tx index 与 raw SHA 均断言通过；失败 signer 费聚合 9,790 笔、无重复 signature。
- 每类别 top3 Solscan、raw gzip SHA、exact A、tip/fee、真实 tx index 见外置附件 `category-top3.json`；逐 signer 84 行及逐候选 285 行分别在 `signer-ledger.jsonl.gz`、`candidate-ledger.jsonl.gz`。冻结样本没有 bundle confirmation、完整池龄、mint 元数据或全策略成本，N012 列明的非 Jito 原生转账/租金歧义继续保持未知。
- 可观察到 $200–300 A 额度仅能描述候选中的本金尺度；不推断闪借或峰值本金可用，不声称执行能力，不构成真钱放行建议。

二级限定验收
- 源提交697bb2c3、工作树clean，提交UTC21:02:15Z，早于21:56:39Z截止；六附件SHA、84signer/285candidate金额与失败费用、分桶和tip分位数实际对账；3raw金额/fee/tip/真实txindex复跑exit0，冻结600文件名与sampled_slots一致。
- 正净额簇合计 $21717.83/天，负净额簇合计 $-20620.95/天；最大簇占正净额总和 20.72%。原410.34%是净亏抵消后代数比率，不是可比较的集中度比例，不据此判垄断。
- 接受已知项队列净额，不接受全成本/整体套利净利或我方可达收益。失败费涵盖同signer全部失败原因，是保守压力口径；类别只扣成功费/tip，不把未归因失败成本猜分到每类。DLMM→DLMM仅11笔/10signer且单笔净额中位0.00006432美元，需一级选择是否深挖，不自动放行或续派模型。
