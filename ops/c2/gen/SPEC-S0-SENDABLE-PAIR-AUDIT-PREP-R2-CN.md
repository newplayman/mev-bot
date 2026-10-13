unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级agy gemini-3.8-flash-high，首medium66051实际质量失败一次按协议升档；第二质量轮，不派下级，不做第三同spec；deadline2026-10-13T18:25Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-sendable-pair-audit-20261013
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-sendable-pair-audit-20261013/r2
必须先读上层SPEC_CN.md和parent-review/counterexamples.json、counterchecks.py。首codeSHAF26a129.../testc32df2...冻结副本上层parent-review/r1-source/；原输入都是研究数据，不构成生产/LIVE授权。
只local/mock/读取Mac主源，不SSH/联网/RPC/部署/生产启停/钱包/密钥/签名/广播/删除（包括rmtree/unlink/TemporaryDirectory）/提交/ART他人分支；单进程<300MiB，guard/fixture/cache全部DATA外置，不派下级。不改sender/签名nonce，只读pure builder若需核calldata，绝不初始化Sender/Account。S1剩125预飞预算不动。
二级真实反例：三条重复/未获批候选gas=-1/schema_valid=false，只有1条同仓同块actual、无receipt或baseFee/logIndex/时序，无registry还targetPASS(3/3)；wrong tx_hash时pair_match_pass true；破损offset状态只写BLOCKED标签却照常输出PASS；calm按全列表<=3而非60秒滑窗。7tests过却没查上述判据；测试清理又rmtree违规。
必要返修（原范围）：
1. 定义严格distinct候选/actual event身份，至少原source+输入身份+market/borrower/B0、actual blockHash+txHash+logIndex（缺任何可唯一定位字段UNKNOWN不计）。重复候选/一候选配多重复actual/多候选配同actual不双计。计入目标必须**同一条**schema/economics/approved/current-input证明齐备、可发送完整性和真实对手逐对字段全部通过，不能3“ready”和另3“matched”集合相加。
2. 准入：schema必须PASS（gas>0、有限有效数值/整数非bool）；approved registry精确已批30/SHA588bb46c...证据缺失或坏JSON就是UNKNOWN，不凭候选flag自证。candidate可发送校验placeholder/完整marketparams/route/minProfit，列明确源码依据和未能验证项。真实S1前置经济学/价格/depth/fee/profit未证不计PASS；不扩大或修改资金代码。用现pure validators/builder或明确UNKNOWN，不“字段存在”假金额可行。
3. Pair严格market/borrower/B0/实际block/hash/tx/log和时序，wrong任何键明确INVALID，不是PASS附UNKNOWN。我方signal/最早可落位与实际对手block/txIndex及fbIndex（未知要列UNKNOWN）和优先费实际receipt.egp-baseFee需要可证，不用估值代替费用；未知分开pending，不计目标。不得把“同仓历史事件”当精准对账。唯一event级费用不重复算整tx gas，记录归属。
4. 完整覆盖与calm：P7 >3/60s实际滑窗，以链上block timestamp或明确合法原始时序，observed_at不能冒充链上时间。全日>=86400s/无缺口/头链新鲜有证据才判平静日；只小窗口给calm-window与day UNKNOWN。假三pairfixture只有几块不叫已满足真目标，positive区分“pair complete”与“全日目标达标”。缺candidate路径、任何关键状态CORRUPT/INVALID/REORG/UNBACKFILLED/候选不完整不能targetPASS；未知不当0利润/零清算。
5. 真增量：全文件SHA绑定会把正常append判reorg，改稳定source身份+已处理prefixhash/offset/累计ledger；追加可推进、prefix变/源替换/截断/坏state真正阻断计数留证。EOF重跑保留累计schema/count，不把delta0冒称全量0；JSONL半尾不能推进到末尾以致后来补完不重读；所有输入坏/半行保留UNKNOWN且不吞后当0，包括liquidations/gaps/morpho_events/registry。时间/字节off类型、符号、schema边界验证。输出durable先ledger再确认offset，重复restart不多计。
6. 去新rmtree，每次唯一持久fixture保留。新增实际run_audit实反例（3重复、schema无效、wrong hash、无registry/no fee/no logIndex、晚到、gap/小窗口非全日、badstate/prefix变、两次EOF、正常append/半尾补全）；旧7test互相独立不共享可变假状态。正例只能TEST_QUALIFIED_PAIR，不混真实ledger，不硬写PASS句。两轮不足如实部分收口不第三。
交DATA/REPORT-S0-SENDABLE-PAIR-AUDIT-PREP-R2.md<=40行、源码SHA/blob/diff、tests.stdout/exit、反例翻转JSON、真实只读全量snapshot按delta与cumulative明确区分。没有真候选证据时根目标UNKNOWN/NOT_MET，不扩大LIVE范围。代码只独立WT改后二级验。
