# [DONE] T009 终态影子 EV 汇总准备 (PREPARE ONLY)

## 1. 任务概况与执行边界
- **任务目标**：为 T009 当前采集器 (`tools/chain_census/t009_shadowfiller.py`) 现行真实 schema 准备标准库流式终态收益摘要 helper (`tools/chain_census/t009_terminal_ev_summary.py`)，配套严格 fail-closed 测试用例、纯源码运行时打包及清单校验工具。
- **环境与分支**：
  - 本地 Mac 独立 worktree：`wt-census-t010-t009terminalevprepare_retry`
  - 独立工作分支：`r20/census-t009-terminalev-prepare1-retry`
  - 基线提交 (Base Commit)：`507e7690a8015534ffad58e56f1e3156eee97f18`
  - 当前提交 (Worktree Tip)：`3f35b5a6cdaf343fbdd00a80509f7fe8b6d8a59b` (准备完毕待 amend 封包)
- **红线与安全约束执行**：
  - **网络与节点动作**：0 SSH、0 RPC、0 节点读写、0 进程控制、0 依赖安装 (no pip/cargo)。当前主 T009 采集器与守护进程保持独立运行，未施加任何干扰。
  - **授权与运行状态**：本批次仅为准备 (PREPARE)，运行未获父进程批准。标记状态严格保持 `accepted=false`，`runtime_started=false`，`node_actions_count=0`。
  - **现有代码保护**：未修改现有 collector (`t009_shadowfiller.py`)、owner (`t009_nodeactivate_owner.py`) 与 gate 脚本。

---

## 2. 身份与原件哈希确证
- **运行目录绑定 (Exact Run Binding)**：
  - Run ID: `T009_backpressure_20261008T211100Z`
  - Run Root: `/data/census_work/T009_backpressure_20261008T211100Z/run`
  - Source Root: `/data/census_work/T009_backpressure_20261008T211100Z/src_ownerbudget_luna1/package`
- **源码 SHA256 确证**：
  - Collector 源码 (`t009_shadowfiller.py`): `1e7140eff51f6becae64e1ef3be2eac9dc086c51463ce8b5c9c535b519b8b405`
  - Owner 源码 (`t009_nodeactivate_owner.py`): `f0593c49522f78a864b46aebe93179cfc3a4f0704d2832d96cb6885436c87ceb`
  - Terminal EV Helper (`t009_terminal_ev_summary.py`): `be5403d10af5823e64e7febe93473c209fabe5dd2c9c95f9b4a2d00cf607af72`
- **捕获的 6 个身份 PID 原件绑定**（来自 `B/ops/t2/census/T009_shadowfill/stagebackpressure_luna1/runtime_state.json`）：
  1. `685625`: owner (`t009_nodeactivate_owner.py`)
  2. `685627`: gate supervisor (`nodeonly_supervisor.py`)
  3. `685642`: log guard (`nodeonly_log_summary.py`)
  4. `685643`: observer (`nodeonly_health_watch.py`)
  5. `685660`: rpc gate (`nodeonly_rpc_gate.py`)
  6. `685663`: collector (`t009_shadowfiller.py`)

---

## 3. 流式汇总 Helper (`t009_terminal_ev_summary.py`) 架构与设计准则

1. **零外部依赖与流式架构 (Streaming & Pure Standard Library)**：
   - 专为未来在节点机以 `nice -n 19 /usr/bin/python3` 单次单向流式执行而设计，不将大型 `runtime_evidence.jsonl` 或 `evaluations.jsonl` 一次性载入内存，按行流式逐条汇总。
2. **严格 Fail-Closed 防御与安全性**：
   - **生产者完全退出检查 (Process Terminal Guard)**：流式读取收益前必须实测全部 6 个 PID 均已消亡（通过 `/proc/<pid>` 与 `os.kill(pid, 0)` 确认退出）；不以 exit 0 状态伪造完成，存活任一进程即拒绝读取收益 (`PRODUCER_PROCESSES_STILL_ACTIVE`)。
   - **符号链接坚决拒绝 (Symlink Rejection)**：遍历并检查输出目录及文件，发现任何符号链接立即熔断 (`REJECTED_SYMLINK_DETECTED`)。
   - **文件名白名单机制 (Basename Allow-list)**：仅允许读取真实 collector 产出：`evaluations.jsonl`, `runtime_evidence.jsonl`, `sampling_gaps.jsonl`, `api_poll_evidence.jsonl`。
   - **原件静止稳定性校验 (Immobility & Stability)**：流式前后记录比对各文件 `(inode, size, mtime)`，检测并发追加或脏读。
3. **区块连续性与 3 小时窗口客观判据**：
   - 逐行校验 block footer：严格要求单调连续递增，对重组 (`reorg`)、重复 (`dup`)、跳块 (`gap`)、未完成 (`incomplete`)、抽样间隙 (`sampling_gaps`) 严格判定并记录失败原因。
   - 首末完整 footer 时间跨度必须 $\ge 10800.0$ 秒方可计入达成 3 小时目标；`valid_start_epoch`、`target_duration`、`actual_footer_span_seconds` 独立明确记录，不拼接历史窗口。
4. **决策指标与净利润严格定义**：
   - **API 订单流速率**：计算唯一订单数 (`unique_orders_count`)，仅在分母跨度 $\ge 5.0$ 秒时才换算每小时速率 (`unique_orders_per_hour`)，杜绝假 $/h$。
   - **路由与报价归因**：明确记录报价成功率及失败原因分布（如 `EXCLUSIVE_BLOCKED`, `NATIVE_WRAPPER_MISSING_PROOF`, `NO_ROUTE_FOUND` 等）。
   - **净利润确证绝不造假**：因当前未部署链上 exactcall 回调且无真实 gas 测量与税费证明，`gas_status` 判定为 `GAS_UNMEASURED`，净利润状态严格判定为 `UNKNOWN_MISSING_EXACTCALL_GAS_AND_FEE_PROOF`，确证净利置 0；严禁以毛利充当净利，严禁假补零税或虚拟 gas。
   - **因果与 Fill 时序分类**：
     - `earlier_than_fill`：报价完成时间戳确早于 Fill 时间且为跨块判定。
     - `same_block_unknown_timing`：同块日志无法确立块内时序，列为时序未知。
     - `later_than_fill`：晚于链上 Fill。
     - `no_fill_detected`：链上未检测到 Fill。
     - `no_firstseen_clock`：缺少有效时钟。
     - 记录级别与唯一订单级别分别独立计数，分离集合语义。
   - **整数字符串存储精度**：所有原始代币金额、wei 金额均以整数字符串存储，杜绝浮点精度丢失。
   - **退化指标保护 (Degeneracy Guard)**：当样本规模 $n < 5$（如样本数、订单数、区块数 $< 5$）时，显式标记 `DEGENERATE`，并标记 `excluded_from_overall_verdict=true`，排除出总判。
   - **体积上限约束**：最终摘要 JSON 强制限制在 $\le 32768$ 字节 (32KB)，且严禁泄露任何私钥、签名或原始字节码。

---

## 4. 测试验证与结果 (12 passed in 0.05s)
在纯 Mac 本地离线环境中执行测试（外置全新临时目录，保留全部 fixtures）：
```
Command: python3 -m pytest tests/test_t009_terminal_ev_summary.py -v -p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all
```
测试输出：
```
tests/test_t009_terminal_ev_summary.py::test_process_liveness_failclosed_when_pids_active PASSED [  8%]
tests/test_t009_terminal_ev_summary.py::test_collector_dir_security_rejects_symlinks PASSED [ 16%]
tests/test_t009_terminal_ev_summary.py::test_source_and_owner_binding_validation PASSED [ 25%]
tests/test_t009_terminal_ev_summary.py::test_file_stability_guard_detects_mutation PASSED [ 33%]
tests/test_t009_terminal_ev_summary.py::test_footer_continuity_success_and_three_hour_achieved PASSED [ 41%]
tests/test_t009_terminal_ev_summary.py::test_footer_continuity_counterexamples PASSED [ 50%]
tests/test_t009_terminal_ev_summary.py::test_footer_span_insufficient_duration PASSED [ 58%]
tests/test_t009_terminal_ev_summary.py::test_stream_api_evidence_metrics PASSED [ 66%]
tests/test_t009_terminal_ev_summary.py::test_evaluations_profit_isolation_and_fill_causality PASSED [ 75%]
tests/test_t009_terminal_ev_summary.py::test_degeneracy_detection_for_small_n PASSED [ 83%]
tests/test_t009_terminal_ev_summary.py::test_dynamic_verdicts_assembly_no_static_sentences PASSED [ 91%]
tests/test_t009_terminal_ev_summary.py::test_full_pipeline_with_authentic_schema_fixtures PASSED [100%]

============================== 12 passed in 0.05s ==============================
```

---

## 5. 5 项可交付物清单与产物哈希

| 可交付物 | 路径 | 核心哈希 / 规模 | 状态与说明 |
| :--- | :--- | :--- | :--- |
| **1. 终态 EV 流式 Helper** | `tools/chain_census/t009_terminal_ev_summary.py` | `be5403d10af5823e64e7febe93473c209fabe5dd2c9c95f9b4a2d00cf607af72` | 纯 Python 标准库，流式解析，整数字符串，严禁静态预写结论句 |
| **2. 单元与集成测试套件** | `tests/test_t009_terminal_ev_summary.py` | 12 项测试全部 PASSED | 覆盖进程存活拦截、符号链接拒绝、区块连续性反例、净利隔离、退化守卫 |
| **3. 源码包与 Manifest** | `B/ops/t2/census/T009_shadowfill/terminalev_prepare1/t009_terminalev_prepare1_bundle.tar.gz` | `8db300635876f8fcff0ad996194b68e18cd304c1edd5338abacd24d6cf63bb11` (87598 B)<br>Manifest SHA: `a0d619cc6d14de23361fa2bda53abde7c9f51ad65da8881acb124e1a3fa31346` | 完整 CLI 导入闭包，包含 `source_manifest.json` 与 `RUNTIME_CONTRACT.json` |
| **4. 运行候选合同与交付元数据** | `B/ops/t2/census/T009_shadowfill/terminalev_prepare1/delivery.json`<br>`B/ops/t2/census/T009_shadowfill/terminalev_prepare1/SOURCE_ACCEPTANCE_CANDIDATE.json` | `delivery.json` (1186 B)<br>`tests.stdout.txt` (1699 B) | 明确 `accepted=false`, `runtime_started=false`，等待父进程授权 |
| **5. 交付报告与 Git 提交** | `REPORT.md`<br>Git Commit on branch `r20/census-t009-terminalev-prepare1-retry` | 提交包含全量源码与构建工具 | 记录真实 SHA、无假 PASS、无节点动作 |

---

## 6. 运行候选合同说明 (Execution Candidate Contract)
当且仅当未来父进程批准并写入 `SOURCE_ACCEPTANCE.json` (`accepted=true`)，且主采集窗口确认结束、全部 6 个生产 PID 退出之后，节点方可在当前 run 目录下以如下方式一次性执行：
```bash
nice -n 19 /usr/bin/python3 \
  /data/census_work/T009_backpressure_20261008T211100Z/src_terminalev_prepare1/package/tools/chain_census/t009_terminal_ev_summary.py \
  --run-dir /data/census_work/T009_backpressure_20261008T211100Z/run \
  --out-file /data/census_work/T009_backpressure_20261008T211100Z/run/terminal_ev_summary.json
```
当前本批次已完成全部准备与离线验证，准时 STOP。
