# Robinhood Chain (4663) RPC 端点实测评估报告 (R-G06 离线审计与校对修订)

## 1. 任务背景与授权
依据 R-G06 授权，对两个新增候选免费公有 HTTP RPC 端点执行只读能力实测数据对账与配置归档：
1. `rh_nodeflare`: `https://rpc.nodeflare.app/robinhood/public`
2. `rh_routeme`: `https://lb.routeme.sh/rpc/evm/4663`
对应代码与离线校验实现已提交至代码 commit: `d7c96123fa3f5218571901a39543e951f0588571`。

## 2. 评测标准与硬性约束
- **chainId 验证**：严格期望 `0x1237` (4663)。未返回有效 chainId 或查询失败立即阻断，不发出后续请求。
- **状态与日志能力**：首步失败端点后续能力（head_state / archive_state / eth_call / eth_getLogs）样本量为 0，属于 UNKNOWN / 未测状态；UNKNOWN 不当作 0，亦不永久证伪可用性。
- **拒绝原因界定**：未观察到 chainId（因网络握手超时或 HTTP 429）严格归因于查询失败/超时或限流，禁止标注为 `CHAIN_ID_MISMATCH`。

## 3. 实测数据与原始 Telemetry 校对矩阵

| Alias | URL | chainId | head | call | archive | logs | span | 真实 RTT | HTTP 响应体 bytes SHA256 | 磁盘文件完整 bytes SHA256 | 裁决状态 | 拒绝原因 / 原始 Telemetry 详情 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `rh_nodeflare` | `https://rpc.nodeflare.app/robinhood/public` | 未返回 (None) | 未测 | 未测 | 未测 | 未测 | 0 | 10020ms (超时) | 无 (None, 0B) | `93260ba2c96869d99ffd1305a691960a61d9440137eacda9628c747b91087777` | **REJECTED** | Query failed: timeout (SSL handshake timed out) |
| `rh_routeme` | `https://lb.routeme.sh/rpc/evm/4663` | 未返回 (None) | 未测 | 未测 | 未测 | 未测 | 0 | 488ms | `9926889e7012d39c9313b7f767f6d45deb0bb1f4e8728b90a7b0d050b03b4c15` (198B) | `f5d8b1084c5531833672a397b604f01d67cd443ef25b42aa4cf2ea655e1e9933` | **REJECTED** | HTTP 429 Too Many Requests (public rate limit exceeded) |

## 4. SHA 对象与 Telemetry 明确区分
1. **原文件整个 bytes SHA256**：
   - `probe_raw_rh_nodeflare.json`: `93260ba2c96869d99ffd1305a691960a61d9440137eacda9628c747b91087777`
   - `probe_raw_rh_routeme.json`: `f5d8b1084c5531833672a397b604f01d67cd443ef25b42aa4cf2ea655e1e9933`
   - `rg06_probe_summary.json`: `0b95816d0642f9cae1091490393d88d44095ae28bc79a67ef02830a433dc0719`
2. **HTTP 响应体 response bytes SHA256**：
   - nodeflare 无响应体；routeme 为 198 字节错误响应体之 SHA256 (`9926889e...`)。
3. **自引用内嵌哈希**：原始 JSON 内部 `raw_file_sha256` 字段为写盘时生成的内部内嵌值（分别为 `c96211f2...` 和 `6a33fb2a...`），绝不代表文件最终完整 bytes SHA。

## 5. 判据退化与反造假分析
1. **无合格端点但不可永久证伪**：实测显示两个候选端点在公网无鉴权条件下无法直接使用（分别因握手超时与公共配额 429），故不并入 Tier 0 生产池。但其协议本身支持 Robinhood 链，限流或瞬时超时不能永久证伪其可用性。
2. **真实单次请求与阻断**：两端点实际均且仅执行了 1 次 `eth_chainId` 请求，总请求数为 2。未发生任何 head/call/code/logs 外溢。
3. **退化样本严格标 DEGENERATE**：n=0 后续能力标退化排除，UNKNOWN 不作 0，绝不捏造反事实探测数据。
