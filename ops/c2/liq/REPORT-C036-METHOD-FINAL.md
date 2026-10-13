[ESCALATE] C036口径最终部分验收：小CSV与链证可并入，分类器/全人口结论驳回，完整基准及经济频率UNKNOWN

- flash-high1512已退出，worker.log再次Remote end closed connection(code2/grpc,error90f5c61b…)，但留下372行工具/114行测试及4个JSON/文案/报告；没有git提交，WT两文件untracked，不凭退出通过。
- 原5测试/处理日志exit0实存；二级复跑5/5PASS(0.045s)，但覆盖不足。独立反例实复现3次错误VERIFIED：缺native trace、native字段缺失、负库存-1；tx.value>0全退回也被误拒。
- 核源safe_num把字符串UNKNOWN转0，直接违背口径；report“84.91%窗口已证套利为0”“16笔均真实闭环/23错配”“q5%–25%”无证，全部驳回。工具/测试不合入主分支、不视为可用后处理器。
- 独立读小CSV真实分层（不是逐hash）：15,680候选活动窗口；candidate计数合计1,068,688是窗口内出现次数，不是独立交易数。
- 旧verified_arb_count字段：2,366窗口有正标记、990窗口明确写0、12,324窗口UNKNOWN；正标记数合计22,946仍是未去重/旧错误分类器标签，不代表已证套利。高报告把990+12324合成13,314零窗口，错误。
- 旧gross_profit_usd字段：1,812窗口正值、1,544写0、12,324 UNKNOWN；仅已填值合计$2,393,903.79仍是旧标价结果，不是上下界/净利润。
- unverified_tx_count合计969,013亦窗口出现次数；不能据它算native trace覆盖率90.67%。所有tx跨pair去重和完整收据人口均未处理，缺失人口/定价比例UNKNOWN。
- 过滤人口基准独立Decimal复算：事件块86729116–86745520、精确两目标池，16行/16唯一hash，CSV旧profit_usd合计25212.5669865199684；仅证过滤文件可复算，不能声称这16笔全链闭环，更不能据此驳原23笔人口。
- 完整23笔与宽窗43/旧26标记的差异未取原candidate/receipt验证；完整基准UNKNOWN，不硬凑、不认已完全复现。
- 接受已有二级链证：两个不同旧大额native净-80/-66.7ETH剔出毛利榜；a557库存净-2,000,000 WALLET是反例；b274 USDG+8101.149355、NVDAx3L净0、native净0，gas5437440534000wei另列。这是token/native闭环样本，不是我方净利或年化证明。
- 频率/金额分层：候选活动15,680/约26.59天；已核经济闭环样本1；全人口经济爆发次数/月频率/净金额区间及我方q UNKNOWN。未核ERC20流入不作下界，UNKNOWN不计0，不出脚本年期望。
- 原扫描器两轮及本次新后处理均不能给全量经济结论；按协议已证部分并R046、其余UNKNOWN，不无限追加返修。若一级要求完整人口补证，须明确仅补原cache人口/唯一hash与闭环证据，不能继续旧错误分类器。
- 证据外置c2liq/c036-method-acceptance-high-20261013/c2-audit.json、rejected-source-sha.json、test_execution.log；现有未提交源保留证据。二级反例/独立分层是实际命令输出。
- 旧本机deadline1882核脚本身份后停止；无节点/生产操作。C030B-C038兼容medium14078与C038真实65min81435仍在途；继续C038只读预审。
