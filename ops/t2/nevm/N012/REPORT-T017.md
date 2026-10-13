[DONE] N012-SOL
1. 严格会计与全量逐笔候选见本执行分支报告；N003 SOL 行已更新。
2. 分支 `nevm/n012-sol` 基于 `b370ad6ef4a803a4dc9d9dd45442aed8a7a94db1`，提交 `d360474cc8e7cf88c7f770b52aa46dca3be579e0`。
3. 600/327330 slots（0.183301%），710,063 tx，失败98,259；legacy475,996/v0 114,541/v1 119,526。
4. 严格候选285，priced285/unpriced0；sample USD 112.468628。
5. 外推上界 $61,357.26/day；去最大 ceil(1%)=3 笔后 $32,548.89/day。
6. signer clusters84；top1 `b619EzHShebQRX7oouwUD5fUo72ai8GgcMLAHkcqfG2`，6 tx、37.26%。
7. 首次DEX协议簇7；top1 `pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA`，59 tx、60.21%。程序自有权 UNKNOWN。
8. Test: `python3 -m py_compile tools/onchain_research/nevm_sol_strict_n012.py` exit0。
9. Test: 三个候选原始gzip复跑，exactint transfer net等于fee-payer balance delta，真实swap栈路径断言 PASS。
10. Negative: 2zBzGt1jaAZh…两次swap但fee payer无positive owner mint delta，未入候选；USDC终态排除断言PASS。
11. Cache: frozen `sampling_plan.json` SHA `e509fef3282d6afda84e5da9e365350693f50d67ec8f6e7237133cbcbfefb35d`；N007价格cache SHA见报告。
12. Derived: candidates.gz SHA `9e91658245d299b073b7cadc0f1916e04b19e3e2ecacbc47b44ca789c87f543f`；summary SHA `4466a056e5a8b38931893136cd202b96b15070bcbccc57e6031f917a6cd4141d`；recheck SHA `695fe296f7d801c05fe640c0d39a5b330064499571db3c7ae90462837dcb77dd`。
13. Raw gzip SHA逐笔随候选记录保存，覆盖172个唯一原始slot gzip。
14. Gap: program upgrade authority/self-owned program、attainable profit、execution cost、coverage ratio、final class仍UNKNOWN；抽样外推≠全网实测/可达。N012-SUI待另一执行器交付。
