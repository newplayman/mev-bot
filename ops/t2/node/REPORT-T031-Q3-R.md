[DONE] T031-Q3-R（自提）：离线 owner admission/tail 与去重补证已完成；只交独立测试分支，不合入冻结候选，不改变 live 放行结论。

本轮按用户00:27Z催办自提，优先完成已结束三级验收再派AGY。首轮自然远端断连、实际CLI3且无测试证据，计一次真实失败；同级第2轮AGY标准前台40min，实际CLI0。执行器/日志/升级纪律已记TASKS，无Codex模型跳级。

基线/冻结候选 `7212295799e82c098afa77e8daa623efa905bc27`，仍clean。独立分支 `r20/rust-int6-q3-mock-20261009-0030z`，测试提交 `c45ebc8e985c2ffca69e416df77f97b3d012add6`，父提交精确721，工作树clean。仅在`rh_replay/src/pipeline.rs`现有`cfg(test)`的block_final_tests模块新增285行；生产逻辑/API/ensure/Cargo.lock未改，未push/merge候选或main。

实际证据：[REVIEW_AND_TEST_CN.md](T031-Q3-R/output-retry/REVIEW_AND_TEST_CN.md)、[RESULT.json](T031-Q3-R/output-retry/RESULT.json)、[commands.json](T031-Q3-R/output-retry/commands.json)、raw日志。新增场景A/B合并运行2 passed/exit0，相关tax_entry_guard 16 passed/exit0。另有既有准入测试1 pass与Sent票据测试1 pass；测试运行/复跑不是新增独立样本。一条初始命令错误、两个空过滤运行和测试编译错误已保留，不计有效通过覆盖。

二级核实际SHA/父提交/clean、关键测试diff和raw，抽复跑场景A一次：1 passed/0 failed/exit0，记录 [PARENT_SPOTCHECK.log](T031-Q3-R/PARENT_SPOTCHECK.log)。共享target三级最新记录18G，未新建target-*；tmp在外置盘。

| 已验证范围 | 实际限制 |
|---|---|
| 真实Pipeline capture/evaluate→owner admit；同frame hot标记、Gate reader阻断；fence epoch/block/hash/owner batch变化、revoked和tail变化拒绝 | 单线程受控函数/回调模拟，未运行runner完整live状态机，也没有真实reorg或节点source provider推进 |
| 旧结果遇到owner dedup变化或已记录票据被拒；相关拒绝后winner/suppressed未误提交 | “send+ACK”测试实际用record_local2_order_sent与idle回调模拟，未发送、未处理真实ACK；不采用三级报告“彻底杜绝double-send”的全局断言 |
| readiness回调false被owner tail拒绝 | ACK pending/halt共用false回调；没有分别执行真实Gate ACK/halt生命周期，相关全路径仍UNKNOWN |
| 49ms样本接受、55ms样本拒绝 | 未精确验证50ms等值边界；实际monotonic时钟持续推进，49ms接受仍受测试调度影响，不宣称纳秒边界或稳定性保证 |
| 16个税entry正反例通过 | 属独立校验函数测试，不证明完整后台live计划→journal/send的税时序闭环 |

结论：这些实测增加了owner admission/tail及票据保护的局部证据；真实跨线程hot send+ACK时序、control-plane ACK丢失/重放、崩溃恢复、per-order dispatch到journal/send的完整source-fence闭环仍未验证。保留现Shadow+BlockFinal ensure；没有Node RPC/性能测量、feed直连、真实签名/发送、引擎/bridge启动或部署。

最新裁决保持：主feed解封前第三轮NO-GO。00:16Z后的节点延迟/抢块/qb+1数据须单列“延迟feed期间”；本轮纯Mac离线测试没有此类节点数据。P4 Q1/Q2回执已补T031：无split录制whole P50全批1.68627/非空1.63161/订单1.36768(n3 DEGENERATE)，不能外推完整live延迟或收益；旧2.78为不同扫描路径不适用live。
