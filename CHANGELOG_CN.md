# v1.2 变更记录（依据八审执行任务书与设计审查）

日期：2026-09-23｜基线：`codex/audit-9fc5044-fixes@2f83a4c`｜任务名：`AUDIT8_EVIDENCE_PIPELINE`

依据：《MEV_BOT_八审执行任务书_2f83a4c_CN.md》、《RH_ATS_设计审查与v1.2修订建议_CN.md》、《RH_ATS_代码审计与覆盖率及MEV可行性评估_2f83a4c_CN.md》。

## 显式修改（逐条依据八审 D-xx）

- **D-01（全链事件驱动目录与双口径分母）**：废除“4 品牌 / 4–12 池”的局限范围。新增 §7.0 事件驱动目录，从区块 0 无缝枚举 Uniswap V4 `Initialize`、Uniswap V3 `PoolCreated`、Ramses V3 `PoolCreated` 与 Pancake V3 `PoolCreated`；§7.4 确立“已创建池累计分母”（V3 ≥288,853, V4 ≥5,013）与“24h 活跃池分母”（≥4,538）双口径；精测池 Top-N 由实测吞吐预算推算，并报告其全链 swap 事件占比。
- **D-02（节点投入回报测算与硬件事实）**：在 §4.1 与 §18 明确当前承载主机 U26D（8 核 / 15 GB 内存 / 可用 159 GB）不满足官方 Nitro 节点要求（官方要求 8+ 核、64–128 GB 内存、TB 级 NVMe 与父链 L1 RPC + Beacon）；将自建节点决策前置至 P1 结束后的决策门，以在位者日净利 × 可争夺份额 vs 节点月成本（~$450/月）进行硬性判定。
- **D-03（在位者已实现套利基线 REALIZED_ARB）**：新增 §12.1 与验收项 I-RESIDUAL。以链上他人已完成的闭环套利为物理下界与时延基准，统计毛利/gas/净利分布、同块回跑比例与块内 index 间隔；影子机会必须扣减在位者已捕获量，产出残余机会。
- **D-04（FCFS 执行地理与对照线）**：§4.2 明确成都主机仅用于离线/研究采集，执行热路径时延必须在美东等候选执行位置实测（实测成都相对美东握手慢约 400ms / 4 块）；C 曲线增加在位者反应时间分位（`incumbent_reaction_ms`）对照线。
- **D-05（Q0 中间价错位层级）**：§12 增设 `Q0_MIDPRICE_DISLOCATION`，明确浮点中间价差仅为价格离散度指标，绝非套利机会，禁止计入候选漏斗、episode 计数或面板机会字段。
- **D-06（禁止同块双成交采样偏差）**：§10.1 与新增验收项 TIM-11 严令禁止“只在两池同一区块都有成交时才比较”的错误采样；以含完整水位的沿用状态为主口径。
- **D-07（公共 RPC 历史状态不可达显式降级）**：实测官方公共 RPC 对历史状态返回 `historical state is not available`；公共端点方案下 E 级完整模拟显式标为 `CAPABILITY_MISSING`，经济结论上限定为 Q。
- **D-08（公共端点两维预算与 PublicNode 限深）**：§3.1 与 §19 增加请求数与字节数两维预算；实测 PublicNode 超过约 60 块即返回 HTTP 403，failover 规则增加历史深度校验，超限时禁止切换。
- **D-09（唯一证据路径条款与旁路检查）**：§20 与新增验收项 PKG-04 确立唯一证据路径：凡不经 Rust `transport` 与 `store` 的产物一律标 `PROTOTYPE_NOT_EVIDENCE`，禁止写入 observation 库；`tools/` 脚本中出现 `urlopen/requests` 且写入 `data/observation` 即判 FAIL。
- **D-10（追链速硬门槛 G-THR）**：新增验收项 G-THR，持续采集吞吐必须 ≥ 目标范围产生速率 × 1.3，并在 15 分钟窗口内证明积压不增长，否则不得启动长跑。
- **D-11（V4 原生 ETH 与 Wrap 腿）**：§7.1/§7.3 将原生 ETH 作为独立资产，WETH 转换显式计算 wrap gas；带 hooks 和动态费池计入目录但标 `HOOK_UNMODELED`。
- **D-12（试探失败成本模型）**：§14 EV 公式增加 `attempts_per_success × failed_attempt_gas` 项，以在位者试探交易（约 32 万次/天）为先验。
- **D-14（研究节奏快速门禁）**：§16 将节奏划分为 P0（1h）→ P1（24h）→ 决策门（`DECISION_GATE.json`）→ 7 天长跑/节点评估。
- **D-15（Sequencer Feed 实时唯一主入口）**：§19.1 增设 `LIVE_TXSTREAM` 官方 Feed 为实时主入口；轮询 RPC 降为研究备用。
- **D-16（官方部署地址核对）**：RamsesX 恢复官方 Factory 命名，未识别工厂标 `UNIDENTIFIED`，只进目录不参与经济计算。

---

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
