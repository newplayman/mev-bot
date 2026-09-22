PARTIAL_CAPTURE

# M0 Real Capture 验收报告

- **Run ID**: `smoke-15s`
- **Status**: `PARTIAL_CAPTURE`
- **Coverage Status**: `PARTIAL_COVERAGE`
- **Stop Reason**: `STOP_REASON_DURATION_REACHED`
- **Config Hash**: `0xcd8038436eaf182300e525f1c6b6d3cc9ec0906097ae6789d67fbd553a68eabf`
- **Total Records Captured**: `22`
- **Total Bytes Captured**: `163373`
- **Segments Count**: `2`
- **Start Block**: `69908006`
- **End Block**: `69908046`
- **Requested Start Block**: `69907957`
- **Last Observed Head**: `69908046`
- **Last Durable Block**: `69908025`
- **Next Block**: `69908026`
- **Pending Backlog Blocks**: `21`
- **Replay Validation**: `PASSED`

## 安全与经济边界声明

- 本录制为纯只读载荷落盘；**未签名、未广播、无交易执行**。
- `market_ready=false`，`live_pnl=null`。
- 离线回放验证核验了载荷 SHA256 哈希与序号严格自增单调性。
