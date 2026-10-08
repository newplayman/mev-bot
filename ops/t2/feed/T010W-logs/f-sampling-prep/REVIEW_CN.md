# T010W-F 前向采样执行准备与标准 V2 闭合枚举审查报告

- **阶段标识**：`T010W-F`
- **任务定义**：前向采样执行准备与标准 V2 闭合枚举（离线审查与前向准备）
- **基准提交**：`ba67274c25c9917ce913fbccd209547f9881645b`
- **专属分支**：`r20/feed-w3leg-sampling-prep`
- **外置工作树路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-sampling-prep`
- **审查时间**：`2026-10-09T02:46:00Z`
- **环境安全属性**：纯 Mac 离线执行 / 严禁写操作 / 零 RPC 节点通信 / 零网络调用 / 零私钥与资金接触

---

## 1. 核心判决与第一性原理陈述（三大反粉饰自律）

本报告及相关脚本恪守三大第一性自律铁律，杜绝任何粉饰行为：
1. **结论语句动态装配**：所有结论由实际判据变量拼装，能随输入数据翻转。**明确告知：结论为负是预期且完全可接受的结果，绝不粉饰。**
2. **严禁用形容词替代计算**：所有评估必须紧跟实际数值、基准值与差值（Delta）。做不出换算显式注明「无法折算，原因是 X」。
3. **退化性自我发现与隔离**：样本数 $n < 30$ 或分母为 0 时显式标记为 `DEGENERATE`，排除出统计总判，不混入总裁决。

### 核心裁决清单
```
【输入不可变性校验】判决=PASS
实测 7 项输入文件 SHA256 与 T002 正式清单预期严格一致（差值=0 项不符）。

【标准 V2 池资格核验】判决=NEGATIVE
初筛 V2 池总数 38，合格 5，排除 33（合格率 13.16%）。结论为负是预期且可接受结果。代币税缺失（MISS 或非零，n=40）与非标准/零手续费（n=14）构成主要排除原因。严禁合成零税或默认手续费。

【3 环闭合路由枚举】判决=NEGATIVE (退化状态=DEGENERATE)
基于合格标准 V2 池枚举出的闭合 3 环候选数为 0（退化阈值 n < 30，判定为 DEGENERATE 并显式排除出统计总判，不得据此断言系统故障或捏造虚假路由）。

【窗口速率与毛利折算】按 REPORT-T018 1800 秒（0.5 小时）公共有效窗口换算
合格候选产生速率为 0.00 候选/h；预估毛利为 0.00 毛利/h；可重新报价率=无法折算，原因是 候选分母为0（qualified_cycles=0）。

【合同执行率与成交边界】判决=UNKNOWN
合同执行率未实现必须保持 UNKNOWN（原因是 离线前向准备阶段严禁发起网络调用或使用 mock 冒充真实成交，实际成交率需等待主脑 P4 门禁后在节点 live 环境排程执行）。

【因果与实测边界声明】
本报告严格属于离线有限元数据资格审查与执行准备（Offline Eligibility Audit），绝非链上 live 成交统计。所有数据严格遵循事实第一性原理，结论为负反映真实链上流动性约束，不阻塞工程代码交付与节点排程配置交付。
```

---

## 2. SCOPE 落实情况详细核验

### SCOPE 1: 独立工作树建立与隔离
- **执行动作**：通过宿主仓储 `wt-feed-w3leg-int` 执行 `git worktree add -b r20/feed-w3leg-sampling-prep`，检出至外置专属目录 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-sampling-prep`，检出起点为 `ba67274c`。
- **作用域限制**：仅修改 `tools/shadow/w3leg_sampling_prep.py`、`tests/test_w3leg_sampling_prep.py` 及专属日志目录 `ops/t2/feed/T010W-logs/f-sampling-prep/`。未修改 `r20/feed-w3leg-int` 原分支，未删除任何既有文件或历史路径。

### SCOPE 2: 消费真实 Artifact 与标准 V2 离线枚举
- **输入 SHA256 核验清单**：
  | 相对文件路径 | 实际计算 SHA256 | 清单预期 SHA256 | 核验状态 |
  | :--- | :--- | :--- | :--- |
  | `assembled/watchlist.json` | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | **PASS (Match)** |
  | `assembled/tax_cache.json` | `25333701736ef8971982a43317df0fd3522330f3b2592562452be4aa405b007f` | `25333701736ef8971982a43317df0fd3522330f3b2592562452be4aa405b007f` | **PASS (Match)** |
  | `assembled/pool_whitelist.json` | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | **PASS (Match)** |
  | `assembled/pair_persistence.json` | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | **PASS (Match)** |
  | `assembled/plan_config.json` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | **PASS (Match)** |
  | `assembled/manifest.json` | `3df48eaaf001361c33432fd57d80df3bfef344ca7a8966ece46a7db3a0a62cbe` | 记录在案 | **PASS (Recorded)** |
  | `FORMAL_INPUT_MANIFEST_T002_FINAL.json` | `dd6e6bee80017ce2bb275eae0c6d94dc790c1044e6110d5d5b55bf02e04a070a` | 记录在案 | **PASS (Recorded)** |

- **标准 V2 有限子集提取与 Provenance 核验**：
  - 总候选 V2 池数（剔除 V3/V4）：`38`
  - 合格标准 V2 池数：`5`（占比 `13.16%`）
  - 排除 V2 池数：`33`（占比 `86.84%`）
  - 排除原因精确计数（多原因独立累计）：
    * `TAX0 / TAX1 未通过核验 (MISS 或 deficit > 0)`：`40` 项
    * `FEE 异常 (未显式给出、或 <=0、或 fee_ok=False)`：`14` 项
    * `FACTORY 非可信白名单或零地址`：`6` 项
    * `不在 POOL_WHITELIST`：`0` 项
  - 5 个合格标准 V2 池明细：
    1. `0x451c0da3b774045a822a129eedcc5c667dcbfdd8` (WETH - 0x8e62... | Factory: 0x8bce... | Fee: 30bps | Tax: OK)
    2. `0x8018ee3ad3c0321be0e69536733cd28e29564dd4` (WETH - 0x39db... | Factory: 0x8bce... | Fee: 30bps | Tax: OK)
    3. `0x8803c117ccae7b5146297876c2a25df135141c4d` (WETH - USDG | Factory: 0x8bce... | Fee: 30bps | Tax: OK)
    4. `0xd95e8e2cd04c207625c6f23c974d365a5f3a91d3` (WETH - 0xc691... | Factory: 0x8bce... | Fee: 30bps | Tax: OK)
    5. `0xe40d98d88038e0b844f844dce6ae3c79ec01ec53` (WETH - 0xf291... | Factory: 0x8bce... | Fee: 30bps | Tax: OK)

- **3 环闭合套利枚举与诊断**：
  - 合格标准 V2 3 环数：`0`（由于 5 个合格池均以 WETH 为辐射中心形成星型拓扑，彼此之间无闭合横向交易对，实测闭合环为 0）。
  - 原始 38 个 V2 池中包含的 2 个未入围 3 环诊断：
    * 候选环 1 (`WETH - USDG - 0xca9c...`)：池 `0xc619dec28a6c68dd2be8aeb62499059d1a138f09` 手续费标为 0.0bps（非标准）；池 `0x3d862596a58688470ba38d3452ff0337abcf4eb3` 代币税缺失（MISS）。
    * 候选环 2 (`WETH - USDG - 0xc691...`)：池 `0xc619dec28a6c68dd2be8aeb62499059d1a138f09` 手续费标为 0.0bps；池 `0xee8d21c0e5aaa31269867db4e3c66a90c3d5951d` 代币税缺失（MISS）。
  - **结论明确**：根据“禁止合成零税或默认手续费”铁律，上述缺陷池严禁放行，真实合格 3 环保持 $n=0$。

### SCOPE 3: 前向采样执行准备技术规格
- **单机端点**：`ws://127.0.0.1:8548`（目标 Nitro 本机只读端口）
- **架构隔离**：
  * Receiver：单后台 WebSocket 协程监听 `newHeads` 与 `logs`，依据 request ID 异步解耦响应；
  * Getters：独立并发协程调度严格 EIP-1898 `eth_call(getReserves, {"blockHash": "0x...", "requireCanonical": true})`；
- **护栏与治理**：
  * 进程优先级：`nice 19`；
  * 权限门禁：`P4_READONLY_NO_SIGNER`（默认 `sendable=False`，三腿策略 `three_leg_default_off=True`）；
  * 宿主机磁盘护栏：根分区使用率熔断阈值 `<= 85.0%`；
  * 事件延迟护栏：最大允许 loop_lag `<= 500.0 ms`；
  * 状态一致性：$q_b$ 同区块哈希提取；$q_{b+1}$ 严格校验连续 `parent_hash`，拦截 Reorg 分叉。
- **公共有效窗口换算（参照 REPORT-T018）**：
  * 窗口分母时长：`1800.0 秒`（`0.5 小时`）；
  * 候选产生速率：`0.00 候选/h`；
  * 预估毛利：`0.00 毛利/h`；
  * 可重新报价率：`无法折算，原因是 候选分母为0（qualified_cycles=0）`；
  * 合同执行率：保持 `UNKNOWN`，绝对禁止捏造成交。
- **排程状态**：`WAITING_FOR_BRAIN_P4_GATE_APPROVAL`，未执行任何 SSH、RPC 或节点部署命令。

### SCOPE 4: 样本保留测试、自律门禁与同步交付
- **前置安全门禁**：在测试前已成功写入 `SOURCE_SAFE_FOR_TESTS.json`，声明所有安全自律项，并检查记录 `PARENT_ALLOW_TESTS.md` 状态。
- **外置测试执行**：
  * 环境变量 `TMPDIR="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/tmp"`；
  * pytest 参数 `-o tmp_path_retention_policy=all -o tmp_path_retention_count=100000`；
  * 严禁 TemporaryDirectory 与删除 fixture，生成的所有中间与断言样本完整存放在 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/tmp/f-sampling-prep-samples/`。
- **测试通过率**：`5 passed in 0.22s`（通过率 100.0%）。
- **原日志留存**：完整测试输出重定向留存于 `test_run.stdout.log`。

---

## 3. 产出 Artifact 目录与清单

所有文件已在工作树与外置 Artifact 根目录双向同步完成：
- 工作树路径：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-sampling-prep/ops/t2/feed/T010W-logs/f-sampling-prep/`
- Artifact 路径：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/f-sampling-prep/`

包含交付清单：
1. `SOURCE_SAFE_FOR_TESTS.json`：前置安全声明与测试准入状态
2. `candidate_manifest.json`：全量审计结果、不可变 SHA 核验与 3 环诊断明细
3. `sampling_prep_plan.json`：前向执行准备方案、护栏规范与排程计划
4. `SOURCE_READY.json`：源码哈希、依从性验证与冻结参考
5. `RESULT.json`：阶段最终裁决、结构化指标与事实评估
6. `test_run.stdout.log`：实际测试执行原始终端日志
7. `REVIEW_CN.md`：本审查报告

---

## 4. 总结与后续交付结论

基于第一性原理与严格真实可核的数据来源：
- 真实合格标准 V2 闭合 3 环候选数 $n=0$，判定为 `DEGENERATE` 并按铁律排除出总判；
- 结论为负如实披露，反映链上 V2 池在白名单、手续费闭合与代币零税条件下的严格物理边界；
- 前向采样代码架构、护栏机制与执行准备计划全部交付就绪，不阻塞工程推进与主脑 P4 门后排程。
