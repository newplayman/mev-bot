[DONE] N012-SOL 严格循环会计
分支：`nevm/n012-sol`，基于 `b370ad6ef4a803a4dc9d9dd45442aed8a7a94db1`；提交：`d360474cc8e7cf88c7f770b52aa46dca3be579e0`。报告：`docs/onchain-research/nevm/N012_SOL_STRICT_CN.md`；N003 SOL 行已在该分支更新。
数据只读冻结 `sol/run2/raw` 与既有 `sampling_plan.json`：600/327330 slots，覆盖率 0.183301%，710063 tx；版本 legacy 475996 / v0 114541 / v1 119526。
严格候选 285，已定价 285，未定价 0；样本 A 正增量 $112.468628。外推上界 $61357.26/天；最大 ceil(1%)=3 笔剔除后 $32548.89/天。
签名者簇 84；Top1 `b619EzHShebQRX7oouwUD5fUo72ai8GgcMLAHkcqfG2`，6 笔、37.26%。首次DEX协议簇 7；Top1 `pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA`，60.21%。自有程序ownership UNKNOWN。
代码SHA256 `887d56aed0558e9020f831f9e559f1a74f1edc82600eddc5bb748480b167aba7`；报告SHA256 `27b1a78000732e98515b955d56f727320a18c1b366849ec27fb6148d54543ec1`；验证：`py_compile` 通过；3笔正例 exactint 的转入−转出=signer A差额，且调用栈下有≥2已知swap；指定2zBzGt…负例有两次swap但fee payer无正向自有mint差额，排除；全部断言 PASS。
派生SHA256：summary `4466a056e5a8b38931893136cd202b96b15070bcbccc57e6031f917a6cd4141d`；all candidates gzip `9e91658245d299b073b7cadc0f1916e04b19e3e2ecacbc47b44ca789c87f543f`；sample recheck `695fe296f7d801c05fe640c0d39a5b330064499571db3c7ae90462837dcb77dd`。Top20含原始gzip SHA；全量逐笔在外置盘 `candidates.jsonl.gz`。
价格只用既有 N007 Binance SOL/USDT 1h VWAP和USDC/USDT peg cache；无新采集。
边界：租金/close、非Jito系统转账、DEX栈外A转账和exactint差异均排除；fee/tips分列不扣。抽样外推不等于全网实测、在位者净利或我方可达利润；可达净利/成本/覆盖比/分类仍UNKNOWN。N012-SUI由上级另一执行器处理。
