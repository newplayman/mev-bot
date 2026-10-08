# T010W-A7 修后全量条件拓扑实验与原始计时报告 (REPLAY_CN.md)

> **执行阶段**: T010W-A7  
> **生成时间 (UTC)**: 2026-10-08T17:57:01.484825+00:00  
> **代码工作树**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-int` (分支 `r20/feed-w3leg-int`)  
> **集成后 HEAD Commit**: `1608ed4bbcc260bfabc365ed8e868df35772945a`  
> **编译二进制**: `/Volumes/My Passport/Local-Migrations/jobs2/target-w3leg-int/release/rh-w3leg-shadow`  
> **二进制 SHA256**: `4740646f019722176bb35bc94d5fbbd5875e2c2dea4b0cbd3ac02898af67dea9`  
> **核心裁决**: `CODE_INTEGRATION: READY_FOR_STAGE_REVIEW; REPLAY_STATUS: VALIDATED_FULL_1752_COVERAGE; C2_DETERMINISM: DETERMINISTIC_SET_AND_ORDER; CAUSAL_STATE: DEGENERATE; PROD_GATE: RETAIN_OFF_SHADOW_ONLY`  

---

## 1. A6 交付消费与基准实际冻结核验

依照第一性原理，消费 A6 实际交付及 `b-independent-luna/a6-review` 独验结论，所有输入基准与状态实际冻结：
- **源码状态**: 当前 HEAD commit `1608ed4bbcc260bfabc365ed8e868df35772945a`。
- **编译二进制**: Release 可执行文件 `/Volumes/My Passport/Local-Migrations/jobs2/target-w3leg-int/release/rh-w3leg-shadow`，实测 SHA256 为 `4740646f019722176bb35bc94d5fbbd5875e2c2dea4b0cbd3ac02898af67dea9`（与 A6 声明值 4740646f... 差值为 0）。
- **P3 六段 Basis 语料**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl` (SHA256: `52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5`)，总交易数 `6640` 笔，其中 229 笔元数据缺失（严格标定 `UNKNOWN_METADATA_MISSING`），有效闭环 6,411 笔 (`6640 - 229 = 6411`)。
- **历史已知池扩展图 (1,359 池)**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/b-stage3/w3leg_1359_watchlist.json` (SHA256: `b0b6eae88526b4c3908c5d6425e722beb43b620135d070b6b8cdab8c49fc6e39`)，覆盖对手成交支持交易 `4308` 笔（作为分母 route，4,308 / 6,411 = 67.1970%）。
- **正式候选白名单 (3,674 池)**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled/pool_whitelist.json` (SHA256: `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308`)，与扩展图交集池数 `856`，扩展图独有池数 `503` (`1359 - 856 = 503`)。
- **运行时驻留白名单状态**: 严格定性为 `UNKNOWN`（守护进程离线且无在线加载快照，无法证明正式白名单或扩展图即为引擎驻留图）。
- **Unique Touched Sets 冻结**: 4,308 笔扩展图支持交易归一化去重后严格对应 `1752` 组唯一池集合，与 1,752 份真实输入文件 100% 对应（差值为 0）。
- **因果状态退化护栏 (DEGENERATE)**: 因果状态有效样本数 $n=0$，真实盈利发现率与同块 $qb+1$ 发现率严格定性为 `UNKNOWN`，不粉饰；结论为负或 UNKNOWN 是客观事实，不作主观臆断。

---

## 2. 真实新鲜 C2 重复启动确定性实验 (20 样本 × 5 次重复 = 100 次真实启动)

杜绝复制旧 C2 数据，采用当前真实二进制在当前机器上全新运行：
- 真实调用次数: `100` 次，全部 Exit Code 0: `True`。
- 候选集合变异样本数: `0` / 20。
- 候选顺序变异样本数: `0` / 20。
- **客观分类判定**: `DETERMINISTIC_SET_AND_ORDER`。
- **Mac 冷启动 Wall Clock 分布** (单进程级):
  - 样本数: 100
  - Min / Mean / Max: 15.247 ms / 16.83 ms / 27.446 ms
  - P50 / P90 / P99: 16.041 ms / 18.996 ms / 20.044 ms

---

## 3. 全量 1,752 组 Touched Pool Sets 条件拓扑回放与原始计时 (Budget 64, 128, 256)

固定工作步数预算 `work-budget = 4096`，候选预算档位 64, 128, 256，全量 1,752 组无抽样全覆盖：

### 3.1 三档全量回放核心指标对比表

| 指标项 | 候选 Budget 64 | 候选 Budget 128 | 候选 Budget 256 |
|---|---:|---:|---:|
| 评测 Touched 集合数 | 1752 | 1752 | 1752 |
| 1752 全集覆盖率 | 100.0% | 100.0% | 100.0% |
| 全部调用 Exit Code 0 | True | True | True |
| 生成候选路由总数 | 104825 | 194837 | 357023 |
| 去重独立路由总数 | 23040 | 39623 | 64042 |
| 触发 Work 截断集合数 | 1752 (100%) | 1752 (100%) | 1752 (100%) |
| 探索总工作步数 | 7176192 | 7176192 | 7176192 |
| **对手路由匹配数 (分母 4308)** | **195** | **351** | **552** |
| **对手路由发现率 (%)** | **4.5265%** | **8.1476%** | **12.8134%** |
| 正式白名单匹配 (分母 2973) | 81 (2.7245%) | 182 (6.1218%) | 295 (9.9226%) |
| Clean白名单匹配 (分母 1252) | 11 (0.8786%) | 30 (2.3962%) | 47 (3.754%) |

> [!IMPORTANT]
> **截断不完备下界说明**: 所有 1,752 组集合在 work-budget=4096 下均发生截断（truncated_count=1752，占 100.0%），上述发现路由与发现率严格作为**不完备搜索下界 (certified lower bound)**，不可视为全状态空间完整闭包遍历。

### 3.2 动态原始单样本总体耗时分布 (拒绝 percentile-of-percentiles)

| 档位 | 指标阶段 | 样本数 N | Min | P50 | P90 | P99 | Max | Mean |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **64** | Cold Wall (ms) | 1752 | 14.86 | 17.996 | 20.437 | 24.928 | 49.805 | 18.21 |
| **64** | Raw Enum (ns) | 1752 | 25917 | 815625 | 3520208 | 3823708 | 8573041 | 1707866.0 |
| **64** | Raw Batch Total (ns) | 1752 | 5684916 | 6920709 | 9590000 | 10742292 | 20259750 | 7758529.0 |
| **64** | Candidate Eval (ns) | 104825 | 41 | 84 | 208 | 875 | 162792 | 144.0 |
| **64** | Actual Quote Call (ns) | 0 | DEGENERATE | DEGENERATE | DEGENERATE | DEGENERATE | DEGENERATE | DEGENERATE |
| **128** | Cold Wall (ms) | 1752 | 15.175 | 18.363 | 21.079 | 28.009 | 72.995 | 18.98 |
| **128** | Raw Enum (ns) | 1752 | 25791 | 822417 | 3534959 | 3969083 | 9997125 | 1718335.9 |
| **128** | Raw Batch Total (ns) | 1752 | 5726500 | 6942666 | 9644916 | 11121167 | 39024292 | 7842649.1 |
| **128** | Candidate Eval (ns) | 194837 | 1 | 84 | 208 | 708 | 41500 | 129.3 |
| **128** | Actual Quote Call (ns) | 0 | DEGENERATE | DEGENERATE | DEGENERATE | DEGENERATE | DEGENERATE | DEGENERATE |
| **256** | Cold Wall (ms) | 1752 | 15.156 | 18.341 | 21.349 | 23.694 | 93.379 | 18.96 |
| **256** | Raw Enum (ns) | 1752 | 25375 | 815959 | 3535333 | 3745875 | 9981792 | 1699585.3 |
| **256** | Raw Batch Total (ns) | 1752 | 5746250 | 6853542 | 9649833 | 10182500 | 31648583 | 7727296.5 |
| **256** | Candidate Eval (ns) | 357023 | 1 | 83 | 166 | 500 | 37250 | 105.5 |
| **256** | Actual Quote Call (ns) | 0 | DEGENERATE | DEGENERATE | DEGENERATE | DEGENERATE | DEGENERATE | DEGENERATE |

> [!NOTE]
> **报价耗时退化 (DEGENERATE)**: 离线回放无链上实时池状态，候选在可用性校验阶段被标记为 `STATE_UNAVAILABLE`，未调用精确报价器；实际 quote_call 样本数 $n=0$，判定退化并显式标定为 `DEGENERATE`，不将 null 误读为 0，也不混入总耗时判决。

---

## 4. 旋转不变性与反向独立性核验

- **同向旋转归一化**: `A->B->C == B->C->A == C->A->B` 经由字典序最小池开始的有向规范化表示，校验结果: `PASS` (相等=True)。
- **反向环路独立性**: `A->B->C != A->C->B` 保持独立保留，不相互覆盖，校验结果: `PASS` (互异=True)。

---

## 5. 生产安全护栏与节点在线状态

- **三腿功能默认关闭**: `three_leg_default_off = true`
- **影子模式运行**: `shadow = true`, `sendable = false`
- **发送合约未修改**: `send_contract_unmodified = true`
- **节点在线指标**: `candidate/h`, `fillrate`, `gross/h` 严格定性为 `NOT_RUN`（本批离线实验不产生真实网络开销与链上盈利，不粉饰）。

---

## 6. 最终结论 (动态拼装)

- 代码集成闸门: `READY_FOR_STAGE_REVIEW`
- 回放验收闸门: `VALIDATED_FULL_1752_COVERAGE`
- C2 稳定性分类: `DETERMINISTIC_SET_AND_ORDER`
- 因果状态分类: `DEGENERATE`
- 生产准入状态: `RETAIN_OFF_SHADOW_ONLY`
- 综合裁决: `CODE_INTEGRATION: READY_FOR_STAGE_REVIEW; REPLAY_STATUS: VALIDATED_FULL_1752_COVERAGE; C2_DETERMINISM: DETERMINISTIC_SET_AND_ORDER; CAUSAL_STATE: DEGENERATE; PROD_GATE: RETAIN_OFF_SHADOW_ONLY`

