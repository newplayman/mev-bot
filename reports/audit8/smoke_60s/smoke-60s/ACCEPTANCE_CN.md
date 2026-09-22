PARTIAL_CAPTURE

# M0 Real Capture 验收报告

- **Run ID**: `smoke-60s`
- **Status**: `PARTIAL_CAPTURE`
- **Coverage Status**: `PARTIAL_COVERAGE`
- **Stop Reason**: `STOP_REASON_DURATION_REACHED`
- **Config Hash**: `0xfbf5dc2310165d54575b1ad2b478f02709835f0e6c95645770b5056fa2b3685d`
- **Total Records Captured**: `16`
- **Total Bytes Captured**: `1791501`
- **Segments Count**: `1`
- **Start Block**: `69910960`
- **End Block**: `69911517`
- **Requested Start Block**: `69910911`
- **Last Observed Head**: `69911517`
- **Last Durable Block**: `69911259`
- **Next Block**: `69911260`
- **Pending Backlog Blocks**: `258`
- **Replay Validation**: `PASSED`

## 安全与经济边界声明

- 本录制为纯只读载荷落盘；**未签名、未广播、无交易执行**。
- `market_ready=false`，`live_pnl=null`。
- 离线回放验证核验了载荷 SHA256 哈希与序号严格自增单调性。
