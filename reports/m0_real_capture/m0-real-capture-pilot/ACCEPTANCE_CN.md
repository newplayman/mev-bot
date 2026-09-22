NOT_RUN: NETWORK_NOT_AUTHORIZED

# M0 Real Capture 验收报告

- **Run ID**: `m0-real-capture-pilot`
- **Status**: `NOT_RUN`
- **Stop Reason**: `NETWORK_NOT_AUTHORIZED`
- **Config Hash**: `0xdb8a6a439e804ddf3dd8bac4337f4599ef3069e57ba4dc7158781749b5b78de4`
- **Expected Endpoint Env**: `ATS_ROBINHOOD_RPC_HTTP`

## 说明与执行指导

当前只读录制子系统由于环境限制进入诚实停止状态：`NOT_RUN: NETWORK_NOT_AUTHORIZED`。

如需在部署环境执行真实观察录制，请设置该环境变量：
```bash
export ATS_ROBINHOOD_RPC_HTTP="https://rpc.mainnet.chain.robinhood.com"
 cargo run --bin ats -- capture --config config/rh-observation.toml --allow-network --duration-secs 900
```

> [!NOTE]
> 本录制链路为有界只读采集模式：未启用签名、无广播、无交易操作。`market_ready=false`，`live_pnl=null`。
