# T010W-D2 实际节点运行护栏修复技术实施报告 (Mac离线/Mock验收)

## 1. 架构目标与本批次修复背景

在父验收 D1 阶段，14 项单元测试已通过且新增了单 WebSocket 多路复用循环，但父审查指出了 5 项安全护栏缺陷，导致系统未达到生产就绪标准：
1. `HostGuardrail.p4_window_active` 仅为内存变量，未检测节点真实 `/data/census_work/P4_WINDOW` 标记，且 `check_all` 未包含 `nice` 级别校验；
2. `headlag` 延迟超限仅打印 stderr 警告，既未丢弃超限区块，也未在持续超限时终止退出；
3. `stop_node_shadow.sh` 未核验目标进程的命令特征与启动身份，且存在 `rm -f ${PID_FILE}` 的高危删除行为；
4. `start_node_shadow.sh` 存在 `ws://127.0.0.1:8548*` 端口通配隐患（可能放行 `85480`），使用了字符串拼接执行，且检查了 Mac 本地根盘而非节点远程根盘；
5. `FakeWsTransport` 在未注入 mock transport 时存在回退调用真实 `websockets.connect` 的隐式 socket 泄漏风险。

在 D2 阶段，立足第一性原理（First Principles Thinking），严格按照 KISS 原则完成上述 5 项护栏的刚性闭环。

---

## 2. 核心护栏强化实现细节

### 2.1 P4 窗口检测与周期性轮询 (`tools/shadow/w3leg_node_adapter.py`)
- **真实节点路径联动**：`HostGuardrail` 增加 `p4_window_file: Path = Path("/data/census_work/P4_WINDOW")`，在非 mock 模式下直接通过文件系统存在性判定；
- **可注入 Checker**：提供 `mock_p4_checker: Optional[Callable[[], bool]]`，在单元测试与离线演练中模拟动态突发 P4 窗口；
- **轮询切片唤醒**：在 WebSocket 接收循环中，设置 `wait_slice = min(1.0, max(0.01, deadline - time.time()))`。即使无消息帧推送，每 1.0 秒最多唤醒一次执行 `check_all()`，确保突发 P4 窗口能在 1 秒内被感知并立即退场。

### 2.2 严格优先级核验 (`check_nice_level`)
- `HostGuardrail.check_all()` 强制纳入 `check_nice_level()`；
- 若当前进程 nice 级别 `< 19`（默认需 >= 19），直接判定失败并返回 `NICE_LEVEL_INSUFFICIENT`，主循环启动前拦截并 exit 85。

### 2.3 Head Lag 单块丢弃与持续失配终止 (`HeadLagGuardrail`)
- **单块短 lag**（`lag > max_head_lag_s` 且持续时长 `< 30.0s`）：
  - 递增 `head_lag_violations += 1`；
  - 丢弃该区块：跳过一致性闸门摄入（`process_new_head`），不向 stdout 写入 `CANONICAL_HEAD`；
- **持续失配超限**（连续失配持续时长 `now - continuous_mismatch_start >= 30.0s`）：
  - 抛出 `SecurityDisciplineViolation("HEAD_LAG_CONTINUOUS_MISMATCH_TERMINATION: ...")`；
  - 触发采集整窗终止退场，生成退出码非 0（exit 86）与最终 EOF 审计摘要。

### 2.4 Fake Transport 刚性拒绝与防隐式真实 Socket
- 若 `is_mock_fixture=True` 但 `transport is None`：
  - 立即抛出 `SecurityDisciplineViolation("FIXTURE_MODE_REQUIRES_EXPLICIT_TRANSPORT")`；
  - 严禁隐式回退到 `websockets.connect`。

### 2.5 严格订阅地址白名单与全链 logs 封禁
- `subscribe_logs` 强制要求传入非空地址列表 `addresses: List[str]`；
- 每个地址必须匹配以太坊 20 字节规范（`^0x[0-9a-fA-F]{40}$`）；
- 禁止全网无过滤订阅 `params=[{}]`。

### 2.6 单连接双订阅乱序 ID 动态匹配
- 维护 `pending_subscriptions: Dict[int, str]`；
- 根据 RPC 返回的 `id` 动态查找对应的 topic（`newHeads` 或 `logs`），解除硬编码 `id == 1 / 2` 的限制，从容应对乱序网络响应。

### 2.7 数据流字段完整性
- 规范化 `CANONICAL_HEAD` 与 `FILTERED_LOG` 输出，确保包含：`mono_ns`、`wall_ns`、`head_lag_s`、`block_hash`、`tx_hash`、`log_index`、`removed`。

---

## 3. 启动与停止脚本强化实现 (`scripts/`)

### 3.1 `start_node_shadow.sh`
- **外置目录**：Mac 输出严格置于 `/Volumes/My Passport/Local-Migrations/jobs2/node_shadow_runs/`；
- **精确端口核验**：通过内置 Python URI parser 严格校验端口必须精确为 8548，严禁使用通配符（如 `8548*` 导致 `85480` 漏过），严禁 userinfo 与代理环境变量；
- **远程节点空间预检**：定义通过 SSH 在远程节点内存中执行预检（检查节点挂载点 `/` 与 `/data/census_work/P4_WINDOW`），杜绝用 Mac 本机磁盘代替节点磁盘；
- **直接 argv 启动**：使用纯数组和管道重定向传递 Python 代码至 SSH stdin，节点端零磁盘文件写入；
- **确切身份记录**：记录精确 PID、启动用户、时间戳、命令特征及会话 ID 到 `node_shadow.identity.json` 与 `node_shadow.pid`。

### 3.2 `stop_node_shadow.sh`
- **双重身份匹配核验**：读取 PID 后，通过 `ps -p "$PID" -o user=,command=` 核验运行用户与命令行特征；
- **防 PID 复用误杀**：若 PID 存在但属于其他用户或命令特征不匹配，立即拒绝终止并 exit 3 或 4，防止误杀系统关键服务或其他生产进程；
- **禁止自动删除**：严禁执行 `rm`, `unlink`。保留 `node_shadow.pid` 与 `node_shadow.identity.json`，追加 `node_shadow.stopped.json` 供全生命周期审计追踪。

### 3.3 `closeout_node_shadow.sh`
- 动态汇总计算流总行数、字节数、SHA256 摘要、分类事件计数（`CANONICAL_HEAD`, `FILTERED_LOG`, `CLOSEOUT_EOF`）；
- 杜绝预写死任何定性结论。

---

## 4. 测试与验证矩阵

测试套件包含 24 项测试（14 项 D1 基线测试 + 10 项 D2 深度反例与极限测试），实现 100% 通过：
1. `test_host_guardrail_disk_and_p4`: 根盘超限与 P4 避让基线测试
2. `test_poolgetter_budget_limits`: PoolGetter 调用限额与 QPS 滑动窗口基线测试
3. `test_dynamic_tick_range_model`: 动态 tick 区间必要覆盖基线测试
4. `test_three_pool_consistency_gate_and_reorg`: 三池同 hash 一致性与 reorg 探测基线测试
5. `test_gate_verdict_filters_ineligible_records`: 闸门判据过滤基线测试
6. `test_zero_denominator_degeneracy`: 退化判据排除基线测试
7. `test_sufficient_sample_verdict`: 充分样本裁决基线测试
8. `test_nitro_ws_endpoint_validation`: 端点基础校验基线测试
9. `test_shadow_rpc_method_allowlist`: 只读 RPC 允许列表基线测试
10. `test_pool_getter_decoder_v2_v3`: V2/V3 ABI 解码基线测试
11. `test_nitro_ws_single_connection_multiplex_and_closeout`: 单连接多路复用基线测试
12. `test_guardrails_active_branches`: 活跃分支护栏基线测试
13. `test_rust_batch_touched_record_contract`: Rust batch touched 契约基线测试
14. `test_anti_whitewashing_fixture_source_attribution`: 防伪洗 FIXTURE 溯源基线测试
15. `test_nitro_ws_single_connection_out_of_order_sub_ids`: 单连接双订阅乱序 ID 解析反例测试 (新增)
16. `test_logs_subscription_address_whitelist_enforced`: logs 订阅白名单强制约束反例测试 (新增)
17. `test_fake_mode_rejects_missing_transport`: fixture 模式缺少 transport 立即拒绝反例测试 (新增)
18. `test_guardrail_nice_level_check_all_fails`: nice 不足 19 时 check_all 刚性失败反例测试 (新增)
19. `test_p4_window_appears_during_active_session`: 会话中突发 P4 窗口即时中止反例测试 (新增)
20. `test_head_lag_drops_single_block_but_continues`: 单块 headlag 超限丢弃反例测试 (新增)
21. `test_head_lag_continuous_mismatch_terminates_session`: 持续 headlag >= 30s 终止整窗反例测试 (新增)
22. `test_ws_endpoint_rejects_85480_and_bad_port`: 端口 85480 拒绝反例测试 (新增)
23. `test_stop_script_identity_and_pid_audit_preserved`: stop 脚本身份核验、防 PID 复用与保留 PID 审计测试 (新增)
24. `test_start_script_no_node_disk_write_contract`: 节点 0 文件写与无动态拼接执行契约测试 (新增)
