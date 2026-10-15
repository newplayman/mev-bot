[ESCALATE] T246 19:28Z 已查清缺失角色：S0 continuous 影子签名器，不是已停 observer

时间：2026-10-15T19:29:57.768038+00:00，早于20:00Z期限；仅只读SSH/本地源码核实，无生产重启。

结论：Mac /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-process-role-t246-ptoq1sma/first_sendable_watch.before.sh 的匹配式为python.*(s0_pipeline|s0_candidate_loop|s0_continuous)[.]py，**不含gen_c112_base_shadow observer**。旧“应为2”源自候选管线+持续影子两独立S0角色；pipeline替代旧candidate PID2133741，旧908277是s0_continuous.py（非observer）。因此一级给的“若为已按裁停observer则期望改1”条件不满足，未把缺失改为健康。

实际19:28:25Z /proc全表按脚本精确匹配：仅3696337 s0_pipeline.py，cmdline SHA 9c0a481100367a6b3c407a294007210e160412dbd8faf3439b9e08a498510ef0、cwd /home/ubuntu/base/c112、线程2；908277/2133741都不存在，未见替代continuous或observer。pipeline源码SHA6cf0bb5b，说明角色是candidate loop+watchlist单进程；s0_continuous SHA780b93a5，源码2行明确Seven-day counterfactual signer/never broadcasts、12/88行sign_event、109行continuous_signed输出。

pipeline非停摆：candidate HB 19:27:16Z附近（实测age69.081s）/processing/line1538/offset596910/watch_worker_alive=true；WB19:20:05Z（age499.76s）、205仓/coverage1/487请求/495.7s。此为存活与批进度事实，不升级为fresh observer/可报价PASS。只读日志尾仍见原2400/h GateTrip/408，本任务不改原闸或重启。continuous_signed.jsonl在默认位置不存在（没有读取任何key/签名内容）。

影响：缺continuous新的影子签名记录/S0签名引用，不等同watchlist+candidate整体死；首条本可发送和S1对S0引用闸仍不完整。Base LIVE关，无新增资金风险。新机observer已停属于另一独立阻断，不能用它解释S0计数缺1。

退出归因边界：未找到旧908277按裁正常停的原证，精确退出时间/原因UNKNOWN；不臆测429/7天到期/STOP。源码可在schema/4xx/连接预算/STOP/窗口完成时退出，哪个发生须旧日志进一步核。不得盲起旧continuous（会读key/签名且连官方feed），更不能因一级允许研究管线重启而扩大为签名器授权。

具体监视+恢复方案已落 S0-MONITOR-ROLE-PLAN-T246-CN.md：按pipeline与continuous分角色各期望1、observer独立STOPPED_BY_POLICY；相同缺失健康键只发一次/恢复再报，约8–15行Mac守护小改，先报审不动原脚本；保真实continuous缺失状态。运行恢复等待现(a)码/t2路径过验后，按各自服务/新feed与t2本人信封授权形成精确启动包，不自行重启。本轮没有停止/重挂Mac守护，所以旧重复告警尚未被本线静默消除。

实际原件：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-process-role-t246-ptoq1sma/REMOTE-READONLY.json、SSH-EXIT.json(exit0)、MONITOR-IDENTITY.json、first_sendable_watch.before.sh。本轮0生产RPC/付费/生产写/启停/私钥读取。T244档2/gpt-6-luna/xhigh/第1次93560继续，未重启/未占RH。
