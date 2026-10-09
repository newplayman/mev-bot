# Robinhood Chain (4663) RPC 端点实测评估报告 (R-G06)

## 1. 任务背景与授权
依据 R-G06 用户授权，对两个新增候选免费公有 HTTP RPC 端点执行只读能力实测与配置归档：
1. `rh_nodeflare`: `https://rpc.nodeflare.app/robinhood/public`
2. `rh_routeme`: `https://lb.routeme.sh/rpc/evm/4663`

## 2. 评测标准与硬性约束
- **chainId 验证**：严格期望 `0x1237` (4663)。不符或查询失败立即拒绝并终止后续请求。
- **状态验证**：
  - `head_state`：`eth_blockNumber` 成功返回正整数块高。
  - `eth_call`：WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`) `name()` (`0x06fdde03`) 返回有效 ABI 字符串 "WETH"；空 "0x" 判定为失败。
  - `archive_state`：在历史高度 83,000,000 (`0x4f26ca0`) 实测 `eth_getCode` 与 `eth_call` 均成功返回有效非空字节码与 ABI 字符串。
- **日志验证 (`eth_getLogs`)**：
  - 冻结窗 `78181879..84107863` 内部已知非空 100 block 窗口（基准 84,000,000）。
  - 标准 Transfer topic (`0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef`)，无 address 过滤 (`addressless=True`)。
  - 阶梯跨度：100 -> 500 -> 1000 -> 5000，首次 range fail 立即终止。
- **并发与安全**：接入共享 SQLite Pacer (`pacing.db`)，每端点硬上限 2.0 rps，429 指数退避，零重试，超时 10s。

## 3. 实测数据与结果矩阵

| Alias | URL | chainId | head | eth_call | archive | logs | span | median RTT | 裁决状态 | 失败原因 / 观测详情 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `rh_nodeflare` | `https://rpc.nodeflare.app/robinhood/public` | 失败 (None) | 未测 | 未测 | 未测 | 未测 | 0 | 无法折算 (超时) | **REJECTED** | `URLError: SSL handshake timed out (15.29s)` |
| `rh_routeme` | `https://lb.routeme.sh/rpc/evm/4663` | 失败 (None) | 未测 | 未测 | 未测 | 未测 | 0 | 3021 ms | **REJECTED** | `HTTP 429: code -32029 (public rate limit exceeded — sign up required)` |

## 4. 判据退化与反造假分析
1. **反粉饰结论**：实测显示两个候选端点在第一步 `eth_chainId` 探测中即失败（分别由于 SSL 握手超时与公网未授权 429 拦截）。结论为全负，不予并入 Tier 0 生产/研究池。
2. **零请求外溢**：严格遵守 chainId 失败阻断原则，两个端点各发起且仅发起 1 次 HTTP 请求即终止，无任何无效流量外溢。
3. **退化标记 (DEGENERATE)**：由于首步 chainId 失败，后续 head/call/code/logs 样本量为 0，各档 n=0 自动标记退化排除，不以推测性数据混入决策。

## 5. 配置更新
- 依据探测结果，已将 `rh_nodeflare` 与 `rh_routeme` 追加写入 `tools/onchain_research/rh_rpc_pool.json` 的 `rejected_candidates` 列表中。
- 现有 Tier 0 端点（`rh_pocket`, `rh_drpc`, `rh_official`, `rh_blxr`, `rh_publicnode`）与 Tier 2 Alchemy 配置完全保持不变。
