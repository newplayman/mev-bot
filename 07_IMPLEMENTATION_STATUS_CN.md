# R14–R19 状态（2026-09-27）

**本节是当前状态的入口；本节以下的 v1.1 内容（Work Packages A–E，Rust 引擎）为历史记录，描述的是另一条早期技术路线（Rust 因果调度器/决策账本），与 R14 起的 Python `tools/shadow`/`tools/live` 路线是两套不同的代码，不要混用两边的测试数/验收状态。** 完整的、面向运维交接的说明见 `docs/HANDOVER_CN.md`。

自 R14 起，仓库的主线是 RH（chain 4663）+ BSC 两条链的雷达/影子（radar/shadow）基础设施：只做数据采集与模拟报价/模拟收敛判定，**从未签名、从未广播**任何交易（`tools/live/signer.py`/`submitter.py` 仍是未实现的抽象接口）。按领域汇总现状：

| 领域 | 现状 | 关键 PR |
|---|---|---|
| RH 链采集与雷达 | 常驻采集（`ats-capture`）+ 逐小时雷达（`rh-radar-hourly`）+ 只读面板（`ats-panel`），R14 起持续迭代（V2/V4 报价、三角套利、股票代币雷达等） | #3–#28 等（R14 系列） |
| BSC 链采集 | 前向采集（PublicNode，≤8 地址/批），R15 起扩展 PancakeV3/V4 覆盖、延迟捕获；R18-O1 新增原子封段（fsync+rename）修复截断段问题，但**尚未部署到生产采集器**（生产仍跑旧版，见 `docs/HANDOVER_CN.md` §9） | #14, #19, #32, #41, #58 |
| RH shadow（影子模式核心） | R16 引入 zero-RPC 流式收敛判定（`ClosingWatch`）；R17 改用免费 sequencer feed 做块时钟、修 403；R18 修正收敛判定系统性偏乐观（H1/H4）、报价异步化、RU 节流与计量、可复判记录字段、seq_feed offset 校准（C1–C6）；R19-LQ 补齐 V3/V4 本地报价解码；R19-RU 上线 V4 poolId 服务端过滤、RU 权重、warmup 样本单独分桶 | #45, #55, #56, #57, #58, #59, #60, #61, #65 |
| 风控 Governor | R19-GOV：`evaluate`/`reserve`/`record_outcome` 三段式生命周期，按资产设借款上限、日 gas/日亏损/连续失败/总止损五类硬门禁，状态持久化+预留 TTL 过期+损坏状态文件隔离；已接入 shadow pipeline 做模拟决策，从未接入真实下单路径。修复了 M3（`record_outcome` 无人调用）审计发现 | #64 |
| ArbExecutorV1 执行合约 | 合约与 `ArbPlan` 构建器（R19-PLAN）已实现，shadow 记录已携带 `arb_executor_v1_calldata`；合约经过多轮**内部审查者复核**（F1 重入/多次支付漏洞、F2 V4 delta 校验、F5 两步转移所有权等已修复），**尚无第三方审计** | #63 |
| 决策证据 | `DECISION_GATE.json` 判词 `INSUFFICIENT_EVIDENCE`（2026-09-23，早于 R14–R19），详见 `docs/DECISION_GATE_NOTES_CN.md` | — |

微实盘（10/1 建议门槛）当前仍缺：ArbExecutorV1 第三方审计、Signer/Submitter 真实实现、限额书面批准；Governor 与 ArbPlan 两项已完成。完整门槛核对见 `docs/HANDOVER_CN.md` §8。

测试数量以 CI 为准（见 `.github/workflows/ci.yml` 与仓库根 `pytest`/`cargo test` 的实际运行结果），本文档与 `README_CN.md` 不再列出会过期的固定测试计数。

---

# 代码实施矩阵与验收状态 v1.1（历史记录，Rust 引擎路线，与上方 R14–R19 Python 路线为两套不同代码）

**交付状态：Work Package A（证据与边界证明选择器）、Work Package B（视界感知曲线持久化与 0006 加法迁移）、Work Package C（全网格因果在线调度器与不可变决策账本）、Work Package D（真实迁移回归与对抗性反例测试）、Work Package E（最小权限 GitHub Actions CI 自动化、语义属性验证与对抗性加固）已全部完成代码实施与测试套件补齐，当前处于 IN PROGRESS（整改就绪，等待独立审计验收）状态。ATS-01~12 核心缺陷、V2 离线引擎缺陷、Luna/xhigh 独立审计指出的全部可执行语义旁路及四审/复核综合指令均已通过真实调用路径与强数据库触发器硬门禁封死。正式市场采集/真实 Nitro/真实四品牌/168h 未运行或未实现。** 绝非 FULL_IMPLEMENTATION。本地离线测试环境（rustc 1.98.1 / cargo / clippy / rustfmt）、Rust 全量测试套件（覆盖 probe 探测、Luna 反例、C1~C9 调度与决策套件、ATS 与 V2 审计回归、契约测试、引擎集成测试共 148 项测试）与 41 项离线契约测试已全部通过。

| 模块 | 文件 | 当前实施范围 | 验证状态 |
|---|---|---|---|
| 配置与安全 (ATS-05) | `rust/src/config.rs` | 只读模式、无私钥/零签名/零广播硬门禁、loopback仅本地监听、多账户配额模型、DEMO离线数据库独立性校验 | PASS (35/35 contracts) |
| 方法与请求 (ATS-06) | `rust/src/request.rs` | 单块 `logs_at` (retain anchor `Some`) 与多块范围日志严格拆分；多块范围日志委托 `logs_range` 且 anchor 恒为 `None`；`logs_by_hash`/`logs_range`/`logs_at` 严格校验所有 topics 为 32 字节十六进制，杜绝范围伪充单块证据 | PASS (ATS-06 真实路径与回归通过) |
| 多源路由与预检 (ATS-05, 06) | `rust/src/router.rs` | 精确探测指定Provider且零故障转移；`CHAIN_MANIFEST.json` 中的 `verified_chain_id_hex` 仅由实际成功的精确网络回执动态推导，离线时恒为 `null`；预检过程在 SQLite 中如实持久化每个 Provider 的探测状态（`SUCCESS`/`FAILED`/`OFFLINE_MOCK_ONLY`/`NOT_RUN`）；`validate_logs_response` 严格按以太坊 JSON-RPC 规范校验 `0x` 数量（拒绝纯数字与前导零）、匹配 address/topics 并由 `provider.max_logs_blocks` 校验窗口；范围日志标记 `NON_EVIDENTIARY` | PASS (ATS-05, 06 真实路径与回归通过) |
| 配额与限流 (ATS-10) | `rust/src/budget.rs` + `rust/src/store.rs` | 消除看板配额双重计数；`spent_micro_units` 为主账本，`RESERVED`、`OK`、`CHARGED_UNKNOWN` 互斥拆分；`Store::open_with_mode` 解耦崩溃恢复，移至收集器显式调用 | PASS (ATS-10 回归通过) |
| 传输层 | `rust/src/transport.rs` | HTTPS exact-host、零重定向、正文上限、确定性本地Mock（涵盖chainId/block/logs/call/exact-probe） | PASS |
| 因果证据链与视界选择 (Work Packages A & B, Luna Round 3 Remediation) | `rust/src/evidence.rs` + `rust/src/store.rs` + `migrations/0006` | **属性保证与防旁路契约：**<br>1. 消除所有新写入遗留旁路：SQLite 触发器与 Store 严格要求每个新增 `curve_points`（无论是 OK 还是 UNKNOWN）必须携带 `evidence_version = 'v6'`（NULL 或非 v6 触发中止）；彻底移除 `save_curve_point` 遗留包装；新 v6 OK 严格要求 `received_at_ms` 非空且满足 `actual <= received <= ready`；溢出安全算术拒绝 `unwrap_or` 填补。<br>2. 概念正交分离：分离 `source_provenance`（来源身份类）、`source_resolution`（发布/时间分辨率）与 `timing_uncertainty_ms`（不确定性）；`boundary_source_agreement` 与 `state_anchors.source_agreement` 严格绑定到 `source_provenance`。<br>3. 结构化 UNKNOWN 契约：新 UNKNOWN 强制 `profit` 必须为 NULL、非空 `target`、非空 `reason`、白名单受控枚举 `gap_code` 及非空 `source_provenance`。<br>4. Fail-closed 遗留 API 表现：既有 v5 原始记录完整保留不动；在 `get_curves` 查询中，非 v6 遗留记录强制暴露为生效状态 `UNKNOWN`、生效利润 NULL、原因 `LEGACY_UNVERIFIED`、`is_legacy_unverified: true`，绝不在因果曲线上伪充已验证 OK；提供 `v6_verified_curve_points` 视图。<br>5. 观测账本闭环：0006 触发器与 Store 严格按 classification 约束：POSITIVE 与 COMPLETE_NONPOSITIVE 必须具备完整的 `anchor_id`、`block_hash`、`complete_prefix = 1` 及 `source_provenance`，且与 `state_anchors` 严格绑定；INCOMPLETE 允许证据字段按缺口为 NULL，但若提供锚点仍严格核验；直写 SQL 伪造 POSITIVE/NONPOSITIVE 绕过测试已全部阻断。 | IN PROGRESS (整改提交，待独立验收) |
| Feed解码 | `rust/src/feed.rs` | Nitro帧解析、交易成功过滤、合并批次识别、PRE-05 L1/L2区块混淆防护（离线夹具验证，真实多源Feed未接入） | PASS (离线测试) |
| 池与数学生产 (ATS-01, 02, 07, P2) | `rust/src/models.rs` | 修正4处 Uniswap V3 TickMath 常量至 canonical v3-core 值；修正兑换步长向上取整除法（整除不+1）；修复零流动性跨Tick与相邻已初始化Tick跳过缺陷；实现 Uniswap V4 Hook 权限标志掩码校验与冲突路由哈希隔离；明确流动性域隔离契约：共享流动性域的别名池必须显式提供相同 `conflict_id`，不同池地址未显式提供相同 `conflict_id` 时绝不混同哈希 | PASS (ATS-01, 02, 07 回归通过) |
| 机会窗口、资金调度与决策账本 (Work Package C, ATS-08, V2) | `rust/src/scheduler.rs` + `rust/src/store.rs` + `rust/src/main.rs` + `rust/src/api.rs` + `migrations/0006` | **属性保证与防旁路契约：**<br>1. 全网格报价持久化：每个区块计算并持久化完整 `SIZE_GRID=[25,50,100,200,300,500,1000]`（5个区块产生35个报价样本），杜绝截断切片。<br>2. 因果在线逐到达时刻独立调度：按 `knowledge_ready_at_ms` 到达顺序针对4个独立场景（100U、300U、500U、1000U）进行在线因果决策；明确区分事后双曲线候选集（`curve_candidates`，严格仅用于事后双曲线绘制）与在线资金调度，capital scheduler 仅在到达时刻直接消费每个区块的 `quote_sample_id`，杜绝以 window_seq 或固定 target_size 写死代表集统一调度的因果旁路，亦不误称事后曲线候选完全不存在。<br>3. 不可变决策账本：0006 加法引入 `capital_decision_ledger`（35 quotes × 4 scenarios = 140条决策），记录 `SELECTED`/`REJECTED` 及受控枚举拒绝原因（`COST_UNKNOWN`/`PROFIT_UNKNOWN`/`NON_POSITIVE_NET_PROFIT`/`KNOWLEDGE_NOT_READY`/`CAPITAL_CAPACITY`/`POOL_CONFLICT`/`DUPLICATE_QUOTE`/`CLOCK_OVERFLOW`），禁止 UPDATE/DELETE，强制 `decision_at >= ready`。<br>4. 初评即登记与强一致性触发器：首评即登记 `seen_quotes` 防范被拒 quote 重复评估产生第二条账本；0006 数据库触发器硬性校验 `run_id`/`block_number`/`amount`/`profit`（NULL 对称）/`ready` 强匹配，强制 `SELECTED` 必须绑定同场景同 quote 的 `capital_events`，`REJECTED` 必须无事件；C9 对抗性直写测试覆盖 17 种伪造分支并全部被拒。<br>5. 资金事件与报价强绑定：`selected_at >= quote.ready`，DB触发器与Store双重校验，支持通过 `quote_sample_id` 完整回查区块、规模、净利润、锚点与时序。<br>6. 调度器去重以 `quote_sample_id` 为粒度，不同 scenario 呈现可观察真实差异；满足 prefix invariance。<br>7. 确定性生命周期：`finish_run` 移至所有 block 决策、资金事件与最终场景指标完全持久化成功之后，保存失败不标记 COMPLETE。 | IN PROGRESS (整改提交，待独立验收) |
| 存储持久化与模式隔离 (ATS-09, V2) | `rust/src/store.rs` + `migrations/0003` + `migrations/0004` + `migrations/0005` + `migrations/0006` | SQLite WAL模式、3.51.3 WAL版本门禁；`open_with_mode` 严格按 Profile 绑定数据库模式；看板快照按 `(run_id, data_kind)` 隔离存储；preflight 与 replay 模式语义一致；迁移 0005 SHA-256 冻结为 `d737e7c0331d2794fb7896d12548aa4e195fff3a44a353c511c030b1ecf87160`；迁移 0006 纯加法可空列设计，不修改 `_sqlx_migrations`，保留全量 v5 业务数据并经真实 SQLx Migrator 回归测试核验 | PASS (1/1 store unit 实机测试通过) |
| RPC鲁棒性与服务注册 (ATS-11) | `rust/src/router.rs` + `rust/src/api.rs` | 重试与冷却时间统一以回执到达时间（`wall_ms()`）为基准计算；`/api/coverage` 无真实持久化注册表时不捏造虚假计数，诚实返回空列表 `[]`；真实资产目录聚合、CU滑动窗口限流、并发singleflight合并、WebSocket专有预算及形式化流水线均未实现 | **PARTIAL / UNSUPPORTED** (诚实标记残留) |
| 证据存储安全 (ATS-12) | `rust/src/api.rs` | 证据读取采用路径组件逐级校验杜绝父级符号链接穿越，打开时采用 `O_NOFOLLOW` 描述符，并在 unix 平台校验打开文件描述符的 inode/dev 杜绝 TOCTOU 替换；严格限制读取大小并在实际读取字节上计算 SHA256 校验；非 Linux 或无 openat2 平台的跨挂载点竞争仍存在理论平台边界 | **PARTIAL / UNSUPPORTED** (诚实标记残留) |
| CLI工具 | `rust/src/main.rs` | `check-config`, `demo`, `serve`, `preflight`, `registry`, `replay`, `collect`（全部通过 `open_with_mode` 打开数据库；preflight 离线非mock provider为 NOT_RUN，manifest 为 null，如实更新 providers 状态；replay 严格按照 v6 证据契约产出观测、报价、代表集、双曲线点与资金事件，支持确定性幂等重跑与证据冲突校验） | PASS |
| 持续集成与语义属性门禁 (Work Package E) | `.github/workflows/ci.yml` + `tools/validate_package.py` | 最小权限（`contents: read`）、Ubuntu runner、全锁定依赖（`--locked`）。自动化执行 `cargo fmt --all -- --check`、`cargo check --all-targets --locked`、`cargo clippy --all-targets --locked -- -D warnings`、`cargo test --all-targets --locked`、`PYTHONDONTWRITEBYTECODE=1 python3 tools/validate_package.py`。设立专门的语义属性验证步骤（验证语义属性而非脆弱固定总测试数）：覆盖 R/C 时间因果、UNKNOWN NULL profit+reason/gap/provenance、0005 hash 冻结、v5->v6保留与 fail-closed、完整7档/35 quote、4场景独立/140 decision、prefix invariance、ready gate、ledger不可变和quote/event强绑定。零密钥/零RPC/零付费服务。 | PASS (本地与 CI 规范通过) |
| 单元、契约与回归测试 | `tests/contracts.rs` + `tests/engine_tests.rs` + `tests/audit_regressions.rs` + `tests/audit_probe.rs` | 包含：Luna 第三轮全部直接 SQL 与 Store 旁路拒绝测试、真实 v5->v6 SQLx 迁移测试、ATS 与 V2 审计回归测试（63）、离线契约测试（35）、端到端引擎集成测试（14）、C1~C9 因果调度/全网格/决策账本/对抗拒绝套件（35，新增原子性测试计入）与 Store 单元测试（1），全量 148 项测试无失败 | 全部通过 (cargo test --all-targets --locked) |
| 包与规范验证 | `tools/validate_package.py` | 41项静态契约、0001~0006 SQL顺序迁移、安全门禁、模式隔离、看板分组与日周转拆分、表头映射及 p95 别名清除回归 | 41/41 PASS |

---

## 仍受外部依赖限制的项目（客观边界与未实现声明）

1. **真实网络只读预检与采集**：
   - 依赖用户明确提供带授权环境变量的真实RPC端点；默认交付采用确定性离线mock/fixture，严禁越权探测外部网络。
2. **零签名 / 零广播 / 零真实资金风险**：
   - 严格锁定 `signing_enabled=false`, `broadcast_enabled=false`, `paid_authorized=false`。
3. **真实7日实盘市场数据与PnL**：
   - 不伪造外部市场行情数据，不计算虚假APR；`live_pnl` 在所有输出中严格保持为 `null`。
4. **范围日志规范哈希映射与分页完备性未实现**：
   - 当前尚未实现多块范围 `eth_getLogs` 在发生链重组或长窗口分页下的 canonical hash mapping 与完备性校验，因此所有范围日志查询结果明确标记为 `NON_EVIDENTIARY/UNSUPPORTED_FOR_ECONOMIC_EVIDENCE`，绝不在因果证据链中冒充完整经济证据。
5. **正式市场生产流水线未实现**：
   - `FORMAL_MARKET_PIPELINE_NOT_IMPLEMENTED`；真实 Arbitrum One Nitro WebSocket 流、链上合约实时状态抓取与四品牌 AMM 实时套利闭环未接入实网。
6. **ATS-11 未实现能力**：
   - 链上真实资产与池目录聚合服务、滑动时间窗口精细 CU 限流追踪、跨 Provider 请求并发 singleflight 合并、WebSocket 专用预算账户管理均未实现。
7. **ATS-12 平台残留**：
   - 采用组件逐级路径检查、`O_NOFOLLOW` 描述符打开、描述符 inode/dev 核验与流式限制读取哈希，消除了应用层路径穿越与大多数 TOCTOU 竞争；但在缺乏内核级 `openat2(RESOLVE_BENEATH)` 的旧内核或非 unix 环境下，仍存在极端并发目录重命名的理论边界。
