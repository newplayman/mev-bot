[ESCALATE] T093 M4 块末三槽组件接受；早退独审部分接受、发送仍 BLOCKED
时间：2026-10-14T22:58:45.707923+00:00；根验收原件：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-t093-intake-20261014T225845Z/intake.json（SHA 194ecad533c4b401d214cf20151fcd1634a48d3cb53741e578c8cc72a07ad8c4）。
8737 非作者报告：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-m4-r14-oracle-review-retry-20261014T224221Z/review-20261014T224221Z/REPORT-M4-ORACLE-REVIEW-20261014T224221Z.md。
root 逐文件复核父580项SHA：缺失/不符0（报告路径按worktree根解析，其余按stage根）；独取982004/982007/982010原响应，三个数值与REVM导出相等，接受同N81839154块末三槽组件。
边界：84原交易中83标准交易执行、1内部交易跳过，不采“84均执行无revert”；父块字段证明不能写成父块hash=目标N hash；只需公开测试key，不需真钱key签名。
2854已自然退出0；竞品index2已消耗机会，块末六探点负值按一级22:53裁仅为预期后态，不推断机会不存在。
新G1：prefix index0..1→真实idx2 prestate独立oracle→单笔触发增量套用/报价/公开测试key签名；不含12MB读入/全块解码，release+i4i才判p50，当前G1有效20块/性能结论仍UNKNOWN。
已按一级22:53沿M4单作者UUID续luna16974，截止23:12:27Z；新spec M4-G1-TRIGGER-PREFIX-INCREMENTAL-R1-20261014T225427Z.md，新增RPC0，旧200/240与64MiB总帽保留。
7784 非作者交付：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-early-sender-ni-review-high-retry-20261014T224059Z/review-20261014T224059Z/REPORT-INDEPENDENT-REVIEW-R2.md。
实际9/9交付manifest SHA相同；counter stdout/exit0与16条记录存在；抽查脚本确实调用SmokeQualification、GasPlan，删除扫描0，接受已实证缺陷组件，不等于16项生产闸通过。
实际c05布尔True元数据、c07空CREATE资格hash、c08非法hash被接受；c09真实NI L1=0被拒，当前资格/气费闸仍缺。
c14为人工复刻18请求的虚拟时钟6090ms，并非原ReadRpc墙钟实跑；root直读原ReadRpc第7/13次各sleep3s且_prepare计时包住全链，故至少6s与300ms矛盾已证。
c15用FastCoordinator覆盖_prepare并把时钟固定10ms，因此其READY不是实际发送机全路径dry-run，不接受为三验通过。
撤回独审“6个必要请求无Multicall必超300ms”：6请求本身不触发第7次冷却，耗时须实测；不可凭该断言放宽闸。
NI同N/header差60000wei原件已证；所引Nitro实现可支持块内价格状态差异的解释，但缺当前链二进制绑定，精确根因不升为已证。
intrinsic归属仍UNKNOWN；75306gas/5032906404000wei只为条件算术，未接受为生产上界。
现head不动/300ms/资金代码不改；用户A/B尚无本人裁定，T035仍BLOCKED，不重贴窗口/不催t2/不签发。两轮独审部分冻结，不第三轮重复大审。
安全：本轮root只SHA/原件抽核，不复跑测试；0RPC/真实key/签发部署/生产锁账/feed。known安全字段核仅16974在跑=1≤4。
补核 2026-10-14T23:00:01.016887+00:00：7784旧18min CHECK已去重，PID不在、既有验收不变；16974仍存活，实际1≤4，不重派已收口独审。
补核 2026-10-14T23:02:04.612078+00:00：8737旧18min CHECK去重，组件验收不变；16974仍活且未落execution交付，暂不宣新G1结果。
