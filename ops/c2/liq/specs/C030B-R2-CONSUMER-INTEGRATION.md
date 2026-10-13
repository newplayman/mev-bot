unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C030B-R2：只修离线订阅/适配层，证明进入同一 controller 演练链路

三级执行器 agy gemini-3.8-flash-medium（用户最新纪律，首次medium；不自行升级/委派）。工作树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c030b-hub-offline-20261013，tip397d96bb；允许接续已退出luna的自有分支。交付目录 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c030b-r2-medium-20261013；截止06:50Z。
必读本工作树 ops/c2/liq/feedhub/{hub_trigger_source.py,c030b_rehearse.py,C030B-candidate.json}、tests/test_c030b_hub_trigger.py；controller只读关注ProductionBackend.rehearse_arm_and_drain/prepare_fund_subrun和C020Controller.run。
一级范围只允许离线准备；保持execute_fund_subrun和HubStartupAdapter.run硬阻断。严禁改发送、签名、nonce、钱包或资金路径；不读key、不连外部网络/SSH/feed、不运行sidecar二进制、不部署/激活/服务操作，不改controller/生产manifest/c020_approved_v2/授权模板。

二级已实际复现（原始输出 c030b-offline-20261013/c2-integration-audit.txt）：
- source.ready=True、error=C020Blocked('gap')后arm_sequence返回(5,0)，错误被arm闸忽略。
- HubProductionBackend继承rehearse_arm_and_drain；feed.recorder.transaction_count恒0，timeout_seconds=0立即golden event did not reach real R046 recorder。
- 原controller期待feed.triggers.queue.mutex，现source.triggers却是queue.Queue（其.queue为deque），接口不兼容。
- queue_size=0和RamFailClosedQueue(0)都无界，违反有限容量承诺。
- 现离线CLI只跑hub/source+假signer/sender，未调用C020Controller.run，也没有验证其预算/路由/journal/lease闸真实接入。

修复与验收：
1. 只在新consumer/backend适配层修接口：计数来自实际socket收到的事件；相容的arm/drain访问（可override离线arm适配，不改原controller）。ready、error、close、心跳超时在arm/next_event前后均fail-closed，gap后绝不能ARM成功。队列/heartbeat/connect/maxline参数非法值拒绝，容量必须正整数。
2. 演练入口/测试须真正调用原C020Controller.run，使用HubProductionBackend（正常__init__，禁止__new__跳初始化）和真实本地AF_UNIX hub；只有外部RPC/签名/发送替换为惰性测试适配器。在真实fund执行之前停止（_rehearse=True），保留同一route_arms/预算/journal/lease/预飞控制流。证明可达REHEARSAL_READY、逐闸PASS、零外部feed/零key/零sign/send；逐一注入路由不匹配、预算不足、journal不一致、lease忙，必须被对应实际闸挡住，不能仅断言方法callable。
3. 不可绕过production check函数给假PASS；若为纯离线固定输入需要mock外部readRPC，报告清楚真假边界。mock签名/发送方法一旦被调用就pytest.fail，避免用FAKE_SEND掩盖真正进入发送。
4. 补真实socket wrong-SHA/run_id、无首heartbeat、先gap再arm、有效分片帧、EOF、正/零/负容量测试。敏感字段不落盘必须解压录制JSONL逐字段核对，不能在压缩bytes里找字符串就算通过。对RAM queue使用实际已审runtime加载/注入后验证，至少证明运行时队列类型实际替换且错误对消费者可见；未证明完整runtime停止/重连语义就写UNKNOWN，不能报已证明。
5. 重跑C030B测试+相关controller回归-k not real_cadence，C030A只在变更涉及它时重跑；证据命令/退出码/测试尾行独立写日志。更新候选manifest的自有SHA，已审基准依赖SHA保持不变。
6. git add仅自有feedhub组件/本项测试，英文commit liq: C030B fix offline consumer integration；不git add -A、不push、不改其他分支、不删除/重置文件。REPORT-C030B-R2.md≤35行：commit/git status/SHA、逐项修复、原始测试日志、同controller演练证据、未证部分UNKNOWN。

Mac单进程<300MB，TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp；临时/缓存只外置盘。Do NOT use run_in_background / background shells; run everything in the foreground and finish. 不再派子代理，不通读仓库。agy429/断连/额度不可用写[ESCALATE]并报告二级，不自行换codex。两轮验收上限：本轮后仍缺的只能标UNKNOWN/部分接受，不发第三轮。
