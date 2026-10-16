[BLOCKED] T334 T332真实代码与13指定raw已收，非作者high首审在途，未合生产
- T332 luna xhigh93705实1201.419s被截止TERM，exit -15；不是零交付。候选commit4ef778e2f39b569930ed4bd82e0e8893df51877e/WT clean，只gen与test_graphql_backoff.py两文件。原件在OUT子目录attempt-20261016T060327Z，不能只看顶层而漏判。
- gen SHA0559e70df6c3951193ede9c82944e49f044c3dd681073b6fd2c0718051937526；test SHA192aeb13ff3393c95cc39a74020326eb89b2df67d62d803cea73d44e33c62ea4，根实hash对平。两文件AST实际删除调用0。HostRateLimiter.wait_and_dispatch仍033原字节，不混T330分支。
- fixed-tests-02：实际13条case各stdout/stderr/raw/exit存在，aggregate13/13/exit0；fixed-suite-01整套13绿/exit0。原6保留+7反例，都是fakeHTTP/假时钟离线，不声称真实外联或生产行为。原syntax/report字段错误留prepatch路径，未抹证据。
- 已交变化：在existinggate同锁内GraphQL发送前reserve、失败不退；永久CF标记持久化；坏pause/计数严格拒；启动bootstrap异常重新外抛、失败宇宙stale；跨实例/59并发/跨小时用例有数值输出。三个实际结果等待非作者抽核，不采作者RESULT判词直接放行。
- 范围注意：_verify_samples从033静默return改成数量!=expected就显式拒，虽属收紧，但与“恢复原0e2校验”非逐字相同。作者SOURCE-AUDIT说无market verification变化不准确，已明确交独审判断范围，不自扩归为批准。其它gate _persist_state merge是否覆盖计数/永久标记也列重点。
- 作者REPORT自称PARTIAL且聚合13全绿，根只接受已对平的数字/代码存在，不按脚本summary认定通过或失败；不因角色卡缺路径单项抹去实际证据，原安全scope仍有效。
- 新非作者首轮：agy2 gemini-3.8-flash effort high PID16924/retained17471/900s；WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-cgen-t334-tc51v9r6；OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t334-graphql-independent-tc51v9r6。0RPC/SSH/key/生产，书面REVIEW+≥3raw+必要指定反例复跑，不改源，不全目录测试。
- 当前T333共享读取独审独立在途；新起跑包只按T328复核源，GraphQL本支不混入。observer保持停，旧guard/journal/ban与S0不动。
