unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C030B：feed hub 接入实时控制路径的离线准备

用户本轮指定三级 codex gpt-6-luna high；一级 05:34Z 指定本项，节点就绪后再用。仅离线编码和测试，不激活、不部署、不连接外部 feed、不签名、不广播、不读钱包或私钥。
工作树：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c030b-hub-offline-20261013，分支 liq/c030b-hub-offline-20261013。
交付目录：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c030b-offline-20261013。所有临时文件必须放外置盘 TMPDIR，Mac 单进程 <300 MB。
截止：2026-10-13T07:00:00Z；先交可复核代码与测试，不以计划替代交付。Do NOT use run_in_background / background shells; run everything in the foreground and finish.

必读，限定这些入口再按依赖查找，不通读仓库：
- ops/c2/liq/specs/C030-FEED-HUB-DESIGN.md
- ops/c2/liq/feedhub/r046_hub.py、tests/test_c030_feed_hub.py（已经 cherry-pick C030A d15f7ac0 + e6d2054a）。
- ops/c2/liq/c020_controller.py 的 R046SharedTriggerSource、ProductionBackend、RehearsalBackend 和 C020Controller。
- ops/c2/liq/c020_approved_v2/{r046_runtime.py,feed_spill_queue.py,r046_recorder.py}（仅只读）。

基准纪律：工作树初始有 7 个候选基准文件的未提交副本，来自二级当前工作树；这些副本不是你的改动，严禁提交/更改：controller、stage-manifest、test_c020_controller、test_c020_production_e2e、test_c033d_runner_pins、scripts/liq_wsnet/r028_trigger_runner.py、tests/test_r028_trigger_runner.py。
controller SHA ff044a63a68793b2732d2610f3cfe82c2199334574fa6b6737a64770cc9be20a；manifest SHA 4d5032b7b516c0f3e75e6e6057a92ff8ad770021c4e8064c931bc5c7fac2be7a。已审 v2 源码和发送/签名/nonce 路径均不改。

实现目标（用新模块/子类/工厂接入，保留原 controller SHA）：
1. 实现 HubTriggerSource：真实 AF_UNIX JSONL，验证 hello 的组件/已审源码 SHA、run_id/seq；只在 heartbeat 已推进后 ready；事件复用既有 trusted router/selector/calldata 校验语义。必须正确处理分片帧、EOF、异常 JSON、gap、bye、停滞 >2s、顺序回退、第二订阅者 reject、拥塞。全部 fail-closed，无自动重连。
2. 准备实时路径 backend 适配器：只订阅已存在 hub，绝不启动 sidecar、不持/抢 liq-feed.lock、不停长录制；批次钱包锁、route_arms、预算和 journal 等已有闸不弱化。close 只关自己的订阅。arm 时丢弃旧触发并计数，随后只消费新序号。
3. 给出可运行的离线 rehearsal 入口，用假签名/发送适配器和真实本地 hub socket；CLI 仅允许离线模式，真实激活必须在后续审核阶段显式解锁，不能借本任务开启。
4. C030 的 spool 风险：新 hub 启动适配层注入内存有界队列，溢出必须显式 gap/fail-closed；证明 calldata/raw_tx 不落入 spool/录制/日志。禁止修改已审 feed_spill_queue.py 或清理磁盘来掩盖泄露。
5. 配置/候选 manifest 写在新文件里，列明待部署的集成入口、SHA 和依赖；不要更新原生产 manifest 或任何授权模板。

验收：实际 socket 集成测试覆盖第1项异常、stop/close 不停录制、无第二 feed 启动、路由/预算闸保留、旧事件排空、背压敏感字段不落盘。跑 C030A 7 测试及本项测试、现有 controller 相关回归（排除 real_cadence 重型演练）。不得把 monkeypatch/文本匹配当作真实 socket 集成证明。
可使用真实夹具 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c024/batch1-0940-0942-sidecar-shaped.jsonl（11 MB），只读；不创建外部连接，localhost/AF_UNIX 测试允许。
只 git add 自己明确新增/修改的组件和测试并提交，message 英文 liq: C030B offline hub integration；不 push，不 amend，不删除文件，不 git reset --hard，不改他人分支。
REPORT-C030B.md ≤40行：commit/状态、关键SHA、确切测试命令/尾行、实时路径接点、保留的生产闸门、尚未验证项、部署前提。证据日志写交付目录；数字必须来自输出，未证写 UNKNOWN。最后回复 ≤20行。
禁止访问任何远端机器、节点 ~/rh、18.191.158.48、路由器/管理接口；禁止资金、RH_LIVE_ARMED、LIVE_STOP、服务/系统配置改动。出现超范围需求写 [NEED-APPROVAL] 并继续独立工作。
