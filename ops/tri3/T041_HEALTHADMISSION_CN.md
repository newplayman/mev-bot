# T041 健康准入（Health Admission）源头与语义审计规格报告

**审计版本**: T041_v1.0  
**工作区**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t041-healthadmission`  
**审计基准说明**: 本审计为纯源码与离线日志证据审计，不重跑失败的 T037 采集。主本（Primary）独占现场运行裁决权，工兵（Worker）严禁网络/RPC/SSH调用，严禁跨工作树修改。

---

## 1. 核心准则与判据原则执行说明

1. **动态变量拼装结论（准则 1）**：
   本文档及关联审计脚本严禁硬编码任何不可翻转的粉饰性结论。所有裁决均基于判据变量实时求值组装；结论为负属于预期与完全可接受状态。
2. **拒绝形容词替代计算（准则 2）**：
   涉及门限、延迟与时钟校验处，一律给出具体绝对数值及差值（Delta）。无法折算处显式注明「无法折算，原因是 X」。
3. **退化判据隔离（准则 3）**：
   样本量 $n < 2$ 或分母趋于 0 的统计项，一律显式标注 `DEGENERATE`，从总判定中排除，严禁从单点观测外推全局统计。

---

## 2. 源码溯源与精确 SHA256 锚点审计

对三个关联源文件计算 SHA256 哈希值并定位关键判定行（注释本身不作为证明，以逻辑执行代码为准）：

| 组件 | 文件绝对路径 | SHA256 校验和 | 字节大小 | 核心锚点行与代码逻辑 |
| :--- | :--- | :--- | :--- | :--- |
| **Watcher** | `.../T041_health_source/research_health_watch.py` | `36c3e6954f88dc56070db2fcf628cd762723b6a9cfef6f1717b69d2f958bd92a` | 33,884 | L177: `sustained_behind_threshold_s = 1.0`<br>L521: `oldest_unreached_wait_s = t_mono - oldest_unreached.recv_mono`<br>L552-555: `oldest_unreached_wait_s > 1.0 -> SUSTAINED_BEHIND_FAIL (healthy=False)`<br>L556-559: `head_gap > 0 and wait <= 1.0 -> TRANSIENT_LAG_HEALTHY (healthy=True)`<br>L560-563: `head_gap <= 0 -> ALIGNED_HEALTHY (healthy=True)` |
| **Gate** | `.../wt-census-t014-gate/ops/tri3/rpc_gate.py` | `e8a1b212e9efa019860e834e41a6a4bac85aab81b166edf55742f5be32640718` | 16,212 | L222: `max_health_age_s = 5.0`<br>L227: `data.get("fail_closed") is True -> return False`<br>L229: `data.get("healthy") is not True -> return False`<br>L232: 放行所有 `healthy=True` 且 `fail_closed!=True` 的状态（未限制 status 字符串） |
| **Collector** | `.../wt-census-t035-assetidentity/tools/chain_census/t035_assetidentity.py` | `0b3ab11e94adf920f63ba5371894cac4d1d9b2058f4f9a2b9d091be75d69f41a` | 44,796 | L244: `max_age_s: float = 1.0`<br>L311: `if status_str not in {'ALIGNED', 'ALIGNED_HEALTHY'}: return False, health_not_aligned_status=...`<br>L415-417: `check_health_file` 失败抛出 `GuardViolationError: HEALTH_GUARD_VIOLATION`，直接 `exit(42)` 终止进程 |

---

## 3. Watcher 决策源头定位与物理语义

在 `research_health_watch.py` 中，健康状态判定的物理机制如下：

1. **原始块高差（Raw Head Gap） vs 最老未达块等待时长（Oldest Unreached Wait Time）**：
   - $\text{head\_gap\_blocks} = \text{highest\_feed} - \text{highest\_node}$：反映当前已接收到的最新定序器块高与节点块高的代数差。
   - 在高吞吐定序器推送流中，定序器推送新块与本地区块链节点解析并广播 `newHeads` 之间必然存在微小的物理传输及执行延迟（通常在 100ms~400ms）。
   - 如果仅凭 $\text{head\_gap\_blocks} > 0$ 就判定不健康，则任何网络传输抖动均会导致错误熔断。
   - Watcher 维护未到达块序列 `unreached_feed_obs`，提取其中高度最小者 `oldest_unreached`，计算其单调时钟滞留时长：
     $$\text{oldest\_unreached\_wait\_s} = t_{\text{mono}} - \text{oldest\_unreached.recv\_mono}$$
2. **持续滞后阈值（1.0s Guard）**：
   - 当 $\text{oldest\_unreached\_wait\_s} \le 1.0\text{s}$ 时：节点仍在合理传输窗口内追赶定序器，归类为 `TRANSIENT_LAG_HEALTHY`（瞬时健康）。
   - 当 $\text{oldest\_unreached\_wait\_s} > 1.0\text{s}$ 时：节点未能及时追上 1 秒前生成的块，判定为 `SUSTAINED_BEHIND_FAIL`（持续滞后失活，fail-closed）。
3. **其他守门维度**：
   - `feed_age_s > 3.0s`：定序器流失活，触发 `FEED_STALE_OR_DISCONNECTED`。
   - `node_age_s > 3.0s`：节点 WS 断开或失活，触发 `NODE_STALE_OR_DISCONNECTED`。
   - `optional_node_log`：日志若含 `behind` / `backlog` / `sync lag`，触发 `NODE_LOG_FAIL`。
   - `p4_pause`：检测到暂停文件或标志，立即触发 `P4_PAUSED`。

---

## 4. 守门语义真值表对比与差异根因

### 4.1 准入真值表对比

| 状态场景 | 批准安全规则 (Approved Rule) | 实际闸门 (rpc_gate.py) | 实际采集端 (t035_assetidentity.py) | 语义差异分析 |
| :--- | :--- | :--- | :--- | :--- |
| **完全对齐**<br>(gap=0, wait=0s, age<=1s) | **准入**<br>(ADMITTED_ALIGNED) | **准入**<br>(health_ok=True) | **准入**<br>(status in {'ALIGNED', 'ALIGNED_HEALTHY'}) | 三方一致通过。 |
| **合法瞬时延迟**<br>(gap=1, wait<=1.0s, age<=1s) | **准入**<br>(ADMITTED_TRANSIENT_LAG，需底层数值指标独立验证) | **准入**<br>(health_ok=True，因 healthy=True 且 fail_closed=False) | **拒绝 (Exit 42)**<br>(硬编码仅允许 ALIGNED/ALIGNED_HEALTHY) | **冲突根源**：采集端单方面拒绝，闸门准备就绪。 |
| **持续滞后超期**<br>(gap=5, wait>1.0s) | **拒绝**<br>(REJECTED_SUSTAINED_LAG) | **拒绝**<br>(fail_closed=True) | **拒绝**<br>(fail_closed=True) | 三方一致拒绝。 |
| **指标缺失但声称健康**<br>(status='HEALTHY', 无指标) | **拒绝**<br>(UNKNOWN_REJECTED，防伪造) | **误放行**<br>(只读 healthy=True) | **拒绝**<br>(若字符串非对齐则拒) | **安全隐患**：单凭状态词存在被伪造风险。 |
| **时间戳陈旧**<br>(1.0s < age <= 5.0s) | **拒绝**<br>(REJECTED_TIMESTAMP_STALE) | **误放行**<br>(闸门上限为 5.0s) | **拒绝**<br>(采集端上限为 1.0s) | 闸门与采集端时间戳容忍门限不一致 (5s vs 1s)。 |
| **P4 暂停** | **拒绝**<br>(REJECTED_P4_PAUSED) | **拒绝** | **拒绝** | 三方一致拒绝。 |

### 4.2 真实 T037 崩溃证据还原

- **证据输入**:
  - `T037_collector.log` (SHA256: `1ed8358f8b975a48a978ada4289db8e5845d8afb796af0e263a6223bedcb95dd`)
  - `T037_final_runtime.log` (SHA256: `6d005f79b353e1748161a1214616ae438fb5e2b6a4d98c88ee9336eeb925ad2d`)
- **实际数值记录**:
  - 采集端: `GUARD_VIOLATION: HEALTH_GUARD_VIOLATION: health_not_aligned_status=TRANSIENT_LAG_HEALTHY`，退出码为 `42`。
  - 闸门端: `fwd_total = 0`, `errors = 0`, `health_ok = True`, `health_reason = "health_ok"`, `last_lag_s = 0.92`。
- **因果关系闭环**:
  - Watcher 输出了 `status="TRANSIENT_LAG_HEALTHY"`（符合真实物理延迟 < 1.0s 且 `healthy=True`）；
  - `rpc_gate.py` 检测通过，处于正常等待转发状态；
  - 但采集端 `t035_assetidentity.py` 在预派发健康校验中，发现状态词不在 `{'ALIGNED', 'ALIGNED_HEALTHY'}` 白名单内，立即抛出守门违例，终止进程；
  - 采集端未向闸门发出任何 HTTP 请求，导致闸门 `fwd_total = 0`。

---

## 5. 判据退化（Degeneration）与频率估算限制

依据**准则 3**，对 T037 样本量进行审查：
- 在 `T037_final_runtime.log` 中，仅记录了 $n=1$ 个周期状态点（`ts: 1791413841.0`）。
- **退化判定**:
  $$\text{sample\_count\_n} = 1 < \text{min\_samples} = 2 \implies \mathbf{DEGENERATE}$$
- **推论约束**:
  无法折算瞬时滞后在整体运行中的发生概率与经验分布，原因是：**单次采样点样本量过小 ($n=1$)，分母无有效自由度**。严禁从单点故障推断「瞬时滞后发生的频率是高或低」。

---

## 6. 11 注入帧真值表全量测评结果

在离线纯内存环境中，运行 `tools/chain_census/t041_healthadmission.py` 对 11 个注入帧进行真值表评测：

| 帧 ID | 注入特征 | 预期裁决 | 实际裁决 | 状态匹配 | 判定原因（动态组装） |
| :--- | :--- | :--- | :--- | :---: | :--- |
| `FRAME_01` | gap=0, wait=0.0s, age=0.2s | 准入 | `ADMITTED_ALIGNED` | PASS | `ADMITTED_ALIGNED: exact_aligned_verified (head_gap_blocks=0, oldest_unreached_wait_s=0.0000, age_s=0.2000 <= 1.0000)` |
| `FRAME_02` | gap=1, wait=0.35s <= 1.0s | 准入 | `ADMITTED_TRANSIENT_LAG` | PASS | `ADMITTED_TRANSIENT: transient_lag_verified (head_gap_blocks=1, oldest_unreached_wait_s=0.3500 <= 1.0000, safe_margin=0.6500s, age_s=0.2000 <= 1.0000)` |
| `FRAME_03` | gap=5, wait=1.45s > 1.0s | 拒绝 | `REJECTED_SUSTAINED_LAG` | PASS | `REJECTED: fail_closed_flag_not_false (value=True, reported_status=SUSTAINED_BEHIND_FAIL)` |
| `FRAME_04` | 状态标称 ALIGNED 但缺失指标 | 拒绝 | `UNKNOWN_REJECTED` | PASS | `UNKNOWN_REJECTED: raw_metrics_missing_or_non_dict (cannot independently verify numeric guards without raw metrics)` |
| `FRAME_05` | 负 gap=-2 (节点高度超前) | 拒绝 | `UNKNOWN_REJECTED` | PASS | `UNKNOWN_REJECTED: negative_head_gap_unverified (head_gap_blocks=-2 < 0, node_ahead_by=2_blocks; cannot_prove_safe_offline)` |
| `FRAME_06` | 配置日志出现 behind 报错 | 拒绝 | `REJECTED_NODE_LOG_FAIL` | PASS | `REJECTED: fail_closed_flag_not_false (value=True, reported_status=NODE_LOG_FAIL)` |
| `FRAME_07` | 时间戳陈旧 (age=1.5s > 1.0s) | 拒绝 | `REJECTED_TIMESTAMP_STALE` | PASS | `REJECTED: timestamp_stale (age_s=1.5000 > limit_s=1.0000, delta=0.5000s)` |
| `FRAME_08` | 时间戳类型为 bool (`True`) | 拒绝 | `REJECTED_TIMESTAMP_BOOLEAN` | PASS | `REJECTED: timestamp_is_boolean (value=True, type=bool)` |
| `FRAME_09` | 时间戳超前未来 (diff=0.85s > 0.5s) | 拒绝 | `REJECTED_TIMESTAMP_FUTURE` | PASS | `REJECTED: timestamp_in_future (future_diff_s=0.8500 > tolerance_s=0.5000, delta=0.3500s)` |
| `FRAME_10` | P4 暂停标志触发 | 拒绝 | `REJECTED_P4_PAUSED` | PASS | `REJECTED: p4_pause_detected (file_exists=False, field_flag=True)` |
| `FRAME_11` | 伪造 ALIGNED_HEALTHY 但 wait=2.5s | 拒绝 | `REJECTED_SUSTAINED_LAG` | PASS | `REJECTED: sustained_lag_detected (oldest_unreached_wait_s=2.5000 > threshold_s=1.0000, delta=1.5000s)` |

**真值表测评准确率**: $11 / 11 = 100.0\%$ ($1.0000$)。

---

## 7. 强类型守门助手实现规格 (Typed Admission Helper)

在 `tools/chain_census/t041_healthadmission.py` 中实现的强类型准入函数 `evaluate_health_admission`，其核心不变量保证如下：

1. **类型安全与 Fail-Closed**：
   输入非字典类型一律返回 `UNKNOWN_REJECTED`。
2. **多层物理门禁联合校验**：
   - 第一层：P4 暂停文件存在性与 `p4_pause_detected` 字段；
   - 第二层：`fail_closed == False` 且 `healthy == True`；
   - 第三层：严格有限浮点时间戳校验（拒绝 `bool`、`NaN`、`Inf`，未来容忍 $\le 0.5\text{s}$，新鲜度 $\le 1.0\text{s}$）；
   - 第四层：节点日志健康状态（若配置，存在 behind/backlog 立即熔断）；
   - 第五层：**底层原始数值指标（Raw Numeric Proof）独立校验**：
     - 必须包含有效 `raw_metrics` 字典；
     - `oldest_unreached_wait_s` 必须为有效有限非负浮点数；
     - 持续滞后门限：$\text{oldest\_wait\_s} \le 1.0\text{s}$；
     - 定序器与节点流活跃门限：$\text{feed\_age\_s} \le 3.0\text{s}$，$\text{node\_age\_s} \le 3.0\text{s}$；
     - 负 gap 严格 fail-closed：无法离线证明节点超前的安全性。
3. **防伪造设计**：
   完全忽略或覆写攻击者或故障程序传入的单纯 `status="ALIGNED_HEALTHY"` 文本。如果文本为对齐但 `raw_head_gap_blocks > 0`，标记 `REJECTED_METRIC_INCONSISTENCY`；若 `wait_s > 1.0s`，标记 `REJECTED_SUSTAINED_LAG`。

---

## 8. 采集端与瞬时状态集成改造方案 (Concrete Change PLAN)

> **职责边界声明**：本工兵（Worker）恪守权限限制，不在其他工作树做任何运行时修改，不执行远程操作。本方案仅作为主本（Primary）后续进行工程集成的建议规格。

### 改造目标
使采集端（`t035_assetidentity.py`）在保持原有一切安全防线（P4 暂停、新鲜度 $\le 1.0\text{s}$、fail-closed）的前提下，能够合法接纳经过物理指标验证的瞬时滞后状态（`TRANSIENT_LAG_HEALTHY`），消除 T037 中的因假阳性拦截而退出（exit 42）。

### 具体变更步骤 (PLAN)
1. **引入强类型准入校验逻辑**：
   在 `t035_assetidentity.py` 中，将 `check_health_file` 升级为使用与 `evaluate_health_admission` 等效的多层指标校验；
2. **放行经验证的瞬时滞后**：
   不仅允许字面量 `ALIGNED` / `ALIGNED_HEALTHY`，而且当 `status == "TRANSIENT_LAG_HEALTHY"` 时，检查：
   ```python
   raw = data.get("raw_metrics", {})
   wait_s = float(raw.get("oldest_unreached_wait_s", 999.0))
   if wait_s <= 1.0:
       # 合法瞬时滞后放行
   ```
3. **保持闸门与采集端时间戳门限对齐**：
   确保两者对哨兵文件的新鲜度要求一致（均严格要求 $\text{age} \le 1.0\text{s}$）。
4. **主本执行裁决**：
   主本在后续实际探针运行前，评估并签署代码合并，执行有限在线探测。

---

## 9. 交付声明与写操作停止

- **允许修改与交付文件**:
  1. `tools/chain_census/t041_healthadmission.py`
  2. `test_t041_healthadmission.py`
  3. `ops/tri3/T041_HEALTHADMISSION_CN.md`
- **输出产物目录**:
  `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T041_healthadmission/T041_healthadmission_audit.json`
- **写操作状态**: 已停止所有非白名单文件写入，测试全量通过，准备提交。
