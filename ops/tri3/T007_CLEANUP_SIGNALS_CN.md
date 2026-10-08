# T-007 单影子监督器清理阶段信号幂等性修复与回归报告

## 1. 真实运行缺陷溯源与堆栈剖析

### 1.1 缺陷事件现场指标与上下文
在 T007 基线运行中，P4 停机窗口于墙钟时间戳 `1791427354.8268785` 触发。
- 现场停止证据路径：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/`
- `runtime_final.json` 记录：
  - `status`: `"STOPPED"`
  - `stop_reason`: `"USER_P4_REQUEST"`
  - `stopped_at_wall`: `1791427354.8268785`
  - `raw_health_count`: `29339`
  - `head_gap_blocks`: `0`
  - `last_freshness_s`: `0.13013005256652832`（阈值 `1.0s`，差值 `0.13013005256652832 - 1.0 = -0.8698699474334717s`）

### 1.2 实际崩溃堆栈复现与成因
现场 `group.log` 末尾记录的异常堆栈如下：
```text
Traceback (most recent call last):
  File "/home/ubuntu/hotpath/t007_census_baseline_nodelay_20261008T0216Z/t007_single_shadow_supervisor.py", line 999, in <module>
    main()
  File "/home/ubuntu/hotpath/t007_census_baseline_nodelay_20261008T0216Z/t007_single_shadow_supervisor.py", line 994, in main
    rc = run_supervisor(cfg_path, out_dir, fillsim_path)
  File "/home/ubuntu/hotpath/t007_census_baseline_nodelay_20261008T0216Z/t007_single_shadow_supervisor.py", line 944, in run_supervisor
    stop_children()
  File "/home/ubuntu/hotpath/t007_census_baseline_nodelay_20261008T0216Z/t007_single_shadow_supervisor.py", line 761, in stop_children
    proc.wait(timeout=max(0.1, deadline - time.monotonic()))
  File "/usr/lib/python3.12/subprocess.py", line 1264, in wait
    return self._wait(timeout=timeout)
  File "/usr/lib/python3.12/subprocess.py", line 2047, in _wait
    time.sleep(delay)
  File "/home/ubuntu/hotpath/t007_census_baseline_nodelay_20261008T0216Z/t007_single_shadow_supervisor.py", line 775, in signal_handler
    raise RuntimeError(f"PARENT_SIGNAL_{signum}")
RuntimeError: PARENT_SIGNAL_15
```

### 1.3 缺陷机理第一性原理分析
1. **信号处理器设计缺陷**：原实现第 774-775 行将 `SIGTERM` 与 `SIGINT` 的处理器无条件绑定为 `raise RuntimeError(f"PARENT_SIGNAL_{signum}")`。
2. **清理阶段非幂等中断**：当监督器因 P4 或首个信号进入 `finally: stop_children()` 并在第 761 行调用 `proc.wait()` 等待子进程退出时，外层控制进程（如 `start_group_remote.py` 或守护机制）发送了第二次 `SIGTERM`（信号编号 15）。
3. **产物丢失与静默失败**：由于 `signal_handler` 在 `finally` 块内部的系统调用中断时再次抛出 `RuntimeError: PARENT_SIGNAL_15`，导致 `finally` 块后续逻辑及外层写出 `supervisor_final.json` 与 `emit({"record": "final", ...})` 的代码被强制短路跳过，结果目录中未能留下监督器最终决策文件。

---

## 2. 源代码修改基准与窄范围修复设计

### 2.1 只读原版基准哈希核验
只读原版 supervisor 路径：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_runtime/t007_single_shadow_supervisor.py`
- 标称 SHA-256: `6c57749a3edb6570035772df00a04faf3b2f6adc2a224fb8f5dc77b6dfbf28ae`
- 实际测得 SHA-256: `6c57749a3edb6570035772df00a04faf3b2f6adc2a224fb8f5dc77b6dfbf28ae`
- 偏差: `0` 字节差异，哈希一致。

### 2.2 允许修改目标与 Narrow Diff 核心改动
目标代码文件：`tools/chain_census/t007_cleanup_signals.py`
改动严格限制于信号处理与退出收尾，保持所有校验参数、二进制绑定（`9c6884f0f1c923ffa84c197da8913b9856125939`）、60分钟窗口要求（`3600.0s`）及守卫检查规则（`1.0s`）不变：

1. **清理期信号幂等化与未覆盖窗口修复**：
   - 增加 `cleanup_in_progress` 状态标志与 `cleanup_signals_received` 记录列表。
   - 当 `cleanup_in_progress is True` 时，`signal_handler` 记录收到的信号编号并安全返回，不再抛出二次异常。
   - **关键覆盖窗口修复**：原始初版实现曾在 `stop_children()` 内层 `finally` 中过早恢复系统默认信号处理器，导致随后在审计判定、写出 `supervisor_final.json` 以及 `emit({"record": "final", ...})`（footer 发射）期间若到达第二个 SIGTERM，进程会被操作系统强制终止（exit code -15）从而丢失 footer。当前修复**将清理安全信号处理器持续保持激活直至所有 final 写入和 footer 发射均已完成**，仅在最外层的 `finally` 中恢复原始信号处理器。
   - 若在 final 写入瞬间收到新信号，动态刷新 `signals_received` 与 `signals_count` 诊断字段并同步持久化。
2. **第一原因保留（Preserve First Reason）与信号诊断计数**：
   - 在 `except BaseException as exc:` 中采用 `if not reason: reason = f"{type(exc).__name__}: {exc}"`。
   - 若监督器因 P4 触发（`RuntimeError: P4_WINDOW_PRESENT`）或因首个信号进入清理，主原因锁定为最初触发源，后续清理期接收的信号不再覆盖该判定。
   - 在 `supervisor_final.json` 及 footer 中显式输出实际收到的信号诊断数据：`signals_received: List[int]` 与 `signals_count: int`。
3. **全局共享 5 秒 KILL 收割截止时间（20s + 5s）**：
   - 第一阶段向子进程组发送 `SIGTERM`，所有子进程共享至多 `20.0s` 截止时间；对 `InterruptedError` 进行容错续等。
   - 第二阶段：修复初版按每个子进程独立计算 5 秒（导致 20s + 5s + 5s = 30s 吃满外部超时无边际）的问题，改为**所有存活子进程共享一个全局 5.0s KILL 收割截止时间**（`kill_deadline = time.monotonic() + 5.0`）。总收割等待时间严格受限于 `20.0s + 5.0s = 25.0s`，为外部 30s 截止时间保留至少 `5.0s` 的写盘与发射边际。
   - 仅对自身持有的精确子进程组（`proc.pid`）发送信号，严禁全局进程扫描或通配杀伤。
4. **状态锁定与真实退出码保证**：
   - 严禁对未收割进程伪造返回值 0：若进程超时未退，`proc.poll()` 保持 `None`（JSON 中为 `null`）。
   - 凡存在未收割（`rc is None`）、非零退出（`rc != 0`）、P4 触发、接收到外部终止信号或有效窗口未达 `3600.0s` 之一者，`status` 强制判定为 `FAILED`，绝不标为 `COMPLETE`。
   - 函数返回真实退出码 `1`（当状态非 COMPLETE 时），不掩盖故障。

---

## 3. 本地真实回归测试套件与量化判据

### 3.1 测试套件执行与判据计算规则
测试套件文件：`test_t007_cleanup_signals.py`
遵循以下计算规则，杜绝主观形容词：
- 耗时指标：`margin_s = deadline_s - elapsed_s`
- 窗口指标：`margin_s = valid_window_s - required_window_s`
- 守卫新鲜度指标：`diff_s = freshness_s - max_freshness_s`
- 判据退化标定：若测试样本 `n < 1` 或计算分母为 `0`，标记 `DEGENERATE = True`，否则 `DEGENERATE = False`。

### 3.2 实际测试输出指标矩阵
测试实际执行命令：`pytest test_t007_cleanup_signals.py -s -v`
实际输出记录（保存于 `OUT_DIR/test_stdout.log`）：

| 测试用例名称 | 关键变量测量值 | 理论判定边界 / 阈值 | 数值差值 (测量值 - 阈值) | 判据退化标记 | 用例结果 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `test_double_term_during_cleanup_regression` | `elapsed_s=1.443s`, `rc=1`, `status="FAILED"`, `reason="RuntimeError: PARENT_SIGNAL_15"` | `outer_deadline <= 30.0s`, `expected_rc=1`, `expected_status="FAILED"` | `margin_s = 30.0 - 1.443 = +28.557s`, `rc_diff = 1 - 1 = 0` | `DEGENERATE = False` | **PASS** |
| `test_p4_trigger_preserves_first_reason_under_term_signal` | `elapsed_s=1.014s`, `rc=1`, `status="FAILED"`, `reason` 包含 `P4_WINDOW_PRESENT` | `outer_deadline <= 30.0s`, `expected_p4_present=True` | `margin_s = 30.0 - 1.014 = +28.986s` | `DEGENERATE = False` | **PASS** |
| `test_completion_window_positive_and_negative` | `positive_window=3605.00s`, `short_window=3500.00s` | `required_valid_s=3600.00s` | 正向 `margin_s = 3605.00 - 3600.00 = +5.00s`; 负向 `margin_s = 3500.00 - 3600.00 = -100.00s` | `DEGENERATE = False` | **PASS** |
| `test_guard_validation_matrix` | 测量新鲜度 `freshness_s=0.100s` | 最大容许 `max_freshness_s=1.000s` | `diff_s = 0.100 - 1.000 = -0.900s`（在允许范围内） | `DEGENERATE = False` | **PASS** |
| `test_unreaped_child_writes_failure_and_null_rc` | 记录未收割返回码 `returncode=None (null)` | `expected_status="FAILED"`, `null_recorded=True` | 未收割数量 `2`, 伪造0数量 `0`, `diff = 0` | `DEGENERATE = False` | **PASS** |
| `test_footer_write_signal_regression_persists_firstreason_and_footer` | 真实子进程在 footer 写盘瞬间注入 SIGTERM：`rc=1`, `status="FAILED"`, `signals_count=2`, `elapsed_s=0.694s`, `footer_count=1` | `outer_deadline <= 30.0s`, `expected_rc=1`, `signals_count >= 2`, footer落盘持久化 | `margin_s = 30.0 - 0.694 = +29.306s`, `signals_diff = 2 - 2 = 0`, `rc_diff = 1 - 1 = 0` | `DEGENERATE = False` | **PASS** |

测试用例总计: `6` 项，全部通过 (`6 passed in 3.19s`)，失败数: `0`。

### 3.3 自测（Self-Test）执行指标
命令：`python3 tools/chain_census/t007_cleanup_signals.py --self-test`
结果：全部 6 项自测断言通过，包括清理期二次 SIGTERM 幂等检查：
```json
{
  "self_test": "PASS",
  "checks": [
    {
      "check": "single_engine_argv_nice19_shadow_no_send",
      "result": "PASS"
    },
    {
      "check": "finalsim_exit_2_rejected",
      "result": "PASS",
      "reason": "fillsim_NONZERO_EXIT_2"
    },
    {
      "check": "short_window_rejected",
      "result": "PASS",
      "reason": "block-final_ENDED_BEFORE_COMMON_60MIN_3589.00S"
    },
    {
      "check": "guard_fail_closed_criteria",
      "result": "PASS",
      "aligned_gap": -1,
      "transient_wait_s": 0.109
    },
    {
      "check": "all_zero_children_accepted",
      "result": "PASS",
      "valid_seconds": 3603.0,
      "required_seconds": 3600.0,
      "margin_seconds": 3.0
    },
    {
      "check": "cleanup_double_term_signal_idempotent",
      "result": "PASS",
      "signals_count": 2
    }
  ]
}
```

---

## 4. 交付清单与状态审计

### 4.1 交付文件元数据清单
依据用户许可，变更仅限于允许的 3 个文件以及外部产物目录 `OUT_DIR`：

| 文件路径 | 状态 | 文件大小 (字节) | SHA-256 校验和 |
| :--- | :--- | :--- | :--- |
| `tools/chain_census/t007_cleanup_signals.py` | 修改/完善代码 | 45,191 | `2b7b81f94bab73e39ca16eade1bdd889463f8e89131d7a314352ecdeb44258ea` |
| `test_t007_cleanup_signals.py` | 修改/扩充测试 | 27,304 | `879ccdc8ed475cf23f622c7b0d04a695f29919edb5da72cdf2bad5b524e8806a` |
| `ops/tri3/T007_CLEANUP_SIGNALS_CN.md` | 更新报告文档 | 11,908 | 见 git 提交 |

### 4.2 外部产物目录内容 (`OUT_DIR`)
外部产物目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007m_cleanupsignals/`
已生成并持久化以下验证产物：
1. `sha256_manifest.json`：包含被引用证据、原版 supervisor、新 supervisor 及测试脚本的哈希与字节大小；
2. `source_diff.patch`：新 supervisor 与只读 accepted supervisor 之间的标准 unified diff；
3. `test_stdout.log`：完整的 pytest 测试运行控制台输出（6 项全部通过，3.19s）；
4. `selftest_stdout.json`：内建自测 `--self-test` 的完整 JSON 输出。

### 4.3 临时目录合规审计
- 所有测试夹具均通过 `tempfile.mkdtemp` 创建于外部 `TMPDIR`（`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/`）。
- 测试套件中**未执行任何** `unlink`、`rmtree`、`remove`、`rm` 或 `TemporaryDirectory` 清理操作，全部保留现场以供追溯。
- 未使用任何外部网络/RPC，未涉及私钥或签名环境，所有进程控制仅限于受测监督器自有的 dummy 子进程。
