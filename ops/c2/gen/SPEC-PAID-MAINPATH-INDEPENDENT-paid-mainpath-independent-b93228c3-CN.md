unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
默认 agy gemini-3.8-flash-medium，独立只读验收。源码已冻结 e5a390db1642252d5c039f0043f33811c5216a21，精确父 d16a62e1bc54834b204f4b861188dd3aa1a4de1f。WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-observer-paid-mainpath-code-20261014T1241Z；OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/paid-mainpath-independent-b93228c3，作者证据=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-paid-mainpath-code-20261014T1241Z/final-validated-v4。
只允许新OUT写文件(open x/mkdtemp)，不得改源/测试/git/生产，不SSH/HTTP/RPC/读key/签名/发送，不后台。内存300MB内，任务20min内。已有39必要回归/19observer回归原始输出要核，不把旧generator16setupError说成PASS，两代表在d16已复现。
先rg+AST交付脚本和source diff防删调用；命中机械替换自己的测试工具后复跑，源码命中则报告不要改源。所有数字主代理会重算，拒绝字面量零事件。
逐项带file:line和真实mock反例：1 paid head/getLogs/eth_call均20CU/0.30每百万；receipt只清算且公共，普通事件费用UNKNOWN；2 strictprofile/proofSHA/坏ledger/bool/anchor/day1.9M月10/prepaid10余额<=2/50&80告警，所有methodcap先于key和dispatch、重试扣费不减；core<=150行；3 head21600/logs21610/call51790这95k总帽是否真实覆盖所有调用路径？bootstrap/refreshed-universe/perblockMC/split408/price/retry全部按真实源码算，成本模型非把硬帽冒充足够需求；head没有retry余量/getLogs仅9余量的风险明确；4 logs2..20实际observer路径排序去重/冲突/removed/畸形txindex/canonical/reorg，不只测另一个未用辅助类；5 paid不可用不免费fallback，不推进失败cursor，不丢pending log缓存，process_block pop缓存后失败重试是否漏/重复；6 run启动head异常、初始化和refresh付费耗尽是否bounded stop，HB含head/lag是否新鲜；7 poll实际处理+sleep4的追平吞吐UNKNOWN，不把数学上限作运行PASS。公共header查验会与S0共享1rps，评估最坏需求但0新RPC。
写REPORT.md、RESULT.json、实际counter脚本stdout/exit/SHA，可写REJECT/PARTIAL并列重要阻断，不改作者代码。禁止真实key读取，不触碰账号余额或资金。
