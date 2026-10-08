# T010W-A6 综合收口集成与真实离线回放冻结报告 (FINAL_REPLAY_CN.md)

> **执行阶段**: T010W-A6  
> **生成时刻 (UTC)**: 2026-10-08T17:37:26Z  
> **代码工作树**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-int` (分支 `r20/feed-w3leg-int`)  
> **集成后 HEAD Commit**: `1b418b51f5349d5b414e2c0f261aafd89dcd331c` (工作树清洁度: `CLEAN`)  
> **编译二进制**: `/Volumes/My Passport/Local-Migrations/jobs2/target-w3leg-int/release/rh-w3leg-shadow` (SHA256: `4740646f019722176bb35bc94d5fbbd5875e2c2dea4b0cbd3ac02898af67dea9`)  
> **核心裁决**: `CODE_INTEGRATED_VERIFIED_EXIT0; REPLAY_STATUS: NOT_VALIDATED; C2: DETERMINISTIC_SET_AND_ORDER; PROD_GATE: RETAIN_OFF_SHADOW_ONLY`  

---

## 1. A5 基准与 C5 修复合入核验

- **A5 来源基准**: source commit `0c1fffc3826942eee87303fa1b0a4ddae7fb6270`, 报告 commit `5ec67b0dde724e38c231296c1e188de23e0b9f59` (exit code 0).
- **C5 修复来源**: commit `22da7d832d025df6fa8a5f03a7eea5002268493a`, 分支 `r20/feed-w3leg-cli-fix` (working tree clean, tests passed, SOURCE_READY.json 存在).
- **int 合入状态**: Cherry-pick 无冲突合入当前 `wt-feed-w3leg-int` 工作树，生成新提交 `1b418b51f5349d5b414e2c0f261aafd89dcd331c`，工作树干净。
- **Release 编译状态**: `rh_replay` release 编译成功，生成可执行文件，SHA256 为 `4740646f019722176bb35bc94d5fbbd5875e2c2dea4b0cbd3ac02898af67dea9`。

## 2. 真输入全量审计与冻结 (第一性原理核算)

依据离线第一性原理计算，所有输入严格区分来源、集合归属与运行态属性：

1. **P3 六段 Basis 文件**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl`
   - 文件大小: `29271343` 字节
   - SHA256: `52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5` (与预期 `52964ed7...` 差值为 0)
   - 总交易行数: `6640` 笔 (三腿确立交易)
   - 元数据缺失行数: `229` 笔 (严格标记 `UNKNOWN_METADATA_MISSING`)
   - 有效闭环行数: `6411` 笔 (`6640 - 229 = 6411`)

2. **历史已知池扩展图 (1,359 池)**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/b-stage3/w3leg_1359_watchlist.json`
   - SHA256: `b0b6eae88526b4c3908c5d6425e722beb43b620135d070b6b8cdab8c49fc6e39`
   - 包含池 ID 数量: `1359`
   - 扩展图支持的交易行数: `4308` 笔

3. **正式候选白名单 (T002 assembly)**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled/pool_whitelist.json`
   - SHA256: `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308`
   - 包含池 ID 数量: `3674`
   - 扩展图与正式白名单重合池数: `856`
   - 扩展图独有（未在正式白名单）池数: `503`
   - 扩展图支持记录中三池均在正式白名单的记录数: `2973` / `4308` (69.0111%)
   - 其中同时属于 Uniswap Clean 的记录数: `1252` / `4308` (29.0622%)
   - 历史扩展图 Clean 交集数: `1425` (与正式白名单 Clean 交集 `1252` 差值为 `173`)

4. **运行时驻留白名单状态**: 严格定性为 `UNKNOWN`。原因: 节点守护进程离线且无在线加载池快照，无法证明正式白名单或扩展图即为引擎驻留图。

5. **反例与旋转不变性核验**:
   - 同向旋转归一化: `True` (A->B->C 与 B->C->A 归一化后一致)
   - 反向环路隔离性: `True` (A->B->C 与 A->C->B 严格独立不合并)

6. **因果状态退化护栏 (DEGENERATE)**:
   - 因果状态有效样本数 n = `0` (退化分母已显式排除出总判)
   - 前向真实盈利发现率: `UNKNOWN` (无真实前置因果日志)
   - 同块 qb+1 真实发现率: `UNKNOWN`
   - 锚点 Delta 实测值: `UNKNOWN` (所有 6640 行实测 delta 均为 UNKNOWN)

## 3. C5 修后实际 Binary 回放取证与计时分析

### 3.1 Work Budget 真实生效值与截断验证

- **低预算档位 (100)**: requested=100, effective=100, steps_explored=100, truncated=1
- **标称预算档位 (4096)**: requested=4096, effective=4096, steps_explored=4096, truncated=1
- **判定**: 真实 steps 均不超过上限，生效预算值在输出中完整记录。

### 3.2 C2 重复启动确定性基准 (20 样本 × 5 次重复 = 100 次真实启动)

- 真实调用次数: `100` 次，全部 exit code 0 (`True`)
- 候选集合变异样本数: `0` / 20
- 候选顺序变异样本数: `0` / 20
- **客观分类判定**: `DETERMINISTIC_SET_AND_ORDER`
- **Mac 冷启动 Wall Clock 分布** (进程级别，不代表 engine hot 延迟):
  - 样本数: 100
  - P50: 17.71 ms
  - P90: 20.52 ms
  - P99: 28.65 ms
  - Min / Max: 15.44 ms / 28.65 ms

### 3.3 多预算档位阶段性代表回放 (预算 64, 128, 256)

| 指标 | Budget 64 | Budget 128 | Budget 256 |
|---|---:|---:|---:|
| 评估样本数 (Unique Touched Sets) | 50 | 50 | 50 |
| 全量分母覆盖率 (1752 总集) | 2.8539% | 2.8539% | 2.8539% |
| 发现路由数 | 3200 | 6292 | 11138 |
| 截断区块数 | 50 | 50 | 50 |
| 探索总工作步数 | 204800 | 204800 | 204800 |
| Cold Wall P50 (ms) | 17.85 | 18.16 | 20.1 |
| Cold Wall P99 (ms) | 73.7 | 40.82 | 34.35 |
| Raw Enum P50 (ns) | 791209.0 | 772542.0 | 761584.0 |
| Raw Enum P99 (ns) | 29884000.0 | 14321000.0 | 3959541.0 |
| Raw Batch P50 (ns) | 6875000.0 | 6798125.0 | 7224042.0 |
| Raw Batch P99 (ns) | 50353084.0 | 26282458.0 | 15672166.0 |

> [!IMPORTANT]
> **回放验证状态裁决**: `NOT_VALIDATED`  
> **原因说明**: `Evaluated representative sample count 50 of 1,752 total unique touched sets (coverage 2.85%); full 1,752 sweep was not run; no self-fabricated READY is permitted.`  

## 4. 自动化测试与生产护栏检查

- **Rust 针对性与回归测试**: 15 passed (13 three_leg_meaning + 2 work_budget, exit 0).
- **Python 测试套件**: 29 passed (test_w3leg_replay, test_w3leg_node_adapter, test_w3leg_gate_verdict, exit 0).
- **Node Shadow Fixture 模拟**: 35 条写入，20 条合规，因果状态 n=0 DEGENERATE，exit 0.
- **生产安全状态**: 默认关闭 (`three_leg_default_off=true`)，不修改合约，不签名，不部署。
- **节点在线指标**: 真实 candidate/h, fillrate, gross/h 均标记为 `NOT_RUN` (供主脑排程审阅，本批不运行真实节点负载)。

## 5. 最终结论 (动态拼装)

- 代码集成闸门: `READY_FOR_STAGE_REVIEW`
- 回放验收闸门: `NOT_VALIDATED`
- C2 稳定性分类: `DETERMINISTIC_SET_AND_ORDER`
- 生产准入状态: `RETAIN_OFF_SHADOW_ONLY`
