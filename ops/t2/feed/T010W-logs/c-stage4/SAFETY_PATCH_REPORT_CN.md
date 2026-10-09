# T010W-C4 安全修补与验收报告

## 1. 任务背景与边界约束
- **任务目标**：接续 `wt-feed-w3leg-safe` 分支 `r20/feed-w3leg-safe` 既有修改，补齐所有安全边界并进行实际 release 编译与多套测试验证。
- **环境安全规则执行**：
  - 严格离线执行，禁止连接外部节点、网络 RPC、生产环境；
  - 节点 8548 仅准备 schema 规范文件（`schema_8548_prep.json`），完全未启动进程；
  - C2 历史冻结产物绝对保护：未修改或覆盖原冻结二进制。

---

## 2. 安全修补核心机制与代码变更

### 2.1 状态继承与规范块锚点校验 (Canonical Anchor & Legal Inheritance)
- **拒绝规则**：当提供 `block_ctx = Some((curr_block, block_hash, epoch))` 时：
  - 任何池状态区块高度大于当前高度（`pool.block_number > curr_block`），严格判定为未来状态并以 `STATE_FUTURE_BLOCK_VIOLATION` 拒绝；
  - 区块哈希为零或与规范上下文哈希不匹配，严格以 `CANONICAL_HASH_MISMATCH` 拒绝。
- **合法继承机制**：
  - 废除“必须 `pool.block_number == curr_block` 否则全拒”的错误假设；
  - 若池状态高度小于或等于当前高度（`pool.block_number <= curr_block`），允许合法继承；
  - 状态标记：若参与的所有池高度均等于当前区块，标记为 `CANONICAL_BLOCK_FINAL`；若存在合法历史高度池，标记为 `INHERITED_CANONICAL`；
  - CLI 直接输入标记为 `DIRECT_INPUT_UNVERIFIED_ANCHOR`，禁止伪装成 `BLOCK_FINAL` 证据。候选资格降级为 `CONDITIONAL_DIRECT_INPUT_CANDIDATE`，`is_sendable_net_qualified = false`。

### 2.2 六向代币/池税率校验与 TTL 过期阻断 (Tax TTL & Fail-Closed)
- **校验覆盖**：三腿交易遍历 3 个跳步，覆盖 6 次输入/输出方向的税率校验（`check_three_leg_tax_safety`）；
- **阻断判据**：
  - 状态不是 `OK` / `KNOWN`；
  - `rule_version != 1`；
  - `deficit_bps != 0.0`；
  - 新增 TTL 判定：若记录标记 `expired == true` 或 `ttl_seconds == 0`，立即拒绝（原因代码：`LEG{}_TAX_EXPIRED_OR_STALE`）；
  - Ramses 等动态费用过期判定：单调时钟差值大于 60 秒时以 `LEG{}_RAMSES_ONCHAIN_FEE_STALE` 拒绝。

### 2.3 确定性枚举与候选/工作预算独立化 (Bounded Work Budget & Lower Bound)
- **预算解耦**：将候选产出预算（`candidate_budget`，默认 32）与图搜索工作步数预算（`work_budget`，默认 50000 步）独立分离；
- **截断与下界**：当图遍历步数耗尽工作预算触发截断时，将 `is_exact_total_count` 标为 `false`，已枚举总数 `total_enumerated` 作为合法下界（Lower Bound），避免误报为精确计数值。

### 2.4 真实纳秒耗时计量与冷态拓扑保留
- **计时统计**：引入真实单调时间计量 `enum_nanos`、`eval_nanos`、`total_eval_nanos`、`batch_total_nanos`；缺失状态不再使用 0us 虚拟耗时替代。
- **冷态拓扑输出**：对于状态不可用（`STATE_UNAVAILABLE`）的代币对，保持输出候选路径的拓扑图结构，同时将报价标记为缺失，合格状态标记为 `false`。

---

## 3. 实际构建与实测数值数据

### 3.1 代码提交与 Release 编译数据
- **工作树分支**：`r20/feed-w3leg-safe`
- **提交信息**：`feat(w3leg): harden canonical anchor, tax ttl, and bounded work budgets`
- **Commit SHA**：`8a32fbb318b220b7ea599438ff41ffc5e809b9a1`
- **代码变动统计**：6 个文件修改，新增 948 行，删除 90 行（净增 858 行）。
- **Release 编译目标**：`rh-w3leg-shadow`
  - 编译器执行退出码：`0`
  - 编译耗时：`80` 秒（1m 20s）
  - 产物路径：`/Volumes/My Passport/Local-Migrations/jobs2/target-w3leg-safe/release/rh-w3leg-shadow`
  - 产物大小：`2,936,012` 字节（约 2.8MB）
  - 产物 SHA256：`9bfa78c9a9723e81ec1003db4bc7fd07b62767b0136610e26cc00f6643233327`

### 3.2 C2 历史冻结二进制无损校验
- **目标路径**：`/Volumes/My Passport/Local-Migrations/codex-t2/target-w3leg-c/release/rh-w3leg-shadow`
- **实测 SHA256**：`ff39af88f3d7783d0b03863adf55d7ba05df83e6bcfe5b23476dc5c08212e2cb`
- **预期 SHA256**：`ff39af88f3d7783d0b03863adf55d7ba05df83e6bcfe5b23476dc5c08212e2cb`
- **差值**：哈希匹配无差异，历史冻结产物完全未被触碰或覆盖。

### 3.3 测试用例执行数值汇总
| 测试套件 | 测试总数 | 通过数 (Passed) | 失败数 (Failed) | 忽略数 (Ignored) | 执行耗时 | 退出码 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `rh_replay::three_leg_meaning_tests` | 12 | 12 | 0 | 0 | 0.01s (总流程 6.19s) | 0 |
| `rh_quote` (全套单元与向量测试) | 12 | 12 | 0 | 0 | 1.85s | 0 |
| `rh_replay::lib` (两腿核心及默认管道回归) | 70 | 68 | 0 | 2 (基准压测) | 134.66s | 0 |
| **总计** | **94** | **92** | **0** | **2** | **142.70s** | **0** |

测试通过率计算：$92 / (94 - 2) = 100.0\%$。

---

## 4. 判据退化显式声明与总判

### 4.1 判据退化报告 (Degenerate Criteria)
- **项目**：A/B 对比实测收益率与对抗胜率
- **状态**：`DEGENERATE`
- **原因**：当前阶段完成 Stage 4 安全修补、Release 编译与离线测试验收，并已交付 `SOURCE_READY.json`。A/B 实盘/影子运行测试尚未启动，样本量 $n = 0$，分母为 0。根据纪律要求，将该判据显式标记为 `DEGENERATE`，并排除在当前阶段总判之外。

### 4.2 阶段总判
- **判据变量汇总**：
  - `release_build_exit_code == 0`：满足（值为 0）
  - `c2_binary_unmodified == true`：满足（哈希一致）
  - `total_tests_failed == 0`：满足（值为 0）
  - `safety_checks_status.all == true`：满足（8 项安全边界均通过测试断言）
- **判定结果**：**通过 (PASS)**。所有修补均通过确定性断言闭合，安全栅栏未被削弱。
