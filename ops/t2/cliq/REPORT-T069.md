[ESCALATE] T069：一级17:04Z新G1判据已实派单一luna作者，先20块；合约保护/费用进入非作者复核。
时间 2026-10-14T17:09:04.176454+00:00；新判据取代旧“所有tx/Nitro完整transition/全部receipt一致”。最终截止2026-10-15T12Z。
- 执行标准用户type0x0/0x2，skip并计0x6a/0x64，ArbSys等stub列语义/来源/调用数；其余type单列UNSUPPORTED，不伪装完整Nitro重放。
- 正确性闸=追踪真实池块末slot0/liquidity或V2 reserves，与同N eth_getStorageAt逐槽完全相等；oracle只作验证，禁止填进REVM/cache/quote答案，不能未被标准tx触及的静态池充样本。
- 计时从收到交易原文bytes起：decode→REVM标准tx→池后态→真实环路决策→隔离测试key签名，同event全段p50/p90/p99；真实miss和coldRPC分类，预装cache外耗时声明，不加各段p50。node级CPU判与AMD实测分开。
- M4单一作者codex gpt-6-luna high actual29977/launcher29976/guards29978,29979；start17:04:39Z、首检查点17:22:39Z；20阶段<=240家庭RPC/256MiB，200需预审沿累计<=1500RPC/512MiB；AMD nice10/4GiB/j1/oom1000，既有cargo绝对路径，不读真钱key。
- 旧cache22439/旧V3retry22472经knownPID/PPID/comm核验后只TERM模型；保留全部产物/背景科研，不停生产。状态SUPERSEDED，不计质量失败，不另派M4作者。
- 后续=source/tests/2smoke可审后有限后台20块；首20有真实数据及正确性闸过再扩200。当前尚无新样本，G1 UNKNOWN，不把计划当已跑；首检查点必须给实际build/jobPID/剩余ETA。
- 合约fee R2 actual11900真实luna（转发模板agy误标）exit0/17:01:24。已有新原件：eth_call/estimateGas第三state override、8负例报告、route01费用估计。
- c2只抽2原负例：MINPROFIT=INSUFFICIENT_PROFIT、OWNER=ONLY_OWNER，JSONRPCid/error.code3/reason正确，完整Error(string)需独审；锁置位拒绝≠真实嵌套重入、MIN_OUT≠借款欠还证明，不把8例字样当全保护闭环。
- c2独读estimateGas原返回597398、乘baseFee30542000=18245729716000wei；历史gross13739110446457，差−4506619269543wei；3×费用代理54737189148000，旧minProfit0不达门。估计≠实付，不外推日净/宣布放弃。
- R2 offline_results fee_status=UNKNOWN/without_unresolved_l1与report fee路径PASS需独审；NI四值未继承运行时覆写，route02/04新费未得，不宣称含L1完整闭环。原总60RPC/266788B声称限额内，2未预登记探针已记录纪律事件，全部间隔UNKNOWN不PASS。
- 新非作者AGY flash-medium独审actual32185/wrapper32178/launcher32177/guards32202,32203；start17:06:22→17:24:22Z；RPC0/SSH0，不改资金代码，只核原source/runtime/8原因/费用与预算/golden，给各闸剩项。
- 本轮实核luna1+agy1=2<=4，无下限。M4只有luna一个作者；合约审计独立不抢同代码路径。未签真钱/发交易/部署/启停生产，LAT4仍未切换。
- 原件：codex-t2/c2liq/m4-g1-single-author-20261014T170437Z/dispatch.json、rh-protect-fee-independent-20261014T170619Z/dispatch.json及root-2cases-fee-arithmetic.json；R2原raw在wt-liq-rh-protect-fee-r2-20261014T164949Z/evidence/rh_protect_fee_r2_20261015T1651Z。
- 过完整合约闸即报一级等待用户本人部署确认；现新增独审预计17:24Z交首件，c2随后抽验；部署后早退单笔冒烟准备已在T066六项，不借旧self-transfer探针信封发送合约call。
