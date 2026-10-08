# T-007 与 T-009 端口及 CPU 协同调度协议方案 (PORT_CPU_COORDINATION_PLAN)

**版本**：v1.0  
**制定主体**：T-007 影子实验准备工作组  
**执行基准**：Commit `b4aee9a7` (Gate Commit) / Source SHA `ec1e79a1` (Supervisor Source SHA)  
**当前状态**：`PREPARED_STOP_NOT_RUN` (全节点离线代码与启动合同闭合阶段，绝对 NOT_RUN)  

---

## 1. 现状事实实测审计与背景

1. **实测节点端口与进程状态 (2026-10-08T17:35:00Z 实测留证)**：
   - **T009 v6 状态**：实际已完全退出 (`STOPPED`)，`ps aux` 无任何 `nodeonly_rpc_gate`、`nodeonly_supervisor` 或 `t009` 进程存活；
   - **端口 18600 状态**：`PORT_18600_FREE` (无任何监听进程)；
   - **历史 Health 文件状态**：`/data/census_work/T009_nodeactivate_luna_v6_20261008T1702Z/run/health.json` 为 17:08 UTC 生成的历史残留，记录年龄已超过 1800 秒，**属于严重过期失效文件，严禁作为当前健康依据引用，全面 Fail-Closed 拒认**；
   - **竞争 Engine 状态**：节点当前运行中的 `rh-engine` 进程数量为 0。

2. **核心纪律要求**：
   - **脚本禁止写死静态结论句**：所有判定句必须由判据变量（如 `port_status`、`health_age_s`、`engine_count` 等）动态拼装，能随实测数据实时翻转。结论为负是完全可接受的客观事实，严禁粉饰。
   - **禁止形容词替代计算**：所有指标必须有数值和差值支撑；做不出折算的显式注明「无法折算，原因是 X」。
   - **判据退化显式剔除**：分母接近 0 或样本量不足的档显式标为 `DEGENERATE`，不混入总裁决。

---

## 2. 独立新 Gate + Owner 闭包规格

为彻底摆脱对已 STOP 的 T009 历史健康文件的依赖，T-007 构建完全自包含的独立新 Gate + Owner 闭包：

1. **代码与版本审定**：
   - Gate Commit SHA：`b4aee9a7c34089c42c73a7db4cbadd450db57a31`
   - Gate Supervisor Source SHA：`ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac`
   - 依赖文件清单：
     - `tools/chain_census/nodeonly_rpc_gate.py`
     - `tools/chain_census/nodeonly_supervisor.py`
     - `tools/chain_census/nodeonly_health_watch.py`
     - `tools/chain_census/nodeonly_log_summary.py`
     - `tools/chain_census/nodeonly_stop.py`
     - `tools/chain_census/t007_gate_owner.py`
2. **独立运行目录结构**：
   - 独立 Gate 工作根目录：`/data/census_work/t007_shadow_expansion/nodepacket/gate`
   - 独立 Health 输出路径：`/data/census_work/t007_shadow_expansion/nodepacket/gate/run/health.json`
   - 独立 PID 文件：`/data/census_work/t007_shadow_expansion/nodepacket/gate/run/gate.pid`
   - 独立日志输出：`/data/census_work/t007_shadow_expansion/nodepacket/gate/run/gate.stdout.log`
3. **独立 Gate 启动与停止管理**：
   - 启动入口：`bash scripts/start_gate.sh`
   - 停止入口：`bash scripts/stop_gate.sh`
   - **停止纪律**：仅通过 `t007_gate_owner.py stop` 依照 `gate.pid` 精确终止属于 T007 的 Gate 进程，**绝对严禁杀其它线的进程，绝对严禁触碰全局 P4 文件**。

---

## 3. 端口 18600 协同与调度协议

`127.0.0.1:18600` 是本节点运行只读研究健康网关的法定端口。为避免 T007 与 T009 之间产生端口冲突或进程互杀，严格执行以下先占与共享协议：

### 规则 A：先占与共享原则 (T007 率先拉起场景)
1. 当 T007 收到明确启动授权拉起独立 Gate 时，检测到 18600 端口为空闲，T007 独占监听 18600；
2. 若 T009 随后修复并准备拉起：
   - T009 启动前必须探测 18600 端口；
   - 发现 18600 已被占用，且对应的 `health.json` 年龄 `<= 1.0s`、Gate 源码 SHA 校验匹配 `ec1e79a1` 时，**T009 必须直接共享该活动健康 Gate**（即将其上游 RPC 指向 `http://127.0.0.1:18600`）；
   - **T009 绝对禁止启动第二个 Gate 导致端口绑定冲突，更绝对禁止向 T007 的 Gate 发送 SIGTERM / SIGKILL 信号**。

### 规则 B：反向共享原则 (T009 率先拉起场景)
1. 若 T009 修复并在 T007 启动前率先拉起了健康 Gate 并监听 18600；
2. T007 执行预飞或启动时，检测到 18600 已在监听：
   - T007 会自动探测外部健康文件（通过 `--existing-health` 参数验证）；
   - 若实测年龄 `<= 1.0s` 且健康状态为 `HEALTHY_NODE_ONLY`，T007 **直接复用该活动 Gate**，跳过本地 Gate 拉起过程；
   - 若 18600 被占用但健康文件过期或缺失，T007 坚决拒绝强行抢占端口，状态标记为 `BLOCKED_WAITING_RUNNING_GATE`。

### 规则 C：串行容错原则 (配置冲突或不兼容场景)
1. 若双方存在不可兼容的 Gate 配置需求，双方任务必须严格**串行执行**；
2. 在前序任务完整执行完毕（退出码 0，且调用自身精确 own stop 释放 18600 端口）后，后续任务方可拉起 Gate；
3. 任何一方均不得在另一方会话未完成时抢占端口。

---

## 4. CPU 与 Engine 调度互斥协议

全节点底层计算资源有限，多 Engine 并发运行会导致 Nitro Head 处理延迟上升（`node_arrival_age_s > 1.0s`），从而引发 Gate 熔断。

1. **单 Engine 互斥铁律**：
   - **全节点全时刻至多允许 1 个 `rh-engine` 实例运行**；
   - T-007 内部严格串行：Phase A (3023 池) 完成并退出后，经分析验证通过，方可拉起 Phase B (3101 池)；
   - T-007 与 T009 跨任务互斥：若 T009 正在运行 Engine，T007 必须排队挂起；反之亦然。
2. **调度优先级纪律**：
   - 所有研究类子进程（包括 Supervisor、Engine、Fillsim、Gate、Health Watch）必须以 `nice 19` 调度执行，确保绝对不挤占系统守护进程与 Nitro 节点底层核心。
3. **启动前互斥强校验**：
   - 启动 Engine 前必须执行 `pgrep -f rh-engine`；
   - 实测竞争数量若 $> 0$，立即 Fail-Closed 终止启动并报错 `FAIL_CLOSED: COMPETING_RH_ENGINE_PROCESS_DETECTED`。

---

## 5. 元数据缺失 658 池不可假支持审计

在候选池扩展过程中，严格遵循事实为本的元数据审计：

1. **池集合统计明细**：
   - 候选池总数：3759 个；
   - Phase A 基线池：3023 个；
   - 补集候选池：736 个；
   - 补集成功解析元数据池：78 个；
   - Phase B 最终实际池数：3101 个（3023 + 78）；
   - **元数据缺失池：658 个**。
2. **拒绝假支持与零 Mock 铁律**：
   - 这 658 个池因链上工厂事件缺乏有效 poolId、缺失代币地址或缺失费率模型，属于真实的 `missing_from_source`；
   - **严禁为了凑数或虚构覆盖率而 mock 假元数据，严禁假装支持！**
   - Phase B 严格且仅包含 3101 个真实解析完毕的池，658 个池在元数据审计中显式标为 `REJECTED_UNSUPPORTED_METADATA_GAP` 并保持未覆盖。
