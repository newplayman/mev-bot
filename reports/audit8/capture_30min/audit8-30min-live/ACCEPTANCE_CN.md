PARTIAL_CAPTURE

# M0 Real Capture 验收报告

- **Run ID**: `audit8-30min-live`
- **Status**: `PARTIAL_CAPTURE`
- **Coverage Status**: `PARTIAL_COVERAGE`
- **Stop Reason**: `ACCESS_DENIED`
- **Config Hash**: `0xcd8038436eaf182300e525f1c6b6d3cc9ec0906097ae6789d67fbd553a68eabf`
- **Total Records Captured**: `91`
- **Total Bytes Captured**: `4091826`
- **Segments Count**: `1`
- **Start Block**: `69908607`
- **End Block**: `69909490`
- **Requested Start Block**: `69908558`
- **Last Observed Head**: `69909490`
- **Last Durable Block**: `69909439`
- **Next Block**: `69909440`
- **Pending Backlog Blocks**: `51`
- **Replay Validation**: `PASSED`

## 安全与经济边界声明

- 本录制为纯只读载荷落盘；**未签名、未广播、无交易执行**。
- `market_ready=false`，`live_pnl=null`。
- 离线回放验证核验了载荷 SHA256 哈希与序号严格自增单调性。
