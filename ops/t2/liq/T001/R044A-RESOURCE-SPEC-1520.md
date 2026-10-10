unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是t2-liq的三级执行器，R044离线准备，当前同档agy gemini-3.8-flash-high，spec更正重派，不算升级或新失败；准备期限2026-10-10T16:04:35.904820+00:00，60min（不含根启动的900s冒烟和7200s影子运行）。CWD只在自己的worktree；不改他人分支。不做真实交易、签名、下单，不加载/读取/打印/复制任何钱包私钥；不设置RH_LIVE_ARMED、不碰LIVE_STOP。只用rh-engine shadow子命令，严禁run或live。禁止删除/rm/reset/forcepush、systemd/cron/节点服务/路由改动，不碰18.191.158.48。只允许Ohio3.18.104.246读取公开状态和部署研究文件，SSH引用~/.ssh/aws-rh.pem；禁止读取钱包文件。用户允许Ohio~/rh的现有输入只读副本，优先本地归档；严禁修改Ohio~/rh。本task数据、tmp、cache、构建都外置盘，不往Mac主盘写大文件。新Ohio目录只能/home/ubuntu/ohio_research/r044-shadow/<run>/。
共用资源合同：第三方免费RPC，全部请求（包括批量元素、初始化/复核/事后）合计≤10rps，要求根可审的统一gate（滚动1秒总量≤9，留安全余量）。429或JSON报quota/额度错误立即锁存停止全任务并notify；不自动换端点绕过额度、不付费。key只环境/文件引用，不入命令行/日志/报告。只公开官方RPC优先，不主动配置付费API。不得启动真实feed（可选项本轮默认不用，feed-arrival字段UNKNOWN）；无需碰liq-feed.lock。新WS订阅/HTTP轮询是第三方状态源，须受gate记账；push事件仅统计，不虚构RPC调用量。
现有材料：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/T4B_ENGINE_TRI_CN.md、T5A_RUST_HOOK_MODELS_CN.md；输入候选ops/tri3/data/inputs/tri3_focus_watchlist.json、tri3_focus_pair_persistence.json、rh_tax_probe_cache.engine.20261006a.json、pair_persistence_all3_f7976d5.json、census_watchlist_p3.json；/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T004-logs/inputs/rh_tax_probe_cache.engine.20261008a.json。旧输入必须记录生成时间/mtime/链上block覆盖、SHA和freshness，不能将旧tax视为当前已证实。缺可信tax/hook/state fail-closed；第三方readonly重建遵守统一gate。
原始输入和证据只读，输出OUT_DIR=/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R044/<A或B>。小脚本/报告/索引进repo。完成commit只自己的路径，写首行[DONE]/[BLOCKED]的中文REPORT，给测试原输出、SHA、文件实际存在、gitstatus、未决项。数字来自数据，不能先写结论。准备任务到期/worker退出独立PID守护通知根，不能靠自己自报。长跑必须根自己起：你只交脚本+RUN_PLAN+冻结pack，不自己后台跑900s/7200s，不模型常驻等数据。完成本阶段立即退出。
反造假三条原文：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

# A：选分支、冻结二进制与安全gate、输入、根可启动的冒烟/2h计划
CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r044-shadow-a，branch liq/r044-shadow-a，base da242df2。核ff85a942、72122957、da242df2哪个同时有shadow+tri3+T5A。核git文件/调用链，若base没有tri3可在你自己的树择取批准候选版本（不改别人的branch，不reset），记录选定commit及最小差分。T5A模型仅存在不等于engine实际启用；hook未集成则先使用非hooked V4，报告明确被排除池/漏报覆盖边界，不凭空补大hookintegration。
参考cargo zigbuild aarch64-unknown-linux-musl，CARGO_TARGET_DIR与TMPDIR显式外置、jobs2。可读R040旧交叉构建方法/工具，只编译你的树，不重用可变他人artifact。构建--features tri3，shadow命令必须--enable-tri，Ohio核SHA；不要假定shadow就不会初始化sender/key，必须核shadow路径调用图并提供禁止签名/发送的dry/fake测试证据。
实现一个全局HTTP/WS只读gate或安全bridge，让engine所有RPC都过它。拒绝发送/签名/account类方法，白名单eth_chainId/blockNumber/getBlock/getLogs/getTransactionReceipt/getTransactionByHash/eth_call/getCode/getStorageAt/fee读类/eth_subscribe logs或newHeads；禁钱包方法及读不相干账户。所有业务逻辑shadow、无probe/privatekey/keyfile配置。第三方WS不可用时可在同预算内用HTTP→本地WS bridge，但明确状态到达时延、block gaps、backfill、reorg/unknown；不能漏gap后仍报PASS。原始RPC响应/每端点计数/latency/requests滚动1s峰值/429/误方法拦截落盘，不泄露有keyURL。hard-stop marker被监督进程发现即终止本task子进程组，预算错误不重试。须测试429、JSONquota、batch元素计数、rollingwindow≤9和发送方法拒绝。
准备输入优先上述本地现有归档；当前pool状态按明确block初始化、来源和时间戳保存；tax过旧应只读重证或标UNKNOWN禁决策，不能eth_send probe。启动时记录activewatchlist、池/环路数量，确认两腿+tri3都实际wire进pipeline，0正机会不构成冒烟失败；state incomplete/coverage low需标限界。
产物：tools/r044_*.py或sh、必要最小Rust改动；READY.json：selected_commit、binarypath/SHA、packSHA、input路径/SHA/time、read-only gate安全证据、tests、run命令数组（无token）、默认外层timeout960/900冒烟和7260/7200正式，OUTPUT只新Ohio目录。RUN_PLAN.json包含根启动smoke、验收函数、smoke PASS通知后再启动2h、finish阶段保存decisions/tri_decisions/corpus/tape/metrics/gatecounts/exit，429立即停通知；一次性研究进程，不是生产service，无资金，不自动重启。15min冒烟PASS要求正常持续900s、链4663、状态新鲜并有真实更新、两腿和tri3已启用、有日志和metrics、峰值≤9rps、无429/额度/禁方法/key加载/发送，决策数可0但说明覆盖；有state/gap问题不能谎称PASS。
与B的数据接口：统一manifest runUTC/blockfirst/blocklast/coverage/timing定义/configS哈；decisions原始不改，另外side-index恢复检测时刻、pool循环、amount/gas/net单位与token标价。B读你的冻结schema，不等最终数据；写R044-DATA-CONTRACT.json。所有RUN_PLAN中的长流程根审过才跑。完成后notify [READY] R044A SMOKE PACK，再退出，不代根跑冒烟。

## 第2档执行指令（首档交付失败，不是等待批准）
首档flash-medium于15:08:54Z exit0，仅输出未勾选计划并请求审核，无任何实现/构建/测试/READY，交付不可用。按用户阶梯v2升级agy gemini-3.8-flash-high一次。用户已授权实现：直接执行所有准备工作，不要只输出计划或等待确认，工具mode accept-edits。保留原16:04:35Z截止，总准备预算不增加。先在自己的树引入ff85a942完整shadow+tri3依赖闭包，明确非hooked fallback；完成gate+安全验证+Linux构建+输入manifest+READY/RUN_PLAN，实际命令和测试证明交付。若预算不足或有真实阻断，报告已完成项及原错误，不得声称准备完成。仅pack准备，长跑根启动。

一级15:14Z明确本次是spec问题：同flash-high重派，不新增失败、不升级；原16:04:35Z截止不变。不要请求Proceed/审核计划/等待许可，已有授权直接完成准备，唯一禁止自主动作是900s/7200s长跑（由根启动）。
## 一级15:15Z最终计数裁决（覆盖旧失败/升级叙述）
A/B之前medium plan-only和本次替换均属spec问题，不算执行器失败；失败计数归零。当前flash-high同档重派，accept-edits直接执行完整准备，必须交代码、实际测试、就绪运行包；A还必须交真实aarch64二进制。不要请求Proceed/计划审核，已有用户授权。原16:04:35Z准备截止保持，长跑根启动。原日志/缓存/代码全部保留，不能删除。
## 一级15:15Z最终计数裁决（覆盖旧失败/升级叙述）
A/B之前medium plan-only和本次替换均属spec问题，不算执行器失败；失败计数归零。当前flash-high同档重派，accept-edits直接执行完整准备，必须交代码、实际测试、就绪运行包；A还必须交真实aarch64二进制。不要请求Proceed/计划审核，已有用户授权。原16:04:35Z准备截止保持，长跑根启动。原日志/缓存/代码全部保留，不能删除。

## 一级15:20Z资源与延迟硬要求（覆盖原冒烟验收合同）
Ohio只有2vCPU，900s冒烟必须每10s落盘rh-engine实际CPU/RSS和block→decision延迟ms，报告中写明峰值/持续超限与缩表情况。CPU口径：process CPU按单核100%（可到200%），同时报告进程/2CPU归一化、整机busy%；连续3个10s样本processCPU>80%视为持续超限（保守闸门）。超限先终止本次shadow研究进程组保留证据，缩小watchlist（保持两腿+tri3有可观测闭环子集、记录旧新count/SHA和excluded池），再重新900s冒烟；最多两次缩表（原→约半→约四分之一），仍超限BLOCKED notify，不循环无限跑。429/quota不属于CPU缩表重跑条件，仍立刻停且不自动重试。缩表本轮只限无资金影子任务，根启动重跑；禁止动生产进程/输入原件。
现有ff85a942决策有recv_ns但没有逐decision结束时间，metrics只在end写histogram；不能靠tail写盘时间或整秒block.timestamp算ms。为shadow输出增加无发送行为变化的最小仪表：每block最早本地状态事件arrival CLOCK_MONOTONIC ns、decision_ready_mono_ns（两腿gate/tri结束各自），逐decision block_arrival_to_decision_ms；两个时间必须同一clock。输入源若HTTPbridge则明确arrival指bridge/engine收到该block状态事件而非sequencer出块时刻。新heads vsfirst-log口径区分，未知时钟字段写UNKNOWN，不用整数timestamp伪精确ms。
CPU sampler每10s读取/proc/PID统计CPU增量和VmRSS，按采样窗口输出decision计数及block→decision p50/p90/p99/max/n/UNKNOWN，允许每窗0decision但n=0标DEGENERATE。同时记buffer/flush延迟来源；必要时stdout或独立低成本metrics sink直接写decisions timing side-index，别只测async flush。采样进程也由根本task监督，退出/timeout/429清理自己子进程，禁止常驻。
READY/RUN_PLAN必须带上述采样器、CPU闸门及每次縮表重跑的条件，输出cpu_rss_latency_10s.jsonl和RESOURCE_SUMMARY。根审二进制SHA+fake监控数据+统计CPU计算测试后再冒烟；2h使用最终PASS的冻结watchlist，统计覆盖差异。两次CPU缩表重跑是一级15:20授权的有界自愈，不改RPC≤10rps规则。
