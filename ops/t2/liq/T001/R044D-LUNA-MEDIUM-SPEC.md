unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是t2-liq三级。一级明确R044D direct gpt-6-luna medium45min（不是自动跳阶梯），绝对截止由wrapper。交完整代码/测试/真实输出，不只计划。只本worktree本题files；不改engine/原source/其他branch/共享INBOX/TASKS，不删除/reset/forcepush。不真钱/签名/发送/钱包私钥/secret/env/~/rh/生产/OhioSSH/feed/在线影子。key仅根Ohio source，同只读gate累计记账，Mac绝不接触key，代理/重定向禁止。
数据源只读：
A C最终根冻结 /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/R044C-final-root-review/data/（candidate_universe.json、order_comparison.json、counterparty_comparison.json、orders.json、signals.json、hit_economics.json、raw_cache完整request/response/ledger、case indices）。C代码92188689/index3889b73a，根15tests/真实重跑/raw3x3PASS，唯range区间重复计数不验收，块coverage完整。
B 正式engine /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T202745Z-formal-frozen/formal/decisions.jsonl、tri_decisions.jsonl、metrics.json、bridge.range_ledger.jsonl、run_config.json、rpc.responses.jsonl.gz；pack/inputs/watchlist.json、tax_cache.json、INPUTS_MANIFEST.json，FROZEN_SHA256.json。
C 一级/根报告本仓ops/t2/liq/REPORT-R044C-FINAL.md、T001/R044C-RENEWAL-ROOT-ACCEPTANCE.json与gate关闭证明。旧partial713/127已取代，所有分桶必须基准最终：Hit5（3唯一tx）、FN759=无信号123+有信号无order636、FP上界261、UNKNOWN3，order269。
root gate READY明确在本树 out/r044d/ROOT_GATE_READY.json，endpoint localhost18600，workercap2999；根D preflight1计入本D<=3000，同formalstate71473→硬上限74473，12rps、batch逐元素记账，429/额度/网络UNKNOWN即停不重试不切endpoint。D使用新ledger/count/ID r044d-*，不重置上游账本，不用C的剩1072扩大D。持久count fsync在dispatch之前，response ID/SHA核验；方法仅eth_chainId（根已4663不用浪费）、eth_call、eth_getCode、eth_getBlockByNumber（仅必要历史状态价证据），禁止任何其他网络/SSH/上游探寻。
原一级任务四条（必须执行，不改口径）：
1 有信号无order最终636笔，按decision/tri日志实际拒绝原因分桶：tax UNKNOWN failclosed、tri state不完整、利润阈值、gas、冷却、其他；每桶unique对手tx数与原生asset/actor毛利合计。一个tx多相交signal拒绝原因可多label另列，但主分桶互斥且636对账，主因按实际gate顺序/明确证据定义，无法定位就UNKNOWN不猜。只共同pool/[arbN-3,N]原窗口关联，不把任意邻近tri cycle当同一路径；two-leg与tri单列。如tx按636定义本来都有signals不能把tri遗漏当真实根因。
2 无信号最终123笔：pool outsidewatchlist/bootstrap失败/state不完整/event未送达/path不枚举(>=4跳)分桶，原因须具体source_line+pool+block匹配。FN范围已allnonhookwatchlist，outside正常0不能捏造；无bootstrap逐pool失败证据就UNKNOWN，不由全局jobsfailed推到特定tx；tx≥4swaps不等价4hop枚举证据，需真实pool/token路径。
3 FP261抽30笔，deterministic selection把规则写manifest/复算明细。用信号块N作为eth_call blockTag（非latest），可用已部署可信官方quoter的单/两腿路线报价，router ABI/地址必须已有冻结/官方repo证据，不能构造不存在函数或钱包发送。实际ETHCALL raw与params/SHA全部保留；失败归UNKNOWN，不将返回0/revert当报价无利润。真实raw nominalout−in−我方估算gas同资产才profit，税从真实manifest时效UNKNOWN，不造0税；过期状态/精度归因有数无证UNKNOWN。分成可核报价正但无对手、报价错误(状态/税/精度有据)、UNKNOWN。只quoter正报价不足证明转账实收税=0，可明确quote-positive tax-unknown。不能假测覆盖真实output，输入source冻结。
4 回答“修掉最大拒绝原因，命中率上限多少”：必须按uniquecompetitortx与uniqueHit3一致单位，在C观察样本范围做假设上界；关联signal多次去重，不把orderHit5混除FNtx759。说明不能因零净额观察cycles就宣称实际收益增长；更真实机会分母缺WETH/trace就经济UNKNOWN。输出基线+该桶unioncandidate上界，reachableprofits按资产分别，不跨币。
一级01:00Z追加WETH/经济闭环：不要猜。先在chainhead对watchlist里有官方归属的Uniswap V2 router调WETH()与V3 periphery调WETH9()，两结果一致才采用；实际请求selector运行时keccak，不抄未知，记录router和返回WETH getCode原字节SHA/chainId/读取块。从本repo已冻结部署/官方地址ABI文件小范围rg（排除secrets/*.env/rpc_raw/target/tmp），不是任意pool合约。没有两路官方地址证据就UNKNOWN，不能拿token名称当primaryproof。不把getCode非空自证WETH。
拿到WETH后先对Hit5(3唯一tx去重)及FN抽30样本做Transfer+Deposit+Withdrawal+tx.value闭环，不含内部native（标注），不重复计wrapped/mint/native腿；现C fulltx全已有，不要重取receipt。最多500新请求子预算（包含router/WETH发现/有必要同块定价calls），属于D3000内，不另加500。nativegas可以与nativecash同单位扣，WETHcash与native映射有证后才扣；USD缺同块价就分asset/raw。发现零tokendelta纯路由不等于盈利套利，保留counter证据。publiccycle_closure参数优先复用，不改别线公共module，必要做本题wrapper。
性能：按block索引signals/tri，不能每tx扫描150k allsignals；gzip流式，本机主盘无大文件。outputs/TMPDIR只能本外置out（见deadline）；固定源SHA mismatch failclosed。真实report最后生成<=30行，fakeout绝不覆真实report。
交 tools/r044d_diagnostics.py、tools/r044d_readonly_collector.py（可复用但新READY/path/count）、tests/test_r044d_diagnostics.py、ops/t2/liq/REPORT-R044D.md；out/data桶逐tx/原因source/asset gross CSV/JSON、30FP历史quote raw与明细、Hit/FN经济closure、upper-bound、summary/manifest/sourcesSHA/gaps、实际commands/stdout。至少测试多reason主桶去重636总和、unknown source不猜、window和pool交集、正负/税unknown报价不虚判、closurewrapped不双计/native内部unknown、gas取order载荷、修最大桶上界单位、额度/429锁存、批量乱序ID、report隔离。
提交只本题files/newSHA/status后退出，由根≤15min验收，不自派/升级/延预算。就算做不完，也交有据partial+UNKNOWN步骤，不装完成。全任务45min截止，网络额度与经济500子预算均强制。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

