# T010W-D1 Node-Shadow 退场审计证据报告

- 会话路径: `ops/t2/feed/T010W-logs/d-node-prep/fixture_session`
- 流记录行数: 11
- 数据体量 (Bytes): 2821
- SHA256 完整性摘要: `940019c058c876e47877ae502778f5c749132bb494f8d82f29153f2407fdba7e`
- 退场结算纳秒戳: 1791481031000000000
- 节点磁盘写入状态: 0 Bytes (纯内存/SSH stdin 管道流向 Mac)

### 尾部证据核验
```json
{"clock_ns": 1791481023480783000, "summary": {"blocks_processed": 5, "budget_exceeded_blocks": 0, "disconnect_count": 0, "eth_calls_failed": 0, "eth_calls_sent": 0, "eth_calls_succeeded": 0, "evidence": {"data_sha256": "fc51035a124565737685ec46917dee496fe39ef9164a9fb421a042fca5e2e653", "source_attribute": "FIXTURE"}, "exit_code": 0, "head_lag_violations": 0, "logs_received": 5, "newheads_received": 5, "reason": "TRANSPORT_EOF_REACHED", "timing": {"duration_s": 0.019512, "end_time_ns": 1791481023480783000, "start_time_ns": 1791481023461271000}, "total_frames_received": 12}, "type": "CLOSEOUT_EOF"}
```
