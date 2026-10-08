# T010W-D2 节点与状态通道未就绪与未实现路径声明 (UNSUPPORTED_STATE_PATHS)

## 1. 核心判定状态
- **NODE_READY_FOR_PRODUCTION**: `FALSE`
- **TRANSPORT_INGESTION_STATUS**: `VERIFIED_MOCK_ONLY` (仅限离线只读 WS 8548 多路复用与安全护栏)
- **QUOTE_EXECUTION_STATUS**: `NOT_IMPLEMENTED`
- **STATE_REPLAY_ENGINE_STATUS**: `NOT_IMPLEMENTED` (规划于 D3 阶段实现)
- **OFFLINE_NODE_SSH_EXECUTION**: `WITHHELD` (Mac 本地开发与 Mock 验收，严禁生产联网与 SSH 执行)

## 2. 严禁混淆与粉饰的未就绪路径清单

### 2.1 真实链上报价 (Real Quote) 与 HashGetter 尚未接入
- 状态: `NOT_IMPLEMENTED`
- 说明:
  - 当前代码中的 `PoolGetterDecoder` 仅为本地只读 ABI 解码器（`getReserves`, `slot0`, `liquidity`, `fee`）。
  - `build_rust_batch_touched_record` 仅为批次请求契约的数据结构打包函数，输入仅为模拟/占位数据。
  - **绝不能将静态 ABI 解码函数或模拟 touched record 误判为真实报价已就绪**。
  - 在未接入真实链上只读 RPC/WS 状态快照前，任何关于有效利润、有效滑点、撮合成交的判定均标记为 `UNKNOWN`。

### 2.2 状态持久化与状态机回放 (State Engine) 模块未接入
- 状态: `NOT_IMPLEMENTED`
- 说明:
  - 本批次（D2）职责边界仅为“单 WebSocket 只读采集传输层、主机护栏与防注入启动/停止脚本安全修复”。
  - 完整多池状态回放、动态 tick 流持久化、tick 边界树形缓存等状态模块不在 D2 范围内，移交 D3 独立实现。

### 2.3 节点直连与真实环境交互通道封锁
- 状态: `STRICTLY_PROHIBITED_IN_DEV`
- 说明:
  - 依据安全纪律，严禁在 Mac 本地开发环境中向远程节点发起 SSH、执行节点写入、调用外部 RPC 或使用代理。
  - 本地所有验收测试均通过确定性 `FakeWsTransport`、注入式 `mock_disk_used_pct`、`mock_nice_level` 及 `mock_p4_checker` 完成，节点端磁盘写入量为严格 0 字节。
