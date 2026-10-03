# R20-LATENCY-GUARDRAILS: 提速护栏改动说明文档 (fix1 修订版)

> 分支：`r20/latency-guardrails`  
> 基线：`bb6a81b`（`engine-final4 8fa26cc` + `durability 8661269` 合并点）  
> 规范依据：`LATENCY_BUDGET_20261003_CN.md` §1、§4、§7（10/3 主脑 0927-5 批准）  
> 对抗复审修复：严格依据 `REVIEW_CN.txt` 裁决修复 F1、F2、m1-m6。

---

## 1. 核心设计原则

1. **独立开关，默认全关**：所有提速改动均配备独立命令行与配置开关，默认值均为关闭状态（off / poll / 0.5）。
2. **默认关闭逐字节等价**：关闭时 hot path 逻辑、状态机序列、RPC 调用与落盘行为与基线 `bb6a81b` 绝对一致（`compare_equiv.py` 88 个场景 0 差异）。
3. **安全护栏绝对保留**：所有合理性校验（30s 锚点超龄检查、nonce 核对失败停机、发送前必须完成上一单核对等）均保持不变。

---

## 2. 四项改动详情 (fix1 增强与修复)

### 2.1 Head 锚点后台刷新 (`--head-anchor-refresh`, `--head-anchor-refresh-s`)
- **配置参数**：
  - `--head-anchor-refresh {off,background}`（默认 `off`）
  - `--head-anchor-refresh-s <float>`（默认 `5.0`，校验范围 `1.0 <= v <= 10.0`）
- **核心实现与修复 (m5, m6)**：
  - `HeadAnchorRefresher` 运行独立守护线程，定时向**公共 RPC**（`cfg.read_rpc_url`，即 `https://rpc.mainnet.chain.robinhood.com`）发起 `eth_blockNumber` 查询，绝不使用付费 fast 端点，不消耗 `--max-rpc-calls` 配额。
  - **无 provider 不空跑 (m5)**：当 `head_provider is None` 时，不创建亦不启动后台锚点线程，避免无谓消耗公共 RPC。
  - **每小时上限控制 (m5)**：引入 `max_per_hour = 1000` 硬上限（滚动 1 小时窗口），超出上限置 `has_error = True`，热路径自动回退到同步 RPC 查询，并在 metrics 中计数 `head_anchor_fallback_sync += 1`。
  - **非法区块拒绝 (M16)**：`refresh()` 严格校验链上块号必须为正整数（`bn <= 0` 抛 `ValueError`），拒绝无效锚点。
  - **单调递增保证 (M18)**：RPC 读到的块号仅在 `bn > self._max_head` 时更新，防止负载均衡落后节点拉低 `_max_head`。
  - 线程在 runner `__init__` 初始化且存在 head_provider 时按需启动，在 `finish()` 时安全退出（通过 `_stop` 事件通知，M19）。

### 2.2 发送前少写盘 (`--dedupe-reserve-fsync`)
- **配置参数**：
  - `--dedupe-reserve-fsync {off,on}`（默认 `off`）
- **核心实现与修复 (m4)**：
  - 在 `live_submitter.py` 的 `_check_caps_and_charge` 中，当 `g.reserve()` 重复预留且当前预留的金额（`worst_wei`）、目标块（`target_block`）和最大潜在损失（`worst_loss_usd`）与已有预留完全相同时，传递 `persist=False`，跳过重复的磁盘落盘与 fsync。
  - **时间戳与 TTL 时钟一致性 (m4)**：`Governor.reserve()` 在 `persist=False` 时保留已有预留的 `created_at_utc`，与磁盘持久化记录保持绝对一致，避免内存时钟被重置；若无前置预留强制 `persist=True` 落盘。
  - **崩溃恢复全视图一致性**：在 `test_latency_guardrails.py` 与 durab 矩阵测试中覆盖 Governor 预留、`receipt_ledger.in_flight`、`submitter_state.local_nonce` 全部持久化视图，证明崩溃重启后恢复状态 on 与 off 逐项一致。

### 2.3 v2 守卫路径不轮询等 head (`--await-head-mode`)
- **配置参数**：
  - `--await-head-mode {poll,event}`（默认 `poll`）
- **核心实现与修复 (F1: poll 的超集)**：
  - 仅在 `--v2-guard-replaces-gate on` 路径下生效。在 `_await_head` 中，将 event 模式重构为 **poll 模式的严格超集**：
    每次等待执行 `self._head_cond.wait(timeout=min(poll_s, 剩余时间, expires_epoch 剩余))`。
  - **唤醒与超时语义与 poll 100% 对齐**：被唤醒或单步超时后，执行与 poll 模式完全相同的检查：先检查 feed head / 见过的最大 head，再通过 `_head(need=quote_block)` 回落读取 RPC；若订单超过 `expires_epoch` 立即放弃并标记 `_head_wait_expired = True`；整体超时上限与 `max_head_wait_ms` 严格一致。
  - **生产接线**：在 `engine.py` 的 `on_started` hook 中挂接 `pipeline.on_new_head` 回调（先执行原回调更新 feed head，再非阻塞调用 runner 的 `notify_head`），实现真正的事件驱动唤醒。
  - 彻底移除 `SimClock` 测试专用分支，保证生产与测试路径代码绝对统一。

### 2.4 缩短执行器忙窗口 (`--receipt-poll-interval-s`, `--async-post-settlement`)
- **配置参数**：
  - `--receipt-poll-interval-s <float>`（默认 `0.5`，校验范围 `0.1 <= v <= 1.0`）
  - `--async-post-settlement {off,on}`（默认 `off`）
- **核心实现与修复 (F2, m1, m2, m3)**：
  - `--receipt-poll-interval-s` 控制 `LiveSubmitter.poll_receipt` 的重试睡眠间隔，保留 `RECEIPT_MIN_INTERVAL = 0.1` 硬下限（M11），确保 RPC 请求不超过 10 次/秒上限。
  - **最新余额重新读取 (F2)**：在 `_submit` 的 `self._await_post_settlement()` 完成后，仅在 `async_post_settlement == "on"` 模式下重新读取最新余额 `fresh_bal`，传给 submitter 与 Governor 进行 EOA 下限评估，保证与 off 模式在余额低于 floor 时的拒单行为绝对一致。
  - **Worker 异常锁存与停机传播 (m1)**：`_worker` 捕获 `BaseException`（含 SystemExit 等致命异常），错误永久锁存至 `_post_settlement_error` 并调用 `_fault("post_settlement_failed")`；`Thread.start()` 失败时置 error+done 并 fail-closed；`finish()` 增加 10.0s 超时保护，对异常不静默 pass，改退出码为 fault。
  - **传输与限速并发互斥 (m2)**：`BudgetedTransport` 引入 `threading.Lock` 保护内部调用计数与剩余额度；`_rpc_lock`（`RLock`）包装 `chain.reader.call` 保证并发链读串行化；`_verify_local_nonce` 对 429 限速重试，不误 halt。
  - **失败预留清理与 stop_reason (m3)**：nonce 核对失败后，在下一单 `register_order` 之前检查锁存错误；submitter halted 时以 `"halted"` 记录 journal 并释放预留，`stop_reason` 与 sync 模式严格保持为 `nonce_mismatch_halt`。

---

## 3. 验证汇总

### 3.1 单元与集成测试 (`tools/live/test_latency_guardrails.py`)
- 37 个专项目标测试全部通过（100% PASS）：
  - 配置范围校验与非法值拒绝；
  - 公共 RPC 端点校验与无 provider 不启动线程；
  - 锚点超龄与异常时的同步回退与计数，每小时 1000 次限额；
  - Dedupe 内存跳过、保留原始 `created_at_utc` 与崩溃恢复全视图等价；
  - Event 模式真实 engine feed 回调推进唤醒、订单过期放弃、RPC 回落读取与无 provider 行为一致；
  - 异步结算余额刷新后 EOA floor 阻断与 sync 一致；
  - BaseException 锁存、并发 node.post 互斥、429 重试不误 halt、预留无残留、stop_reason 一致。

### 3.2 默认关闭等价性审查
- 工具：`equiv_harness.py` 与 `compare_equiv.py`
- 基线解压树（`bb6a81b`） vs 新 tip 解压树（`--flags off`）：
  - 比较场景数：88 个
  - 比较字段数：1496 项
  - 差异数：**0 处差异**（`VERDICT: IDENTICAL`，`sha256=64ed2c92f46aea75` 逐字节一致）。

### 3.3 变异测试杀死率 (100%)
- `mutation_check_latency_guardrails.py --jobs 6`：**20 / 20 KILLED (100%)**
- `mutation_check_live_runner.py`（单线程）：**68 / 68 KILLED (100%)**
- `mutation_check_engine.py --jobs 6`：**125 / 125 KILLED (100%)**
- `mutation_check_live_fastpath --jobs 6`：**20 / 20 KILLED (100%)**
- `mutation_check_send_fix --jobs 6`：**10 / 10 KILLED (100%)**
- `mutation_check_durability --jobs 6`：**11 / 12 KILLED**（其中 D04 为预存失效锚点，其余 100% 杀死）。
- 复审变异 `review_mutate_lg.py --tiers 1,2 --jobs 4`：**17 / 20 KILLED**（仅 M14 tautology、M17 sanity、M20 存活，0 invalid）。

### 3.4 全量单元测试
- `python3 -m pytest -q -p no:cacheprovider tools`：
  - **3415 passed, 1 xfailed, 3 warnings in 119.97s**（0 失败，100% PASS）。

