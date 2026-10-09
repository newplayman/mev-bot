[DONE] T031-Q3：后台下单安全不变量的只读源码审计与抽查完成；保留 Shadow + BlockFinal ensure，静态证据不足以批准 live。主脑00:20Z裁决：主feed解封前第三轮NO-GO。

精确对象 `7212295799e82c098afa77e8daa623efa905bc27`，工作树clean。当前 `rh_engine/src/runner.rs:820-822` 硬门限定split-scan为Shadow+BlockFinal；本次没有修改ensure/源码，没有测试、构建、SSH、节点测量或交易。以下仅回答“未来若启live”的源码约束与缺口，最终准入由主脑裁定。

最终三级原件：[Q3_FINAL_CN.md](T031-Q3/luna-final/Q3_FINAL_CN.md)、[HANDOFF_CN.md](T031-Q3/luna-final/HANDOFF_CN.md)。两轮AGY报告的越界结论不采用，原件保留；luna-high按两次真实验收不通过后补证。二级抽查实际命令均rc0，重点核ACK/timeout、intent→send错误处理、税TTL、V3 fee常量和HEAD clean。

调用链：canonical verified batch→后台快照/WorkerFence→worker私有Pipeline评估→owner `admit_background_pair`→每单dispatch检查→`handle_order_and_commit_sent`→OrderPath/Adapter→Submitter/Gate→持久intent→send。worker不直接下单或改主管线去重；后台通道共用订单路径不等于所有异步安全性质已经验证。

| 不变量 | 实际file:line证据 | 已有约束与缺口/未知 |
|---|---|---|
| 去重票据 | `runner.rs:202-224`；`order_flow.rs:594-595,681-684`；`pipeline.rs:2909-2928,1326-1332` | winner仅OrderResult::Sent提交ticket，拒单不提交。Best1 suppressed提前memo是普通热通道既有语义，不能直接定性污染。崩溃后的map恢复未核实。 |
| B′3/在途自身反转 | `pipeline.rs:589-605,1272-1332`；`runner.rs:1943-1947,1963-1975` | worker私有快照无生产提交权；owner有Gate reader及admission reader，并重查fence、deps、hot-frame、Gate、50ms TTL。worker缺reader是事实，但“计算期间hot send+ACK后旧结果仍准入”的可达性未模拟，UNKNOWN，不能称已证实共享去重损坏。 |
| 单在途/ACK/halt | `rh_ctl/src/gate.rs:883-907,1184-1187,1641-1670`；`runner.rs:2701-2703` | CAS单槽，pending ACK阻断下一单；匹配最后order且governor_ok才清pending，负ACK halt。ACK丢失不会自行清pending。ACK先清内存pending后尝试写ACK日志，写失败仅记事件；相关崩溃/ACK重放恢复本次未核实，不能宣称所有恢复路径绝对安全。 |
| timeout | `rh_ctl/src/tracker.rs:5,104-134`；`gate.rs:1422-1466`；`runner.rs:1788-1795` | tracker30秒产生ExpiredUnknown，须poll_timeouts实际执行；outcome先持久化后释放in-flight，日志失败halt并保留槽。**timeout不清outcome_ack_pending**，下一单仍需相应合法ACK等闸门满足；aux的5秒等待不是30秒tracker。 |
| head/anchor/source_advanced | `rh_replay/src/background_scan.rs:12-23`；`pipeline.rs:1272-1295,1315-1325`；`runner.rs:2689-2715`；`order_adapter.rs:347-357`；`submitter.rs:455-470,675-719` | WorkerFence比epoch/block/hash；owner entry/tail重查source、head、撤销与TTL，每单dispatch再检查source invalid/head/Gate/ingress。后续Adapter/Submitter查head lag、BlockClock fresh/head match、window/halt/kill。owner最后source epoch/hash检查至journal/send之间无跨线程原子锁定，也未再次传递校验完整source hash；窗口时长未测，不称微秒，不声称链上Guard已兜底。source_advanced当前frame作废属于fail-closed。 |
| nonce/intent/发送不确定 | `gate.rs:972-1025,1132-1187`；`rh_submit/src/submitter.rs:722-839,843-868` | lease nonce检查、intent含raw/hash落盘成功后推进nonce并置ACK pending，再send。post-commit发送错误按ExpiredUnknown/halt，不能认为sequencer未收到或复用nonce。重启恢复、control-plane ACK重放、实际崩溃注入均未验证。 |
| 税逐条目校验 | `rh_replay/src/types.rs:564-608,718-743`；`rh_plan/src/tax.rs:11-29`；`rh_plan/src/plan.rs:302-335`；`order_adapter.rs:406-430`；`runner.rs:1805-1832` | status=OK、rule、合法非未来timestamp、age≤TTL；UNKNOWN/STALE/NONZERO拒绝，age恰等TTL有效。owner重查tax deps，计划/Adapter复用税门；最后journal/send前没有在线重读tax数据的证据，TTL边界与异步时间窗仍需模拟。 |
| fee/minProfit | `pipeline.rs:50,1195-1223,1298-1325`；`order_adapter.rs:466-524`；`rh_plan/src/plan.rs:338-381` | V3 onchain fee常量**600秒**，owner入口与tail再次验新鲜度/覆盖；恰等阈值可过。Adapter构建live plan、计算minProfit并传SubmitInput，plan核估算利润。不是已证明的链上收益/保护，状态变化和临界值需模拟。早先AGY的30秒说法不采用。 |
| 热/后台互斥与同head单数 | `pipeline.rs:1235,1292`；`runner.rs:2701-2715`；`gate.rs:883-907` | 同frame热候选标记阻断后台准入，owner主线程串行派发且受全局单在途/ACK限制。没有“每head最多一单”硬约束；不能把hot priority解释成整个head永久互斥。 |

表内runner/order_flow/order_adapter路径位于`rh_engine/src/`；pipeline路径位于`rh_replay/src/`；submitter位于`rh_submit/src/`。所有引用对应上述精确721工作树，不对应正在开发分支。

必要补证设计（仅设计，未执行）：暂停worker后插入同frame热候选/send/ACK，观察旧结果是否被各owner guards挡；模拟ACK丢失、正负/错order ACK、30秒timeout和日志失败；在admission/dispatch/journal/send各边界推进epoch/hash/head；验证税TTL±1/等值、future/status、V3 fee600秒边界及minProfit临界。没有这些针对live等价路径的验证，不能仅移除ensure就认为安全。

纠错口径：Gate已有单在途保障，未发现绕过证据；head=102且clock_head=102不会HeadBlockMismatch，quote lag在允许范围内并不违规，WS滞后可能fail-closed拒单。Suppressed memo与source撤销不自动构成安全漏洞；也不把静态保障泛化为“无缺口、绝对保证”。

最新运行环境：用户00:20Z通知主feed00:16Z断线403，目前仅延迟feed约500ms落后。解封前第三轮NO-GO；00:16Z后延迟/抢块/qb+1测量须标“延迟feed期间”且不混前样本。本Q3纯离线源码审计，无该期间节点测量。P4 Q2已证旧2.78新侧HOT/split而旧侧whole，不支持live无split收益；Q1/Q2由P4继续，本线不作性能结论、不改ensure、不部署。
