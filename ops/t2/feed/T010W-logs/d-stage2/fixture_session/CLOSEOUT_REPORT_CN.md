# T010W-D2 Node-Shadow 退场审计证据报告

- 会话路径: `ops/t2/feed/T010W-logs/d-stage2/fixture_session`
- 流记录总行数: 11
  - CANONICAL_HEAD 计数: 5
  - FILTERED_LOG 计数: 5
  - CLOSEOUT_EOF 计数: 1
- 数据体量 (Bytes): 3855
- SHA256 完整性摘要: `eebdce4d55f00c51d975aa9ca15fbb8e19869ce5be978dd38d0fe40cb5ab474a`
- 退场结算纳秒戳: 1791482007000000000
- 节点磁盘写入状态: 0 Bytes (纯内存/SSH stdin 管道流向 Mac 外置盘)
- 审计文件保留状态: PID 与身份文件完整保留，未执行任何 rm/unlink

### 尾部证据核验
```json
{"clock_ns": 1791482007246607000, "summary": {"blocks_processed": 5, "budget_exceeded_blocks": 0, "disconnect_count": 0, "eth_calls_failed": 0, "eth_calls_sent": 0, "eth_calls_succeeded": 0, "evidence": {"data_sha256": "5e60c8e8f9be937ee890dbebb1e6a4f87318fac855f143e51f2a77ad8947961c", "source_attribute": "FIXTURE"}, "exit_code": 0, "head_lag_violations": 0, "logs_received": 5, "newheads_received": 5, "reason": "TRANSPORT_EOF_REACHED", "timing": {"duration_s": 0.01474, "end_time_ns": 1791482007246607000, "start_time_ns": 1791482007231867000}, "total_frames_received": 12}, "type": "CLOSEOUT_EOF"}
```
