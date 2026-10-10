[DONE] R035 luna medium30min返修已派，20次待新diff审过
实际派发约2026-10-10 03:38Z；硬截止04:08Z；当前2026-10-10 03:41:12Z。
执行器/root/r035_threaded_feed，gpt-6-luna medium；唯一writer在同原预算内，本线不模型监督。
独立树wt-liq-r035-threaded-feed，branch liq/r035-threaded-feed，基线17aa2e84（用户审过b854a1b8）。
五项：独立feed线程持续arrival戳；age>50ms或seq落后>=2陈旧闸门；ARMED预落盘+热路径零fsync；全段journal/结果计时；G018真实重复sender同池共现top1–2竞争池。
“2个以上”按保守包含2，fake边界明确；ARMED崩溃需锁nonce，未发NOT_SENT_DISCARDED，实际UNKNOWN停不重试不释放。
ARMED耐久失败/异步queue溢出/后台writer失败不得放行；读线程join关闭后解统一Ohio feed锁，始终1连接。
配置保留day$1累计$3/10-16、唯一probe路径/零值自转账；新max20模板与竞争池证据SHA交审。
输入G018 docs及外置raw swap日志/候选对/txindex/result，严禁router代pool或共现代因果；V4保留manager+poolId身份。
作者需fake main E2E、读线程不被准备RPC阻塞、stale/armed/fsync0/restart/async异常等反例，完整diff/SHA/stdout与短report。
全offline/fake，无真实RPC/feed/SSH/key/签名广播；不合根、不跑20。
此前真实5次03:31–03:33Z已结算/nonce224/latest=pending；journal0 UNKNOWN，upper$0.0058315348815030010/累计upper$0.0256833362808269390。
spot费用约$0.0053；recv读出打晚/约130ms热路径为一级review结论，本轮不得当完整分段采样。
规格T001/R035-THREADED-FEED-SPEC.md；审过后再预飞/唯一feed/max20→对账→分布报告，不追加旧池样本。
