# R20-LATENCY-GUARDRAILS: 提速护栏改动说明文档

> 分支：`r20/latency-guardrails`  
> 基线：`bb6a81b`（`engine-final4 8fa26cc` + `durability 8661269` 合并点）  
> 规范依据：`LATENCY_BUDGET_20261003_CN.md` §1、§4、§7（10/3 主脑 0927-5 批准）

---

## 1. 核心设计原则

1. **独立开关，默认全关**：所有提速改动均配备独立命令行与配置开关，默认值均为关闭状态（off / poll / 0.5）。
2. **默认关闭逐字节等价**：关闭时 hot path 逻辑、状态机序列、RPC 调用与落盘行为与基线 `bb6a81b` 绝对一致（`compare_equiv.py` 88 个场景 0 差异）。
3. **安全护栏绝对保留**：所有合理性校验（30s 锚点超龄检查、nonce 核对失败停机、发送前必须完成上一单核对等）均保持不变。

---

## 2. 四项改动详情

### 2.1 Head 锚点后台刷新 (`--head-anchor-refresh`, `--head-anchor-refresh-s`)
- **配置参数**：
  - `--head-anchor-refresh {off,background}`（默认 `off`）
  - `--head-anchor-refresh-s <float>`（默认 `5.0`，校验范围 `1.0 <= v <= 10.0`）
- **核心实现**：
  - `HeadAnchorRefresher` 运行独立守护线程，定时向**公共 RPC**（`cfg.read_rpc_url`，即 `https://rpc.mainnet.chain.robinhood.com`）发起 `eth_blockNumber` 查询，绝不使用付费 fast 端点，不消耗 `--max-rpc-calls` 配额。
  - 热路径 `_provider_head()` 在 `background` 模式下直接读取 feed head 与后台刷新的 RPC 锚点，不再每单同步阻塞调用 `eth_blockNumber`。
  - **合理性检查全保留**：保留 `PROVIDER_ANCHOR_MAX_AGE_S = 30.0` 检查与超前上限检查；若锚点超过 30s 未更新或后台线程异常，自动回退到同步 RPC 查询，并在 metrics 中计数 `head_anchor_fallback_sync += 1`。
  - 线程在 runner `startup()` 时按需启动，在 `close()` 与 `finish()` 时安全退出；`off` 模式下不创建亦不启动线程。

### 2.2 发送前少写盘 (`--dedupe-reserve-fsync`)
- **配置参数**：
  - `--dedupe-reserve-fsync {off,on}`（默认 `off`）
- **核心实现**：
  - 在 `live_submitter.py` 的 `_check_caps_and_charge` 中，当 `g.reserve()` 重复预留且当前预留的金额（`worst_wei`）、目标块（`target_block`）和最大潜在损失（`worst_loss_usd`）与已有预留完全相同时，传递 `persist=False`，跳过重复的磁盘落盘与 fsync。
  - `Governor.reserve` 接口新增 `persist: bool = True` 参数，内存状态（`pending_orders`、时间戳）照常更新，但仅在 `persist=True` 时写盘。
  - **崩溃恢复一致性**：若在跳过落盘的前后任意点发生系统崩溃，由于前一次预留已完全持久化至磁盘，重启后 Governor 恢复出来的预留状态、in_flight 记录和 local nonce 与 off 时完全一致。

### 2.3 v2 守卫路径不轮询等 head (`--await-head-mode`)
- **配置参数**：
  - `--await-head-mode {poll,event}`（默认 `poll`）
- **核心实现**：
  - 仅在 `--v2-guard-replaces-gate on` 路径下生效。在 `_await_head` 中，当模式为 `event` 时，使用 `threading.Condition`（`self._head_cond`）监听新块通知（`notify_head`）。
  - 超时上限与现行 `max_head_wait_ms` 严格一致；超时后返回 `(self._max_head, wait_ms, False)`，与 poll 模式的超时语义完全一致。
  - `maxBlockNumber` 基点、`min_block_margin` 与 slack 语义完全不变。
  - 非 v2 守卫路径（v1 或 v2 未开启 guard-replaces-gate）保持原生 poll 逻辑，不受任何影响。

### 2.4 缩短执行器忙窗口 (`--receipt-poll-interval-s`, `--async-post-settlement`)
- **配置参数**：
  - `--receipt-poll-interval-s <float>`（默认 `0.5`，校验范围 `0.1 <= v <= 1.0`）
  - `--async-post-settlement {off,on}`（默认 `off`）
- **核心实现**：
  - `--receipt-poll-interval-s` 控制 `LiveSubmitter.poll_receipt` 的重试睡眠间隔，下限 0.1s 确保 RPC 请求不超过 10 次/秒上限。
  - `--async-post-settlement on` 时，在收到交易回执（receipt）后，将后续的余额缓存刷新（`_balance_cache.refresh()`）与本地 nonce 核对（`_verify_local_nonce()`）放入后台线程异步执行，主流程立即解除忙等待，允许下一单提前出队评估。
  - **严格的前置阻断**：在下一单进入广播（`_submit()` / `_send_raw`）前，强制通过 `self._await_post_settlement()` 等待上一单的异步结算完全结束；若 nonce 核对发生不一致，与同步模式一样立即触发停机（`submitter.halt`），下一单绝对不得发出。

---

## 3. 验证汇总

### 3.1 单元与集成测试 (`tools/live/test_latency_guardrails.py`)
- 17 个专项目标测试全部通过：
  - 配置范围校验与非法值拒绝；
  - 公共 RPC 端点校验；
  - 锚点超龄与异常时的同步回退与计数；
  - Dedupe 内存跳过与崩溃恢复终态等价；
  - Event 等待模式唤醒与超时语义；
  - 异步结算完成前下一单发送阻断与 nonce 故障停机。

### 3.2 默认关闭等价性审查
- 工具：`equiv_harness.py` 与 `compare_equiv.py`
- 基线解压树（`bb6a81b`） vs 新 tip 解压树（`--flags off`）：
  - 比较场景数：88 个
  - 比较字段数：1496 项
  - 差异数：**0 处差异**（`VERDICT: IDENTICAL`，`sha256=64ed2c92f46aea75` 逐字节一致）。

### 3.3 变异测试杀死率 (100%)
- `mutation_check_latency_guardrails.py`（新变异套件）：**12 / 12 KILLED (100%)**
- `mutation_check_live_runner.py`（单线程）：**68 / 68 KILLED (100%)**
- `mutation_check_engine.py --jobs 6`：**125 / 125 KILLED (100%)**
- `mutation_check_live_fastpath --jobs 6`：**20 / 20 KILLED (100%)**
- `mutation_check_live_speed --jobs 6`：**51 / 51 KILLED (100%)**
- `mutation_check_guard_gate --jobs 6`：**28 / 28 KILLED (100%)**
- `mutation_check_send_fix --jobs 6`：**10 / 10 KILLED (100%)**
- `mutation_check_durability --jobs 6`：**11 / 12 KILLED**（其中 D04 为预存失效锚点，其余 100% 杀死）。

### 3.4 全量单元测试
- `python3 -m pytest -q -p no:cacheprovider tools`：
  - **3395 passed, 1 xfailed** in 119.46s。
