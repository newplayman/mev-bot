# [DONE] T-009 新三小时窗独立合同准备（第二轮 Attempt 2）

## 1. 结论与判定汇总（判据变量拼装，无形容词，结论为负与未知严格保留）

- **任务定位与执行角色**：Mac 本地离线环境，三级执行器 `gemini-3.8-flash-medium`，执行 Attempt 2 独立合同准备、全闭包校验、时限与隔离规则升级。
- **候选准入判定状态**：
  - `candidate`: `true`
  - `accepted`: `false`
  - `live_admissible`: `false`
  - `node_action_permitted`: `false`
  - `node_runs_count`: `0`
  - `global_stop_asserted`: `true`
  - `unfreeze_round_status`: `"ROUND_3_NO_GO"`
- **准源闭包与父批准裁决**：
  - 历史基线 Commit `781c0f8f5e3a00720fb91b7b6718aa68fd93ae2a`：历史包中 `tools/chain_census/t009_nodeactivate_owner.py` 包含 `CENSUS_CONTROLLED_CLOCK_EPOCH`，属已拒验基线，严禁宣称准源。
  - 参考未来 Pipeline 候选 Commit `7d8ef5e67002c50da8cca6f1c7f1888c4997f64e`：当前仅完成了父有限时钟测试校验，**缺失实际父准入材料**（`parent_approval: null`）。
  - 启动闭包准入判定：`parent_approval_status: "NO_PARENT_APPROVAL_MATERIAL_PRESENT"`，判定为 `NOT_APPROVED`；准备器坚决拒签 `accepted: true`。
- **Feed 状态与归因指标**：
  - `feed_mode`: `"DELAYED_FEED_ONLY"`（事件时间：`2026-10-09T00:16:00Z`，对应 Unix 时间戳 `1791504960.0 s`）。
  - `feed_lag_ms`: `500 ms`。
  - `feed_lag_source`: `"USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"`。
  - `official_feed_restore_status`: `"UNKNOWN"`。
  - 本机 WebSocket fresh 不证明抢块或主 feed 恢复；真实早于 Fill 时序与净 EV 证明缺失，判定保持 `"UNKNOWN"`。
  - 无法折算回调实际 Gas 消耗与税率，原因是缺少链上动态调用跟踪记录与实测数据，保持 `"UNKNOWN"`。
  - 严禁拼接旧 86 min 历史窗口数据，严禁混合 pre-delay 记录。
- **节点执行与预飞证据判定**：
  - 本次任务未触碰节点，未运行节点脚本，未提供新鲜节点预飞原件输入；
  - 预飞判定：`preflight_status: "NOT_RUN"`，节点健康判定：`node_health: "UNKNOWN"`（严禁虚构健康或空闲状态）。
  - 真实 P4 出现触发全局 STOP 且不恢复。

## 2. 证据路径与交付清单

交付目录位于外置盘：
`B/ops/t2/census/T009_shadowfill/newwindow_contract_agy2/`
（完整绝对路径：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/newwindow_contract_agy2`）

交付产物清单：
1. `candidate_newwindow_contract.json`：离线候选合同规约（包含 5 进程绑定元组、路径防逃逸要求、时限预算核算、Feed 归因与时期隔离标准）。
2. `candidate_source_manifest.json`：全 17 文件启动闭包哈希核验与 envclock 静态审计清单。
3. `DELIVERY_MANIFEST.json`：交付清单、Git 元数据与测试结果汇总。
4. `t009_newwindow_contract_bundle.tar.gz`：交付归档包。
5. `tests.stdout.txt`：17 项离线对抗测试完整标准输出。
6. `package/`：工具与测试用例的解压目录。
7. `REPORT-T009-NEWWINDOW-CONTRACT.md`：本报告原件。

工作树源码与测试路径：
- 离线合同准备器：`tools/chain_census/t009_newwindow_contract_preparer.py`
- 交付包构建脚本：`tools/chain_census/build_newwindow_contract_delivery.py`
- 离线对抗测试用例：`tests/test_t009_newwindow_contract.py`

## 3. 数值计算与预算核算（纯数值与差值，无形容词）

1. **持续影子窗预算指标核算**：
   - 持续 Durability 窗口最小要求：`10800.0 s`（整 3 小时）。
   - 预飞准备预算（Gate prep）：`180.0 s`。
   - 运行后清理余量（Post cleanup）：`120.0 s`。
   - 总运行预算硬指标要求：`10800.0 + 180.0 + 120.0 = 11100.0 s`。
   - 允许借用 Walltime 或 Fsync 截断借时：`False`。
   - 提案预算：`11100.0 s`，预算差值：`11100.0 - 11100.0 = 0.0 s`（差值 = 0.0s，达标）。
2. **硬时限与授权窗口要求**：
   - 必须通过明确合同字段：`not_before`、`start`、`hard_deadline`、`start_authorization_expires`。
   - 比较基准：直接采用 Python 原生未篡改 `time.time()`，严禁从 `os.environ` 读取生产时钟。
   - 硬截止期余量要求：`hard_deadline - max(now, start) >= 11100.0 s`。
   - 若有效窗口余量 `< 11100.0 s`，按差值 `11100.0 - 余量` 报告赤字并拒验。
   - 若 `now > start_authorization_expires`，按差值 `now - start_authorization_expires` 报告过期赤字并拒验。
3. **退化判据（DEGENERATE）核验**：
   - 当任何时间戳出现 `NaN`、`Infinity`、负值（`<= 0.0`），或样本记录列表长度为 `0` 时，准备器显式标记为 `DEGENERATE`，并排除出总判，不混入决策。
4. **全 5 进程绑定元组与多维健康阈值指标**：
   - 绑定角色全集：`owner`、`launcher`、`gate`、`health`、`log`。
   - 观测绑定元组全集：`(pid, startticks, boot_id, exe, cwd, argv, source_sha256)`。
   - 历史 PID 碰撞数：必须 `= 0`。
   - 进程间 `boot_id` 不一致数：必须 `= 0`。
   - 真实观测健康时效：`health_age_seconds <= 1.0 s`（超期差值 `health_age - 1.0 > 0` 立即拒验）。
   - 真实观测消费延迟：`consumer_lag_seconds <= 2.0 s`（超期差值 `consumer_lag - 2.0 > 0` 立即拒验）。
   - 观测时钟漂移阈值：`abs(observed_clock - current_now) <= 5.0 s`。
   - 磁盘分区上限：根分区 `< 85.0%`，`/data` 分区 `< 85.0%`。
   - 端口独占：`port 18600` 必须为 owner 独占。
   - P4 标记：必须为 `False`。
5. **路径隔离指标**：
   - 根路径规范化：严格等于或属于 `/data/census_work/` 子目录。
   - 相对逃逸判定：包含 `..` 计数 `= 0`。
   - 历史运行路径碰撞：与已知历史目录（`KNOWN_HISTORICAL_RUN_DIRS`）碰撞数 `= 0`。
   - 规划独立路径：`/data/census_work/t009_shadowfill_run_newwindow_retry`。
6. **样本时期隔离指标**：
   - 缺 sample 状态：显式报告 `status: "UNKNOWN"`, `records_evaluated: 0`，严禁假造 `record_count: 1`。
   - 事件时间锚点：`1791504960.0 s`。若记录时间戳 `< 1791504960.0 s`，计算差值并拒验。
   - 混入历史 86min 标识计数：必须 `= 0`。

## 4. 离线对抗测试执行结果（17 项全 PASS）

测试命令：
`pytest tests/test_t009_newwindow_contract.py -v --basetemp=/Volumes/My Passport/Local-Migrations/codex-t2/tmp/pytest_t009_contract_delivery_retry -o cache_dir=/Volumes/My Passport/Local-Migrations/codex-t2/cache/pytest_cache_contract_delivery_retry -p no:cacheprovider`

执行环境：
- Python: `3.13.2`
- Pytest: `8.1.1`
- 运行耗时：`0.08 s`
- 退出码：`0`（17 passed in 0.08s）

测试输出清单与覆盖明细：
1. `test_envclock_backdating_in_source_rejected`: 验证源码中包含 `CENSUS_CONTROLLED_CLOCK_EPOCH` 拒验。
2. `test_envclock_clean_source_accepted`: 验证原生 `time.time()` 干净代码通过。
3. `test_closure_file_mutation_and_missing_rejected`: 验证闭包文件缺失与 SHA 变异拒验。
4. `test_parent_approval_missing_yields_not_approved`: 验证缺失真实父准入材料返回 `NOT_APPROVED`。
5. `test_path_escaping_and_collision_rejected`: 验证 `../../` 路径逃逸与历史运行目录碰撞拒验。
6. `test_timing_deadline_insufficient_or_expired_rejected`: 验证硬截止期可用余量不足 11100s 或授权过期拒验。
7. `test_timing_degenerate_nan_inf_negative`: 验证 NaN/Infinity/负值时间戳显式输出 `DEGENERATE`。
8. `test_preflight_missing_yields_not_run_and_unknown`: 验证无节点预飞输入返回 `NOT_RUN` 与 `UNKNOWN`。
9. `test_stale_pid_reuse_rejected`: 验证 5 进程中存在历史 PID 碰撞时拒验。
10. `test_5_process_binding_missing_role_or_tuple`: 验证 5 进程缺角色（如缺 log）或缺元组字段时拒验。
11. `test_boot_id_mutation_or_drift_rejected`: 验证进程间 boot_id 不一致或漂移拒验。
12. `test_health_age_expired_despite_marker_one`: 验证即使标记为 1，但 `health_age > 1.0s` 判定失效。
13. `test_consumer_lag_exceeded_despite_count_valid`: 验证即使消费计数合规，但 `consumer_lag = 3.0s > 2.0s` 判定失效。
14. `test_non_finite_or_high_disk_usage_rejected`: 验证磁盘率为 Infinity 或 `>= 85.0%` 拒验。
15. `test_empty_sample_yields_unknown_null_no_dummy_dn1`: 验证空样本返回 `UNKNOWN`，不注入任何虚假记录。
16. `test_period_isolation_rejects_pre_event_and_86min_stitching`: 验证混入早于事件时间戳或旧 86min 记录拒验。
17. `test_candidate_contract_generation_discipline`: 验证候选规约严格保持 `accepted: false`, `candidate: true`, `node0`, `STOP`。

## 5. 未决、依赖与工程风险披露

1. **父准入材料真实依赖**：
   - 依赖父分支正式签发对 7d8（或后续修复包）的全闭包准入签名与授权凭据；当前保持 `NOT_APPROVED`。
2. **节点真实预飞依赖**：
   - 依赖后续获得实盘主脑授权后，在节点上执行真实预飞获取真实的 5 进程 PID/ticks/boot 凭证，在此之前保持 `NOT_RUN` / `UNKNOWN`。
3. **真实 3 小时连续运行依赖**：
   - 至今尚未完成连续 `>= 10800 s` 的无混合独立影子窗采集，真实收益与成交率保持不可知。
4. **全局纪律恪守**：
   - 全程在 Mac 唯一 worktree 离线运行，未连接节点，未调用 RPC，未触碰密钥资金，未创建本地 EVM。全局状态严格保持 `STOP`。
