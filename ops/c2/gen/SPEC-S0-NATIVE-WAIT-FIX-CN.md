unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级agy gemini-3.8-flash-medium，新增runtime持续peer长等待的独立实现任务（诊断63359已收口），默认medium，不派下级。deadline2026-10-13T20:00Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-native-wait-fix-20261013，HEAD29ee12f9，即生产S0 hguard9204...
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-native-wait-fix-20261013
必读兄弟s0-native-wait-diag-20261013/{driver_competition_sim.py,fixtures/sim_contention_1/raw_timestamps_audit.json,parent-review/driver.stdout}。二级同驱动独立持久fixture复跑再次S0第一请求被24次observer持续peer挤到最后，约28s，min间隔1s/3参与者全完成。仅证明存在持续竞争拖延，不“必然无限”等宏观推断，不把947s整轮全部归因gate。
此为29ee上线后新runtime947s/分钟级等待修复，与旧2质量轮有限6派发+429安全任务分开；原任务不第三。只改S0/research host_rpc_guard.py+必要pure tests，不改observer/S1/报价/其他WT。当前新机observer因一级条件回滚至c1583209830，S0管线3185242（候选19:00:47原408停更，报价修复另high71514在做）；S1终审待用户t2本人授权，本线不得任何真钱动作。
严格local/mock/no SSH/RPC/联网/部署/资金key2/签名广播/删除/提交；RSS<300MiB/fixtures外置保留。现S1冻结sender822fd138.../stage旧hostguard529614...均不改/不消耗S1余52。
实现要求：
1. 在不要求更新现c158或冻结S1的前提下，S0 native turn需要真正有界可得/公平性；连续peer不能每轮抢先使S0持C2host锁几十秒。可考虑持native锁只睡合理短interval（<=~1.05s，绝不600s）而不释放后重新抢，或其他兼容旧peer的方案；在REPORT讲清tradeoff。这是新scope可改自拟“所有sleep必须outside”的旧实现约束，但600s paused须立即拒绝/释放，不阻另endpoint。若需要新ticket协议而旧peer不参与，不能假称compatible，不部署observer，准备具体方案报。
2. 必须有绝对deadline/有界锁获取/总queue等待：若旧peer不合作或状态future导致无法得turn，有限时间(建议单请求5s)抛可分类UNKNOWN/等待耗尽，0socket/no budget escape；不要无限sleep/长持host/native；过deadline不继续请求、不发多次。不中断他人peer进程，不拿另端点/IP绕rate/ban，不改原限速<=1rps/host<=1.8rps。
3. 保留strict failclosed坏JSON/NaN/Inf/负数/不可写/坏ban与last、2400/hour/120row/watch450持久physical attempts、原锁顺序host→native；预算状态不reset。h.acquire的调用者有真实time.time与mockclock/sleep，不能epoch/monotonic混算，time.monotonic可用于本进程deadline，native存time.time。429两state.pause600s，S0只scope不称未改observer也遵守pause。
4. 复用真实AST c158/frozenS1三进程连续peer24+/S0/S1，实测等待分布和>=.98s派发间隔；S0须在peer仍运行时至少获一turn或明确有界UNKNOWN，不直到peer结束才算成功。持续测试60s内停止，0外网，测试尸体清理进程可terminate自己fixtures子进程，文件不能删除。
5. 确定性错误/未来时间/持锁者case验证deadline达后0dispatch，其他endpoint不因受禁端点排队长挂；有界wait异常与S0调用者的UNKNOWN/停轮处理需明确，不能引入新的silent failopen或把异常误认429/525永久ban。必要原70相关回归用持久KeepDir避免原测试删除，真实physical budget入口测试，不手工+=当所有预算PASS。
交<=40行REPORT、SHA/blob/diff、完整tests.stdout/exit、可复跑driver+raw(别打印完整大payload)、已证/UNKNOWN/具体S0部署文件；没有source级全部PASS不发READY给生产，不部署/起任何服务。S1真钱只用户本人t2当轮授权，保持不变。
