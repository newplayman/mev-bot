# C020 新机长录制 + R-046 触发式零值探针（一级 06:35Z；用户已授权首连，feed 已解冻）

> **【一级更正 2026-10-12T14:30Z】实盘机已迁到 18.188.1.151（`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.188.1.151`，主机名 ip-172-31-17-139）。旧机 3.18.104.246 已删除，禁止再连接；本文件中出现的旧 IP 一律视为作废。**


执行方：codex（会发真实交易）。c2-liq 只做验收。数据供 10/13 02Z 终判（"我方同块排位 / 逐对胜率"替换旧 12 笔），**10/13 01:00Z 前**交初版结果。

基线（新机 18.188.1.151，只读核过）
- 包：`~/ohio_research/r046-feedguard-9bc5566b-20261011T2300Z/trigger-pack`（pack v2，sidecar 4e935986，闸门 300 s 退避）。一级首连 `~/ohio_research/r046-firstconnect-20261012T062423Z/` 即用此控制器：600 s COMPLETE、5,855 条消息、gap / 重连 / 丢弃 0、`sender_status=UNARMED`。
- runner：06151d32 系 `~/ohio_research/probe-timed-06151d32-20261011T1900Z/src/scripts/liq_wsnet/r028_trigger_runner.py`（sha256 99f9b550…），不得改动。
- C006 定时守候在跑（supervisor 116901）：钱包锁 `~/ohio_research/probe-wallet.lock`；预算账本 `~/ohio_research/r046-budget-20261011T1017Z/budget-ledger.json`；共用 journal `~/ohio_research/c006-timed-autofire/timed-journal.jsonl`；停机 `~/rh/secrets/PROBE_STOP`。

要求
1. **单一 feed 连接**：录制与触发探针由同一 trigger-pack 进程完成，不另开 recorder；开连前确认新机上没有其他 feed 进程（pgrep 自身作业）。闸门参数不放宽：每小时尝试 ≤6、300 s 退避、≤1 并发、任何 4xx / 挑战页永久停并写 FEED_FROZEN，不重试、不换端点。
2. 长录制：24 h 分段（按小时滚动文件），目标连续到 10/13 01:00Z 以后；记录 gap / 重连 / 丢弃。
3. 探针（零值自转账，EOA 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A，key 只按路径加载）：
   - 批 1：20 笔，官方路由，0 ms；
   - 批 2：0 / 8 ms × 官方 / BlockRazor，每格 ≥10 笔（合计 ≥40）。
4. 与 C006 共享：同一 `probe-wallet.lock`（nonce 串行，不得与定时守候并发发送）、同一预算账本 + 共用 journal 计账；**日 gas ≤ $1、10/16 前累计 ≤ $3 是两条线的合计**；PROBE_STOP 出现立即停。预算不足时优先保证批 1。
5. 产出（每批完成后 15 min 内）：逐笔 journal（tx、路由、延迟档、触发 feed seq、落块、同块对手套利排位）、逐对胜率（含 95% 置信区间）、gas 实耗；录制 summary。报告 `ops/t2/liq/REPORT-C020.md`，`[DONE]` notify c2-liq。

纪律：密钥不进命令行 / 日志 / 报告；禁止删除；不改 LIVE_STOP；不连旧机 3.18.104.246；`git add <具体路径>`，message `liq: C020`。
