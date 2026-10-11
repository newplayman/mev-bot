# C109 定时零值探针：c2-gen → codex t2-liq 文件接口（2026-10-12）
- 文件（Mac）：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c108/predicted_times.jsonl`；同内容在 AMD `/home/d3/mev-research/gen/c108_wsnet_shadow/predicted_times.jsonl`，由 Mac 侧同步循环每 2 s 拉一次（追加写，只增不改）。
- 每行 JSON：`{"pred_id","market","borrower","block_target","ts_target","predicted_at_utc","pred_from_block","lead_s","hf_now","est_gross_usdg","status"}`
  - `ts_target`：预测 HF 首次 <1 的块时间戳（Unix 秒）。C106 实测：赢家落在"时间戳首次 = ts_target 的第一块"的 txIndex=1；RH 块时间戳为秒级，一秒内多块。
  - `block_target`：估计值（可能为 null），以 `ts_target` 为准。
  - `status`：`NEW` / `UPDATED`（同 borrower 新预测覆盖旧值，以最新 `predicted_at_utc` 为准）/ `CANCELLED`（还款或补仓后不再跨越）。
- 发送建议：目标墙钟 = `ts_target` 秒边界 − Δ（Δ=0/50/100/200 ms 各档）；Ohio 需 NTP 校时并记录偏差。`lead_s` < 3 s 的预测请跳过（来不及同步 + 发送），并记 SKIPPED。
- 延迟提醒：AMD→Mac→Ohio 的文件链路会增加数秒延迟；若 t2-liq 能直接从 AMD 拉取（只读 ssh/rsync），优先直连。
- 回传（t2-liq 写）：`.../gen/c108/probe_results.jsonl`，每行 `{pred_id, delta_ms, send_wallclock_utc, tx_hash, landed_block, landed_ts, tx_index, rpc_ack_ms, gas_usd}`；c2-gen 负责与实际清算赢家对账分析。
- 硬线：零值自转账、授权探针 EOA、日 gas ≤$1、10/16 前累计 ≤$3、预飞 PASS、UNKNOWN 即停；c2-gen 不写也不审发送端以外的资金代码。
