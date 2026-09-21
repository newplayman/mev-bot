# 代码实施矩阵与验收状态 v1.1

**交付状态：本地离线引擎已编译测试，正式市场采集/真实 Nitro/真实四品牌/168h 未运行或未实现。** 绝非 FULL_IMPLEMENTATION。本地离线测试环境（rustc 1.98.1 / cargo / clippy / rustfmt）及 50 项 Rust 单元/集成测试（1 项 store 单元 + 35 项契约 + 14 项引擎）与 40 项离线契约测试已全部通过，但正式外部依赖、真实多源 Nitro Feed、四品牌 AMM 链上合约及 168 小时市场观测均未运行或未实现。

| 模块 | 文件 | 当前实施范围 | 验证状态 |
|---|---|---|---|
| 配置与安全 | `rust/src/config.rs` | 只读模式、无私钥/零签名/零广播硬门禁、loopback仅本地监听、多账户配额模型 | PASS (35/35 contracts) |
| 方法与请求 | `rust/src/request.rs` | identity、hash block、EIP-1898 call、bounded getLogs、blockNumber构造与校验 | PASS |
| 多源路由与调度 | `rust/src/router.rs` | 故障域隔离、多Provider能力筛选、并发去重、401/403禁用、429 Retry-After解析、EIP-1898 blockHash校验熔断 | PASS |
| 配额与限流 | `rust/src/budget.rs` | 整数微单位预留、RateGate滑动区间、跨请求同源共享限速 | PASS |
| 传输层 | `rust/src/transport.rs` | HTTPS exact-host、零重定向、正文上限、确定性本地Mock（涵盖chainId/block/logs/call） | PASS |
| 状态与证据 | `rust/src/evidence.rs` | 6点双视角曲线（R/C分离）、`t0 = max(recv, valid, comp)`、pointwise/continuous生存期、原因追踪 | PASS (STA/TIM门禁) |
| Feed解码 | `rust/src/feed.rs` | Nitro帧解析、交易成功过滤、合并批次识别、PRE-05 L1/L2区块混淆防护（离线夹具验证，真实多源Feed未接入） | PASS (离线测试) |
| 池与数学生产 | `rust/src/models.rs` | Uniswap V3精确整数AMM与TickMath、V4 Hook拦截、Ramses指纹校验、2/3-hop循环路由、SIZE_GRID（真实合约地址未核验） | PASS (STA-01~07) |
| 资本调度 | `rust/src/scheduler.rs` | 单资本排他互斥锁、连续机会去重、冲突计数、情景周转率与空闲率、live_pnl恒为null | PASS (CAP-01~09) |
| 存储持久化 | `rust/src/store.rs` | SQLite WAL模式、11类全量表CRUD与聚合统计、3.51.3 WAL版本门禁与DEMO模式隔离、最新Episodes确定性逆序与分页稳定 | PASS (1/1 store unit 实机测试通过) |
| REST API | `rust/src/api.rs` | `/healthz`, `/api/overview`, `/api/providers`, `/api/quotas`, `/api/coverage`, `/api/episodes`, `/api/curves`, `/api/capital`, `/api/evidence/:id`（路径穿越防护与SHA256重算） | PASS (HTTP/1.1集成验证) |
| CLI工具 | `rust/src/main.rs` | `check-config`, `demo`, `serve`, `preflight`, `registry`, `replay`, `collect`（正式依赖未具备时拒绝执行并退出非0，仅DEMO profile放行合成数据） | PASS |
| 单元、契约与引擎测试 | `src/store.rs` + `tests/contracts.rs` + `tests/engine_tests.rs` | 1项store单元测试 + 35项契约测试 + 14项端到端引擎集成测试（含EIP-1898故障注入与WAL版本门禁实测、CLI Replay持久化回归测试） | 50/50 PASS |
| 包与规范验证 | `tools/validate_package.py` | 40项静态契约、SQL语法、安全门禁、9组模式夹具校验、无头看板双曲线分组与字段表头映射回归 | 40/40 PASS |

---

## 仍受外部依赖限制的项目（客观边界）

1. **真实网络只读预检与采集**：
   - 依赖用户明确提供带授权环境变量的真实RPC端点；默认交付采用确定性离线mock/fixture，严禁越权探测外部网络。
2. **零签名 / 零广播 / 零真实资金风险**：
   - 严格锁定 `signing_enabled=false`, `broadcast_enabled=false`, `paid_authorized=false`。
3. **真实7日实盘市场数据与PnL**：
   - 不伪造外部市场行情数据，不计算虚假APR；`live_pnl` 在所有输出中严格保持为 `null`。
