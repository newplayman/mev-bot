# G5 离线同WS日志/头顺序缓存独立技术报告

> **声明与约束说明**
> - **运行状态**：`NOT_LIVE`（离线环境，无节点进程启动，无网络连接，仅使用内存 fixture 与单调时钟推进）。
> - **工作目录与分支**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-head-order`，分支 `r20/feed-w3leg-head-order`（基于 SHA `d031a31037e4b551ab4405c9c562eba396662dd2` 创建）。活动分支/采集中工作区 `wt-feed-w3leg-state` 保持只读未触碰。
> - **安全护栏**：全流程仅执行只读 RPC 方法，无私钥读取、无交易签名、无外部发送、无生产服务修改。未改动任何共享 REPORT、TASKS 或 STATUS。
> - **正收益推断禁令**：减少 drop（消除因日志先于头到达导致的假性 invalid_identity）严禁推断为正收益。本次修复仅提供后续候选分析样本，不推断任何盈利改善。

---

## 一、问题背景与第一性原理剖析

### 1.1 现象分析与根因
在真实单 WS 连接流中，发现 target pool `0x8803c117ccae7b5146297876c2a25df135141c4d` 的事件日志比 canonical header 早约 0.2–0.4ms（200,000–400,000 ns）到达。
在旧实现中，`TouchWindowTracker.on_touch` 假设每个到来的 log 其对应的 block 必须已经存在于 `canonical_heads` 字典中。当日志先到时：
- `canonical_heads.get(block) is None`
- 条件判断 `canonical_heads.get(block) != block_hash` 触发
- 代码直接抛出 `ValueError` 并将该日志归为 `invalid_identity` drop

这导致同一 block 内包含的有效事件（包括 Sync、Swap 重复事件）直接丢失，产生了 9 条假性 `invalid_identity` 漏样。

### 1.2 最小离线实现方案（KISS 原则）
1. **显式有限 pending 缓存**：
   - 容量参数：`pending_capacity = 64`（当前设置 64，超限则 drop 为 `overflow`）。
   - 超时参数：`max_pending_age_ms = 250.0`（250ms，超限则 drop 为 `expiry`）。
   - 过滤准入：仅 3 个白名单目标池（`TARGET_POOLS`）且 `removed == False` 的合法日志允许进入 pending 缓存；非目标池直接 drop 为 `unmatched_pool`，removed 日志直接 drop 为 `removed`。
2. **严格单流驱动（同一 WS）**：
   - 不增加新 WS 连接、不通过额外 RPC 轮询补头、不阻塞 `ws.recv()` 异步循环。
   - 当同一 WS 后续到达 matching canonical head 时，比对 height + hash（exact same hash head）。
   - 比对成功且无并发活跃任务（`self.active is None`）时，派发已有 singlejob/inflight1 路径。
3. **时钟与证据保留**：
   - 完整保留 `log_receive_mono_ns`、`block_hash`、`address`、`tx_hash`、`log_index` 及 matching 时的 `laterhead_mono_ns`。
   - quote 派发使用真实单调时钟 `time.monotonic_ns()`，严禁篡改或回填历史时钟。
4. **QB+1 Terminal 证据真实性**：
   - 仅当同 WS 真实接收到 QB+1 且 `parent_hash` 严格匹配时记录 terminal。
   - 若超时未收到，记录 `DROPPED_TERMINAL_NOT_OBSERVED` 并明确丢弃，绝不虚造 terminal。

---

## 二、判据与数值计算（禁止形容词替代计算）

### 2.1 判据定义与退化检查

| 判据项 | 计算公式 / 变量 | 目标阈值 | 测量数值 | 数值差值 (实际 - 目标) | 退化标记 | 单项判决 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **P1: 安全规则违规数** | `total_violations` (正则扫描禁用模式) | 0 项 | 0 项 | +0 项 | 正常 (n_files=3) | 合规 (PASS) |
| **P2: 离线测试通过率** | `passed_tests / total_tests` | 5 / 5 (100.0%) | 5 / 5 (100.0%) | +0.0% | 正常 (n_tests=5) | 合规 (PASS) |
| **P3: 待决缓存容量上限** | `pending_capacity` 溢出触发阈值 | 64 条 | 64 条 | +0 条 | 正常 (第65条触发) | 合规 (PASS) |
| **P4: 待决缓存超时阈值** | `max_pending_age_ms` 超时触发阈值 | 250.0 ms | 250.0 ms | +0.0 ms | 正常 (251ms触发) | 合规 (PASS) |
| **P5: 派发任务并发度** | `max_inflight` (活跃任务数量上限) | 1 个 | 1 个 | +0 个 | 正常 (严格单一任务) | 合规 (PASS) |
| **P6: 收益折算** | `estimated_pnl_delta` | 无法折算 | 无法折算 | 无法折算，原因是离线环境且严禁将减少drop推断为正收益 | DEGENERATE (排除出总判) | 不计入 |

> **退化项说明**：
> 判据 P6 因属于严禁推断项目且无链上执行撮合数据，样本量 $n=0$，标记为 `DEGENERATE`，已显式排除出总判，不混入总裁决。

---

## 三、5 项独立离线测试执行结果

测试脚本：`tools/shadow/test_w3leg_head_order_buffer.py`
执行环境：Mac Python 3.13.2 / pytest-8.1.1（无网络、仅内存 fixture、显式禁用 cacheprovider）

```
tools/shadow/test_w3leg_head_order_buffer.py::test_01_log_before_head_target_dispatches_single_job_on_matching_head PASSED [ 20%]
tools/shadow/test_w3leg_head_order_buffer.py::test_02_non_target_log_never_buffered PASSED [ 40%]
tools/shadow/test_w3leg_head_order_buffer.py::test_03_hash_mismatch_prevents_job_execution PASSED [ 60%]
tools/shadow/test_w3leg_head_order_buffer.py::test_04_pending_buffer_capacity_overflow_and_age_expiry PASSED [ 80%]
tools/shadow/test_w3leg_head_order_buffer.py::test_05_removed_duplicate_and_no_forged_parent_terminal PASSED [100%]
============================== 5 passed in 4.06s ===============================
```

### 3.1 测试细项结果

1. **测试 1 (`test_01_log_before_head_target_dispatches_single_job_on_matching_head`)**：
   - 场景：日志比 head 早 0.3ms（300,000 ns）到达。
   - 状态验证：`on_touch` 返回 `None`，进入 `pending_logs`（容量 1），活跃任务数 `active=None`；
   - 随后 matching head 到达，派发 exactly 1 job（包含 4 个 pinned diagnostic cases）；
   - 证据字段：`log_receive_mono_ns = 1,000,000,000`，`laterhead_mono_ns = 1,000,300,000`，差值 `+300,000 ns`；
   - 重复推送测试：同一 block 再次收到 log/head 时，记录 `duplicate` drop，不产生第 2 个 job；
   - 端到端异步循环测试：`NitroWSShadowCollector` 在 `DuplexFixtureWS` 驱动下成功消费 21 帧，生成 8 个 cases，证据链完整。
2. **测试 2 (`test_02_non_target_log_never_buffered`)**：
   - 场景：非 target pool 地址日志到达；
   - 验证：直接记录 `drop_counts["unmatched_pool"] += 1`，`len(pending_logs) == 0`，不进缓存，随后到达 head 不派发任何 job。
3. **测试 3 (`test_03_hash_mismatch_prevents_job_execution`)**：
   - 场景 A（日志先到）：head hash 与 log hash 不匹配，触发 `mismatch` drop（差值 hash_A != hash_B），清除待决缓存，不派发任务；
   - 场景 B（头先到）：已观察 head hash 与后到 log hash 不匹配，触发 `mismatch` drop，不派发任务。
4. **测试 4 (`test_04_pending_buffer_capacity_overflow_and_age_expiry`)**：
   - 容量子项：推入 64 条日志，pending 达到 64 条（差值 64 - 64 = 0）；推入第 65 条时触发 `overflow` drop（差值 65 - 64 = +1），pending 维持 64 条未扩张；
   - 超时子项：基准时间 $t_0$，在 $t_0 + 251\text{ms}$（超过 250ms 阈值 1ms）head 到达，触发 `expiry` drop，待决缓存清空，不派发任务。
5. **测试 5 (`test_05_removed_duplicate_and_no_forged_parent_terminal`)**：
   - removed 子项：`removed=True` 直接 drop 为 `removed`，不进缓存；
   - 重复子项：同一 block 连续收到 Sync 与 Swap 日志，Swap 识别为 `duplicate` drop，只保留 1 条待决记录，最终只派发 1 个 job；
   - 父哈希子项：新到达 head 的 `parent_hash` 与当前 block hash 失配，`tracker.on_head` 返回 `False`，`next_head_terminal` 保持 `None`，closeout 时 `terminal_observed=False`，QB+1 明确丢弃，未伪造任何 terminal。

---

## 四、动态拼接总决

```text
[判定输入变量]
valid_tests_count = 5
passed_tests_count = 5
failed_tests_count = 0
violations_count = 0
degenerate_criteria_count = 1 (P6 PnL exclusion)

[判定规则计算]
overall_status = "PASS" if (failed_tests_count == 0 and violations_count == 0 and valid_tests_count == 5) else "FAIL"

[总裁决声明]
根据 5 项有效判据（有效样本数=5，退化排除数=1，通过数=5，失败数=0，违规数=0，与目标差值=+0），
动态组装总结论：离线同WS日志/头顺序缓存实现（G5）离线验证全部通过，系统满足最小有限缓存、精准严格匹配、明确分类丢弃及无网络护栏约束。
```

---

## 五、产物归档记录

- 新 Commit SHA：`1ea10a6d54238e55e08bca681ddcf6a3f2db12f6`
- 分支名称：`r20/feed-w3leg-head-order`
- 存放位置：
  1. `wt-feed-w3leg-head-order/T010W-logs/g5-head-order-buffer/`
  2. `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/artifacts/T010W-logs/g5-head-order-buffer/`
- 归档文件清单：
  - `commit_sha.txt`
  - `git_status.txt`
  - `source_SAFE.txt`
  - `actual_pytest_output.txt`
  - `REPORT_G5_HEAD_ORDER_BUFFER.md`
