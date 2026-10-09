[DONE] 收工交接：停止派活、保留离线证据；不是实盘放行。

# t2-p4 自包含交接（2026-10-09）

## 最新控制状态
用户03:31Z决定安全收工：主脑报告Nitro03:30Z已停，节点将关机，/data会清空、根盘保留；官方feed封禁至约10/15 14:33Z。上述时间是一级提供状态，本线未连接节点复验。禁止新三级（含此前T032例外也停止），在跑不杀。本线协作代理清单仅3个已完成代理；最后3个agy任务均已有NATIVE_EXIT记录，无本线已知在途执行员。停止自提，等待明确恢复通知；后续先读INBOX最新时间戳。

保持Nitro/systemd/docker/feed绕过禁令。没有新部署、交易或节点访问。不要按历史排队消息重启研究。钱包/密钥不在本交接，也不进入git。本轮没有push。

## 目标与已完成结论
本线负责P4准备、逐单只读复盘、block-final报价与Pipeline延迟研究/验收；真实执行仅用户授权窗口，交接不授予发送权限。

1. T009首轮：26单全部skipped_onchain、0成交/0revert，gas37087094120000wei；26/26事件/receipt/ledger一致，结算ACK完整。两笔普通ETH入账合计7841396762596wei，现金桥残差0，来源用途/身份未知，不计策略收入。主报告REPORT-T009.md及ops/rusthot/P4_ROUND1_SUMMARY_CN.md，Mac T009-logs含链上原件与hash。
2. T021第二轮11单固定批：评估→发出中位65.527589ms，其中Pipeline64.007120ms；发出→进块中位463.377375ms的远端接受/排序时点缺失，不归因为已证Timeboost。详REPORT-T021.md及ops/rusthot/P4_ROUND2_LATENCY_ROOTCAUSE_CN.md，以原报告精确数字为准。
3. T022窗口TCP/CPU采样结束，实际采样窗内发送0单，逐单关联DEGENERATE；新TCP建立P50 1.161871ms不等于发送HTTP响应。详REPORT-T022.md，Mac T022-logs。
4. T016/T018 block-final路径已有此前限域验收，报告REPORT-T016.md、REPORT-T018.md；T018 5ms门一级豁免。不得把旧时效数据当当前延迟feed期间结果。
5. T023c冻源39f4ec21bab404af5c1d7ce4f164229f2a235252供T031合入。独审正确性限录制corpusACCEPT_WITH_MINORS，不保证所有未来流。旧2.77577倍已撤回live适用性：新replay --t023c-hot-only走split，旧诊断忽略此flag，不能证明live无split。REPORT-T023c-FINAL-GATES-2157.md及FREEZE-2208均追加勘误。
6. Q1/Q2最终无split同corpus离线对照（精确int5c 0a743b4fa408249318db0f7a686658772be7f79e vs int6 7212295799e82c098afa77e8daa623efa905bc27）：6851全部批whole P50 5.6901665→3.3744165ms，1.68627倍；5574非空批6.3859375→3.9138755ms，1.63161倍；3订单批13.7485→10.052396ms，1.36768倍，DEGENERATE。P99及不依赖开关的优化file:line见REPORT-Q1-Q2-0015.md。共6次实际replay0，独立raw复核已交；whole含离线解码/仪表，不冒真实live/socket/sender收益。原始argv/Q2重建的证据层级已写入报告。
7. 门③node21热批eval P50 26.470879ms，closure/pair/venue分段缺失UNKNOWN。Mac3订单closure87/64/67、quote_estimate调用118/126/24，仅本地预估。REPORT-T023c-CLOSURE-FINAL.md及agy-1412/t023c-closure-final-luna-2337（35核查通过）。没有证据把全部成本归给某池型。
8. T024已结案，曾违规重启事故见INCIDENT_T024_RESTART_20261008.md；严禁重开维护。不要拿健康路径404修正作新重启批准。

## 未完成项与恢复后的优先级
P0：T032正式候选独立复审。node03:21Z回执候选da242df21c25fa71830171b806fa617927b38014，父40f788fab951d2df972fde2f200addde3bcb59b2，branch r20/rust-int61-t032-final-20261009，node称clean/未push。本线尚未复审，不ACCEPT、不启live。先读node REPORT-T032.md/T032/luna-final/DIFF_SUMMARY_CN.md及候选SHA；核ACK落盘失败保持pending/halt、dedup发送前durable intent恢复、source epoch/hash与dispatch授权原子边界、hot Sent+ACK后旧BG失效，另核grant后物理发送 freshness的限制。不得照搬旧assert不安全行为当安全通过。
P4独立baseline harness652ca451已收件：作者7测试、原始2日志存在，ACK与dedup缺口通过捕获安全断言失败证明；source推进边界与旧BG调度缺公开hook，BLOCKED_TESTABILITY。REPORT-CHECKPOINT-0235.md、agy-1412/t032-fault-harness-0222-retry。无候选实测。node新候选在本轮收工后不得继续派活，待恢复。
P1：T025利润随延迟衰减曲线仍未完成。旧影子时长不满60min，不能拼接；21候选完整身份配对n=0，PnL UNKNOWN。合同/观测补丁隔离，未进入int6：
- d527离线观测typed hash/static lane/lazy formatting；原NaN、跨run key、ABI三缺陷由独审复现。
- contract修正版0136-retry作者Python42/raw OK及Rust25/raw，二级NaN抽1测试0；新独审0222仅计划空交，无REPORT，首次独审失败，待恢复后再同级，不因已有实现两次而误算独审次数。命令cwd模板及覆盖旧OUT0122问题未核。
- decoder0222-retry有实现/报告，未完整验收；源码仍把模拟证据叫VERIFIED_ON_CHAIN_TRACE_EVIDENCE，报告仍含未证L1费50–90%，不采这些结论。真实生产ABI/backend/trace能力、费用归属、身份fence尚需独立核，不能直接启60min。
报告REPORT-T025.md、REPORT-CHECKPOINT-0222.md、REPORT-CHECKPOINT-0235.md；执行器与实际日志TASKS.md。未来影子只本机Nitro8548，不能复用旧v5官方feed订阅器。00:16Z后时效样本标“延迟feed期间”隔离。
P2：T019预取优化5acab43a已Mac功能门/源码准备，节点CPU收益和真实最后相关log→eval≤5ms仍UNKNOWN/NOT_RUN，不能提前宣称提速。REPORT-T019.md。T023c phaseobs归档改动未验收，不合入生产。其他历史T005/T012/T017等状态以各REPORT为证，不沿用旧TASKS“进行中”作为活进程。

## 关键分支、SHA及push
|本线工作树/分支|当前完整SHA|push状态（本地remote refs）|
|---|---|---|
|wt-p4-t023c-tail2 / r20/rust-p4-t023c-tail2|39f4ec21bab404af5c1d7ce4f164229f2a235252|无remote ref包含；主脑待统一push|
|wt-p4-t019-prefetch / r20/rust-p4-t019-prefetch|5acab43aed75b11ef894239c889ba544c5f7a38b|无remote ref包含；主脑待统一push|
|wt-p4-t025-context-2157 / r20/rust-p4-t025-context-2157|a1cbb9c05c1b2984ff40545779aaa9c058591c43|无remote ref包含；主脑待统一push|
|wt-p4-t025-joint-fix-2253 / r20/rust-p4-t025-joint-fix-2253|d527e808a4a062e9f58d7beb3c5d03f9e074048c|无remote ref包含；主脑待统一push|
|wt-p4-t032-fault-harness-0136 / r20/p4-t032-fault-harness-0136|652ca45186cb2a5d1220e380159920471051e6df|无remote ref包含；主脑待统一push|
|wt-p4-blockfinal-replay / r20/rust-p4-blockfinal-replay|200bb96932d89717163586bdf23ccee74437651c|无remote ref包含；主脑待统一push|
|wt-p4-t023c-phaseobs-1711 / r20/rust-p4-t023c-phaseobs-1711|374357afd9707a86eb3f6294dbf769d11130a9c3|无remote ref包含；主脑待统一push|

以上7树本轮git status核clean。两处未提交内容已本地归档：blockfinal-replay 200bb969是旧测试二进制/日志归档；phaseobs 374357af是未验收观测WIP（5源码32插入5删除），不改变冻结39f4。生产freeze与归档WIP必须区分。
本线53树完整清单、HEAD/branch/clean/本地remote包含记录见SHUTDOWN_WORKTREES_20261009.json。未fetch，不声称实时远端状态；“无ref包含”表示本地无法证明已push。已有T018 332b31ee/9c6884f等被origin/int5c本地ref包含，见清单。int6旧基线属于node其他树，不改；T032新候选仅一级回执状态。诊断565b53d/557e1ac/cc1d277只计时，不作为生产carry。原冻结源码39f4无dirty。

## 节点路径与Mac保存状态（关机后/data不可依赖）
Mac artifact根：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts；以下相对路径均在此。
- /home/ubuntu/rhlive/run/{canary,window}根盘路径、历史p4_go.sh/p4_stop.sh/p4mon2.sh：一级称根盘保留，本线未复验。T009-logs/node-snapshot、T021-logs、T022-logs及REPORT-T020.md保留已用证据/离线工具，不保证根盘当前每份文件一致。
- /data/t025_baseline800_tool_v5_after_AB_20261008T1305Z 与 /data/t025_baseline800_restart_v5_after_AB_20261008T1305Z：Mac T025-logs/restart-v5保存已下载启动proof/partial/分析；没有证明关机前全目录完整镜像。旧/data/t025_baseline800_{tool,restart}_v4_20261008T115629Z、v5_20261008T124657Z及/data/t025_shadow_v1_inputs也视为失效。工具/输入引用及离线修正版在Mac，需将来按manifest重建，不使用旧官方feed直连实现。
- /data/t024_current_retry_20261008T122008Z：Mac T024-logs与事故报告有使用过的证据；私有配置/inspect仅节点保留，未复制密钥，不承诺完整镜像。不得恢复执行debug计划。
- /data/t023c_luna_run_1601_c23633_retry1真实node21原件及/data/t023c_stream1ac_tool_20261008工具：Mac T023c-logs/luna-node-1601与stream1ac-node保存所用证据；/data/p4r2_0a743b4f/bin/rh-engine旧节点二进制未来不能假存在，Mac有源码和构建证据，不证明该节点binary完整镜像。
- T023c节点闸门/影子使用过的数据与报告在T023c-logs/{node-gate-tail2,luna-node-1601,node-gate*,real600-independent,order-trigger-latency}；Mac真实node21、录制run5-inputs及关键raw已在外置盘。没有做/data全量备份；只以Mac现存manifest证明文件。
- T019-logs/node-gate/packet-freeze.json、T025启动proof及本线REPORT中直接/data路径提取表SHUTDOWN_DATA_PATHS_20261009.txt。该表是历史报告引用，不是活节点目录清单。角色/data/census_work/P4_WINDOW为历史闸门路径，不能按历史状态猜文件缺失。所有未知data路径/副本完整性明确UNKNOWN。
- Q1六次rawruns、BIN SHA/input manifest、Q2审计原件均在agy-1412/t023c-q1-live-equivalent-0015、t023c-q1-independent-0025、t023c-q2-flag-audit-0015；纯Mac已保存，不依赖未来/data。
共享编译目录codex-t2/cargo-target-p4最后三级报告7.06GiB，未重新全盘du；源码/报告留外置盘，无新target/删除。

## 本地提交和恢复纪律
artifact根不是git库；交接、完整本线分支表和/data引用表将额外复制到本线r20/rust-p4-blockfinal-replay的ops/t2/p4/shutdown-20261009并本地提交保存，提交SHA见REPORT-SHUTDOWN-20261009.md。原始大数据不批量加git，仍在外置盘。日志/报告不删，没有push或改他人分支。
恢复先：主脑允许恢复→核feed/节点状态及/data丢失范围→新预算/执行器协议→T032独审→重建只读研究包。任何部署/真实启动须重新有效授权与安全门；历史批准不构成本轮自动启动。现在待命。
