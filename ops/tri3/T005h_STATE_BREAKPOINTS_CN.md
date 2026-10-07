# T-005h 状态覆盖断点拆解与代码源审计报告

## 摘要与判定声明

本报告针对 T-005 前向实时样本（164,665,664 字节快照，SHA256 `aef3668fed25fc746e00228a56bdf7ff3bf383fdc51e5aa557ac9491e6821580`）的 191,109 条决策行开展状态缺失原因的精确分区拆解与引擎代码源审计。

- **判据状态**：`VALID`（退化检测：`is_degenerate=False`，样本量 n=191,109 >= 10，分母非零）。
- **负向结果声明**：前向状态完整率仅为 4.411095%（8,430 / 191,109），历史状态不可用相关缺失占未完成行的 83.6987%（152,900 / 182,679）。取消 RPC 频次上限（unlimited）并未解决状态覆盖问题，此负向结果为客观测量事实。
- **范围界定**：本任务仅执行只读测量、独立校验与源码审计，不修改引擎代码，不伪造测试，不移除固定块约束（pinned block discipline），不启动/部署生产进程。

---

## 一、输入指纹与独立交叉复核

| 指标项 | `summary.json` 输入值 | `T005_forward_primary_recalc.json` 重算值 | 差值（Delta） | 判定 |
| :--- | :--- | :--- | :--- | :--- |
| **数据源快照 SHA256** | `aef3668fed25fc746e00228a56bdf7ff3bf383fdc51e5aa557ac9491e6821580` | `aef3668fed25fc746e00228a56bdf7ff3bf383fdc51e5aa557ac9491e6821580` | 0 字符不匹配 | 完全一致 |
| **总决策行数** | 191,109 | 191,109 | 0 行 | 完全一致 |
| **完整行数 (`complete`)** | 8,430 | 8,430 | 0 行 | 完全一致 |
| **不完整行数 (`incomplete`)** | 182,679 | 182,679 | 0 行 | 完全一致 |
| **历史状态缺失行数** | 152,175 | 152,175 | 0 行 | 完全一致 |
| **正向报价行数** | 5 | 5 | 0 行 | 完全一致 |
| **负向完整行数** | 8,425 | 8,425 | 0 行 | 完全一致 |
| **正向报价最大净额** | $0.090344 | $0.090344 | $0.000000 | 完全一致 |

### 归因与经济边界约束
1. **决策行频次 vs 独立机会数**：191,109 行与 182,679 不完整行均为三元环前向评估决策日志行频次（row frequency），不是独立的套利机会数（unique opportunity count）。一个池未完成初始化会导致包含该池的多个候选环在每一跳或每个新事件中重复记录失败行。
2. **缺失状态净收益严格未知**：当 `state_complete == false` 时，由于无法完成流动性与价格折算，净收益不可计算，记为未知（unknown），严禁记为 0，亦不得计入已成交收益。
3. **5 行正向报价性质**：5 行净额大于 0 的完整报价（最大 $0.090344）为本地 Quoter 估算前向报价，Gas 为预估值，未经过上链与打包撮合，非已实现期望收益（executed EV）。

---

## 二、状态不完整原因群（182,679 行）无重叠精确分区

`summary.json` 中记录的 702 个 `state_incomplete_reasons` 原始键经逐项严格映射，划分为如下互斥且完备的异常家族（总和完全守恒，无重叠）：

| 异常家族代码 | 行频次 (Count) | 占未完成行比例 | 占总行比例 | 异常机理与特征说明 |
| :--- | :--- | :--- | :--- | :--- |
| `tickspacing_historical` | 79,540 | 43.5409% | 41.6202% | V3 `tickSpacing` multicall 报错 `historical state ... is not available` (code -32000) |
| `ticks_historical` | 38,070 | 20.8398% | 19.9206% | V3 `ticks()` multicall 报错 `historical state ... is not available` (code -32000) |
| `v4_slot0_historical` | 28,501 | 15.6017% | 14.9135% | V4 `slot0` extsload 报错 `historical state ... is not available` (code -32000) |
| `tick_bitmap_historical` | 5,759 | 3.1525% | 3.0135% | V3 `tickBitmap` multicall 报错 `historical state ... is not available` (code -32000) |
| `v4_ticks_historical` | 209 | 0.1144% | 0.1094% | V4 `ticks` extsload 报错 `historical state ... is not available` (code -32000) |
| `v4_tick_bitmap_historical` | 96 | 0.0526% | 0.0502% | V4 `tickBitmap` extsload 报错 `historical state ... is not available` (code -32000) |
| **历史状态不可用小计** | **152,175** | **83.3019%** | **79.6273%** | **JSON-RPC -32000 节点历史状态树已修剪（Pruned）** |
| `ticks_layer_stale` | 725 | 0.3969% | 0.3794% | Geth/Nitro Trie 报错 `layer stale / missing trie node`（同属节点内存状态修剪） |
| **节点状态修剪合计** | **152,900** | **83.6987%** | **80.0067%** | **节点底层状态可用性导致的覆盖缺失（绝对主导因素）** |
| `slot0_subcall` | 13,587 | 7.4376% | 7.1096% | V3 Multicall3 整体调用成功，但 `slot0` 子调用失败（`MULTICALL_SUBCALL_FAILED`） |
| `missing_pool` | 13,027 | 7.1311% | 6.8165% | `PoolStateStore` 中无该池状态（涉及 176 个独立池地址，运行期间未收到该池 Event） |
| `local_market_ref` | 3,165 | 1.7325% | 1.6561% | 环评估时 `eth_price` 或 `base_fee_wei` 尚未就绪（`tri_runner.rs` 首道拦截） |
| `unknown_reasons` | 0 | 0.0000% | 0.0000% | 未识别异常（守恒缓冲，实测为 0） |
| **总计（Sum）** | **182,679** | **100.0000%** | **95.5889%** | **分区总和与原始不完整计数差值 Delta = 0（完全守恒）** |

---

## 三、代码源审计：文件与行号定位（`file:line`）

对 `rh_engine` 与 `rh_replay` 的状态引导、缓存持久化、重试机制及环评估进行逐行静态代码审计：

### 1. 固定块引导时机与初始化
- [rh_engine/src/main.rs#L965-L976](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_engine/src/main.rs#L965-L976)：
  引擎启动时通过 `bootstrap_rpc.call_raw("eth_blockNumber", &[])` 获取当前单点块号 `head_block`。
- [rh_engine/src/main.rs#L1027-L1035](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_engine/src/main.rs#L1027-L1035)：
  调用 `pl.startup_eager_bootstrap_live(head_block)`，随后在进入事件处理主循环前，通过 `while !pl.eager_bootstrap_done && pl.in_flight_count() > 0` 循环排空初始 eager bootstrap 队列。
- [rh_replay/src/pipeline.rs#L1284-L1312](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_replay/src/pipeline.rs#L1284-L1312)：
  `startup_eager_bootstrap_live(head_block)` 将所有 eager 池（数百至数千个）全部以 `pinned: head_block` 打包为 `WorkerJob::Bootstrap` 发送给工作线程池。

### 2. 固定块约束（Pinned-Block Discipline）与 RPC 传参
- [rh_replay/src/pipeline.rs#L170-L205](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_replay/src/pipeline.rs#L170-L205)：
  `execute_bootstrap_job_with_rpc` 将固定块号转为十六进制 `let block_ref = format!("0x{:x}", pinned);`，作为调用参数传递给 `scratch.init_v3_window` 或 `scratch.init_v4_window`。
- [rh_replay/src/window.rs#L520-L560](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_replay/src/window.rs#L520-L560)：
  V3 `init_v3_window` 向节点发起携带 `block_ref` 的 `eth_call` Multicall3。如果节点未保存该历史块的状态，返回错误 `{"code":-32000,"message":"historical state ... is not available"}`，代码将其捕获并格式化为 `TICKSPACING_CALL_FAILED: ...`。
- [rh_replay/src/window.rs#L1100-L1122](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_replay/src/window.rs#L1100-L1122)：
  V4 `init_v4_window` 针对 PoolManager 的 `extsload` 发起携带 `block_ref` 的调用，同样捕获该错误并格式化为 `V4_SLOT0_EXTSLOAD_FAILED: ...`。

### 3. 错误持久化与缓存粘性（Sticky Failure）
- [rh_replay/src/pipeline.rs#L1146-L1170](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_replay/src/pipeline.rs#L1146-L1170)：
  当工作线程返回失败（`other` 分支）时：
  1. `self.scheduler_stats.jobs_failed += 1`；
  2. 设置冷却时间 `self.fail_until.insert(key, now_mono() + 60.0 * (1.0 + u))`（60 秒以上冷却）；
  3. **关键持久化**：`if let Some(win) = other { if old_initialized != Some(true) { self.lss.windows.insert(key, LocalWindow::new(win)); } }`。
     此时传入的 `win` 为 `initialized == false`，且 `win.init_reason` 携带具体的错误字符串（即 `TICKSPACING_CALL_FAILED: {"code":-32000...}`）。
  4. 重试入队检查：`if n < EAGER_RETRY_MAX`（常量 3，见 [rh_replay/src/pipeline.rs#L65](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_replay/src/pipeline.rs#L65)），最多重试 3 次。
- [rh_replay/src/pipeline.rs#L777-L780](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_replay/src/pipeline.rs#L777-L780)：
  在重试队列被唤醒时，`request_window_async_inner` 检查 `self.fail_until`。在 60 秒冷却期内，直接返回 `ReqStatus::Cooldown` 并被推回队列。

### 4. 评估热路径排除与粘性拦截
- [rh_engine/src/tri_runner.rs#L215-L258](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_engine/src/tri_runner.rs#L215-L258)：
  在遍历拓扑枚举出的 cycles 时：
  1. 行 218-220：若未获得市场参考价，赋值 `incomplete_reason = Some("MISSING_LOCAL_MARKET_REFERENCE")` 并直接 break；
  2. 行 236-240：若 `pl.store.states` 不包含该池，赋值 `incomplete_reason = Some("MISSING_POOL_STATE: ...")` 并 break；
  3. 行 244-257：检查 `pl.lss.windows.get(&pid_key(pid))`。若 `!w.window.initialized`，直接读取上面持久化保存的 `w.window.init_reason`，组合为 `LOCAL_STATE_NOT_INITIALIZED: ...` 并 break。
- **推论与事实界限**：
  - *代码证实事实*：`tri_runner.rs` 纯粹只读 `pl.lss.windows`，热路径上**从不主动调用** `request_window_async`。
  - *运行期推论（Marked Inference）*：由于启动时将几千个池同时固定在同一个 `head_block`，非归档节点在工作线程处理到后半批池时，该块的状态树已从节点内存中修剪。失败结果带着 `historical state ... is not available` 写入 `lss.windows`，并触发 60 秒冷却。在主循环运行的 90 秒观测期内，任何包含这批池的 cycle 在每个区块、每条 log 被评估时，都会命中该未初始化窗口，从而产生 152,175 次重复报错行。

### 5. Hook 池排除逻辑
- [rh_replay/src/pipeline.rs#L409-L415](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_replay/src/pipeline.rs#L409-L415)：
  构造函数默认将 `m.is_v4 && m.hooks.is_some()`（带 Hook 的 V4 池）排除出 `eager_pools`。
- [rh_replay/src/pipeline.rs#L578-L584](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_replay/src/pipeline.rs#L578-L584)：
  仅当显式启用 `census_eager_hooked` 标志时，才通过 `live_eager_order` 追加 Hook 池。

---

## 四、机制解析：为何取消频次上限（Unlimited）无法解决覆盖问题

1. **RPC 限流 vs 状态不可用的本质区别**：
   - 频次上限（Rate Ceiling，如 25 rps）触发的是客户端请求排队或 HTTP 429。
   - `historical state <hash> is not available` (code -32000) 是以太坊/Arbitrum 节点（非归档节点）在执行 `eth_call` 时的底层 EVM 错误，表示该区块对应的 state root 已经从 Trie 内存缓存中修剪（Pruned），不再保留在磁盘/内存中。
   - 当请求固定在已经失效的历史块时，即使 RPC 速率设为无限（`max-rps 0`），发出的请求依然 100% 返回 -32000 错误。
2. **启动突发冲击与固定块老化（Pinned-block Aging）**：
   - 引擎启动瞬间获取 `head_block` N，随后一次性发起数千个池的引导请求。
   - Arbitrum 出块间隔约 250ms，且非归档节点仅保留极浅的历史状态（通常仅几秒至几十秒内）。当工作线程池并发消化队列耗时数十秒时，块 N 的状态已被节点丢弃。
3. **失败粘性与重试机制的脱节**：
   - 初始引导失败后，窗口以未初始化状态写入缓存，并被设置 60 秒的 `fail_until` 冷却。
   - 此时引擎主循环已经开始按每个区块的事件枚举 cycles。每个 cycle 遇到该池均立即记录此错误。
   - 重试虽然会将固定块更新为当时的 `feed_head`（[rh_replay/src/pipeline.rs#L793](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_replay/src/pipeline.rs#L793)），但由于冷却长达 60 秒且最大重试次数仅 3 次（[pipeline.rs#L65](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-state/rh_replay/src/pipeline.rs#L65)），在短时间观测期内根本无法完成全量覆盖。

---

## 五、同块新鲜重引导（Same-Block Fresh Re-bootstrap）与最小后续补丁建议

为在不破坏固定块约束的前提下提高覆盖率，提出以下最小补丁原则：

### 1. 严禁事项（Anti-Patterns）
- **严禁降级为 `latest` 模式**：
  若将 `block_ref` 改为 `"latest"`，各腿状态读取将产生跨块不一致（Block Drift），拼装出链上从未真实存在过的虚假套利状态（Frankenstein State），引发灾难性误报。
- **严禁伪造测试或放宽判据**：
  覆盖率不足是节点配置与引导策略的真实体现，不能通过修改测试断言或人造打分门槛掩盖。

### 2. 最小改动方案（Proposed Minimal Patch）
1. **分批近头块动态更新（Rolling Head Pinning）**：
   在 `startup_eager_bootstrap_live` 中，避免对全量池单次全量广播旧 `head_block`；改为分批并发，每批重新校验当前最新头部块号，确保 RPC 到达节点时状态仍然活跃。
2. **拓扑环评估前置过滤（Prune Uninitialized Pools from Graph）**：
   在 `tri_runner.rs` 枚举 cycles 时，若某池处于未初始化状态，直接从活跃图节点中暂时抑制，避免每一跳、每个新区块重复进行无效循环枚举并产生数十万行无意义的重复决策报错。
3. **短期快速重试退避替换固定 60 秒冷却**：
   针对启动期 -32000 报错，识别为节点状态修剪，立即以最新 Head 块触发快速重试（如 200ms 退避），而非等待 60 秒。

### 3. 未解疑问声明（Arbitrum ArbSys 块号校准）
在 Arbitrum Nitro 架构中，EVM 内部 `block.number`（对应 L1 块号或 Nitro 特殊映射）与 RPC 暴露的 L2 块号存在已知的模型偏差（T-004 报告已记录）。当前代码中 ArbSys 块号校准关系**仍属未知**，本报告不声称已解决该校准问题，后续方案必须依赖节点 RPC 与预编译合约的实测证据。

---

## 六、测试验证与交付物哈希

### 1. 交付文件清单
1. `tools/tri3/t005_state_breakdown.py`
2. `test_t005_state_breakdown.py`
3. `ops/tri3/T005h_STATE_BREAKPOINTS_CN.md`

### 2. 单元测试运行标准输出
```
test_classify_reason_coverage (test_t005_state_breakdown.TestStateBreakdown.test_classify_reason_coverage) ... ok
test_count_conservation (test_t005_state_breakdown.TestStateBreakdown.test_count_conservation) ... ok
test_degenerate_small_sample (test_t005_state_breakdown.TestStateBreakdown.test_degenerate_small_sample) ... ok
test_degenerate_zero_rows (test_t005_state_breakdown.TestStateBreakdown.test_degenerate_zero_rows) ... ok
test_missing_net_unknown (test_t005_state_breakdown.TestStateBreakdown.test_missing_net_unknown) ... ok
test_negative_fixtures_and_recalc_mismatch (test_t005_state_breakdown.TestStateBreakdown.test_negative_fixtures_and_recalc_mismatch) ... ok
test_real_census_summary_if_present (test_t005_state_breakdown.TestStateBreakdown.test_real_census_summary_if_present) ... ok
test_unknown_reason_preserves_all (test_t005_state_breakdown.TestStateBreakdown.test_unknown_reason_preserves_all) ... ok

----------------------------------------------------------------------
Ran 8 tests in 0.001s

OK
```
测试全部通过，无退化，无假阳性。
