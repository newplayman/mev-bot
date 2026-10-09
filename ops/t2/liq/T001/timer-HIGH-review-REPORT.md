[BLOCKED] L1 timer HIGH 冻结独立复核
快照：2026-10-09 09:48:05 UTC；wt-liq-l1-timing-fix SHA=644f590cb10857878999b268a9af5130f5c78028；git status clean。
抽查 `test_paper_reserve_releases_before_dispatch_and_commits_only_after_dispatch_marker` 与 `test_window_rejects_same_block_prediction_and_signed_after_would_dispatch`：2 passed in 0.13s；无RPC/SSH。
已修上轮预算问题：reservation独立于spent（`safety.py:68-95`）；never-dispatch终态释放（`cli.py:52-65`）；durable would_dispatch后才commit为hypothetical upper bound（`cli.py:338-356`）；不写actual spent。恢复根据signing/intent/dispatch记录释放或commit并UNKNOWN终态、不重签（`cli.py:68-139`）。
计时实现支持due前签、nonce持久推进（`cli.py:247-290`）；共享RPC admission后检查STOP、quote age、due与lateness，再fsync would_dispatch，并记实际RPC请求/响应时刻（`cli.py:323-381`、`simulation.py:43-85`）。0x/no-revert仍是OUTCOME_UNKNOWN（`simulation.py:112-116`）。默认RPC 1.5 rps/上限1.5（`timer.py:22,40-42`）；没有以旧0.3rps断言必然超时。POOL缺失在adapter fail closed（`morpho.py:99-109`）。
C2 prior约束正确用prediction.t与mirror_received_at较晚者，并要求其早于事件ts及预测block严格小于事件block（`audit.py:179-190`）。签名必须不晚于due/dispatch，dispatch限due至due+lateness（`:197-219`）；heartbeat覆盖至少6h、间隔≤60s（`:134-148`）。
[BLOCKER] 现成流程没有生成已校准chain clock offset：唯一run-start producer `scripts/liq_wsnet/observe_6h.sh:26-30` 固定写`clock_offset_ms=0`、`CALIBRATION_PENDING`；CLI偏移默认0（`cli.py:591`），全线代码未发现block-cadence/offset学习器或REVIEWED字段生产者；audit必拒pending（`audit.py:131-137`）。因此按现有脚本即使6h完整也必定无法接受；不能手填REVIEWED。若以block timestamp校准，需保存请求发送/响应接收wall ns与block number/timestamp样本并给精度界限；当前RPC snapshot无此双边请求时刻字段（`rpc.py:115-127`）。
[BLOCKER] 父audit仍可吃缺身份的“实际事件”：`audit.py:157-171`只要求market/borrower/block/ts/txIndex，tx/logIndex可缺省，随后仍用复合键计入actual_events；至少应强制合法tx hash+logIndex并基于二元组去重。
[BLOCKER] intent与would_dispatch配对只按event_id+attempt，并检查签名时间≤marker时间（`audit.py:197-219`），没有要求两条记录的signed_tx_hash相同；可把另一签名的同attempt marker配给该intent，造成时序假阳性。
剩余资金API风险：`Guard.record_gas_cost`将spent+reserved+committed相加后全写回spent（`safety.py:149-158`），当前无调用点，但若用于receipt实际费用会把hypothetical/reserve误报为actual；应仅累计实际receipt费用并另算预算占用。
结论：冻结版修复了reserve生命周期、dispatch记账、crash不重签和RPC admission后时序复核；clock calibration无生产者及audit缺tx/log/签名hash绑定使6h接收标准仍有必修阻断。本轮代码静态+2项抽测；实际6h/C2、RPC=0。
