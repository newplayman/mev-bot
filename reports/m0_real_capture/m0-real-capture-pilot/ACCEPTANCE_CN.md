BLOCKED_ACCESS: MISSING_ENDPOINT_ENV

# M0 Real Capture 验收报告

- **Run ID**: `m0-real-capture-pilot`
- **Status**: `BLOCKED_ACCESS`
- **Stop Reason**: `MISSING_ENDPOINT_ENV`
- **Config Hash**: `0xf9cb50735142937868b1f13a55f4e62f097c515e6d9e57cc2d4dacd9fe1cda06`
- **Expected Endpoint Env**: `ATS_ROBINHOOD_RPC_HTTP`

## 说明与执行指导

当前只读录制子系统由于环境限制进入诚实停止状态：`BLOCKED_ACCESS: MISSING_ENDPOINT_ENV`。

如需在部署环境执行真实观察录制，请设置该环境变量：
```bash
export ATS_ROBINHOOD_RPC_HTTP="https://rpc.robinhood.com/<YOUR_TOKEN_PATH>"
 cargo run --bin ats -- capture --config config/rh-observation.toml --allow-network --duration-secs 900
```

> [!NOTE]
> 本录制链路为有界只读采集模式：未启用签名、无广播、无交易操作。`market_ready=false`，`live_pnl=null`。
