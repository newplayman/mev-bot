# T007q 缓存窗口刷新年龄 vs 源事件年龄选择诊断报告

## 1. 事实基准与证据链输入 (Input Evidence & Source Manifest)

本报告由离线确定性分析工具 `tools/chain_census/t007_window_refresh.py` 严格基于只读证据输入与 9c 原源码计算生成。
原源码锚定提交为 `9c6884f0f1c923ffa84c197da8913b9856125939`，重点审查模块为 `rh_replay/src/replay.rs:266-273`。
分析全程在内存中读取，对 `results.tar.gz` 采用内存解包读取流，零磁盘文件解压抽取，严禁执行任何删除操作。
所有结论句严格由判据变量动态组装，严禁写死结论，禁止用形容词替代计算，退化判据显式标记 DEGENERATE 并独立排除。

| 输入项 / 证据源文件 | 存储状态 | SHA-256 校验和 |
| :--- | :--- | :--- |
| `T007_baseline_partial_primary_raw.json` | **PRESENT** | `3102a1536dbb458d4784baa4760922c358f2756ad7aaa3e4140ee349d9c7aa25` |
| `T007_primary_source_age_diagnostic.json` | **PRESENT** | `502234b184101a10923322b27b5e328d39d2c38ea04a1bc10479d9028c277248` |
| `plan_config.json` | **PRESENT** | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` |
| `shadow_candidates.jsonl` | **PRESENT** | `896deae40c2ce9504d4ab422ca9eec70cb04b20b1d62631bbad00588ca16eb68` |
| `fillsim.jsonl` | **PRESENT** | `6f58056ee41a2bf5934b68088d3e62af7eaa0f324459bb5198f39d5e0b347a81` |
| `results.tar.gz` | **PRESENT** | `2e33a5ea4abef311b4c22f69070b09e22f2e631c13354bab2d9e4ce4972fb1c6` |

- **源码锚定提交**: `git 9c6884f0f1c923ffa84c197da8913b9856125939`
- **代码审查行号**: `rh_replay/src/replay.rs:266-273`

---

## 2. 9c 源码缓存窗口年龄机制 vs 源状态事件年龄机制 (Window Age vs Event Age)

### 2.1 源码逻辑还原与字段减法提取

根据 `9c` 提交中 `rh_replay/src/replay.rs:266-273` 的原始实现：

```rust
let mut w_ages = Vec::new();
if let Some(b) = res.window_last_refresh_block_cheap {
    w_ages.push(sig.block_number.saturating_sub(b));
}
if let Some(b) = res.window_last_refresh_block_expensive {
    w_ages.push(sig.block_number.saturating_sub(b));
}
let local_window_age_blocks = w_ages.into_iter().max().unwrap_or(0);
```

在此实现中：
1. **`local_window_age_blocks` (本地窗口刷新年龄)**：
   - 物理含义：衡量本地报价引擎（local2 tick window 结构）自上次通过 RPC 全量拉取/初始化池子 tick 窗口以来的区块跨度（即 `sig.block_number - window_last_refresh_block` 的最大值）。
   - 运行时 `run_mode = replay` 是日志辅助标识，不代表历史数据不可篡改或具有历史重演证明力；不做出任何部署环境或源字节码等价的认证断言；亦不声称独立的规范链状态可用性。
2. **`source_last_event_age` (源状态事件年龄)**：
   - 计算公式：$\max(\text{quote\_block} - \text{state\_block\_cheap}, \text{quote\_block} - \text{state\_block\_expensive})$。
   - 物理含义：衡量参与套利的双边流动性池，自最近一笔链上状态变更事件（如 Swap, Mint, Burn 等更新事件）发生时的区块，距离当前报价区块的间隔。

### 2.2 两类年龄指标的实测分离

- **机制区分**：本地 window 结构即使距上次全量拉取历经上万区块（例如 Seq 2 的 `local_window_age_blocks = 11446`），只要底层流动性池的状态变更通过事件日志流持续实时推送，池子当块状态便始终是最新的（`source_last_event_age = 0`）。
- **实测表现**：在此选定的 52 笔计划中，若以本地窗口刷新年龄进行事前过滤，将淘汰实际观测到的已执行订单 (ArbExecuted)。

---

## 3. 核心案例剖析：seq 2 与 seq 3 的极端反差 (Key Case Studies)

在全部 52 笔计划中，存在两笔最关键的极端反差案例：

| 候选计划 | local_window_age_blocks | quote_block | state_block_cheap | state_block_expensive | source_last_event_age | 年龄差值 | Offset 1 模拟毛利 (USD) | 占 Offset 1 总毛利比例 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Seq 2** | `11446` | `82970169` | `82970169` | `82970169` | `0` | `+11446` | `335.8397285920134651175686658` | `56.13%` |
| **Seq 3** | `1` | `82970170` | `82970170` | `82970169` | `1` | `0` | `179.7630595081043846837018595` | `30.04%` |

### 案例 1：Seq 2 案例分析
- **数值表现**：`local_window_age_blocks = 11446`，便宜池和昂贵池的事件区块均为 `82970169`，报价区块亦为 `82970169`，故事件更新年龄 `source_last_event_age = 0`，差值达到 `11446` 区块。
- **金额表现**：Seq 2 在 Offset 1 的模拟执行毛利为 **335.8397285920134651175686658 USD**，为全样本中第一大单笔收益。
- **策略表现**：
  - 若执行 `window_age <= 128` 规则：Seq 2 因 $11446 > 128$ 被系统剔除，损失 $335.8397285920134651175686658 USD 收益；
  - 若执行 `last_event_age <= 0` 规则：Seq 2 因 $0 \le 0$ 被保留。

### 案例 2：Seq 3 门槛差异案例
- **数值表现**：`local_window_age_blocks = 1`，但昂贵池事件区块为 `82970169`，报价区块为 `82970170`，故事件更新年龄 `source_last_event_age = 1`，差值为 `0`。
- **金额表现**：Seq 3 在 Offset 1 的模拟执行毛利为 **179.7630595081043846837018595 USD**（第二大单笔收益）。
- **策略表现**：
  - 在 $\text{threshold} = 0$ 时：`last_event_age <= 0` 剔除了 Seq 3（未保留 $179.7630595081043846837018595 USD），而 `window_age <= 0` 则产生退化（$n=0 < 5$ 全部剔除）；
  - 在 $\text{threshold} = 1$ 时：两套规则均成功保留 Seq 3。

---

## 4. 反事实过滤多档阈值评测表格与数值比较 (Counterfactual Threshold Census)

诊断针对观测构建的 52 笔计划，在 Offset 1 与 Offset 2 下分别独立评测（**两 Offset 互斥独立，绝不相加**）。
评测阈值档位包含：`0, 1, 8, 32, 128`。

### 4.1 Offset 1 评测对比表

> 注：Offset 1 完整无过滤的理论上限为 52 笔计划，40 笔 ArbExecuted，12 笔 ArbSkipped，总条件毛利为 **598.3199180669836493780745141 USD**。

| 年龄规则 | 阈值 | 保留计划数 | 执行笔数 (E) | 跳过笔数 (S) | 未知笔数 | 条件毛利 (USD) | 丢失 Seq 2 | 丢失 Seq 3 | 判据退化状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **window_age** | 0 | 0 | 0 | 0 | 0 | `0.0000000000000000000000000` | True | True | **DEGENERATE (n=0 < 5)** |
| **window_age** | 1 | 32 | 24 | 8 | 0 | `229.1941421453966558482645620` | True | False | 正常 |
| **window_age** | 8 | 50 | 39 | 11 | 0 | `262.4801894749701842605058483` | True | False | 正常 |
| **window_age** | 32 | 50 | 39 | 11 | 0 | `262.4801894749701842605058483` | True | False | 正常 |
| **window_age** | 128 | 50 | 39 | 11 | 0 | `262.4801894749701842605058483` | True | False | 正常 |
| **last_event_age** | 0 | 5 | 3 | 2 | 0 | `338.4904148356311958805052567` | False | True | 正常 (n=5) |
| **last_event_age** | 1 | 10 | 7 | 3 | 0 | `522.5360915953170242496127999` | False | False | 正常 |
| **last_event_age** | 8 | 27 | 21 | 6 | 0 | `542.5045594605294523235281296` | False | False | 正常 |
| **last_event_age** | 32 | 49 | 38 | 11 | 0 | `597.3278260669836493780745141` | False | False | 正常 |
| **last_event_age** | 128 | 49 | 38 | 11 | 0 | `597.3278260669836493780745141` | False | False | 正常 |

#### Offset 1 核心数值差异分析：
- **在阈值 128 处**：
  - `last_event_age <= 128` 保留毛利为 `597.3278260669836493780745141` USD；
  - `window_age <= 128` 保留毛利为 `262.4801894749701842605058483` USD；
  - **差值**：`+334.8476365920134651175686658` USD。
  - 原因：`window_age <= 128` 规则由于 Seq 2 的窗口年龄高达 11446，即便放宽至 128 个区块，依然将 Seq 2 排除，导致其保留金额减少了 $335.8397285920134651175686658 USD（扣除 Seq 52 的 $0.9920919999999999999999999 USD 后的净差额为 $334.8476365920134651175686658 USD）。

---

## 4.2 Offset 2 评测对比表

> 注：Offset 2 完整无过滤的理论上限为 52 笔计划，31 笔 ArbExecuted，21 笔 ArbSkipped，总条件毛利为 **73.1540430576299352777313193 USD**。

| 年龄规则 | 阈值 | 保留计划数 | 执行笔数 (E) | 跳过笔数 (S) | 未知笔数 | 条件毛利 (USD) | 丢失 Seq 2 | 丢失 Seq 3 | 判据退化状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **window_age** | 0 | 0 | 0 | 0 | 0 | `0.0000000000000000000000000` | True | True | **DEGENERATE (n=0 < 5)** |
| **window_age** | 1 | 32 | 18 | 14 | 0 | `38.5406001099684340578665672` | True | False | 正常 |
| **window_age** | 8 | 50 | 31 | 19 | 0 | `73.1540430576299352777313193` | True | False | 正常 |
| **window_age** | 32 | 50 | 31 | 19 | 0 | `73.1540430576299352777313193` | True | False | 正常 |
| **window_age** | 128 | 50 | 31 | 19 | 0 | `73.1540430576299352777313193` | True | False | 正常 |
| **last_event_age** | 0 | 5 | 2 | 3 | 0 | `2.8889340829604630601418964` | False | True | 正常 (n=5) |
| **last_event_age** | 1 | 10 | 4 | 6 | 0 | `5.8935208549169469961846035` | False | False | 正常 |
| **last_event_age** | 8 | 27 | 16 | 11 | 0 | `25.1280487375133910403491046` | False | False | 正常 |
| **last_event_age** | 32 | 49 | 30 | 19 | 0 | `72.6579970576299352777313193` | False | False | 正常 |
| **last_event_age** | 128 | 49 | 30 | 19 | 0 | `72.6579970576299352777313193` | False | False | 正常 |

#### Offset 2 核心数值分析：
- 在 Offset 2 下，Seq 2 被跳过（ArbSkipped，毛利 0 USD），Seq 3 亦被跳过（ArbSkipped，毛利 0 USD）。
- 在 Offset 2 中，丢失 Seq 2 与 Seq 3 产生毛利差值为 0.0000000000000000000000000 USD（二者在 Offset 2 均为 ArbSkipped，毛利均为 0 USD），但在 window_age<=128 规则下两笔计划均被淘汰（计划剔除数各为 1 笔）。

---

## 5. 判据退化审查与边界界定 (Degeneracy & Boundary Specification)

### 5.1 判据退化显式报告
按照样本容量判据，当某档位 $n < 5$ 时，该档位存在小样本统计退化：
- **退化档位 1**: `Offset 1 window_age threshold=0`，保留样本 $n = 0 < 5$，显式标记 **DEGENERATE**；
- **退化档位 2**: `Offset 2 window_age threshold=0`，保留样本 $n = 0 < 5$，显式标记 **DEGENERATE**。

上述两档已被从总裁决评价中显式排除，数值保留记录但不纳入策略稳定性判断。

### 5.2 认识论边界与反事实声明
1. **仅限历史观测计划诊断**：本诊断仅针对已在日志中实际构建出的 52 笔计划在模拟器中的历史反事实筛选表现；
2. **严禁推演未来因果有效性**：本诊断不构成策略未来期望收益 (Future EV)、Gas 规避有效性或前向因果有效性的证明；
3. **不声称全流水线覆盖**：在 52 笔候选订单生成之前，前置阶段已有 26 笔被拦截（22 笔利润未达门槛，4 笔前适配拒绝），本诊断仅覆盖已生成的 52 笔计划；
4. **结论客观性**：在本次审查的 52 笔计划中，window-rule 过滤规则淘汰了实际观测到的执行订单 (raw ArbExecuted)，而 event-rule 保留了该订单。此结论为负是可接受且预期的事实，不作粉饰。

---

## 6. 自动化判定总结与交付物校验 (Verdicts & Artifact Verification)

### 6.1 动态组装判定语句 (Dynamic Verdict Assembly)

以下语句由运行环境基于真实变量动态拼装生成：

1. **Seq 2 判定**:
   > `seq2_local_window_age_blocks=11446 与 state_event_age=0 存在数值差异 (差值=11446)；在 window_age<=128 规则下 lost_seq2=True，而在 last_event_age<=0 规则下 lost_seq2=False。该差异导致 window_age<=128 比 last_event_age<=128 在 offset 1 少保留观测毛利 334.8476365920134651175686658 USD。`

2. **Seq 3 判定**:
   > `seq3_local_window_age_blocks=1 与 state_event_age=1 (差值=0)；在 threshold=0 时，last_event_age 剔除 seq3 (lost_seq3=True)，而 window_age 在 threshold=0 退化 (n=0 < 5)。`

3. **策略规则对比判定**:
   > `在本次审查的 52 笔选定候选计划样本中，两套年龄规则在 threshold=128 条件毛利差值为 334.8476365920134651175686658 USD。因 seq2 本地窗口刷新年龄=11446 远超 128 但源事件年龄=0，window_age<=128 规则淘汰了实际观测到的执行订单 (raw ArbExecuted，损失单笔毛利 335.8397285920134651175686658 USD)，而 last_event_age<=128 规则完整保留了该笔订单。此诊断仅反映所观测 52 笔构建计划的历史筛选表现，不构成全局价格失效过滤器的普适性断言，亦不代表未来期望收益 (Future EV) 或预热因果有效性。结论为负是可接受且预期的事实，不作粉饰。`

### 6.2 交付物清单与哈希

| 文件路径 | 说明 |
| :--- | :--- |
| `tools/chain_census/t007_window_refresh.py` | 确定性离线窗口年龄与事件年龄诊断工具 |
| `test_t007_window_refresh.py` | 包含回归、反事实异常、退化与哈希匹配的全量测试套件 (17/17 通过) |
| `ops/tri3/T007_WINDOWREFRESH_CN.md` | 本中文诊断报告 |
| `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007q_windowrefresh/t007_window_refresh_summary.json` | 完整诊断指标 JSON 导出 |
| `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007q_windowrefresh/input_sha256_manifest.json` | 输入证据 SHA-256 清单 |
| `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007q_windowrefresh/per_plan_age_comparison.json` | 52 笔候选订单双年龄与区块对比明细 |
