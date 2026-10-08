# T-007 影子实验启动闭包安全审查报告 (SAFETY_REVIEW) - ATTEMPT 2

**审查阶段**：T-007 节点三级执行 Stage 准备第二次同级修正 (ATTEMPT 2，基 305a71db)  
**审查模式**：Mac 本地离线验证 (FOREGROUND_UNATTENDED_MAC_LOCAL)，零网络、零外部 RPC、零生产修改  
**状态标定**：`PREPARED_NOT_RUN` (严禁假称实测 60min 或实测收益)  
**自动化回归测试**：32 passed in 18.95s (落盘见 `docs/pytest.stdout.txt`)

---

## 1. 三大红线纪律遵循核验

| 红线编号 | 纪律要求 | 实现机制与核验结果 | 判定状态 |
| :--- | :--- | :--- | :--- |
| **规则 1** | **禁止预先写死结论句** | 所有分析器与判定模块 (`t007_shadow_expansion_analyzer.py`, `t007_shadow_expansion_probe.py`, `t007_own_stop.py`) 的结论句均由数值变量、差值百分比与退化标志动态格式化拼装。明确支持负结论（如未满 3600s 标定 `DURATION_BELOW_WINDOW`，差值直接展示）。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。 | **PASS (100% 动态拼装)** |
| **规则 2** | **禁止形容词替代计算** | 杜绝「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」等主观模糊修辞。所有比较必须输出实际测量值与阈值差（如 `disk_used_pct=42.15% <= 85.0%, diff=42.85%`；`age=0.25s <= 1.0s, diff=0.75s`；`valid=3590s < 3600s, diff=10.00s`）。做不出换算就写「无法折算，原因是 X」。 | **PASS (数值与差值完全量化)** |
| **规则 3** | **判据退化自主报告** | 当分母接近 0、某档 $n$ 过小、候选集为空或无观测样本时，显式标定 `DEGENERATE` 状态，并将其排除出总裁决，绝不混入有效结论。 | **PASS (自主捕获与剔除)** |

---

## 2. 第二次同级修正四大范围落实审计

### 2.1 范围 1：修 Health 校验 (Fail-Closed 强化)
1. **最大记录年龄 <= 1.0s**：`max_staleness_s = 1.0`（原首交 5.0s 彻底废除），超时 0.001s 即 fail-closed 拒不放行，并精确报告差值。
2. **严格拒绝任何未来时戳**：`timestamp_wall > wall_now` 立即以 `FAIL_CLOSED_FUTURE_TIMESTAMP` 拒绝，容忍度严格为 0.0s（废除原首交 1.0s 宽松容忍）。
3. **全局深度扫描 NaN / Inf**：递归检查 payload 内全部数值字段（顶层、`raw_metrics`、`log_guard` 等），发现任一 NaN 或 Inf 立即拒绝。
4. **字段缺失检查**：`mode`, `timestamp_wall`, `healthy`, `fail_closed`, `raw_metrics`, `log_guard`, `p4_pause_detected`, `feed_relative_lag` 缺一不可。
5. **不健康状态拦截**：`healthy is not True`、`fail_closed is not False`、`p4_pause_detected is not False` 均严格 fail-closed。
6. **log_guard 失效拦截**：`log_guard` 必须为 dict 且 `healthy is True`。
7. **Node Arrival Age 护栏**：`node_arrival_age_s > 1.0s` 拒绝并输出差值，`node_arrival_age_s < 0.0s` 负数异常拒绝。
8. **保留 nodeonly 完整 schema**：`mode == "NODE_ONLY_WITH_LOG_GUARD"`, `feed_relative_lag is None`，严格禁止官方 feed 探针，绝不将裸 RPC / getBlock 冒充健康。

### 2.2 范围 2：修有效采样计时 (两端验证与安全停机)
1. **采样检查周期 <= 0.5s**：主循环采样轮询间隔严格限制在 `<= 0.5s`（默认 0.2s，测试 0.05s），绝不再 15s 才查一次护栏。
2. **两端验证有效区间 (Two-Endpoint Verification)**：
   仅当小区间 $[t_{prev}, t_{curr}]$ 的两端（上一次护栏检查与本次护栏检查）均完全通过、且 Engine 真实到达 Ingest Readiness 时，实际物理耗时 $t_{curr} - t_{prev}$ 才计入有效时间。
3. **异常 Stop 并记录 Gap，不拼接伪连续**：
   若中间出现护栏异常，区间秒数绝不计入有效时间；立即调用 `stop_current_children` 精确终止本会话，记录 gap 并抛出异常退出，绝不将破碎离散区间拼凑伪装成连续 `>= 3600s`！
4. **根盘读取失败 Unknown 必须停止而非 0.0**：
   废除 `check_root_disk_usage` 异常时返回 `0.0` 的隐患实现；读取失败或 Unknown 时抛出 `ROOT_DISK_USAGE_UNKNOWN` 立即停止。
5. **根盘 > 85% 精确停 Own**：
   实际根盘使用率 `> 85.0%` 时触发 `ROOT_DISK_USAGE_GT_85` 并精确停止本会话子进程。
6. **所有 Node 新增目录必须在 `/data`**：
   工作基准重定位至 `/data/census_work/t007_shadow_expansion/stageprepare`，所有临时/运行/产物目录全部在 `/data` 下。

### 2.3 范围 3：接目前最终 Gate 999f729d 接口与多任务避让/复用
1. **Gate Commit 绑定**：
   默认绑定目前最终 Gate Commit SHA `999f729d14159937cb965a15f49011e9134763b7`，支持配置绑定父级最终接受 SHA 而非硬编码旧 SHA。
   已知 Gate `999f729d` 的 ps 扫描对 nitro 配置字符串存在误判，另三级正在窄修；配置已做好解耦绑定准备。
2. **18600 单 Gate 规则与多任务防冲突**：
   未来 T009 或其他任务占据 18600 时，本包严禁启动第二 Gate，严禁干扰其 Owner 进程！
   提供 `check_or_reuse_gate` 接口：若 18600 端口已被占用且验证为 fresh & healthy，本包显式复用该 18600 网关；若未就绪则排队等待，严禁制造端口冲突。
3. **T007 单 Engine 串行纪律**：
   同一时间节点最多仅 1 个 engine 运行，绑定 `nice -n 19`。Phase A 与 Phase B 顺序执行。
   A/B 两组仅输入范围差异（`watchlist.json` 3023池 vs `extended78_watchlist.json` 3101池），原 T018 命令行 flags、binary SHA (`8c5c52dc...`) 以及 pair_persistence SHA (`ccd34de3...`) 严格冻结不变。

### 2.4 范围 4：全套真实 Mock 测试与 Clean 交付
1. 包含针对四大范围的真实自动化测试：
   - `test_nodeonly_health_schema_good_and_bad_failclosed`
   - `test_disk_usage_unknown_stops_and_fails_closed`
   - `test_effective_sampling_two_endpoint_verification_and_gap_stop`
   - `test_gate_999f729d_interface_binding_and_reuse_no_competing_gate`
   - `test_exact_own_stop_on_root_disk_gt_85_without_touching_global_p4`
2. 全部 32 项自动化测试 100% 通过，落盘保存至 `docs/pytest.stdout.txt`。
3. 工作区保持干净，所有交付产物同步归档至外置盘 `B/T007_shadow_expansion/stageprepare_attempt2`。

---

## 3. 审查裁决

**裁决状态**：`SAFETY_VERIFIED_STAGE_READY_NOT_RUN`  
全部四大范围修正已完全实现并经过 32 项测试实测通过。交付状态严格标定为 `STAGE_PREPARED_NOT_RUN`，不假报 60min，等待下一节点执行授权。
