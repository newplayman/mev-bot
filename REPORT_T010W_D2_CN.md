# T010W-D2 实际节点运行护栏修复验收报告 (纯Mac/Mock)

## 1. 任务背景与执行准则
- **任务代号**: T010W-D2
- **阶段目标**: 修复 D1 阶段被拒收的 5 大实际节点运行护栏与防注入缺陷
- **基线提交**: `c42b05d211df25f17abb66645d81a13e1eb3e589`
- **当前分支**: `r20/feed-w3leg-node-prep`
- **执行环境**: 纯 Mac 离线开发与 Mock 验收，严格禁止向节点发送 SSH/RPC/外部 feed/代理

---

## 2. 核心缺陷项与修复闭环核验

| 序号 | D1 父验收拒收项 | D2 修复实现 | 验证用例 / 证据 |
|---|---|---|---|
| 1 | `HostGuardrail.p4_window_active` 仅内存值，不查节点 `/data/census_work/P4_WINDOW`；`check_all` 不查 `nice` | 接入真实路径 `Path("/data/census_work/P4_WINDOW")` 与注入 checker；WS 循环切片 1.0s 轮询；`check_all` 必查 `nice >= 19` | `test_p4_window_appears_during_active_session`<br>`test_guardrail_nice_level_check_all_fails` |
| 2 | `headlag` 超限仅警告不停 | 单块超限丢弃不入链；连续失配持续 `>= 30.0s` 刚性终止整窗退出 86 | `test_head_lag_drops_single_block_but_continues`<br>`test_head_lag_continuous_mismatch_terminates_session` |
| 3 | `stop` 未核身份且 `rm -f PID_FILE` | 双重核验运行用户与命令签名；PID 复用拒绝终止并 exit 3/4；严禁 rm，保留 PID 与 identity 审计文件 | `test_stop_script_identity_and_pid_audit_preserved` |
| 4 | `start` 端点通配 `8548*`、eval 拼接、检查 Mac 根盘而非节点 | Python URI 严格校验 host/port（拒绝 `85480`）；杜绝字符串拼接执行；节点零落盘预检定义；确切 PID+身份文件 | `test_ws_endpoint_rejects_85480_and_bad_port`<br>`test_start_script_no_node_disk_write_contract` |
| 5 | `fake_transport` 无注入时可能回退到真实 connect | `is_mock_fixture=True` 缺少 transport 立即拒绝并退出 86，严禁隐式 socket | `test_fake_mode_rejects_missing_transport` |
| 6 | logs 订阅未传地址，输出遗漏关键字段 | 强制要求非空白名单；JSONL 输出补齐 `mono_ns`, `wall_ns`, `blockHash`, `txHash`, `logIndex`, `removed` | `test_logs_subscription_address_whitelist_enforced`<br>`test_nitro_ws_single_connection_out_of_order_sub_ids` |

---

## 3. 测试与度量计算结果 (基于事实与判据，杜绝粉饰)

- **总执行测试数**: 24
- **测试通过数**: 24
- **测试失败数**: 0
- **测试通过率**: 100.0% (24 / 24)
- **测试套件耗时**: 0.13s
- **Mock 会话流记录行数**: 11
- **Mock 会话数据大小**: 3855 Bytes
- **Mock 会话数据 SHA256**: `eebdce4d55f00c51d975aa9ca15fbb8e19869ce5be978dd38d0fe40cb5ab474a`
- **节点磁盘写入量**: 0 Bytes (纯 SSH stdin 管道流向 Mac 外置盘)

---

## 4. 生产准入裁决与未就绪路径声明

- **SAFE_TRANSPORT_INGESTION_READY**: `TRUE` (只读 WebSocket 8548 多路复用采集器与主机护栏全部就绪)
- **NODE_READY_FOR_PRODUCTION**: `FALSE`
- **依据与事实**:
  1. 真实链上报价 (Real Quote) 与 HashGetter 状态为 `NOT_IMPLEMENTED`；静态 ABI 表与 mock touched 记录仅为离线解码与契约定义，不能伪称真实报价已就绪；
  2. 完整状态回放与 tick 树机模块状态为 `NOT_IMPLEMENTED`，规划由 D3 阶段独立实现；
  3. 严格遵循离线纪律，未执行任何线上网络与节点 SSH。
