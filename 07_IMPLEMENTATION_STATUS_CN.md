# 代码实施矩阵与验收状态 v1.1 (Phase A + Phase B Luna Audit & V2 Final Integrity Remediation Applied)

**交付状态：Phase A、Phase B 核心缺陷（ATS-01~12）、V2 离线引擎缺陷及 Luna Final Audit（P1-1~P1-5、P2）、增量审计（P1-1/P1-2/P2）与最终边界防护（P1-1 legacy capital_events 拦截、P1-2 持久化层未来知识门禁、P2 报价锚点校验）全部完成真实调用路径修复与本地对抗性回归。ATS-01~08、ATS-09、ATS-10 实路通过；ATS-11 与 ATS-12 标记为 PARTIAL / UNSUPPORTED 并诚实记录残留边界。正式市场采集/真实 Nitro/真实四品牌/168h 未运行或未实现。** 绝非 FULL_IMPLEMENTATION。本地离线测试环境（rustc 1.98.1 / cargo / clippy / rustfmt）及 113 项 Rust 单元/契约/端到端/审计回归测试（1 项 store 单元 + 63 项 ATS 与 V2 审计回归 + 35 项契约 + 14 项引擎集成）与 41 项离线契约测试已全部通过。

| 模块 | 文件 | 当前实施范围 | 验证状态 |
|---|---|---|---|
| 配置与安全 (ATS-05) | `rust/src/config.rs` | 只读模式、无私钥/零签名/零广播硬门禁、loopback仅本地监听、多账户配额模型、DEMO离线数据库独立性校验 | PASS (35/35 contracts) |
| 方法与请求 (ATS-06) | `rust/src/request.rs` | 单块 `logs_at` (retain anchor `Some`) 与多块范围日志严格拆分；多块范围日志委托 `logs_range` 且 anchor 恒为 `None`；`logs_by_hash`/`logs_range`/`logs_at` 严格校验所有 topics 为 32 字节十六进制，杜绝范围伪充单块证据 | PASS (ATS-06 真实路径与回归通过) |
| 多源路由与预检 (ATS-05, 06) | `rust/src/router.rs` | 精确探测指定Provider且零故障转移；`CHAIN_MANIFEST.json` 中的 `verified_chain_id_hex` 仅由实际成功的精确网络回执动态推导，离线时恒为 `null`；预检过程在 SQLite 中如实持久化每个 Provider 的探测状态（`SUCCESS`/`FAILED`/`OFFLINE_MOCK_ONLY`/`NOT_RUN`）；`validate_logs_response` 严格按以太坊 JSON-RPC 规范校验 `0x` 数量（拒绝纯数字与前导零）、匹配 address/topics 并由 `provider.max_logs_blocks` 校验窗口；范围日志标记 `NON_EVIDENTIARY` | PASS (ATS-05, 06 真实路径与回归通过) |
| 配额与限流 (ATS-10) | `rust/src/budget.rs` + `rust/src/store.rs` | 消除看板配额双重计数；`spent_micro_units` 为主账本，`RESERVED`、`OK`、`CHARGED_UNKNOWN` 互斥拆分；`Store::open_with_mode` 解耦崩溃恢复，移至收集器显式调用 | PASS (ATS-10 回归通过) |
| 传输层 | `rust/src/transport.rs` | HTTPS exact-host、零重定向、正文上限、确定性本地Mock（涵盖chainId/block/logs/call/exact-probe） | PASS |
| 因果证据链 (ATS-03, 04, V2-P1, P1-4, P1-5, Final-P1-2) | `rust/src/evidence.rs` + `rust/src/store.rs` + `migrations/0002` + `migrations/0005` | 冻结 R/C 曲线起点单集原点，严格维护三个独立时间（`target_time_ms`, `actual_state_time_ms`, `knowledge_ready_ms`）；R/C 点因果就绪门禁统一对齐知识就绪时间（`knowledge_ready > target_time` 产出 `UNKNOWN/FUTURE_KNOWLEDGE`，但保留实际选定状态时间与元数据）；持久化层与 SQLite 触发器双重硬门禁拦截 `status=OK` 且 `knowledge_ready_at_ms > target_time_ms`（报错 `FUTURE_KNOWLEDGE_OK_POINT`）；迁移 0005 建立 `BEFORE INSERT` 触发器强校验曲线点完整字段且拒绝任何非 `OK`/`UNKNOWN` 状态（`INVALID_CURVE_POINT_STATUS`）；迁移 0005 对非空 legacy 0004 曲线数据实行事务 fail-closed 拦截（`CANNOT_UPGRADE_NONEMPTY_LEGACY_CURVE_POINTS_REBUILD_REQUIRED`）；`evidence_files` 增设 UPDATE/DELETE 禁止触发器保障只追加 | PASS (ATS-03, 04, V2 与 Final-P1-2 回归通过) |
| Feed解码 | `rust/src/feed.rs` | Nitro帧解析、交易成功过滤、合并批次识别、PRE-05 L1/L2区块混淆防护（离线夹具验证，真实多源Feed未接入） | PASS (离线测试) |
| 池与数学生产 (ATS-01, 02, 07, P2) | `rust/src/models.rs` | 修正4处 Uniswap V3 TickMath 常量至 canonical v3-core 值；修正兑换步长向上取整除法（整除不+1）；修复零流动性跨Tick与相邻已初始化Tick跳过缺陷；实现 Uniswap V4 Hook 权限标志掩码校验与冲突路由哈希隔离；明确流动性域隔离契约：共享流动性域的别名池必须显式提供相同 `conflict_id`，不同池地址未显式提供相同 `conflict_id` 时绝不混同哈希 | PASS (ATS-01, 02, 07 回归通过) |
| 机会窗口、资金调度与回放隔离 (ATS-08, V2, P1-1, P1-2, P1-3, P2, Final-P1-1, Final-P2) | `rust/src/scheduler.rs` + `rust/src/store.rs` + `rust/src/main.rs` + `rust/src/api.rs` + `migrations/0004` + `migrations/0005` | 彻底移除 `save_opportunity_window` 公开旁路；引入只追加机会观测账本 `opportunity_observation_ledger`（以 `(run_id, route_hash, block_number)` 为键，DB触发器阻断UPDATE/DELETE，对证据数组做规范化排序与SHA-256摘要杜绝乱序冲突，无论是OPEN还是CLOSED窗口只要观测属性冲突均返回 `EVIDENCE_CONFLICT`，同键完全相同则幂等无操作；文档中诚实注明直接 SQL INSERT 无法在 SQLite 内重算规范摘要的局限性）；报价样本强制非空 `anchor_id` 与 `anchor_hash` 并由 Store 与 DB 触发器强校验存在于 `state_anchors` 且区块哈希一致（`UNVERIFIED_STATE_ANCHOR`）；窗口表强加 `window_seq >= 1`、`sample_count >= 1` 以及 OPEN 与 CLOSED 字段互斥约束；迁移 0005 对非空 legacy 0004 `capital_events` 实行事务 fail-closed 拦截（`CANNOT_UPGRADE_NONEMPTY_LEGACY_CAPITAL_EVENTS_REBUILD_REQUIRED`）；彻底移除无场景资金事件公开写入接口，资金事件强制要求非空 `scenario_id` 与 `base_token_address`，并以存储事务与 DB 触发器双重硬约束 `event.run_id == episode.run_id == scenario.run_id` 且 `event.base_token_address == episode.base_token_address == scenario.base_token_address`；资金场景与事件金额严格校验规范正整数金额（拒绝前导零/格式错误）；回放样本 ID 引入 `{run_id}:{route_hash}:{block}:{size}` 防碰撞多路由标识；前端日周转严格绑定 `turnover_per_day`，累计周转使用 `turnover_total`；`/api/capital` 接收规范十进制字符串安全反序列化 `capital_raw`（校验拒绝格式错误/负数/前导零/溢出并返回 400，省略时返回全量 scenarios，指定值时精准查找既有场景拒绝任意分母重算） | PASS (ATS-08 及 V2 存储与调度回归通过) |
| 存储持久化与模式隔离 (ATS-09, V2) | `rust/src/store.rs` + `migrations/0003` + `migrations/0004` + `migrations/0005` | SQLite WAL模式、3.51.3 WAL版本门禁；`open_with_mode` 严格按 Profile 绑定数据库模式（`DEMO_SYNTHETIC` 与 `OBSERVATION`，混合模式报错拒绝）；看板快照按 `(run_id, data_kind)` 隔离存储；preflight 与 replay 模式语义一致；证据文件持久化冲突感知与只追加保护 | PASS (1/1 store unit 实机测试通过) |
| RPC鲁棒性与服务注册 (ATS-11) | `rust/src/router.rs` + `rust/src/api.rs` | 重试与冷却时间统一以回执到达时间（`wall_ms()`）为基准计算；`/api/coverage` 无真实持久化注册表时不捏造虚假计数，诚实返回空列表 `[]`；真实资产目录聚合、CU滑动窗口限流、并发singleflight合并、WebSocket专有预算及形式化流水线均未实现 | **PARTIAL / UNSUPPORTED** (诚实标记残留) |
| 证据存储安全 (ATS-12) | `rust/src/api.rs` | 证据读取采用路径组件逐级校验杜绝父级符号链接穿越，打开时采用 `O_NOFOLLOW` 描述符，并在 unix 平台校验打开文件描述符的 inode/dev 杜绝 TOCTOU 替换；严格限制读取大小并在实际读取字节上计算 SHA256 校验；非 Linux 或无 openat2 平台的跨挂载点竞争仍存在理论平台边界 | **PARTIAL / UNSUPPORTED** (诚实标记残留) |
| CLI工具 | `rust/src/main.rs` | `check-config`, `demo`, `serve`, `preflight`, `registry`, `replay`, `collect`（全部通过 `open_with_mode` 打开数据库；preflight 离线非mock provider为 NOT_RUN，manifest 为 null，如实更新 providers 状态；replay 执行两个独立机会窗口与完整非正分隔生命周期，产出2个窗口、15个报价样本、2个代表集、24个双曲线点、4个资金场景与场景绑定事件，支持确定性幂等重跑与证据冲突校验） | PASS |
| 单元、契约与回归测试 | `tests/contracts.rs` + `tests/engine_tests.rs` + `tests/audit_regressions.rs` + `src/store.rs` | 1项store单元测试 + 63项Phase A/B/Luna/V2审计回归测试 + 35项契约测试 + 14项端到端引擎集成测试 | 113/113 PASS |
| 包与规范验证 | `tools/validate_package.py` | 41项静态契约、0001~0005 SQL顺序迁移、安全门禁、模式隔离、看板分组与日周转拆分、表头映射及 p95 别名清除回归 | 41/41 PASS |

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
