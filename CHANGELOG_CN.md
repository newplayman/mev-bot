# v1.1 变更记录

基线：用户提供的`RH_ATOMIC_TURNOVER_SHADOW_开发与验收规格_v1.0_CN.md`。

基线 SHA-256：`af683f607e95fd043a726b4bdfa7ec08feffebedacf917df4b31f114abdd9888`。

## 保留

同链/同工作资产/原子闭环目标；非长期LP；固定路线/投入R/C曲线；168小时固定窗口；只读/零签名/零广播/默认不付费；状态完整性、费用、同资本调度与自身影响的原有门禁；四品牌未知部署/Hook不猜测。

## 显式修改

- §3.1从单Alchemy免费方案扩展为FREE_MULTIPROVIDER_BOUNDED；原20M CU表限定为Alchemy单账户情景。
- §5按本次新要求采用独立Rust，不迁移或重写旧主仓库。
- §6/§9的10块日志限制明确为Alchemy特定套餐，其他来源各自核验。
- §17从“无需Dashboard”变为必须只读面板，文件证据仍权威。
- 新增§19–22、MRP/ENG/UI验收、数据库/API规范、Rust骨架、离线预览和测试工具。
- 核验后保留v1.0正确的0.04 CU/byte；撤销后续聊天中0.0002的错误修正。
- 撤销“Key数保证完成”“跨服务商CU直接相加”“多数票证明canonical”等不充分推断。
- V2 离线引擎与 Luna Final Audit 修复落地：
  - R/C 曲线起点单集冻结，分离固定目标时间、选定状态时间与知识就绪时间；因果就绪门禁统一对齐知识就绪时间；候选知识超前时诚实产出 UNKNOWN/FUTURE_KNOWLEDGE 且保留因果元数据。
  - 前端面板修正：日周转严格绑定 `turnover_per_day`，累计周转使用 `turnover_total`，移除误导性 `scheduled_turnover`；`/api/capital` 接收规范十进制字符串安全反序列化 `capital_raw`（校验拒绝格式错误/负数/前导零/溢出并返回 400，省略时返回全量 scenarios，指定值时精准查找既有场景拒绝任意分母重算）。
  - P1-1: 移除 `save_opportunity_window` 公开旁路；`process_opportunity_observation` 接收显式确定性经济证据（`OpportunityObservationEvidence`）并严格在内部判定准入与关闭，不完整证据既不开启也不关闭窗口；对已开启窗口重复相同观测保持幂等（`sample_count` 零漂移），冲突重放报错 `EVIDENCE_CONFLICT`。
  - P1-2: 强加 `(window_id, run_id, route_hash)` 存储与 DB 触发器级双重一致性校验（`QUOTE_SAMPLE_WINDOW_MISMATCH`）。
  - P1-3: 迁移 0005 拒绝伪造历史窗口数据，对非空 legacy 0004 窗口数据实行事务 fail-closed 拦截（`CANNOT_UPGRADE_NONEMPTY_LEGACY_OPPORTUNITY_WINDOWS_REBUILD_REQUIRED`）。
  - P1-4: 迁移 0005 触发器强校验曲线点完整因果字段且拒绝任何非 `OK`/`UNKNOWN` 状态（`INVALID_CURVE_POINT_STATUS`）；对非空 legacy 0004 曲线数据实行事务 fail-closed 拦截（`CANNOT_UPGRADE_NONEMPTY_LEGACY_CURVE_POINTS_REBUILD_REQUIRED`）。
  - P1-5: `evidence_files` 增设 UPDATE/DELETE 禁止触发器保障只追加（`CANNOT_UPDATE_ECONOMIC_EVIDENCE` / `CANNOT_DELETE_ECONOMIC_EVIDENCE`）。
  - P2 完整性项：资金事件强加 `(scenario_id, run_id, base_token)` 一致性约束；资金场景四元组唯一性冲突规范化映射为 `EVIDENCE_CONFLICT`；回放样本 ID 引入 `{run_id}:{route_hash}:{block}:{size}` 防碰撞多路由标识；明确流动性域隔离契约与别名 `conflict_id` 要求。
  - **Luna 增量审计修复**：
    - P1-1: 引入只追加经济观测账本 `opportunity_observation_ledger`（主键 `(run_id, route_hash, block_number)`，DB 触发器禁止 UPDATE/DELETE），对输入证据数组做规范化字典序 SHA-256 摘要；CLOSED/OPEN 窗口重放相同观测完全幂等无操作，任何时间戳/利润/完备性/锚点/分类变动均报错 `EVIDENCE_CONFLICT`；窗口开启与变迁前严格校验 `anchor_id` 存在于 `state_anchors` 且区块哈希一致（否则报错 `UNVERIFIED_STATE_ANCHOR`）。
    - P1-2: 资金事件强制要求非空 `scenario_id` 与 `base_token_address`（移除无场景事件公开写入接口），存储事务层与 DB 触发器双重强加 `event.run_id == episode.run_id == scenario.run_id` 且 `event.base_token_address == episode.base_token_address == scenario.base_token_address`，重放相同事件幂等无操作，冲突重放报错 `EVIDENCE_CONFLICT`。
    - P2 完整性项：`opportunity_windows` 增加 `window_seq >= 1` 与 `sample_count >= 1` CHECK 约束，强加 OPEN 行 close 字段全为 NULL 与 CLOSED 行 close 字段全不为 NULL 互斥约束；金额输入全面通过 `Amount::parse` 进行规范格式校验（拒绝前导零/格式错误/溢出）。
  - **Luna 最终边界与锚点防御修复**：
    - P1-1 迁移 0005 历史资金事件拦截：在迁移 0005 执行前增加触发器校验，若 legacy 0004 `capital_events` 存在任何数据行，则主动抛出 `CANNOT_UPGRADE_NONEMPTY_LEGACY_CAPITAL_EVENTS_REBUILD_REQUIRED` 并事务回滚，要求操作员通过确定性回放重建；空数据库升级顺畅通过。
    - P1-2 持久化层未来知识门禁：`status=OK` 的曲线点强制要求 `knowledge_ready_at_ms <= target_time_ms`，Store 写入层与 SQLite 触发器层双重硬校验违规并报错 `FUTURE_KNOWLEDGE_OK_POINT`；`status=UNKNOWN` 伴随 `reason=FUTURE_KNOWLEDGE` 且上下界为 NULL 保持合法表示；保留 R/C 曲线生成逻辑。
    - P2 报价锚点完整性：持久化经济证据 `opportunity_quote_samples` 强制非空 `anchor_id` 与 `anchor_hash`，Store 写入前与 DB 触发器强校验 `anchor_id` 存在于 `state_anchors` 且与 `block_hash` 一致（`UNVERIFIED_STATE_ANCHOR`）；如实记录 SQLite 无法重算 Rust 规范 SHA-256 摘要的直接 SQL INSERT 局限性。
  - CLI 回放确定性执行两个独立机会窗口与完整非正分隔生命周期，持久化15个报价样本、2个代表集、24个双曲线点、4个资金场景与场景绑定事件，支持确定性幂等重跑与证据冲突校验。

## 验证与未运行边界

- **已验证**：本地离线引擎已编译测试（rustc 1.98.1），113 项 Rust 单元、契约与审计回归测试（1项 store 单元 + 63项 ATS 与 V2 审计回归 + 35项契约 + 14项引擎集成）、41 项离线 Python 契约与模式校验全部通过。Phase A / Phase B / Luna 最终审计与边界加固全部落地。
- **未运行 / 未实现**：正式市场采集/真实 Nitro 多源 Feed/真实四品牌 AMM 链上合约部署/168h 连续市场观测未运行或未实现；绝非 FULL_IMPLEMENTATION。未连接外部生产 RPC、未访问生产密钥或钱包私钥，不输出虚假利润。
