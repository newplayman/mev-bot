# S1 首次 crashstate 初始化方案：二级两轮修订收口（2026-10-14T20:54:35.676962+00:00）

结论 PARTIAL / NOT_EXECUTED。字段/构造链已核；首次真实初始化和完整dry未PASS。无生产文件写入/没有解STOP或启LIVE。风险原文已由用户18:48:53贴出，但资格仍需四验。

- 闸状态分离：`morpho_crash_state.json`只管扫描cursor/近60秒事件/paused/tier/cooldown；`s1_state.json`固定起点1792003733.0与168h期限；sender fees/results/pending管理历史实费与预留。不能把K1费用/runtime放进crashstate替代三个账。
- 实际sender5f89在1806严格resolve既有生产文件，1809检查cursor整数；实际crashgate19299b构造在71–82缺文件默认空态/pausedfalse/cursor0。后者不等有效bootstrap；直接head cursor/空events/pausedfalse没有近窗与旧锁证明，已拒。
- ROOT五例实调用MorphoCrashGate：missing与empty_schema均pausedfalse/cursor0（missing不创建文件）；prior_pause/bad_json/bad_event均pausedtrue，旧reason/cursor保留。stdout/exit0是真的函数证据，非重写validator，但只能证明边界，不能证明首次生产鲜度。
- 规则常量20/30/50/350、回滚10或日>$1、亏10、余额40可从代码核；当前状态是否完整继承须实际账/provenance，不能由常量存在声明PASS。
- 固定K1 fixture真实读取SHA6effbcebb490b9be99c68bafb326e761e9f7f8c9be455445bad5ac2ac756d225；txc17fa064…2017/块52603200/status0，gas77895×egp6000000+l1Fee8849120079=476219120079wei≈$0.0011574230028938068。这些是已结算历史，不证明当前nonce/余额；四行d8663a62是新机K1 **ledger.jsonl**，不是fees.jsonl。

最小有证据的bootstrap计划（只设计，未发RPC/未初始化）：
1. 只读盘点所有既有STOP/paused/tier/cooldown、sender账及旧UNKNOWN/intent，锁停无法解释时保持paused/UNKNOWN；不能因首次新文件丢失历史状态。K1追加结算只覆盖对应已核tx，不自动清其他旧未知。
2. 读取独立pinned header H(number/hash/timestamp)，选择起块 S，再实核 S.header.timestamp≤H.timestamp−60；若不够往前扩，不能直接S=H跳过窗口。起点选择的2秒出块估计只给候选，最终用真实timestamp证明。
3. 过滤Morpho地址+Liquidate topic取[S,H]日志，响应完整性/范围/失败均留raw SHA；对每个含事件块取canonical header核blockHash并给事件真实timestamp。事件ID=txHash:logIndex，去重，按真实timestamp形成近60秒window，不以收到时间伪造事件发生时间。
4. 重读pinned H canonical hash与当前head；H被重组则证据失效。头推进需补(H,Hfinal]日志/对应header，最多有限轮；任何遗漏/跨度不足/预算不足/数据旧则paused/UNKNOWN，不造空events当安静。
5. state来自实际已验证事件与cursor，独立immutable proof存rawSHA/代码SHA/区间/时间/old-state与STOP保留清单/已知gap；额外metadata能否被现class_save保留未知，后续实现不得默默丢proof。old latch未经合法处置不得pausedfalse。
6. 只在新唯一stage目录形成候选及manifest；实际生产初始化要一级审定方案/部署边界，根不写生产账。readonly consumer仍应严格读取真实来源并复制只读shadow，不缺文件默认空。

方法数不可写死为6。费用/请求计划 `Hheads+Sboundary+Llog_ranges+Eevent_headers+Kcanonical+Ffinal_refresh+Rretry`；E/L/F由事件密度/端点范围/链头推进决定。nonce latest/pending、owner/codehash、余额、Oracle/GPO/仓位等另属于完整S1预飞，不能藏入这份bootstrap最低式。R5现209/300余91，是否足够完整dry UNKNOWN；不reset/不暗增预算。

241监控与30执行：registry SHA588bb46…含241行/30approved属于配置证据；真实241覆盖分母仍未证明。s1_monitor128是sender events120s，不能当observer3块/6s/30s实现。新机observer停/U26D旧HB，真实fresh仍BLOCKED。

P7范围：常设已准自动识别窗口/免逐窗贴；manual3/10是旧检查点需新码对齐。原滚动10min≤10及更严格频率仍保留；冷却最低30min不等自动解除用户STOP/UNKNOWN/亏损熔断。普通窗口结束与资金熔断分开，不能一并清latch。

两轮收口：medium22272的定位接受/unsafe init与测试拒；high28350 print退出0但无REPORT/INPUTS/probe，全DATA扫描与后台grep任务被harness收走，无实质新交付。禁止第三同spec。ROOT小核验替代静态伪proof只补已证边界，未填充未知成本/状态。
证据DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112：s1-live-input-bootstrap-network1-q_a4hhak/ROOT-REJECT-1.md；s1-live-input-bootstrap-r2-high-88kwsw3h/ENDED.json/agy-high.log；s1-bootstrap-root-probe-h615j8ia/{probe.py,stdout,stderr,exit,ROOT-PROBE.json,ROOT-FEE-RECALC.json}。
下一新scope只码S1独立observer资金新鲜度硬闸，codex luna high /root/s1_live_observer_fresh_gate，在b0基准独立WT；P7 lifecycle/生产bootstrap另项，不借此宣布四验通过或启用。
