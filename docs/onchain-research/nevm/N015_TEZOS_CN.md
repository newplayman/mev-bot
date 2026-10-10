# N015 Tezos 当前验收状态

- [DONE] medium严格普查拒收；源fc7a5dc8，产物存在且rc0。
- 三group SHA/owner/exact transactionId/token contract+tokenId gross及declaredfee独立重算，A净4659/3102/2392 raw重现。
- 原strict gate未用status，dust1e9而报告<=1；failed+A盈利但B损失999999999反例仍strict，已实际复现。
- symbol合并资产、ID范围关联、entrypoint/alias当DEX、manager内容原子性未证，strict14及top1不合。
- 稳定币价格硬设1无窗口peg证据，不采USD净额0.002002或日化0.048048。
- 全链严格/日净/可达/成本覆盖比UNKNOWN；v2 high45min冻结优先修复，三档待证。
- 证据：TEZOS/T2-MEDIUM-FAIL.json、T2-RAW3-VERIFY.json、T2-VERIFY.log、HIGH/STARTED.json。
