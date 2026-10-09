# N-001 XRPL 会计审计（N-002 验收）

- 结论：样本账本存在 11 笔 `tesSUCCESS` 自循环 Payment；抽查的 3 笔均无法由当前 metadata 证明至少 2 次 DEX 调用，因此 0 笔可列为严格合格套利。不是证明没有套利；此样本证据不足，采集可继续。
- 来源报告：`wt-nevm-n001-xrpl/docs/onchain-research/nevm/N001_XRPL_DESK_CN.md`；共同口径：`N002_ACCOUNTING_CN.md`。仅读取已落盘 JSON.gz 与 manifest，未请求 RPC。
- 抽样文件：`ripple_s2_fullhistory_ledger_107519919_hist24h.json.gz`；gzip SHA256 `ab262cd5d409df213c75e5373e2bd386c4e954e7eb46e8d0886513f604b06ef0`；解压响应 SHA256 `7b2cd1a60e5274936afc7cbb7fc7151375d28751cc4ae5313ae0e1933d0c396c`，与 manifest 相符。Ledger 107519919，hash `D3AC96253A49040B59F8BAE68A36CC521F1BD7AA5D5FEA049D41BADD5011DA0F`。
- Δ 均按 Account 视角；XRP 为 drops，IOU 资产键含 currency+issuer。RippleState 已按 low/high 方向翻转；Fee 已包含在 AccountRoot Δ 内，不再扣或加回。
- `2A65889FA627A33CBFE53CE3F6C53704C492BF62DC3F26572FC82BED9BF932E7`，账户 `rVVaRnktKdWsT7ToPbbnfVuTWGSJAp5i9`，`tesSUCCESS`、自循环、Fee 12：XRP Δ `+878604 drops`；XDC/rL2mB7aK22Fdzvx7Hp277cJcvPNC2V3QeF Δ `-923335.0793124`。AccountRoot 原始差即 +878604；不得将 Fee 加回成利润。AffectedNodes 无 Offer/AMM；≥2 DEX 调用未证，UNKNOWN/不合格。 [交易](https://livenet.xrpl.org/transactions/2A65889FA627A33CBFE53CE3F6C53704C492BF62DC3F26572FC82BED9BF932E7)
- `3FF3359111A95F99FD2BE30B7F1633A609B900D2B309E575FE1DD65389A051CD`，同账户，Fee 12：XRP Δ `-12 drops`；XDC/rL2mB7aK22Fdzvx7Hp277cJcvPNC2V3QeF `+923335.0793124`；HBAR(`48424152`)/rBWPqhs7YZdUN2CJcZPQTv4qAvqts3nkBw `-5414891.433765`。4 个 RippleState 不是 4 次调用；无 Offer/AMM，≥2 调用未证。dust 未预先定义，净闭环也 UNKNOWN。 [交易](https://livenet.xrpl.org/transactions/3FF3359111A95F99FD2BE30B7F1633A609B900D2B309E575FE1DD65389A051CD)
- `EA8650BF19FCAEE2156E37F5B52C13654E478BA6F02FADE9EBAAAB18E685B8AB`，账户 `r123QZphcAocEj6k9E3biWxcQACNKVHLz`，Fee 12：XRP Δ `-112 drops`；BEAR(`42454152`)/rBEARGUAsyu7tUw53rufQzFdWmJHpJEqFW Δ `+0.05647085894088377`。有 1 个 Offer 节点，不能证明 ≥2 调用；dust 未定义，严格净闭环 UNKNOWN。 [交易](https://livenet.xrpl.org/transactions/EA8650BF19FCAEE2156E37F5B52C13654E478BA6F02FADE9EBAAAB18E685B8AB)
- 以上原始响应 gzip SHA 同一份文件，逐笔 hash/Account/结果/费率及节点已从文件复核；浏览器链接只作便捷核验。成功费率分别为 12/12/12 drops。Fee 字段须与 AccountRoot 净变化交叉核对；2A 的 XRP Δ 已含费用影响。
- 口径错误：Offer/AMM 节点数量、RippleState/AffectedNodes 数量及 `Paths` 跳数都不等于实际 DEX 调用次数。元数据对象数量不能虚构成两次兑换；必须有可核实成交/调用证据。N-001 称所需字段“均完备”过度断言。
- N-001 的 `FinalFields.Balance - PreviousFields.Balance + Fee` 是试图还原扣费前变动的公式，不能作为 N-002 的账户净 Δ/净利润；应直接使用 AccountRoot 差值，Fee 只作解释项。`Amount`、`SendMax`、`delivered_amount` 的价差也不能替代完整账户资产 Δ。
- RippleState 持有方向：balance 从 low account 视角存储；账户为 high 时反号。应以账户排序和对应 RippleState 两侧还原，并按 issuer 区分同 currency。Created/Deleted 节点分别补零；不得将 trustline 限额视为资产。
- 文献修订：arXiv:2106.16158 不是 *Flash Boys*；实际题为 *Jack The Rippler: Arbitrage on the Decentralized Exchange of the XRP Ledger*，作者 Gaspard Peduzzi、Jason James、Jiahua Xu（2021）。建议替换该条题名、作者及其“循环套利”描述引用；不要把另一篇 Flash Boys 论文内容归到此编号。佐证：https://arxiv.org/abs/2106.16158
- 原文“消耗 XDC”也应更精确写成“账户 XDC/rL2… Δ=-923335.0793124”，并将 XRP `+878604 drops` 明确标为手续费后净变化；未证 DEX 调用前不得称其合格收益。
