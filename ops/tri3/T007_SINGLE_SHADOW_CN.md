# T-007 单一 Block-Final 影子组监督器（Single Shadow Group Supervisor）工程设计与验证报告

## 1. 任务背景与核心要求

依据一级任务 `INBOX T-007` 及二级调度规范，在验证我方可得收益（qb+1 块末与 qb+2 状态下）时，必须将 T018 现有的双影子（legacy + block-final）架构收敛为**单一 Block-Final 影子组（Single Shadow Group）**。同时，适配不可修改的只读模拟器 [shadow_candidate_fillsim.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/shadow_candidate_fillsim.py)，在保证无节点写权限、无交易签名、无网络广播的前提下，实现精准、受控的前向影子观测。

明确执行准则：
1. **结论为负是可接受、甚至预期的结果，不得粉饰。** 所有裁决结论由实测判据变量动态拼装，绝不预设写死任何定性断言。
2. **禁止用形容词替代计算。** 任何对比必须紧跟实测数值与差值（如 $\Delta = \text{实测} - \text{阈值}$）；若无法折算则显式标注原因。
3. **判据退化自动识别与报告。** 样本数 $n$ 不足或分母接近 0 时，显式标记 `DEGENERATE` 并从综合判定中排除。

### 1.1 核心约束落实矩阵

| 约束项 | 设计与代码实现 | 校验状态 |
|---|---|---|
| **单引擎锁定** | 仅启动单个 `block-final` 物理引擎，使用 `nice -n 19` 调度，标签锁定为 `block-final` | 已验证 |
| **二进制锁定** | 固定锁定源码 SHA `9c6884f0f1c923ffa84c197da8913b9856125939`，路径 `/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow`，SHA256 `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab` | 已验证 |
| **输入范围限制** | 输入路径必须在 `/home/ubuntu/hotpath/t007_census_` 下，或允许基线 `/home/ubuntu/hotpath/t018_inputs_601901e86935`；5 个只读配置输入（watchlist, pool_whitelist, pair_persistence, plan_config, tax_cache）进行严格 SHA256 对账 | 已验证 |
| **无签名只读** | `--mode shadow`，绝对不包含 `--private-key` / `--signing-key` / `--send` / `--broadcast` / `--state-override` | 已验证 |
| **端点适配** | 引擎与模拟器 RPC 均指向 Loopback HTTP 18600，WebSocket 指向 WS 8548（只读） | 已验证 |
| **运行时长边界** | 引擎 `--duration-s 3900`，模拟器 `--duration-s 4300`，硬看门狗 `4800s`，启动就绪超时 `300s`，就绪后严格要求物理引擎存活时间 $\ge 3600.0\text{s}$ | 已验证 |
| **健康护栏（Guard）** | 本地循环 $\le 0.25\text{s}$ 检查 P4 标记与 Guard JSON。时间戳新鲜度严格要求 $\le 1.0\text{s}$（非 bool、有限数值）。严格核验 raw 指标与节点日志 | 已验证 |
| **双健康状态判据** | 支持 `ALIGNED_HEALTHY` 与短暂抖动 `TRANSIENT_LAG_HEALTHY`（允许 $0 < \text{wait} \le 1.0\text{s}$）。超过 $1.0\text{s}$ 持续滞后坚决拒绝 | 已验证 |
| **冻结模拟器兼容** | legacy 流作为空桩挂载，显式标记 `ADAPTER_EMPTY_NOT_MEASURED`，匹配 actual schema footer，排除出物理性能测试 | 已验证 |
| **进程与资源安全** | 仅终止自身所启动的子进程组（`os.killpg` SIGTERM $\to$ SIGKILL），写入 `COLLECTOR_STOP`，严禁全局删除或杀外部进程 | 已验证 |
| **完成校验与竞态审计** | 循环结束后再次对所有子进程 poll，必须全部真实返回码为 0，且实际存活窗口 $\ge 3600.0\text{s}$ | 已验证 |

---

## 2. 字段映射文档与严格 Fail-Closed 护栏体系

通过对实际 T069 采集的 [health.json](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T069_actual/health.json) 与 [health_samples.jsonl](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T069_actual/health_samples.jsonl) 的逆向对账，监督器建立全量强类型字段核验规则：

### 2.1 字段映射与判定阈值表

```
字段名称                                期望类型与取值约束                          失败判定（Fail-Closed 异常）
----------------------------------------------------------------------------------------------------------------------------------
timestamp_wall                         有限数值 (int/float, 非 bool)                GUARD_TIMESTAMP_IS_BOOLEAN / NOT_NUMERIC
                                       now - timestamp_wall <= 1.0s (快照上限)      GUARD_STALE_TIMESTAMP_...S_EXCEEDS_1.0S
healthy                                typed bool 严格等于 True                     GUARD_HEALTHY_FLAG_NOT_TRUE
fail_closed                            typed bool 严格等于 False                    GUARD_FAIL_CLOSED_FLAG_TRUE
p4_pause_detected                      typed bool 严格等于 False (不可缺失/不可为str) GUARD_UNKNOWN_MISSING_P4 / NOT_TYPED_BOOL / TRUE
p4_window_present                      存在时 typed bool 严格等于 False             GUARD_P4_WINDOW_PRESENT_EXPLICIT_TRUE
degeneration                           必须存在且为 dict                            GUARD_UNKNOWN_MISSING_DEGENERATION
degeneration.is_degenerate             typed bool 严格等于 False                    GUARD_IS_DEGENERATE_TRUE
degeneration.degenerate_reasons        必须为空列表 []                              GUARD_DEGENERATE_REASONS_NON_EMPTY
optional_node_log                      必须存在且为 dict                            GUARD_UNKNOWN_MISSING_OPTIONAL_NODE_LOG
optional_node_log.[configured,         必须存在且全部 typed bool 严格等于 True       GUARD_NODE_LOG_<FIELD>_NOT_EXACTLY_TRUE
  file_present, parsed, healthy]
optional_node_log.age_s                有限非负数值 0.0 <= age <= 20.0s             GUARD_NODE_LOG_AGE_OUT_OF_BOUNDS
optional_node_log.latest_line          必须包含合法 JSON summary 字符串             GUARD_NODE_LOG_LATEST_LINE_NOT_JSON_SUMMARY
  summary.source_error                 typed bool 严格等于 False                    GUARD_NODE_LOG_SOURCE_ERROR_NOT_FALSE
  summary.matched_lines                typed int 严格等于 0                         GUARD_NODE_LOG_MATCHED_LINES_NOT_INT_ZERO
  summary.sampled_lines                typed int >= 0                              GUARD_NODE_LOG_SAMPLE_COUNT_NOT_NONNEG_INT
  summary.observed_epoch               有限数值, now - epoch <= 20.0s               GUARD_NODE_LOG_OBSERVED_EPOCH_STALE
raw_metrics.feed_seq_number            typed int >= 0                              GUARD_INVALID_FEED_SEQ
raw_metrics.node_head_number           typed int >= 0                              GUARD_INVALID_NODE_HEAD
raw_metrics.feed_age_s                 有限非负数值 0.0 <= age <= 3.0s              GUARD_FEED_AGE_EXCEEDS_BOUND
raw_metrics.node_age_s                 有限非负数值 0.0 <= age <= 3.0s              GUARD_NODE_AGE_EXCEEDS_BOUND
raw_metrics.oldest_unreached_wait_s    有限非负数值 <= 1.0s (持续滞后上限)           GUARD_SUSTAINED_LAG_EXCEEDS_1S
```

### 2.2 状态判定规则（HEALTH RULE）

健康检查器严格支持两种且仅有两种合法健康状态：
1. **`ALIGNED_HEALTHY`（完全同步健康）**：
   - `head_gap_blocks <= 0`（节点区块高度领先或持平主序）；
   - `oldest_unreached_wait_s == 0.0`（无滞后等待时间）；
   - `oldest_unreached_head is None`（无未到达头部区块）。
2. **`TRANSIENT_LAG_HEALTHY`（短暂抖动健康）**：
   - 允许短暂网络或出块抖动，必须同时满足：
     - `head_gap_blocks > 0`（正向差值，节点暂时落后）；
     - $0.0 < \text{oldest\_unreached\_wait\_s} \le 1.0\text{s}$（等待时间处于暂态安全裕度内）；
     - `oldest_unreached_head is not None`（存在明确追踪的待到达区块编号）。
3. **Fail-Closed 拒绝条件**：
   - 若 $\text{oldest\_unreached\_wait\_s} > 1.0\text{s}$（持续滞后超过 1 秒），无论顶层 status 为何，一律判定违规停机抛出 `GUARD_SUSTAINED_LAG_EXCEEDS_1S`；
   - 负等待时间（$\text{wait} < 0.0$）或 NaN 异常抛出 `GUARD_NEGATIVE_OLDEST_UNREACHED_WAIT`；
   - `status="DEGENERATE"` 或其他非健康状态坚决拦截。

---

## 3. 冻结模拟器兼容与 Dummy Legacy 流隔离

### 3.1 兼容适配机制

只读冻结的 [shadow_candidate_fillsim.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/shadow_candidate_fillsim.py) 第 437 行强制要求输入流包含 `legacy` 与 `block-final` 两路。监督器通过注入桩实现零进程开销的纯文件适配：
1. `legacy/diag/shadow_candidates.jsonl`：0 字节空文件；
2. `legacy/diag/metrics.json`：写入：
   ```json
   {
     "shadow_candidate_observer": {
       "records_written": 0,
       "records_dropped": 0
     },
     "stream_adapter": "ADAPTER_EMPTY_NOT_MEASURED"
   }
   ```
3. `legacy.log`：写入符合 frozen parse observer 正则提取规则的尾部行：
   ```text
   [shadow-candidates] records_written=0 records_dropped=0 incomplete=false
   ```

### 3.2 物理度量隔离规则

- 在监督器输出结果 `supervisor_final.json` 中显式声明：
  ```json
  "stream_adapters": {
    "block-final": "MEASURED_PHYSICAL",
    "legacy": "ADAPTER_EMPTY_NOT_MEASURED"
  }
  ```
- **物理度量绝对隔离**：`legacy` 流仅作为接口适配器存在，不启动任何物理引擎进程，不消耗任何执行资源，完全排除出实验物理性能度量，绝不作为基线性能数据。物理实验测量有且仅有 `block-final` 这一组。
- 实验有效完成严格以物理引擎就绪且有效运行时间 $t_{\text{valid}} \ge 3600.0\text{s}$ 且所有实际子进程退出码均为 0 为准。严禁伪造真实数据。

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
    }
  ]
}
```

自测数值对账：
1. `single_engine_argv_nice19_shadow_no_send`：实测调度等级 `nice -n 19`，模式 `shadow`，报价模式 `block-final`，无任何签名及发送标记；
2. `finalsim_exit_2_rejected`：注入 `fillsim` 返回码 2，实测抛出异常 `fillsim_NONZERO_EXIT_2`，拦截成功；
3. `short_window_rejected`：注入存活时间 $3589.00\text{s}$，阈值 $3600.0\text{s}$，差值 $\Delta = -11.00\text{s}$，实测抛出异常拒绝；
4. `guard_fail_closed_criteria`：验证 `ALIGNED_HEALTHY`（$\text{gap} = -1 \le 0$）与 `TRANSIENT_LAG_HEALTHY`（$\text{wait} = 0.109\text{s} \le 1.0\text{s}$）放行，同时验证缺少 `p4_pause_detected`、缺少 `optional_node_log`、`feed_age_s = 1e9`、持续滞后 $1.05\text{s} > 1.0\text{s}$ 均被拦截；
5. `all_zero_children_accepted`：注入存活时间 $3603.0\text{s}$，阈值 $3600.0\text{s}$，差值 $\Delta = +3.0\text{s}$，全部子进程退出码为 0，实测通过。

### 5.2 独立单元测试套件（`test_t007_single_shadow_supervisor.py`）

执行命令：
```bash
pytest -v test_t007_single_shadow_supervisor.py
```
测试涵盖 12 项测试：
1. `test_config_validation`：验证输入路径必须在指定前缀下，且二进制哈希严格一致；
2. `test_dummy_legacy_adapter_empty_not_measured`：验证 dummy legacy 桩生成包含 `stream_adapter: ADAPTER_EMPTY_NOT_MEASURED`，且 `legacy.log` 包含 actual schema footer；
3. `test_finalsim_exit2_rejects`：真实注入子进程退出码 2，验证完成校验拒绝并抛出 `fillsim_NONZERO_EXIT_2`；
4. `test_guard_missing_and_invalid_fail_closed`：验证缺失、格式损坏、非字典 payload 的 fail-closed；
5. `test_guard_optional_node_log_fail_closed`：验证缺失节点日志、布尔标志非 True、年龄 $> 20.0\text{s}$、非 JSON summary、源错误为 True、匹配行数非 0、观察 epoch 滞后 $> 20.0\text{s}$ 均被拒绝；
6. `test_guard_raw_metrics_fail_closed`：验证缺失原始指标、`feed_age_s > 3.0s`（如 `1e9`）、`node_age_s > 3.0s`、负数等待时间、持续滞后 $> 1.0\text{s}$、完全对齐状态下存在缺口或非零等待均被拦截；
7. `test_guard_status_and_p4_fail_closed`：验证非受支持状态（`DEGENERATE`）、P4 标志为 True、缺失 `p4_pause_detected`、字符串布尔值 `'false'` 以及缺失 `degeneration` 均被拒绝；
8. `test_guard_timestamp_non_numeric_and_stale_fail_closed`：验证布尔值时间戳、字符串时间戳、无限时间戳以及陈旧时间戳（实际差值 $\Delta = +0.1\text{s}$ 超出 $1.0\text{s}$ 阈值）被拒绝；
9. `test_guard_transient_lag_healthy_rules`：验证 `TRANSIENT_LAG_HEALTHY` 具有正向缺口（$\text{gap} = 1$）、等待时间（$0.109\text{s} \le 1.0\text{s}$）、非空区块编号时正常放行；缺口 $\le 0$、等待时间 $= 0.0$ 或缺少未到达区块时被拒绝；
10. `test_rc0_and_complete_simulated_metadata_bounded_model`：运行完整有界仿真，子进程全 0 退出，生成完整的 `supervisor_final.json`，元数据完整；
11. `test_short_window_rejects`：注入有效存活时长不足 3600 秒（实际 $3599.5\text{s}$，阈值 $3600.0\text{s}$，差值 $\Delta = -0.5\text{s}$），验证校验器拒绝；
12. `test_single_engine_argv_nice19_shadow_and_no_send`：严格断言参数包含 `nice -n 19`、`--mode shadow`、`--quote-mode block-final`、RPC 端点 `18600`、WS 端点 `8548`，且绝对不含任何私钥、签名与发送参数。

测试执行汇总：
- 运行测试用例数：12 项
- 测试总耗时：1.28 秒
- 退出码：0（全部 PASSED）

---

## 6. 文件 SHA256 校验和

| 文件路径 | SHA256 校验和 |
|---|---|
| `ops/tri3/t007_single_shadow_supervisor.py` | `a741ac8a99bfe5dfe70507a0659b2bef293632d5a313546b724670f869469329` |
| `test_t007_single_shadow_supervisor.py` | `2c094fe95f9be9e82c03aabeae62d5647f1b109db7016ae648676b9330f77a9d` |
| `ops/tri3/T007_SINGLE_SHADOW_CN.md` | 由当前提交版本固化 |

二级小修：真实观察器round(wait,3)可能给瞬时正gap的等待0.0，允许0..1s并核未达head严格整数且高于node；>1s仍拒绝。freshness参数严格有限非bool且0..1s。
