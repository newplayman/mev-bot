# SUI_TRIGGER_T108 交付

判据严格为 `event_count > 200` 或 `estimated_executor_bonus_usd > 2000`。结论由观测值和 coverage 动态组合；结论为负可接受、甚至预期，不粉饰。计数下界已超过 200 时即触发并带 coverage；count 未知但已证 bonus 超阈值仍触发。

本轮定位并复用 NF 的真实 GraphQL 分页查询：`events(first:50, after, filter:{afterCheckpoint,beforeCheckpoint,type})`，Suilend `lending_market::LiquidateEvent`、NAVI `event::LiquidationEvent` / `LiquidationCallEvent`。UTC窗口为左闭右开 24 小时；按 `(digest,event_seq)` 去重并单列 unique tx。分页预算是每日共享 50，API 是每日共享 600 次、单飞至少 10 秒、响应上限 8 MiB、月数据 1 GiB。预算文件跨运行持久化；collector 支持显式 `--date`，raw 使用尝试序号不可覆盖。scheduler timeout 时记 BLOCKED 后推进下一日，重启跳过已登记日。

小写 `u26d` 部署目录为 `~/mev-research/nevm/sui_trigger_t108`。一次 2026-10-10 smoke 返回 HTTP 200 共 13 次；Suilend 1 页、NAVI 2 页均 terminal，两个 count 都为 0、unique tx 都为 0、coverage COMPLETE。因 bonus UNKNOWN，结果为 PRICE_BLOCKED，不代表 bonus 阈值未触发。smoke raw 与 ledger 已同步至外置盘 `onchain-research-data/nevm/sui_trigger_t108/smoke-2026-10-10/`。最终部署 SHA 见 RESULT/REMOTE_PLAN；后续月预算补丁没有做第二次 smoke。

Suilend事件 raw bonus 字段存在，但运行时缺逐事件 coinMetadata 与当前 USD price adapter，故 USD UNKNOWN。NAVI LiquidationEvent 无显式 reward 字段，bonus UNKNOWN。三条接受缓存 raw 的 digest 均在 multiGetTransactions 数组内找到并保留 SHA；缓存 HTTP status 未记，保持 UNKNOWN。

离线验证：`python3 -m unittest tools.onchain_research.test_nevm_sui_trigger_t108 -v`，10 tests passed；`python3 -m py_compile ...` 通过。scheduler 未启动，首 slot 为 2026-10-12T07:00Z，末 slot 为 2026-11-10T07:00Z。
