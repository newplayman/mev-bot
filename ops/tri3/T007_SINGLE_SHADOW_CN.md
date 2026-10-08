# T-007 单一 Block-Final 影子组监督器（Single Shadow Group Supervisor）工程设计与验证报告

## 1. 任务背景与核心要求

依据一级任务 `INBOX T-007` 及二级调度规范，在验证我方可得收益（qb+1 块末与 qb+2 状态下）时，必须将 T018 现有的双影子（legacy + block-final）架构收敛为**单一 Block-Final 影子组（Single Shadow Group）**。同时，适配不可修改的只读模拟器 [shadow_candidate_fillsim.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/shadow_candidate_fillsim.py)，在保证无节点写权限、无交易签名、无网络广播的前提下，实现精准、受控的前向影子观测。

### 1.1 核心约束落实矩阵

| 约束项 | 设计与代码实现 | 校验状态 |
|---|---|---|
| **单引擎锁定** | 仅启动单个 `block-final` 引擎，使用 `nice -n 19` 调度，标签锁定为 `block-final` 以兼容下游分析器 | 已验证 |
| **二进制锁定** | 固定锁定源码 SHA `9c6884f0f1c923ffa84c197da8913b9856125939`，路径 `/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow`，SHA256 `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab` | 已验证 |
| **输入范围限制** | 输入路径必须在 `/home/ubuntu/hotpath/t007_census_` 下，或允许基线 `/home/ubuntu/hotpath/t018_inputs_601901e86935`；5 个只读配置输入（watchlist, pool_whitelist, pair_persistence, plan_config, tax_cache）进行严格 SHA256 对账 | 已验证 |
| **无签名只读** | `--mode shadow`，绝对不包含 `--private-key` / `--signing-key` / `--send` / `--broadcast` / `--state-override` | 已验证 |
| **端点适配** | 引擎与模拟器 RPC 均指向 Loopback HTTP 18600，WebSocket 指向 WS 8548（只读） | 已验证 |
| **运行时长边界** | 引擎 `--duration-s 3900`，模拟器 `--duration-s 4300`，硬看门狗 `4800s`，启动就绪超时 `300s`，就绪后严格要求存活时间 $\ge 3600\text{s}$ | 已验证 |
| **健康护栏（Guard）** | 本地循环 $\le 0.25\text{s}$ 检查 P4 标记与 Guard JSON。时间戳新鲜度严格要求 $\le 1.0\text{s}$（非 bool、有限数值），严禁放宽至 2.0s。拒绝单纯 label，严格核验 raw 指标 | 已验证 |
| **进程与资源安全** | 仅终止自身所启动的子进程组（`os.killpg` SIGTERM $\to$ SIGKILL），写入 `COLLECTOR_STOP`，严禁全局删除或杀外部进程 | 已验证 |
| **完成校验与竞态审计** | 保留并沿用一级主控的退出竞态审计：循环结束后再次对所有子进程 poll，必须全部真实返回码为 0，且实际存活窗口 $\ge 3600.0\text{s}$ | 已验证 |

---

## 2. 字段映射文档（映射 T069 采样 JSONL 到 Guard 护栏）

通过对实际 T069 采集的 [health.json](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T069_actual/health.json) 与 [health_samples.jsonl](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T069_actual/health_samples.jsonl) 进行逆向结构化对账，Guard 检查器建立了以下底层字段映射与严格判据：

```
T069 采样字段                                Guard 检查要求与判据                    失败判定（Fail-Closed）
------------------------------------------------------------------------------------------------------------------
timestamp_wall                             finite float/int, not bool,            GUARD_TIMESTAMP_IS_BOOLEAN
                                           now - timestamp_wall <= 1.0s           GUARD_STALE_TIMESTAMP_...S
status                                     严格等于 "ALIGNED_HEALTHY"             GUARD_STATUS_NOT_ALIGNED_HEALTHY_...
healthy                                    严格等于 True (bool)                   GUARD_HEALTHY_FLAG_NOT_TRUE
fail_closed                                严格等于 False (bool)                  GUARD_FAIL_CLOSED_FLAG_TRUE
p4_pause_detected / p4_window_present      严格等于 False                         GUARD_P4_PAUSE_DETECTED_TRUE
raw_metrics.head_gap_blocks                整数 <= 0 (非正数，节点不滞后)          GUARD_HEAD_GAP_EXCEEDS_ALIGNED_BOUND_...
raw_metrics.oldest_unreached_wait_s        有限浮点数 == 0.0 (无累积滞后)          GUARD_UNREACHED_WAIT_NONZERO_...
raw_metrics.feed_age_s                     有限非负浮点数                         GUARD_INVALID_FEED_AGE_...
raw_metrics.node_age_s                     有限非负浮点数                         GUARD_INVALID_NODE_AGE_...
raw_metrics.feed_seq_number                非负整数 >= 0                          GUARD_INVALID_FEED_SEQ_...
raw_metrics.node_head_number               非负整数 >= 0                          GUARD_INVALID_NODE_HEAD_...
degeneration.is_degenerate                 严格等于 False                         GUARD_IS_DEGENERATE_TRUE
optional_node_log.healthy                  配置时必须为 True                       GUARD_NODE_LOG_NOT_HEALTHY
optional_node_log.latest_line              不得包含 "behind" 或 "backlog"         GUARD_NODE_LOG_REPORTS_BEHIND_OR_BACKLOG
```

> [!IMPORTANT]
> **反造假与退化判定**：严禁仅依据顶层 `"healthy": true` 或 `"status": "ALIGNED_HEALTHY"` 放行。必须深入校验 `raw_metrics` 与 `degeneration`。若样本数不足导致 `status="DEGENERATE"`，或底层 `head_gap_blocks > 0`，监督器立即判定不通过并执行 fail-closed 停机，绝不进行投机性放行。

---

## 3. 冻结模拟器兼容设计

被测试环境锁定的 [shadow_candidate_fillsim.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/shadow_candidate_fillsim.py) 第 437 行具有强约束：
```python
if {label for label, _ in sources} != {"legacy", "block-final"} or len(sources) != 2:
    parser.error("exactly two streams are required: --candidate legacy=PATH and --candidate block-final=PATH")
```
为了在只启动单引擎（`block-final`）的同时保持模拟器代码严格只读冻结（DO NOT MODIFY），监督器在工作目录下生成空 `legacy` 兼容桩：
1. `legacy/diag/shadow_candidates.jsonl`：空文件（0 字节）。
2. `legacy/diag/metrics.json`：写入 `{"shadow_candidate_observer": {"records_written": 0, "records_dropped": 0}}`。
3. `legacy.log`：空文件。

在模拟器生命周期中，`tail_candidate("legacy", ...)` 将读取到 0 行；模拟器退出阶段对账时：
- `written (0) == observer_rows_read["legacy"] (0)` 完全匹配；
- `plan_built_offset_rows == 0`，`plan_rejected_candidates == 0`；
- 无任何未完成项，`incomplete_count == 0`；
- 模拟器正常以退出码 0 退出。
由此，系统既完全符合了“仅启动单引擎”的物理与计算资源要求，又无缝对接了既有的下游分析流水线。

---

## 4. 配置文件模板与示例

### 4.1 基线组配置（BASELINE: 复用 T018 原始输入）

```json
{
  "input_dir": "/home/ubuntu/hotpath/t018_inputs_601901e86935",
  "input_sha256": {
    "watchlist.json": "83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3",
    "pool_whitelist.json": "73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308",
    "pair_persistence.json": "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61",
    "plan_config.json": "bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba",
    "tax_cache.json": "69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc"
  },
  "owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
  "guard_path": "/data/census_work/health.json",
  "p4_path": "/data/census_work/P4_WINDOW",
  "rpc_url": "http://127.0.0.1:18600",
  "ws_url": "ws://127.0.0.1:8548",
  "binaries": {
    "block-final": {
      "source_sha": "9c6884f0f1c923ffa84c197da8913b9856125939",
      "path": "/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow",
      "sha256": "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"
    }
  }
}
```

### 4.2 扩展普查组配置（CENSUS: 736 池或自定义输入）

```json
{
  "input_dir": "/home/ubuntu/hotpath/t007_census_expansion_736pools_a1b2c3d4",
  "input_sha256": {
    "watchlist.json": "<exact_sha256_64_hex>",
    "pool_whitelist.json": "<exact_sha256_64_hex>",
    "pair_persistence.json": "<exact_sha256_64_hex>",
    "plan_config.json": "<exact_sha256_64_hex>",
    "tax_cache.json": "<exact_sha256_64_hex>"
  },
  "owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
  "guard_path": "/data/census_work/health.json",
  "p4_path": "/data/census_work/P4_WINDOW",
  "rpc_url": "http://127.0.0.1:18600",
  "ws_url": "ws://127.0.0.1:8548",
  "binaries": {
    "block-final": {
      "source_sha": "9c6884f0f1c923ffa84c197da8913b9856125939",
      "path": "/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow",
      "sha256": "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"
    }
  }
}
```

---

## 5. 测试与验证执行结果

### 5.1 监督器内置快速自测（`--self-test`）
执行命令：
```bash
python3 ops/tri3/t007_single_shadow_supervisor.py --self-test
```
输出 stdout：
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
      "result": "PASS"
    },
    {
      "check": "all_zero_children_accepted",
      "result": "PASS",
      "valid_seconds": 3603.0
    }
  ]
}
```

### 5.2 独立单元测试套件（`test_t007_single_shadow_supervisor.py`）
执行命令：
```bash
python3 -m unittest test_t007_single_shadow_supervisor.py
```
测试涵盖：
1. `test_single_engine_argv_nice19_shadow_and_no_send`：严格断言参数包含 `nice -n 19`、`--mode shadow`、`--quote-mode block-final`、RPC 端点 `18600`、WS 端点 `8548`，且绝对不含任何私钥、签名与发送参数。
2. `test_finalsim_exit2_rejects`：真实注入子进程退出码 2，验证完成校验拒绝并抛出 `fillsim_NONZERO_EXIT_2`。
3. `test_short_window_rejects`：注入有效存活时长不足 3600 秒（实际 $3599.5\text{s} - 0.0\text{s} = 3599.5\text{s} < 3600.0\text{s}$，差值 $-0.5\text{s}$），验证校验器拒绝。
4. `test_guard_missing_and_invalid_fail_closed`：验证缺失、格式损坏、非字典 payload 的 fail-closed。
5. `test_guard_timestamp_non_numeric_and_stale_fail_closed`：验证布尔值时间戳（`True`）、字符串时间戳、无限时间戳以及陈旧时间戳（实际差值 $1.1\text{s} > 1.0\text{s}$，超出 $0.1\text{s}$）被拒绝。
6. `test_guard_status_and_p4_fail_closed`：验证非 `ALIGNED_HEALTHY` 状态（如 `DEGENERATE`）及 P4 存在标志触发中断。
7. `test_guard_raw_metrics_fail_closed`：验证底层 `head_gap_blocks = 1`（差值 $+1$ 块）、`oldest_unreached_wait_s = 0.5s`（差值 $+0.5\text{s}$）以及日志含 `behind` 被拦截。
8. `test_config_validation`：验证输入路径必须在指定前缀下，且二进制哈希严格一致。
9. `test_rc0_and_complete_simulated_metadata_bounded_model`：运行完整有界集成仿真模型，子进程全 0 退出，生成完整的 `supervisor_final.json`，元数据完整。

测试执行汇总：
- 运行测试用例数：9 项
- 测试总耗时：0.962 秒
- 退出码：0（全部 PASS）

---

## 6. 文件 SHA256 校验和

| 文件路径 | SHA256 校验和 |
|---|---|
| `ops/tri3/t007_single_shadow_supervisor.py` | `479b5702d12fd64a28fcbfecd47e715ed4ce22b94cb0123c7c0b59561d1ec9f8` |
| `test_t007_single_shadow_supervisor.py` | `64397e29eaf60cfa6ab04db926e4c54c569258c5ca76ca5f0d033afe97e7b791` |
| `ops/tri3/T007_SINGLE_SHADOW_CN.md` | `b23a748c9676bb7c2443a9b1c940b543714dfb0266497ec953765e9b720b080b` |
