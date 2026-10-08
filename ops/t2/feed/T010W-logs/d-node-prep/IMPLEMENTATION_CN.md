# T010W-D1 实现真实只读 8548 采集入口实施与离线验证交付报告

## 一、任务背景与核心目标

父阶段抽查发现旧实现中 `tools/shadow/w3leg_node_adapter.py` 仅有底层数据结构与准入闸门类，缺乏 `__main__`、`argparse` 与实际 `live_ws` 采集驱动，导致执行时直接退出 0，无法作为真实可交付的节点采集入口。

本任务（**T010W-D1**）在独立外置盘工作树 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-node-prep`（分支 `r20/feed-w3leg-node-prep`，基于 `5ec67b0d` 创建）中，严格遵循“纯 Mac 开发 / 离线 Mock 验收，不执行真实节点运行”的最高安全铁律，完整实现了以下核心工程闭环：

1. **真实可用的只读采集器 CLI 与 WS 循环驱动**：
   - 保留原有全部准入结构（`HostGuardrail`, `PoolGetterBudget`, `PoolStateSnapshot`, `DynamicTickRangeCalculator`, `ThreePoolConsistencyGate` 等）；
   - 新增 `NitroWSShadowCollector`：单 Nitro 8548 WebSocket 同时多路复用 `newHeads`、`logs` 订阅以及同连接只读 `eth_call`；
   - 显式维护请求自增序列 ID、订阅 ID 路由、顺序帧计数、断线计数与最终 Closeout 凭据。

2. **绝对严格的安全防御与方法白名单**：
   - 采用标准 `urllib.parse.urlsplit` 严苛校验 URI：仅允许精确 host `127.0.0.1` / `localhost`、port `8548`；严禁带 userinfo、严禁重定向或外部 IP；
   - 严禁代理环境：检测到任何代理环境变量（`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` 等）直接拦截；
   - 严格只读 RPC 方法允许列表：仅允许 `eth_subscribe`（限定 `logs` 与 `newHeads`）、`eth_unsubscribe`、`eth_getLogs`、`eth_getBlockByHash`、`eth_blockNumber`、`eth_call`；任何写方法、签名方法或未授权调用一律拒绝；
   - 0 敏感路径读取：不读取任何 secret、token 或 signer 密钥；不配置任何 livearmed 变量。

3. **真数据路径架构（节点 0 文件写入，数据纯流式回流 Mac）**：
   - Linux 节点端：通过 SSH stdin/mem 内存以 `nice 19` 运行临时 helper，不落任何本地磁盘文件（不写 `/tmp`、不写 `/data`、不启动服务）；
   - 数据通道：业务数据一律通过 `stdout` 以结构化 JSONL 流式输出并累加 SHA256 摘要；脱敏状态与心跳一律通过 `stderr` 打印；
   - Mac 端 Launcher：由本地进程捕获标准输出并落盘到 Mac 外置盘目录（`/Volumes/My Passport/Local-Migrations/jobs2/...`），记录精准 PID，支持随时安全终止与退场 EOF 证据核算。

4. **链上状态真实解码与 Rust 3-Leg Adapter 契约整合**：
   - 实现了真实的 `PoolGetterDecoder`：覆盖 Uniswap V2 `getReserves`、Uniswap V3 `slot0`（含 signed int24 补码还原）、`liquidity`、`fee`；
   - 状态未闭合或不支持池型显式标记 `UNKNOWN` 或拒绝资格（输出 `UNSUPPORTED_STATE_PATHS.md`）；绝不在 WS 上虚构 storage diff，绝不假造数据；
   - 产出符合 `rh-w3leg-shadow --batch-touched-jsonl` 的请求契约标准。

---

## 二、代码改动与交付物清单

### 1. 核心源码修改与新增
- `tools/shadow/w3leg_node_adapter.py` (SHA256: `49a63756b51f06e0234fc950cca7266bd52e16461f79bb357ce7ac35013efa19`)
  - 扩展 URI 验证器 `validate_nitro_ws_endpoint`
  - 扩展 RPC 方法守卫 `guard_shadow_rpc_method`
  - 实现真实只读解码器 `PoolGetterDecoder`
  - 实现单连接双订阅与只读 RPC 多路复用器 `NitroWSShadowCollector`
  - 实现内置离线确定性模拟通道 `FakeWsTransport`
  - 实现完整命令行入口 `parse_args` 与 `main()`
- `tests/test_w3leg_node_prep.py` (SHA256: `a03ee56aa30b9c20328082b07c082f41cc913fd23cc25f0e187af5af751f0fe2`)
  - 覆盖端点安全校验、方法白名单、V2/V3 解码、单连接双订阅多路复用、护栏分支拦截、Rust 契约与反粉饰数据源属性。

### 2. 调度与审查脚本 (ops/t2/feed/T010W-logs/d-node-prep/scripts/)
- `start_node_shadow.sh` (SHA256: `53b1601d2a56c51a18e7149585a744c5e71aadea82955446d7df8f35b3278b60`)
  - 包含 `SCHEDULED_BY_BRAIN=1` 门禁与根盘 `< 85%` 校验；
  - 采用 reviewable 模式：打印完整的节点 SSH 内存管道启动命令，待主脑确认排程，开发环境下不盲目执行。
- `stop_node_shadow.sh` (SHA256: `a51473df6f7d81e0c44b4f3f2f423d2cb474117246625eb3725bb1a65dce6d76`)
  - 依据 PID 发送 SIGTERM 并优雅等待，超时 SIGKILL，彻底防止孤儿进程。
- `closeout_node_shadow.sh` (SHA256: `08f9b6e545c3c64a5a0699cf075aae0120bc7b9d6ed3be63490da5575ce7e0eb`)
  - 提取数据流尾部 EOF 凭证，核算行数、字节数、SHA256 完整性摘要。

### 3. 文档与产物
- `UNSUPPORTED_STATE_PATHS.md`: 明确支持的池型与不支持 State 路径清单
- `SOURCE_READY.json`: 源码校验与安全合规凭据
- `RESULT.json`: 结构化测试结果与护栏评估指标
- `test_run.stdout.log`: 完整 14 项单元测试通过日志
- `fixture_session/`: 离线确定性 mock 采集流与审计证据 (`CLOSEOUT_SUMMARY.json`, `CLOSEOUT_REPORT_CN.md`)

---

## 三、测试与离线确定性验收数据

### 1. 单元测试全集核验
执行命令：
```bash
pytest -v tests/test_w3leg_node_adapter.py tests/test_w3leg_gate_verdict.py tests/test_w3leg_node_prep.py
```
**实测结果**：
- 测试总数: 14 项
- 通过项数: 14 项
- 失败项数: 0 项
- 执行耗时: 0.10s (绝对耗时)
- 退出码: 0

详细明细：
1. `test_w3leg_node_adapter.py::test_host_guardrail_disk_and_p4`: PASSED
2. `test_w3leg_node_adapter.py::test_poolgetter_budget_limits`: PASSED
3. `test_w3leg_node_adapter.py::test_dynamic_tick_range_model`: PASSED
4. `test_w3leg_node_adapter.py::test_three_pool_consistency_gate_and_reorg`: PASSED
5. `test_w3leg_gate_verdict.py::test_gate_verdict_filters_ineligible_records`: PASSED
6. `test_w3leg_gate_verdict.py::test_zero_denominator_degeneracy`: PASSED
7. `test_w3leg_gate_verdict.py::test_sufficient_sample_verdict`: PASSED
8. `test_w3leg_node_prep.py::test_nitro_ws_endpoint_validation`: PASSED
9. `test_w3leg_node_prep.py::test_shadow_rpc_method_allowlist`: PASSED
10. `test_w3leg_node_prep.py::test_pool_getter_decoder_v2_v3`: PASSED
11. `test_w3leg_node_prep.py::test_nitro_ws_single_connection_multiplex_and_closeout`: PASSED
12. `test_w3leg_node_prep.py::test_guardrails_active_branches`: PASSED
13. `test_w3leg_node_prep.py::test_rust_batch_touched_record_contract`: PASSED
14. `test_w3leg_node_prep.py::test_anti_whitewashing_fixture_source_attribution`: PASSED

### 2. 静态安全与违禁代码扫描
执行静态扫描：
```bash
python3 -c "from tools.shadow.safety import assert_no_signing_source; from pathlib import Path; assert_no_signing_source(Path('tools/shadow')); print('SAFETY SCAN PASSED')"
```
输出：`SAFETY SCAN PASSED`（无任何私钥、签名或广播违规词）。

### 3. 离线 Mock 数据流与退场凭据审计
在完全离线无节点连接环境下，通过 `--mode fixture --fake-transport` 生成数据流，并由 `closeout_node_shadow.sh` 核算：
- 节点端磁盘写入量: `0 Bytes` (纯内存标准输出管道流向 Mac)
- Mac 外置盘接收记录行数: `11`
- 数据总字节数: `2821 Bytes`
- 数据流 SHA256: `940019c058c876e47877ae502778f5c749132bb494f8d82f29153f2407fdba7e`
- 数据源属性标注: `FIXTURE` (严格保持，不假称真实 fillrate)

---

## 四、反粉饰铁律与退化说明

1. **客观判据与数据翻转**：
   所有判断（根盘使用率、Nice 级别、P4 窗口、Head Lag、同 Hash 校验、Tick 覆盖跨度）均由底层变量实时计算后拼接生成，无死静态结论；
2. **拒绝形容词替代计算**：
   任何比较均附带实际数值与差值（例如根盘使用率实测 90.40% 超过阈值 85.00%，差值 +5.40% 即刻拦截退出 85）；
3. **退化隔离**：
   离线验收样本数据中，分母不足 30 时显式标记 `DEGENERATE` 并排除出总裁决，数据源属性严格标识为 `FIXTURE`，不宣称“node ready”或真实 fillrate。
