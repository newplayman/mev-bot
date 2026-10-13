unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是三级 agy gemini-3.8-flash-medium；本任务是一级16:12Z新P0生产故障，不是旧BATCH-PROGRESS第三轮返修。只做本地修复与mock，二级验收后自行依一级预授权部署/重启；三级不得SSH/联网/部署/生产启停。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-p0-progress-20261013
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-p0-progress-20261013
截止2026-10-13T17:15Z。单进程RSS<300MiB，缓存/TMP/测试证据只外置；不提交、不删除（测试也不得清理删除）、不碰ART、其它分支、资金、钱包、签名、私钥、key2、~/rh、18.191.158.48，不派下级。
WT research 7个相关文件已由二级复制实际生产版本；production-before/含源码/输入/offset/HB/alerts/rpc_log/loop_stats及sha256.json，冻结不改。不要移植旧BATCH-PROGRESS未完整验收的大journal候选。
事实：新机S0 PID2133741在15:46:40Z RpcFailure HTTP525退出，无替代。observer2684789与shadow908277在跑不能碰。offset130672/累计line_count168/11:37:03；positions文件现338行。alerts line_no12736实际是loop_index，不能称输入12736行。12:09起此loop经历多轮2400hourly暂停和120per-position BudgetExhausted，最终525。实际代码/端点以冻结版本为准，根因需逐点file:line+mock入口证明；检查整批处理与逐仓报价回退/市场状态查询、暂停是否循环/offset何时写、被丢掉的行，不能凭推测填结论。
要求最小生产修复：
1. 对每个输入仓位设硬请求上限（最多现120，不抬高），含失败/轮换/collect_state/quote全路径，不能在报价或重试中reset逃逸。超限先持久写明确UNKNOWN记录（input身份、市场/borrower/B0、预算/原因、源码引用）再跳过，不能产出可发送或收益0。
2. 批次进度逐仓或小批持久推进，不让一个大batch四小时占着旧offset；真实输入行号/byteoffset/当前仓位写HB，loop_index另列。必须保留未成功、未经UNKNOWN持久记录的输入，不能提前整批offset吞数据。正常、预算UNKNOWN、不可用端点、429/hourly暂停的mock入口跑多行证明推进/剩余保留。坏/半JSON仍failclosed，不跳过伪成功。不回退生产offset、不重放已消耗历史行。
3. HTTP525应禁用实际故障端点并仅轮换免费publicnode/drpc；不加入llama（已有525），不用key2。共享串行<=1rps/单并发、总rolling-hour2400保留，429仍整个该端点暂停600s。失败轮换也消耗原总预算/每行预算；不能每换端点重置计数。近端eth_call/读取可回退，历史publicnode archive拒要UNKNOWN而非死磕。所有端点失败则UNKNOWN终结该仓位/明确HB，不无限retry或重启风暴，保留原安全stop。
4. 重启不得借机重置本小时用量。检查现rpc_log是否有可靠时间；不足则写恢复建议：新进程保守暂停至旧进程退出+3600s（16:46:40Z）或其它可证更严界限，绝不假造0。需要闸门持久状态可小范围新增，独立于RPC日志正确计失败请求；不要改其它生产消费者。
5. 给二级明确部署文件清单/SHA、备份方式、start_pipeline.sh执行步骤、前后PID/HB/offset核、STOP存在时禁止起、失败回滚方案（不删除、不offset倒退），并检查启动参数兼容。只写方案，不执行生产。
测试要用实际candidate_loop入口，两个仓位第一120耗尽UNKNOWN第二可继续；长batch中断后持久进度不重处理已终结行；525禁端点→免费回退成功/全失败UNKNOWN；429暂停/2400不增/STOP可打断；网络全mock，不用耗时真实600s。测试fixture长期保留DATA，不用删除型TemporaryDirectory。现有相关S0测试运行适量，任何失败如实。报告<=40行DATA/REPORT-S0-P0-PROGRESS.md、diff.patch、manifest.json、tests.stdout、反例结果及UNKNOWN。
结论必须由真实数据翻转，禁止预写PASS。只证工程推进；0候选不是0清算，也不能假填3条。第一优先是S0≥3可发送逐对对上目标的管线恢复。
