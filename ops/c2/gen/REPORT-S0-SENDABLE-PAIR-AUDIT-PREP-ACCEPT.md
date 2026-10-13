[DONE] S0逐对采集器首轮REJECT-1，留独立候选未合入/未跑生产；首medium质量失败后升high返修。

- medium66051/guard73682已退出，二级持久fixtures复跑7tests/.003s/OK；测试全过不足以证明准入判据正确。
- DATA/s0-sendable-pair-audit-20261013/parent-review/counterexamples.json实证：三份完全相同候选、gas=-1/schema_invalid、无registry/无receipt/无baseFee/无logIndex，只有一条同仓同块清算，target却PASS/sendable3/pairs3；当日gap仍UNKNOWN也不阻断。
- actual txHash与morpho event txHash不一致，match_pair_exact仍pair_match_pass=true。错误不可用于LIVE前置。
- 破损offset state `{`被标CORRUPT_STATE_RESET_BLOCKED后仍继续计算并输出上述PASS；状态标签没有真正阻断计数。
- analyze_calm_windows按全列表事件总数<=3判CALM，未实现60s滑窗/完整日覆盖。未知candidate输入也按统计0/NOT_MET而不是全局UNKNOWN。
- 新测试setUpClass引入rmtree；二级以全新fixture路径与禁止删除的patch复跑，未执行删除路径。SHA/Topic应复核，LIQUIDATE_TOPIC与已审crash_gate常量相等已实证。
- 增量positions source_version用全文件SHA，正常append即“版本变”，状态status被忽略；再次运行EOF的合法schema计数变0，无累计ledger重建。半行advance后后续append无法重读。
- 暂可保留只读parser/字段UNKNOWN思路，不能计目标达标，也不据此宣称真实主源338位置有效0/市场交集0（须全文件独立复算）。R2须保持三条独立、全部同一记录齐备证据才PASS。
