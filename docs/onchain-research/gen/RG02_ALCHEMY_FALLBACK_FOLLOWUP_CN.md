# RG02 Alchemy 兜底门控补记

- 官方支持表列出 Robinhood Mainnet：<https://www.alchemy.com/docs/reference/node-supported-chains>；这只说明产品支持，不代表当前账户、套餐或方法已经实测可用。
- 配置显式 `opt_in=true`；环境变量 `RPC_RH_ALCHEMY_HTTP` 为空时仍禁用，不读密钥文件，也不输出 URL/token。
- 启用前必须实际读得 `eth_chainId=0x1237` 和 `eth_blockNumber`；两次探测都经过共享 pacing。
- 探测仅开放已成功验证的 `eth_chainId` 与 `eth_blockNumber`。归档状态、`eth_call`、`eth_getLogs` 和交易查询保持关闭，须各有真实成功探测证据才可配置为布尔 `true`；字符串 `UNKNOWN` 不通过门控。
- `alchemy_attempts`、`alchemy_successes`、`alchemy_attempt_reasons` 记录请求路由；`alchemy_probe_attempts` / `alchemy_probe_reasons` 单列启动时真实探测；`get_alchemy_attempt_share()` 是路由尝试数/逻辑请求数。
- 启动探测先查共享 cooldown，pacing 后再查一次；仅显式配置有界等待时才等。HTTP 429、JSON-RPC 429 及其他失败均写共享指数退避，失败遥测只留脱敏类别。
- `Request` 构造也处于异常脱敏范围内；无 scheme 或错误凭据引用会关闭探测，异常与统计不回显原始字符串。
- 旧 `fallback_events` / `get_fallback_share()` 是通用端点错误事件，可能每请求多次，不能解释为 Alchemy 用量。
- 验证：离线回归覆盖缺凭据、错误 chainId、head 探测、未知能力 fail-closed、公共端点失败不计 Alchemy；目标测试输出存放于外置 `gen/rpc_pool/fallback_fix1/`。
