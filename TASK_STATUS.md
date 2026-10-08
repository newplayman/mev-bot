# T-007 影子实验工具链任务状态报告 (TASK_STATUS)

## 1. 任务背景与状态概览
- **任务编号**: T-007 (第二次尝试交付，保留第一次 commit `6a777023` 历史)
- **分支**: `r20/census-t007-shadowintegration`
- **交付状态**: **COMPLETED (已就绪，STOP 交付，等待下一级三级启动)**
- **前次失败根因与修正**:
  1. `t007_shadow_expansion_fillsim.py` main 仅打印后返回 0：已完整重构，最小 fork 继承 T018 真实采集循环与 simulate_one，接入 netmetrics 适配器提取 `trace_root_gas_used`；
  2. 监督器命令未显式传 18600 且脚本名不对齐：已显式传递 `--http-url http://127.0.0.1:18600`，对齐脚本名为 `t007_shadow_expansion_fillsim.py`，拦截裸 8547 端口；
  3. 节点 CPU 协调：由 dual concurrent 升级为 sequential 串行调度，Phase A 运行达标且完全退出后才启动 Phase B，确保节点同一时间最多 1 个 engine；
  4. 节点路径重定位：完全重定位至 `/data/census_work/...`，彻底清除 Mac 本地路径泄漏。

## 2. 五大 SCOPE 完成清单

- [x] **SCOPE 1**: 从 T018 真实 collector (`shadow_candidate_fillsim.py` SHA `0fe07719...`) 做最小 fork/adapter：
  - 完整继承 51KB 真实采集循环、candidate tail、WS 8548 newHeads、simulate_one (owner check + eth_call + debug_traceCall) 与 final footer 退出码审计；
  - 显式绑定 18600 只读网关，硬性拦截拒绝裸 8547 (`BARE_PORT_8547_REFUSED`)；
  - 接入 `t007_netmetrics_collector_adapter.py`，准确抽取 `trace_root_gas_used` 与费用上下文，支持 `--complement-pools` 标记。
- [x] **SCOPE 2**: 完善串行监督器 (`t007_shadow_expansion_supervisor.py`)：
  - 保证节点同一时间最多 1 个 engine，nice 19；
  - 输入重定位至 `/data/census_work/t007_shadow_expansion/`；
  - Fail-Closed 校验二进制 SHA (`8c5c52dc...`) 与输入文件 SHA；
  - 守门护栏全面生效：P4_WINDOW 停、RPC_PAUSE 停、根磁盘 >85% 停、gate lag > 1.0s 停；
  - 独立硬截止：单组有效 >= 3600s (启动与 bootstrap 不计)，单组硬截止 4800s，全实验硬截止 10800s，断联后自收尾。
- [x] **SCOPE 3**: A/B 范围实证与拓扑诊断 (`t007_shadow_expansion_inputs.py`)：
  - 实证核验：补集 736 池中仅 78 池解析出元数据 (明确 V4 bytes32 poolId 与 20 字节地址区别)，658 未解析明确标记未覆盖；
  - 税键缺口：78 个已解析池中 43 个缺失代币税键，单列未写全支持；
  - 保留 85 prior baseline 池；锁死所有 seed 参数与 block-final binary。
- [x] **SCOPE 4**: 真实集成回放测试 (`tests/test_t007_shadow_expansion.py`)：
  - 基于 T018 真实样本建立 Mock HTTP (18600) + Mock WS (8548) 回放；
  - 验证 Executed/Skipped/footer 完整写入与未知状态归类；
  - 验证监督器串行生命周期驱动与数据写入；
  - 全套 17 项测试通过，保持 `-p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all`，无删除操作。
- [x] **SCOPE 5**: 本地分支提交与外置交付包生成：
  - 外置归档目录：`B/ops/t2/census/T007_shadow_expansion/integration_attempt2/`；
  - 生成 `node_experiment_bundle.json`, `SAFETY_REVIEW.md`, `STAGE_AND_LAUNCH.md`, `delivery.json`；
  - analyzer 接入 netmetrics root gas 计算真实 net USD/h，未满 3600s 标定为 `NOT_RUN`。

## 3. 测试验证汇总 (Exit Code: 0)

```
============================= test session starts ==============================
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t010-t007shadowintegration
tests/test_t007_shadow_expansion.py::test_inputs_audit_and_difference_exact PASSED [  5%]
tests/test_t007_shadow_expansion.py::test_generate_node_experiment_bundle_no_mac_paths PASSED [ 11%]
tests/test_t007_shadow_expansion.py::test_supervisor_last_child_nonzero_rejected PASSED [ 17%]
tests/test_t007_shadow_expansion.py::test_supervisor_valid_duration_boundary_3599_and_3600 PASSED [ 23%]
tests/test_t007_shadow_expansion.py::test_supervisor_guardrail_p4_window PASSED [ 29%]
tests/test_t007_shadow_expansion.py::test_supervisor_guardrail_root_disk PASSED [ 35%]
tests/test_t007_shadow_expansion.py::test_supervisor_guardrail_bare_8547_rejected PASSED [ 41%]
tests/test_t007_shadow_expansion.py::test_supervisor_fail_closed_on_input_sha_change PASSED [ 47%]
tests/test_t007_shadow_expansion.py::test_fillsim_cli_bare_8547_rejected PASSED [ 52%]
tests/test_t007_shadow_expansion.py::test_fillsim_cli_command_rejection_of_8547 PASSED [ 58%]
tests/test_t007_shadow_expansion.py::test_fillsim_cli_command_rejection_of_3599s PASSED [ 64%]
tests/test_t007_shadow_expansion.py::test_fillsim_schema_replay_events_with_root_gas PASSED [ 70%]
tests/test_t007_shadow_expansion.py::test_fillsim_classifications_on_anomalies PASSED [ 76%]
tests/test_t007_shadow_expansion.py::test_supervisor_command_level_sequential_execution_mock_engine PASSED [ 82%]
tests/test_t007_shadow_expansion.py::test_analyzer_dynamic_assembled_verdicts_and_negative_acceptance PASSED [ 88%]
tests/test_t007_shadow_expansion.py::test_preflight_probe_mock PASSED    [ 94%]
tests/test_t007_shadow_expansion.py::test_fillsim_real_mock_http_ws_drain_and_footer PASSED [100%]
============================= 17 passed in 12.39s ==============================
```

## 4. 产物 SHA256 清单

| 路径 | SHA256 |
|---|---|
| `tools/chain_census/t007_shadow_expansion_fillsim.py` | `df18acc1e57be4daa9a7234ec5beafbcede8e6a34ad22c6c7800f3a36294499e` |
| `tools/chain_census/t007_shadow_expansion_supervisor.py` | `7c91779d204a6dbdcc8310d4390041593260366399d9f5d45e70086fa50bdf43` |
| `tools/chain_census/t007_shadow_expansion_analyzer.py` | `2150a75f40c1780f168f55f5f48961540667f7dbfb3150f2e00048c8091bf99f` |
| `tools/chain_census/t007_shadow_expansion_inputs.py` | `ce945492f76631aa59369eca8ade1f6b6c4e99da82df9f433ef676839e377fec` |
| `tools/chain_census/t007_shadow_expansion_probe.py` | `510125d868818392a24190ff8d32fad27295c0dce8090bdb5265b56f8b87caf6` |
| `tools/chain_census/t007_netmetrics_collector_adapter.py` | `2598ec012d726aad5df4e3b009fbd706bc751f59da8a6023229cd2f014c6b935` |
| `tests/test_t007_shadow_expansion.py` | `416692e023ad7db5d307048a6385f10429c20a9e881e62f57e7043cb5d8a2f6e` |
| `docs/SAFETY_REVIEW.md` | `297310b826bb691ee3bb4041938cf7507556efe16544787970ef74876359fd92` |
| `docs/STAGE_AND_LAUNCH.md` | `fc7fc3a549dd34358e886cc7b6b5bca224aa2116f2d658d85d6f93ce4f87f90d` |
| `delivery.json` | 见仓库根目录及外置目录 `integration_attempt2/delivery.json` |
