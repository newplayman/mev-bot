# REPORT-T009-FULLPIPELINE-INTEGRATE-ACCEPTANCE: T009 全管道三组件联调与生产时钟硬化验收报告 (Round 2 Retry)

- **报告标识**: `REPORT-T009-FULLPIPELINE-INTEGRATE-ACCEPTANCE`
- **执行角色**: `t2-census` 三级标准 agent (`gemini-3.8-flash-medium` 纯 Mac 本地前台执行)
- **交付包路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/fullpipeline_integrate_agy2`
- **代码仓库**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t010-t009fullpipeline_retry`
- **当前分支**: `r20/census-t009-fullpipeline-retry`
- **Base Commit**: `781c0f8f5e3a00720fb91b7b6718aa68fd93ae2a`
- **准入裁决**: `candidate accepted = false`
- **节点状态**: `node0` (零真实节点 / 零远程RPC / 零SSH / 零网络 / 零部署 / 零私钥与签名)
- **解封前第三轮审计判定**: **NO-GO** (严格执行全局 STOP)

---

## 1. 任务背景与第二轮返工项（生产时钟硬化）

在首轮交付中，测试虽然通过，但父级审查发现生产代码 `tools/chain_census/t009_nodeactivate_owner.py` 的 `current_time()` 读取了环境变量 `CENSUS_CONTROLLED_CLOCK_EPOCH`，导致可通过环境变量回拨时钟绕过生产硬截止检查，父级据此拒准；同时指出报告记录的 commit SHA 不得为前置旧 commit。

针对上述拒绝项，本轮完成以下彻底治理：
1. **彻底移除生产代码中的受控时钟环境变量入口**:
   - 在 `tools/chain_census/t009_nodeactivate_owner.py` 中，删除所有读取 `CENSUS_CONTROLLED_CLOCK_EPOCH` 语句；
   - 生产 `current_time()` 严格返回真实操作系统时钟 `time.time()`，绝无任何环境变量或外部回拨后门；
   - 生产固定硬截止时间 `HARD_DEADLINE = 1791505800.0` 保持严格不变，零放宽、零延长、零重设；
   - 当前真实时间已超过 1791505800.0，生产启动时 `startup_budget_available(now)` 明确返回 `False`，抛出 `INSUFFICIENT_TIME_TO_HARD_DEADLINE` 并严格执行 STOP。
2. **测试受控 Clock 严格隔离在 tests 内部**:
   - 仅在 `tests/test_t009_nodeactivate_owner.py` 内部，通过 `pytest` 的 `monkeypatch.setattr(owner_module, "current_time", lambda: ...)` 提供受控时钟 fixture；
   - 增加恶意环境变量注入反例测试（`test_malicious_env_clock_cannot_bypass_expired_deadline_cli`）：验证向命令行子进程注入恶意环境变量 `CENSUS_CONTROLLED_CLOCK_EPOCH` 时，生产 CLI 严格忽略该环境变量，因真实时钟已过期而抛出 `INSUFFICIENT_TIME_TO_HARD_DEADLINE` 并以退出码 1 终止，绝不生成授权标记 `T009_SHADOWFILL_START_AUTHORIZED`；
   - 增加生产真实时钟过期明确 STOP 测试（`test_production_real_clock_is_strictly_expired_stop`），确认生产环境下的硬停止裁决。

---

## 2. 核心组件整合与 17 个文件可启动闭包核查

本集成包在唯一工作区内整合了父级已验收的三个核心能力与既有已审 node-only 组件：

1. **父准证据闭环 (Evidence Closure, commit `6bcb39f2`)**:
   - 严格继承 `parentHash` 连续性校验与 `requireCanonical: true` 链式检查；
   - 首个完整 canonical block 经真实底层 `fsync` 刷盘后生成 `valid_window_start.json`，确立可验证 durability 边界，严禁依墙钟捏造；
   - 排除末尾不完整区块 footer（incomplete tail footer），仅计完整连续区块跨度。

2. **父准订单域闭环 (Order Domain Closure, commit `892a51c9`)**:
   - 协议层异常处理（`OrderDomainUnsupported`、`OrderBadAbi`）逐单隔离（pop 并计入独立统计，不污染整体 denominator，不影响其它单处理）；
   - 状态相关的 `MULTI_TICK_QUOTE_UNSUPPORTED` 逐块隔离：报价与净利记为 `Unknown`，但**严禁**从待评估队列中 pop，保留供后续区块恢复。

3. **父准前向报价闭环 (Forward Quote & Tick Loader, commit `80306993`)**:
   - 完整引入依据 Uniswap V3 `TickBitmap.sol` 官方双向扫描机制的有界跨 tick exact-integer 计算；
   - 生产级硬门控：单块最多预加载 8 words (tick bitmap), 16 initialized ticks, 64 eth_call RPC 请求上限（注意：64 仅为单块 tick-loader 请求门控，非 collector 总预算）；超限抛出 `BUDGET_EXHAUSTED`，绝不以 partial 输出冒充 positive 收益。

4. **可启动闭包 17 个文件核查 (17 Files Complete Closure)**:
   交付包归档内包含且仅包含以下 17 个关键文件，经解包比对 100% 完整：
   - 合约与元数据 (3): `STARTUP_CONTRACT.md`, `SAFETY_REVIEW.md`, `source_manifest.json`
   - 配置文件与依赖 (3): `config/primary_explicit_standard_v3_catalog.json`, `feed_source_proof.json`, `requirements-t009.txt`
   - 核心生产源码 (2): `tools/chain_census/t009_shadowfiller.py`, `tools/chain_census/t009_nodeactivate_owner.py`
   - 已审 Node-Only 组件 (5): `tools/chain_census/nodeonly_supervisor.py`, `tools/chain_census/nodeonly_rpc_gate.py`, `tools/chain_census/nodeonly_health_watch.py`, `tools/chain_census/nodeonly_log_summary.py`, `tools/chain_census/nodeonly_stop.py`
   - 验证测试套件 (4): `tests/test_t009_evidence_closure.py`, `tests/test_t009_forwardquote.py`, `tests/test_t009_shadowfiller.py`, `tests/test_t009_nodeactivate_owner.py`

---

## 3. 全套测试套件真实执行结果 (67/67 PASSED, EXIT 0)

全套 4 个测试套件在独立外置临时缓存下真实执行，无跳过、无伪造，最终退出码为 0，真实标准输出记录于交付包目录 `tests.stdout.txt`。

- **测试套件执行清单**:
  - `tests/test_t009_evidence_closure.py`: 11 passed (100%)
  - `tests/test_t009_forwardquote.py`: 17 passed (100%)
  - `tests/test_t009_shadowfiller.py`: 32 passed (100%)
  - `tests/test_t009_nodeactivate_owner.py`: 7 passed (100%)
  - **总计**: **67 passed in ~8.3s, exit code 0**

---

## 4. 提交 SHA 与交付物递归处理规范

针对“报告文件自身 commit 导致递归 SHA”的问题，本任务严格遵循规范：
1. 仓库内代码、测试、配置及本报告在 `wt-census-t010-t009fullpipeline_retry` 分支 `r20/census-t009-fullpipeline-retry` 提交后，确立最终唯一 commit SHA；
2. 交付归档包输出至外置目录 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/fullpipeline_integrate_agy2`；
3. 外部交付目录中的 `manifest.json`、`source_sha256.json`、`DELIVERY_REPORT.md` 与 `actualcommitclean` 动态记录该最终 commit SHA 及干净的 `git status` 证明，坚决不拿旧 commit 冒充最终。

---

## 5. 真实工程缺口披露与实盘否定声明

### 5.1 回调机制仍为抽象原型 (Callback Abstract Gap)
- 原型合约 `38c200b5` 从未部署于 Robinhood 链上，其在 UniswapX 架构中的 fill 授权与回调执行路径仅为离线抽象模型；
- 由于无链上实际回调执行授权，无法获取真实的交易级 `exactcall gas trace`；
- 所有评估记录中的 gas 与 net profit 字段必须且只能标记为 `GAS_UNMEASURED` 与 `UNMEASURED_NO_CALLBACK_EXACTCALL`（或 `Unknown`）；
- **严禁**因算法测试通过或毛利计算大于零（gross positive）而宣称系统具备实盘盈利能力。

### 5.2 真实 3 小时有效窗口未达标 (Window Incompleteness Gap)
- 历史观测数据中的跨度（例如 `5135.44s`）仅代表包含末尾不完整记录的时间跨度，真实的 `valid_window_start.json` 在当时未独立刷盘确立（`valid_start` 属于 `Unknown`）；
- 任何低于 10800 秒（3小时）的跨度，或缺乏连续 `parentHash` 刷盘保证的窗口，均判定为不达标；
- 建议的新 `>=3h` 准入合同与参数目前**仅作为草案**，绝不能通过修改本地代码或借用墙钟时间来拼凑 3 小时；
- 未来必须经父级正式批准完整数据源后，通过独立 fresh 预飞采样重新确立有效窗口。

### 5.3 延迟 Feed 测量的独立性要求 (Feed Measurement Independence Gap)
- 用户报告的 `event 00:16Z / lag 500ms` 仅为环境归因元数据（`USER_REPORTED_NOT_INDEPENDENTLY_MEASURED`），并非由 collector 自身在节点上独立测量得出；
- 官方主 feed 恢复状态目前保持 `Unknown`（`healthy_ws_alone_proves_restore: false`）；
- 延迟 feed 的测量必须保持完全独立，**严禁**将后 00:16Z 数据与前 00:16Z 数据拼接计算连续性。

---

## 6. 总裁决与终态纪律

1. **候选准入裁决**: `candidate_accepted: false`
2. **节点运行状态**: `node0` (零真实节点接触)
3. **解封前第三轮审计判定**: **NO-GO**
4. **终态动作**: 完成上述完整代码时钟硬化、全套测试验证、打包归档、解包验证及工程缺口报告后，严格遵守纪律，执行全局 **STOP**。
