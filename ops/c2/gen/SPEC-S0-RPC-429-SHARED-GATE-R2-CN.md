unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级 agy gemini-3.8-flash-high。medium90109已质量失败一次，第二质量轮；不第三同spec、不派下级。deadline2026-10-13T18:45Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-rpc-429-gate-diag-20261013
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-rpc-429-shared-gate-20261013/r2
先读上层SPEC_CN.md、parent-review/counterexamples.json；原6tests/7.264s虽OK但不代表协议实现对。
质量失败：1) S0先native timestamp后C2host lock排队，二级持外部C2锁让S0排队，observer下一native dispatch后松锁，实际同端点gap0.0003159秒。需修真实socket前锁序，不能逻辑入口timestamp冒充实际派发；禁止随便全部降0并宣称通过。2) 测试S1/OBS名义参与者实际都是你新函数，不是已冻结sender/生产c158；使用AST提取纯dispatcher/HostRateLimiter（不导入初始化Sender/Account）实测至少三实际进程共享文件；S1冻结原src WT/tools/base_liq/sender/sender.py，只读且SHA822fd138...。真实observer冻结source=上层parent-review/observer-c158-source.py，SHA c32e25e4ad5a36b9077ad431a75455e19ae114cbf8b1eb1ff7acd7808adde0b2，二级SSH仅只读取得。
3) 准备observer patch在持global lock时sleep60又return，让调用者继续请求，既放行禁端点又阻别endpoint。须正确拒绝/重试，不假return安全；同机器pause endpoint不长期持全局锁，不改架构/生产。对原始生产行为先给反例，对patch后给0socket和crossendpoint正常实测。兼容patch只准备，生产需一级另批准。不能改S1任何源码/配置/依赖/预算，S1冻结副本stage不改；不要因它不能兼容就虚称全机PASS，按两轮部分交付真实列UNKNOWN。
4) report_rate_limit swallow坏state异常、check_banned坏ban failopen、last时间写失败仍请求，需failclosed；验证NaN/Inf/负数/非对象或坏字段状态、坏锁/不可写，不以mock断言字段存在代替真实派发测试。不要卡600s或做10minstage。
5) 同端点3实际进程各至少2次wall gap>=.98s，无同端点overlap；添加确定性C2排队反例翻转；HTTP429双state暂停600s+实际观察者兼容；跨endpoint不死锁；原逐仓120/hour2400/watch450、物理attempt持久/两线程mutex回归实调用，不只手工tracker+=1当test。
只local/mock，无SSH/RPC/联网/生产启停/签名广播/钱包key/删除/提交；全部fixture外置保留/RSS<300MiB。修改只research host_rpc_guard.py+必要research tests，observer只另patch，S1冻结只AST取函数测试。
交REPORT<=40行、SHA/blob/diff、tests.stdout/exit、独立participants raw timestamps+最小间隔、socket0反例/observer patch apply-check/hash并明确审批、余项UNKNOWN。不能把状态缺口和429关联说成实测因果根治/免费provider精确额度。二级原S0预授权不含observer，不自行部署。
