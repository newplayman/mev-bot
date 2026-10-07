# T014: Research RPC Gate 只读白名单补全与错误统计修正规范

## 1. 缺陷来源与实证分析 (Evidence & Problem Statement)

在 tri3 研究运行的实证数据（run2 与 run3）中，发现了两项核心设计与统计缺陷：

1. **`READ_ONLY_ALLOWLIST` 缺失标准只读价格方法 `eth_gasPrice`**：
   - 实证观测：实际运行引擎中大量调用 `eth_gasPrice`，但旧版 `READ_ONLY_ALLOWLIST` 遗漏了该方法。在 run2 运行中观察到 `eth_gasPrice` 233 次调用中有 94 次异常；在 run3 中直接被 gate 拒绝了 17 次（返回 `-32601`）。
   - 影响：引擎无法正常获取链上 gas 价格基准，且被误拦截为非法方法。

2. **异常统计归因污染与伪造上游故障**：
   - 现象：旧版 `H.do_POST` 将上游调用 `out = g.upstream(body)` 与客户端回写 `self._send(200, out)` 置于同一个 `try...except` 块中。
   - 缺陷：当客户端提前断开连接（触发 `BrokenPipeError`、`ConnectionResetError`）时，异常被捕获并执行 `g.err += 1`，接着尝试发送 502 报错。这使得纯客户端断连被错误记录为「上游节点故障」（false upstream failure）。
   - 衍生风险：如果在回写断开后盲目重试上游，将产生不必要且不可控的重放流量。

3. **`paused_s_total` 指标语义歧义**：
   - 旧版在 `wait_open()` 中，当处于暂停状态时，每个处于等待状态的请求协程/线程每睡眠 0.1s 均对 `self.paused_s` 累加 0.1。
   - 当有 $N$ 个请求并发排队时，每挂钟秒累加 $N$ 秒。该指标的本质是 **「等待人秒」（waiter-seconds）**，而非单调递增的 **「挂钟暂停时间」（wall-clock pause time）**。若将其直接解读为挂钟暂停，会导致统计严重失真。

---

## 2. 修复设计与实现规则 (Design & Implementation)

### 2.1 白名单扩充与特权拦截保全 (Task 1)
- 在 `ops/tri3/rpc_gate.py` 的 `READ_ONLY_ALLOWLIST` 中新增标准只读方法 `"eth_gasPrice"`。
- 保留并强化对写操作、敏感操作的全面拦截：
  - `DENY_PREFIXES` 包含：`eth_send`, `eth_sign`, `personal_`, `admin_`, `debug_`, `miner_`, `engine_`, `txpool_`, `wallet_`。
  - 严禁放行任何交易提交（如 `eth_sendRawTransaction`）、无界限调用或绕过健康检查的请求。

### 2.2 错误统计分流与断开处理 (Task 2)
- 将上游错误与客户端回写错误物理隔离：
  - `g.upstream_err` (`upstream_error`)：仅在上游 HTTP/网络调用失败（超时、连接拒绝、5xx 等）时累加。
  - `g.client_err` (`client_response_error` / `client_error`)：仅在上游成功后向客户端回写 200 发生异常（如 `BrokenPipeError`）时累加。
  - `g.err` (`errors`)：保留作为向前兼容指标，其数值为 `upstream_err + client_err`，文档明确声明其为两类人群的并集兼容统计，而非单一上游总体。
- 回写发生 `BrokenPipe` 时，记录 `client_err` 后立即退出，**严禁重试上游**。
- 当上游本身调用失败时，尝试向客户端回写 502；若此时客户端亦已断开，抑制该异常，**绝对不将上游故障二次重复计入 `client_response_error`**。

### 2.3 暂停统计指标语义规范 (Task 3)
- 历史指标字段 `paused_s_total` 保持原有累计值机制不变（不执行重置，保证向前兼容）。
- 文档与代码规范明确定义：`paused_s_total` 计量单位为 **waiter-seconds**（每等待线程每 0.1s 累加 0.1s），严禁将其称为挂钟暂停（wall pause）。
- 新增显式统计别名字段 `paused_waiter_s_total`（数值与 `paused_s_total` 一致），消除使用者理解歧义。
- 严禁弱化任何既有安全门禁：
  - 健康文件新鲜度检查（默认最大年龄 5.0s，未来时间戳容忍 <= 0.5s）；
  - 时间戳非有限值（NaN / Infinity）与非法格式一律熔断 fail-closed；
  - 连续 2 次探针滞后超过 `max_lag_s` 自动暂停；
  - P4 暂停文件存在时即时熔断，且此时健康探针严禁请求上游；
  - `fail_closed: true` 或 `healthy: false` 状态绝不自动恢复放行。

---

## 3. 离线测试矩阵与量化裁决 (Offline Testing & Numeric Evaluation)

在 `test_t014_gate.py` 中构建完全离线的内存传输（`FakeWriter`），不建立任何外部网络套接字或 RPC 访问，覆盖以下场景：

| 测试用例项 | 触发条件 | 目标预期 (Target) | 实测结果 (Actual) | 差值 (Delta) | 状态 | 退化标志 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `allowlist_contains_eth_gasPrice` | 检查白名单集合 | 1 | 1 | 0 | PASS | 否 |
| `deny_prefixes_contains_wallet` | 检查拒绝前缀集合 | 1 | 1 | 0 | PASS | 否 |
| `broken_pipe_upstream_error_zero` | 上游成功后客户端管道破裂 | 0 | 0 | 0 | PASS | 否 |
| `broken_pipe_client_error_one` | 上游成功后客户端管道破裂 | 1 | 1 | 0 | PASS | 否 |
| `upstream_fail_client_error_not_double_counted` | 真实上游故障且客户端亦破裂 | 0 | 0 | 0 | PASS | 否 |
| `paused_waiter_s_total_alias_match` | waiter-seconds 别名字段比对 | 1.25 | 1.25 | 0.0 | PASS | 否 |
| `simulated_empty_sample_check` | 空样本量检测 ($n=0$) | 0 | 0 | 0 | PASS | **DEGENERATE (排除)** |

### 裁决组装与退化检测说明
- 结论语句禁止写死，完全由布尔判据变量拼装。
- 差异值均严格计算绝对值差：$\text{Mean Abs Delta} = 0.0000$。
- 对样本量 $n \le 0$ 或分母为 0 的判据显式标记 `DEGENERATE` 并从总评中剔除，不混入总裁决。
- 明确准则：测试结论为负是可接受且预期的，不进行任何粉饰。

---

## 4. 交付与权限边界 (Delivery & Boundary)

1. **允许文件变更清单**（仅限此 3 个文件）：
   - `ops/tri3/rpc_gate.py`：修复白名单、错误分流与 waiter-seconds 注解。
   - `test_t014_gate.py`：离线测试套件与量化判据脚本。
   - `ops/tri3/T014_GATE_ACCOUNTING_CN.md`：本技术规格与审计文档。
2. **测试夹具保留**：
   - 测试夹具保存在外部驱动器 `ops/tri3/test_fixtures_retained`，严禁执行文件删除（无 unlink / rmtree）。
3. **运维与生产权限**：
   - 本任务不触碰节点生产环境，不包含进程重启或热部署操作。
   - Primary 后续将独立安排代码审计、research gate 守护进程重启以及 PID 元数据清理工作。
