# REPORT-T009-FULLPIPELINE-INTEGRATE-ACCEPTANCE: T009 全管道三组件联调与工程缺口验收报告

- **报告标识**: `REPORT-T009-FULLPIPELINE-INTEGRATE-ACCEPTANCE`
- **执行角色**: `t2-census` 三级标准 agent (`gemini-3.8-flash-medium` 纯 Mac 本地前台执行)
- **交付包路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/fullpipeline_integrate_agy1`
- **代码仓库**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t010-t009fullpipeline`
- **当前分支**: `r20/census-t009-fullpipeline`
- **Base Commit**: `6bcb39f2c6e7b95dff956ea0ba3ed66a5573c4a1`
- **当前 Commit**: `dae7f767436c16b1555c9c89a2d0904ea0f41f73` (commit clean)
- **准入裁决**: `candidate accepted = false`
- **节点状态**: `node0` (零真实节点 / 零远程RPC / 零SSH / 零网络 / 零部署 / 零私钥与签名)
- **解封前第三轮审计判定**: **NO-GO** (严格执行全局 STOP)

---

## 1. 任务完成概况与组件整合结果

本任务在唯一专属工作区 `wt-census-t010-t009fullpipeline` 上，不动源分支，基于同 git objects 独立检出与 resolve，完成了已获父级验收的三个核心组件的完整统一联调：

1. **父准证据闭环 (Evidence Closure, commit `6bcb39f2`)**:
   - 严格继承 `parentHash` 连续性校验与 `requireCanonical: true` 严密链式检查；
   - 实现了首个完整 canonical block 经真实底层 `fsync` 刷盘后确立 `valid_window_start.json` 的 durability 生命周期，严禁依墙钟捏造；
   - 排除末尾不完整区块 footer（incomplete tail footer），仅计完整连续区块跨度。

2. **父准订单域闭环 (Order Domain Closure, commit `892a51c9`)**:
   - 完善了订单协议层异常处理（`OrderDomainUnsupported`、`OrderApiMetadataUnknown`、`OrderBadAbi`）；
   - 实现了多输出订单等非支持订单的逐单隔离（pop 并记入独立统计，不污染整体 denominator，不影响其它单处理）；
   - 确立了缺失 quote 的逐块隔离机制：当单块遇到 `MULTI_TICK_QUOTE_UNSUPPORTED` 等状态依赖缺失时，报价与净利记为 `Unknown`，但**严禁**将其从待评估队列中 pop 掉，允许下一区块池子状态更新后自动恢复评估。

3. **父准前向报价闭环 (Forward Quote & Tick Loader, commit `80306993`)**:
   - 完整引入依据 Uniswap V3 `TickBitmap.sol` 官方双向扫描机制的有界跨 tick exact-integer 计算；
   - 严格落实生产级硬门控：单块最多预加载 8 words (tick bitmap), 16 initialized ticks, 64 eth_call RPC 请求上限；超限抛出 `BUDGET_EXHAUSTED`，绝不以 partial 输出冒充 positive 收益。

4. **已审 Node-Only 组件引用对齐**:
   - 严格按照规范，直接从 B 既有已审包（`terminalev_prepare1`）复制 `nodeonly_supervisor.py`、`nodeonly_rpc_gate.py`、`nodeonly_health_watch.py`、`nodeonly_log_summary.py`、`nodeonly_stop.py`，禁止修改其他线源码。

5. **Feed 证据元数据与合同字段对齐**:
   - 统一标记为 `DELAYED_FEED_ONLY / event 00:16Z / lag 500 USER_REPORTED_NOT_INDEPENDENTLY_MEASURED`；
   - 官方主 feed 恢复状态严格保留为 `Unknown`；
   - `QUOTE_BUDGET`、`open_eligibility`、`currency_conversion` 统一为标准 `Unknown`。

---

## 2. 真实测试套件验证结果 (65/65 PASSED, EXIT 0)

全套 4 个相关的测试套件均已在独立外置临时缓存下真实执行，无跳过、无造假，最终 exit code 0，真实标准输出记录于 `tests.stdout.txt`。

```
=== COMMAND: python3 -m pytest -p no:cacheprovider -o tmp_path_retention_count=1000000 -v tests/test_t009_evidence_closure.py tests/test_t009_forwardquote.py tests/test_t009_shadowfiller.py tests/test_t009_nodeactivate_owner.py --basetemp=/Volumes/My Passport/Local-Migrations/codex-t2/tmp/census_fullpipeline_temp/pytest_basetemp_deliver ===
=== EXIT CODE: 0 ===

tests/test_t009_evidence_closure.py: 11 passed (100%)
tests/test_t009_forwardquote.py: 17 passed (100%)
tests/test_t009_shadowfiller.py: 32 passed (100%)
tests/test_t009_nodeactivate_owner.py: 5 passed (100%)

============================== 65 passed in 8.38s ==============================
```

- **受控 Clock 说明**: 针对包含硬编码旧截止时间（`HARD_DEADLINE = 1791505800.0`）的过期 fixture 测试，通过注入受控 clock（`CENSUS_CONTROLLED_CLOCK_EPOCH`）进行测试推进，生产代码的硬截止时间与启动预算逻辑严格保持原值，零放宽。

---

## 3. 交付归档包与解包验证清单

完整交付包输出至：`B/ops/t2/census/T009_shadowfill/fullpipeline_integrate_agy1`

### 3.1 核心交付物文件与 SHA256
| 文件名 | SHA256 校验和 | 属性说明 |
| :--- | :--- | :--- |
| `t009_fullpipeline_bundle.tar.gz` | `f00ebd5cf53c7d81ce19a9d51dee03001d9c27b3484ddff701c034098d1019ca` | 完整集成启动包归档 (118,643 bytes) |
| `manifest.json` | `56191a3c74906efd02a06144e548d1c793ba642231264c703b41e3d74c0e6fc8` | 启动包总清单 (accepted: false, node0) |
| `source_sha256.json` | `58d7c227cb9348b61e27a65b93198cf9825b68ae693db1ec5dd3eb238b6d8a7c` | 源码文件逐项 SHA256 映射表 |
| `tests.stdout.txt` | `6256f2284cf72d8290e29b1be888f4c28f09d8544c06e12e3e9d821262d1d033` | 65 项测试全部通过的真实 stdout 记录 (exit code 0) |
| `SAFETY_REVIEW.md` | `b949d3cad3338bbd0bf10ee6fd31c3ecf5f241ac69b6c4e63f7c2c174908aabe` | 完整安全审查纪律文档 |
| `STARTUP_CONTRACT.md` | `1188df7185ab183c989258d4756000dbf32bf270712f1d06d1f511bd8d147483` | 启动合同声明书 |

### 3.2 包含的核心组件源码哈希
- `tools/chain_census/t009_shadowfiller.py`: `2cbeea84666f7d9ffd998bbb75b12f2150dc322951bf881d3c4f0b0e5f75765e`
- `tools/chain_census/t009_nodeactivate_owner.py`: `924e194941353a88f145f781e0c456f4cf71a6ae18df24aa525d63bc0e2bbb09`
- `tools/chain_census/nodeonly_supervisor.py`: `ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac` (引用自 B 已审包)
- `tools/chain_census/nodeonly_rpc_gate.py`: `0a80708ede71fecf361a6174c9586282a58cf36674193bd9e00f7b29ed618fe9` (引用自 B 已审包)
- `tools/chain_census/nodeonly_health_watch.py`: `023e52eb6b0da8002997183a8ef8e1938ba0959a46a3b9c3986c51ae021a4105` (引用自 B 已审包)

### 3.3 独立解包与 CLI 验证
- 解包目录：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/census_fullpipeline_temp/unpack_verify`
- 校验结果：解包后所有 17 个文件逐一比对 SHA256，与清单 100% 吻合，零错误、零文件损坏。
- CLI 验证：
  - `python3 tools/chain_census/t009_shadowfiller.py --help` -> EXIT 0
  - `python3 tools/chain_census/t009_nodeactivate_owner.py --help` -> EXIT 0

---

## 4. 真实工程缺口披露与实盘否定声明

### 4.1 回调机制仍为抽象原型 (Callback Abstract Gap)
- 原型合约 `38c200b5` 从未部署于 Robinhood 链上，其在 UniswapX 架构中的 fill 授权与回调执行路径仅为离线抽象模型；
- 由于无链上实际回调执行授权，无法获取真实的交易级 `exactcall gas trace`；
- 所有评估记录中的 gas 与 net profit 字段必须且只能标记为 `GAS_UNMEASURED` 与 `UNMEASURED_NO_CALLBACK_EXACTCALL`（或 `Unknown`）；
- **严禁**因算法测试通过或毛利计算大于零（gross positive）而宣称系统具备实盘盈利能力。

### 4.2 真实 3 小时有效窗口未达标 (Window Incompleteness Gap)
- 历史观测数据中的跨度（例如 `5135.44s`）仅代表包含末尾不完整记录的时间跨度，真实的 `valid_window_start.json` 在当时未独立刷盘确立（`valid_start` 属于 `Unknown`）；
- 任何低于 10800 秒（3小时）的跨度，或缺乏连续 `parentHash` 刷盘保证的窗口，均判定为不达标；
- 建议的新 `>=3h` 准入合同与参数目前**仅作为草案**，绝不能通过修改本地代码或借用墙钟时间来拼凑 3 小时；
- 未来必须经父级正式批准完整数据源后，通过独立 fresh 预飞采样重新确立有效窗口。

### 4.3 延迟 Feed 测量的独立性要求 (Feed Measurement Independence Gap)
- 用户报告的 `event 00:16Z / lag 500ms` 仅为环境归因元数据（`USER_REPORTED_NOT_INDEPENDENTLY_MEASURED`），并非由 collector 自身在节点上独立测量得出；
- 官方主 feed 恢复状态目前保持 `Unknown`（`healthy_ws_alone_proves_restore: false`）；
- 延迟 feed 的测量必须保持完全独立，**严禁**将后 00:16Z 数据与前 00:16Z 数据拼接计算连续性。

---

## 5. 总裁决与终态纪律

1. **候选准入裁决**: `candidate_accepted: false`
2. **节点运行状态**: `node0` (零真实节点接触)
3. **解封前第三轮审计判定**: **NO-GO**
4. **终态动作**: 完成上述完整代码整合、全套测试验证、打包归档、解包验证及工程缺口报告后，严格遵守纪律，执行全局 **STOP**。
